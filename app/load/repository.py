"""LOAD: every database write of the ETL pipeline lives here.

The key idea is `save_page`: all rows of one page are written in a single transaction, and the
page is marked 'done' in the same transaction. That is the checkpoint. If anything fails before it,
nothing of that page is stored, and a retry simply starts again at that page.
"""

import json
import time

from loguru import logger

from app.core import db
from app.models.page import PageData
from app.transformation.tables import parse_number, looks_like_continuation
from app.transformation.chunking import table_chunks

LEASE_SECONDS = 180  # a worker owns a document this long; it renews the lease after every page


def search_name(filename: str) -> str:
    """'acme_corp_10k_2022.pdf' -> 'acme corp 10k 2022' (added to the search index so company names match)."""
    stem = filename.rsplit('.', 1)[0]
    return stem.replace('_', ' ').replace('-', ' ')


def _insert_chunk(
    conn, name: str, doc_id: str, page_no: int, table_id: int | None, chunk: dict
) -> None:
    """Store one chunk and its search-index row (`name` is the file name, so company names match)."""
    chunk_id = conn.execute(
        'INSERT INTO chunks (doc_id, page_no, kind, table_id, label, text, bbox) VALUES (?,?,?,?,?,?,?)',
        (
            doc_id,
            page_no,
            chunk['kind'],
            table_id,
            chunk['label'],
            chunk['text'],
            json.dumps(chunk['bbox']),
        ),
    ).lastrowid
    conn.execute(
        'INSERT INTO chunks_fts (text, chunk_id, doc_id, kind) VALUES (?,?,?,?)',
        (f'{name} {chunk["text"]}', chunk_id, doc_id, chunk['kind']),
    )


def table_rows(table_id: int, n_rows: int) -> list[list[str]]:
    """The cells of a stored table, put back into rows."""
    cells = db.fetch_all(
        'SELECT row_idx, text FROM table_cells WHERE table_id=? ORDER BY row_idx, col_idx',
        (table_id,),
    )
    rows: list[list[str]] = [[] for _ in range(n_rows)]
    for cell in cells:
        rows[cell['row_idx']].append(cell['text'])
    return rows


# ---------------------------------------------------------------- documents


def create_document(
    doc_id: str, filename: str, sha256: str, file_path: str, page_count: int
) -> None:
    with db.transaction() as conn:
        conn.execute(
            'INSERT INTO documents (id, filename, sha256, file_path, page_count, created_at) VALUES (?,?,?,?,?,?)',
            (doc_id, filename, sha256, file_path, page_count, time.time()),
        )
        conn.executemany(
            'INSERT INTO pages (doc_id, page_no) VALUES (?, ?)',
            [(doc_id, n) for n in range(1, page_count + 1)],
        )


def get_document(doc_id: str) -> dict | None:
    return db.fetch_one('SELECT * FROM documents WHERE id = ?', (doc_id,))


def list_documents() -> list[dict]:
    """Every document with the numbers shown in the library table."""
    return db.fetch_all(
        """
        SELECT d.*,
          (SELECT COUNT(*) FROM pages p WHERE p.doc_id = d.id AND p.status = 'done') AS pages_done,
          (SELECT COUNT(*) FROM doc_tables t WHERE t.doc_id = d.id) AS table_count,
          (SELECT COUNT(*) FROM chunks c WHERE c.doc_id = d.id AND c.kind = 'figure') AS figure_count,
          (SELECT COUNT(*) FROM issues i WHERE i.doc_id = d.id) AS issue_count,
          (SELECT COUNT(*) FROM llm_calls l WHERE l.doc_id = d.id) AS llm_calls,
          (SELECT COUNT(*) FROM llm_calls l WHERE l.doc_id = d.id AND l.status = 'error') AS llm_failures,
          (SELECT COALESCE(SUM(l.total_tokens), 0) FROM llm_calls l WHERE l.doc_id = d.id) AS tokens
        FROM documents d ORDER BY d.created_at DESC
        """
    )


def delete_document(doc_id: str) -> None:
    with db.transaction() as conn:
        conn.execute('DELETE FROM chunks_fts WHERE doc_id = ?', (doc_id,))
        conn.execute('DELETE FROM documents WHERE id = ?', (doc_id,))  # other tables cascade


# ---------------------------------------------------------------- job queue


def claim_next_document() -> str | None:
    """Take one document to process. Safe with many workers: the UPDATE is atomic, so only one wins.

    A document is up for grabs when it is queued (and its retry delay has passed), or when it is
    'processing' but the worker that owned it died (its lease ran out).
    """
    now = time.time()
    row = db.fetch_one(
        """
        UPDATE documents SET status = 'processing', lease_until = ?
        WHERE id = (
            SELECT id FROM documents
            WHERE (status = 'queued' AND not_before <= ?) OR (status = 'processing' AND lease_until < ?)
            ORDER BY created_at LIMIT 1
        )
        RETURNING id
        """,
        (now + LEASE_SECONDS, now, now),
    )
    return row['id'] if row else None


def set_stage(doc_id: str, stage: str) -> None:
    """Tell the UI what we are doing. This also renews the lease (a heartbeat)."""
    db.run(
        'UPDATE documents SET stage = ?, lease_until = ? WHERE id = ?',
        (stage, time.time() + LEASE_SECONDS, doc_id),
    )


def mark_ready(doc_id: str, seconds: float) -> None:
    db.run(
        "UPDATE documents SET status='ready', stage='ready', error=NULL, lease_until=0, "
        'processing_seconds = processing_seconds + ? WHERE id = ?',
        (round(seconds, 1), doc_id),
    )


def mark_failed(doc_id: str, error: str, seconds: float = 0) -> None:
    db.run(
        "UPDATE documents SET status='failed', error=?, lease_until=0, "
        'processing_seconds = processing_seconds + ? WHERE id = ?',
        (error[:500], round(seconds, 1), doc_id),
    )


def requeue(
    doc_id: str, delay: float, error: str, count_attempt: bool = True, seconds: float = 0
) -> None:
    """Put the document back in the queue to run again after `delay` seconds."""
    db.run(
        "UPDATE documents SET status='queued', stage='waiting to retry', error=?, lease_until=0, "
        'not_before=?, attempts = attempts + ?, processing_seconds = processing_seconds + ? WHERE id = ?',
        (error[:500], time.time() + delay, 1 if count_attempt else 0, round(seconds, 1), doc_id),
    )


def retry_document(doc_id: str) -> None:
    """The 'Retry' button. Pages that are already 'done' are kept: processing resumes at the failed page."""
    with db.transaction() as conn:
        conn.execute(
            "UPDATE pages SET status='pending', error=NULL WHERE doc_id=? AND status='failed'",
            (doc_id,),
        )
        conn.execute(
            "UPDATE documents SET status='queued', stage='queued', error=NULL, attempts=0, not_before=0, lease_until=0 "
            'WHERE id = ?',
            (doc_id,),
        )


# ---------------------------------------------------------------- pages


def pending_pages(doc_id: str) -> list[int]:
    rows = db.fetch_all(
        "SELECT page_no FROM pages WHERE doc_id=? AND status != 'done' ORDER BY page_no", (doc_id,)
    )
    return [r['page_no'] for r in rows]


def mark_page_failed(doc_id: str, page_no: int, error: str) -> None:
    db.run(
        "UPDATE pages SET status='failed', error=? WHERE doc_id=? AND page_no=?",
        (error[:500], doc_id, page_no),
    )


def add_issue(doc_id: str, page_no: int | None, code: str, message: str) -> None:
    db.run(
        'INSERT INTO issues (doc_id, page_no, code, message) VALUES (?,?,?,?)',
        (doc_id, page_no, code, message),
    )


def save_page(
    doc_id: str, filename: str, data: PageData, chunks: list[dict], seconds: float
) -> None:
    """THE CHECKPOINT. Write everything about one page in one transaction."""
    name = search_name(filename)
    with db.transaction() as conn:
        # Re-running a page must not duplicate anything, so clear its old rows first.
        conn.execute(
            'DELETE FROM chunks_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE doc_id=? AND page_no=?)',
            (doc_id, data.page_no),
        )
        conn.execute('DELETE FROM chunks WHERE doc_id=? AND page_no=?', (doc_id, data.page_no))
        conn.execute('DELETE FROM doc_tables WHERE doc_id=? AND page_no=?', (doc_id, data.page_no))
        conn.execute('DELETE FROM issues WHERE doc_id=? AND page_no=?', (doc_id, data.page_no))

        table_ids = []
        for index, table in enumerate(data.tables):
            table_id = conn.execute(
                'INSERT INTO doc_tables (doc_id, page_no, idx, title, bbox, n_rows, n_cols, header, source) '
                'VALUES (?,?,?,?,?,?,?,?,?)',
                (doc_id, data.page_no, index, table.title, json.dumps(table.bbox), len(table.rows),
                 len(table.rows[0]), json.dumps(table.rows[0]), table.source),
            ).lastrowid  # fmt: skip
            table_ids.append(table_id)
            for r, row in enumerate(table.rows):
                for c, text in enumerate(row):
                    box = table.cell_boxes[r][c] if r < len(table.cell_boxes) else None
                    conn.execute(
                        'INSERT INTO table_cells (table_id, row_idx, col_idx, text, num, bbox) VALUES (?,?,?,?,?,?)',
                        (
                            table_id,
                            r,
                            c,
                            text,
                            parse_number(text),
                            json.dumps(box) if box else None,
                        ),
                    )

        for chunk in chunks:
            table_id = table_ids[chunk['table_idx']] if chunk['table_idx'] is not None else None
            _insert_chunk(conn, name, doc_id, data.page_no, table_id, chunk)

        for code, message in data.issues:
            conn.execute(
                'INSERT INTO issues (doc_id, page_no, code, message) VALUES (?,?,?,?)',
                (doc_id, data.page_no, code, message),
            )

        conn.execute(
            "UPDATE pages SET status='done', kind=?, error=NULL, seconds=? WHERE doc_id=? AND page_no=?",
            (data.kind, round(seconds, 2), doc_id, data.page_no),
        )


# ---------------------------------------------------------------- tables that span pages


def link_split_tables(doc_id: str, filename: str) -> int:
    """Find tables that continue on the next page, link them, and flag them. Returns how many were found.

    The continuation has no header of its own, so we give it the header of the first part. That keeps
    every number next to its column name when the text is searched and shown to Gemini.
    Safe to run again: it first removes the links from the previous run.
    """
    name = search_name(filename)
    tables = db.fetch_all(
        'SELECT * FROM doc_tables WHERE doc_id=? ORDER BY page_no, idx', (doc_id,)
    )
    for t in tables:
        t['bbox'] = json.loads(t['bbox'])

    db.run(
        'UPDATE doc_tables SET continued_from=NULL, continues_on_next=0 WHERE doc_id=?', (doc_id,)
    )
    db.run("DELETE FROM issues WHERE doc_id=? AND code='split_table'", (doc_id,))

    found = 0
    for previous, following in zip(tables, tables[1:]):  # noqa: B905
        if not looks_like_continuation(previous, following):
            continue
        found += 1
        header = json.loads(
            previous['header']
        )  # already the root header if `previous` is a continuation too
        title = (previous['title'] or 'Table').replace(' (continued)', '') + ' (continued)'

        rows = table_rows(following['id'], following['n_rows'])
        if rows and rows[0] == header:
            rows = rows[1:]  # the report repeated its header on the new page

        with db.transaction() as conn:
            conn.execute('UPDATE doc_tables SET continues_on_next=1 WHERE id=?', (previous['id'],))
            conn.execute(
                'UPDATE doc_tables SET continued_from=?, header=?, title=? WHERE id=?',
                (previous['id'], json.dumps(header), title, following['id']),
            )
            conn.execute(
                'DELETE FROM chunks_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE table_id=?)',
                (following['id'],),
            )
            conn.execute('DELETE FROM chunks WHERE table_id=?', (following['id'],))
            for chunk in table_chunks(title, header, rows, following['bbox']):
                _insert_chunk(conn, name, doc_id, following['page_no'], following['id'], chunk)
            message = f'Table runs from page {previous["page_no"]} onto page {following["page_no"]}; the parts were linked'
            for page_no in (previous['page_no'], following['page_no']):
                conn.execute(
                    "INSERT INTO issues (doc_id, page_no, code, message) VALUES (?, ?, 'split_table', ?)",
                    (doc_id, page_no, message),
                )
    if found:
        logger.info(f'{doc_id}: linked {found} table(s) that continue on the next page')
    return found


# ---------------------------------------------------------------- document profile


def save_profile(doc_id: str, title: str | None, summary: str | None, entities: list[str]) -> None:
    db.run(
        'UPDATE documents SET title=?, summary=?, entities=? WHERE id=?',
        (title, summary, json.dumps(entities), doc_id),
    )
