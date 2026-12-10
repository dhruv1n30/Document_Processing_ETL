"""Find the passages that may answer a question (SQLite full-text search, BM25 ranking).

Why this and not embeddings? It needs no extra Gemini calls (free-tier friendly), it matches exact
numbers and names well, and every hit is a chunk with a page and a region. See ARCHITECTURE.md.

For every selected document we take the best few tables AND the best few text/figure chunks, so a
cross-document question always gets evidence from each document.
"""

import re
import json

from app.core import db
from app.core.config import settings

STOP_WORDS = {
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'did', 'do', 'does', 'for', 'from', 'had', 'has',
    'have', 'how', 'in', 'is', 'it', 'its', 'of', 'on', 'or', 'than', 'that', 'the', 'their', 'there',
    'these', 'this', 'to', 'was', 'were', 'what', 'when', 'where', 'which', 'who', 'with', 'about',
    'according', 'between', 'compare', 'much', 'many',
}  # fmt: skip


def make_fts_query(question: str) -> str | None:
    """'What was Acme's R&D in 2022?' -> '"acme" OR "research" OR "development" OR "2022"'."""
    text = question.lower().replace('r&d', 'research development')
    words = [w for w in re.findall(r'[a-z0-9]+', text) if w not in STOP_WORDS and len(w) > 1]
    unique_words = list(dict.fromkeys(words))
    return ' OR '.join(f'"{w}"' for w in unique_words) or None


def best_chunks(query: str, doc_id: str, tables: bool, limit: int) -> list[dict]:
    kind_test = "= 'table'" if tables else "!= 'table'"
    rows = db.fetch_all(
        f"""
        SELECT c.id, c.doc_id, c.page_no, c.kind, c.table_id, c.label, c.text, c.bbox, d.filename
        FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.chunk_id JOIN documents d ON d.id = c.doc_id
        WHERE chunks_fts MATCH ? AND chunks_fts.doc_id = ? AND chunks_fts.kind {kind_test}
        ORDER BY bm25(chunks_fts) LIMIT ?
        """,  # noqa: S608 - kind_test is one of two fixed strings, never user input
        (query, doc_id, limit),
    )
    for row in rows:
        row['bbox'] = json.loads(row['bbox'])
    return rows


def ready_document_ids(doc_ids: list[str] | None) -> list[str]:
    """The documents we may search: ready ones, narrowed to the user's selection if there is one."""
    rows = db.fetch_all("SELECT id FROM documents WHERE status = 'ready' ORDER BY created_at")
    ready = [r['id'] for r in rows]
    return [d for d in ready if d in doc_ids] if doc_ids else ready


def search(question: str, doc_ids: list[str]) -> list[dict]:
    """Chunks for the prompt, numbered S1, S2, ... The model cites these numbers."""
    query = make_fts_query(question)
    if not query:
        return []

    sources: list[dict] = []
    for doc_id in doc_ids:
        sources += best_chunks(query, doc_id, tables=True, limit=settings.TABLE_CHUNKS_PER_DOC)
        sources += best_chunks(query, doc_id, tables=False, limit=settings.TEXT_CHUNKS_PER_DOC)
    for number, source in enumerate(sources, start=1):
        source['source_id'] = number
    return sources
