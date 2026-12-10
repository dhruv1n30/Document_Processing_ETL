from fastapi import APIRouter

from app.core import db
from app.services import llm

router = APIRouter()


@router.get('/stats')
def stats():
    """Question totals, recent questions and the Gemini quota. Per-document numbers are in GET /documents."""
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
    return {'quota': llm.quota_status(), 'queries': totals, 'recent_queries': recent}
