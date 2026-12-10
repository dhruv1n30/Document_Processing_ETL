"""The background worker: picks documents from the queue and processes them.

It runs as a thread inside the API process. `claim_next_document` is atomic, so two workers never
take the same document, and they all share one Gemini quota through the `llm_calls` table.
"""

import threading

from loguru import logger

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


def start_worker_thread() -> threading.Event:
    """Start the worker in the background. Set the returned event to stop it."""
    stop = threading.Event()
    threading.Thread(target=work_loop, args=(stop,), name='etl-worker', daemon=True).start()
    return stop
