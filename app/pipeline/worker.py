"""The background worker: picks documents from the queue and processes them.

Run inside the API process (default, RUN_WORKER=true) or as its own process for more throughput:
    python -m app.pipeline.worker
Start as many worker processes as you like. `claim_next_document` is atomic, so two workers never
take the same document, and they all share one Gemini quota through the `llm_calls` table.
"""

import threading

from loguru import logger

from app.core import db
from app.load import repository as repo
from app.pipeline.processor import run_job

POLL_SECONDS = 2


def work_loop(stop: threading.Event) -> None:
    logger.info('Worker started')
    while not stop.is_set():
        try:
            doc_id = repo.claim_next_document()
            if doc_id:
                run_job(doc_id)
                continue
        except Exception:
            logger.exception('Worker loop error')
        stop.wait(POLL_SECONDS)
    logger.info('Worker stopped')


def start_worker_thread() -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    thread = threading.Thread(target=work_loop, args=(stop,), name='etl-worker', daemon=True)
    thread.start()
    return thread, stop


if __name__ == '__main__':
    db.init_db()
    work_loop(threading.Event())
