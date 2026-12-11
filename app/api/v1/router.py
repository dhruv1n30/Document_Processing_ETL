from fastapi import APIRouter

from app.api.v1.endpoints import query, stats, documents

router = APIRouter()
router.include_router(documents.router, prefix='/documents', tags=['Documents'])
router.include_router(query.router, tags=['Q&A'])
router.include_router(stats.router, tags=['Stats'])
