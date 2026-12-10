from contextlib import asynccontextmanager

from loguru import logger
from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from app.core import db
from app.core.config import BASE_DIR, settings
from app.api.v1.router import router
from app.pipeline.worker import start_worker_thread


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    stop = None
    if settings.RUN_WORKER:
        _, stop = start_worker_thread()  # the background ingestion worker
    logger.info(f'{settings.APP_NAME} started (model: {settings.MODEL_NAME})')
    yield
    if stop:
        stop.set()
    logger.info(f'{settings.APP_NAME} shutting down')


app = FastAPI(
    title=settings.APP_NAME,
    description='Multi-modal document ETL and citation-verified Q&A.',
    version='1.0.0',
    lifespan=lifespan,
)

app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.ALLOWED_HOSTS)  # DNS-rebinding protection
app.include_router(router, prefix='/api/v1')


@app.get('/health', tags=['Health'])
def health_check():
    return {'status': 'healthy', 'service': 'document_processing_etl'}


app.frontend('/', directory=str(BASE_DIR / 'app' / 'static'))  # the web UI (plain HTML/JS, no build step)
