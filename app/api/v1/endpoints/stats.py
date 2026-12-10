from fastapi import APIRouter

from app.core import db
from app.services import llm

router = APIRouter()


@router.get('/stats')
def stats():
    """Token use, processing time and failure rates: per document, per query, and for the Gemini quota."""
    documents = db.fetch_all(
        """
        SELECT d.id, d.filename, d.status, d.processing_seconds,
               COUNT(l.id) AS llm_calls,
               COALESCE(SUM(l.status = 'error'), 0) AS llm_failures,
               COALESCE(SUM(l.total_tokens), 0) AS tokens
        FROM documents d LEFT JOIN llm_calls l ON l.doc_id = d.id
        GROUP BY d.id ORDER BY d.created_at DESC
        """
    )
    for d in documents:
        d['failure_rate'] = round(d['llm_failures'] / d['llm_calls'], 2) if d['llm_calls'] else 0.0

    totals = db.fetch_one(
        """
        SELECT COUNT(*) AS total,
               COALESCE(SUM(status = 'answered'), 0) AS answered,
               COALESCE(SUM(status = 'refused'), 0) AS refused,
               COALESCE(SUM(status = 'error'), 0) AS errors,
               ROUND(COALESCE(AVG(seconds), 0), 2) AS avg_seconds,
               COALESCE(SUM(prompt_tokens + output_tokens), 0) AS tokens
        FROM queries
        """
    )
    recent = db.fetch_all(
        'SELECT id, question, status, verified_ratio, seconds, llm_calls, prompt_tokens + output_tokens AS tokens '
        'FROM queries ORDER BY id DESC LIMIT 15'
    )
    return {'quota': llm.quota_status(), 'documents': documents, 'queries': totals, 'recent_queries': recent}
