from urllib.parse import urlparse

from fastapi import Request, APIRouter, Depends, HTTPException

from app.api.v1.endpoints import query, stats, documents


def reject_cross_site_writes(request: Request) -> None:
    """Stop CSRF: a web page you visit must not be able to upload files or start Gemini calls through
    this local app. Browsers always send an Origin header on cross-site POST/DELETE requests, so a
    write whose Origin is not this server is refused. Tools like curl send no Origin and still work."""
    origin = request.headers.get('origin')
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin:
        if urlparse(origin).netloc != request.headers.get('host'):
            raise HTTPException(status_code=403, detail='Cross-site request blocked')


router = APIRouter(dependencies=[Depends(reject_cross_site_writes)])
router.include_router(documents.router, prefix='/documents', tags=['Documents'])
router.include_router(query.router, tags=['Q&A'])
router.include_router(stats.router, tags=['Stats'])
