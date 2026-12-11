"""Process one document: Extract -> Transform -> Load, page by page, with checkpoints.

Stages (shown in the UI as `stage`):
    page N/M         Extract + Transform + Load for one page (saved as one checkpoint)
    linking tables   join tables that continue on the next page
    profiling        one small Gemini call for the title / summary / entities (optional)
    ready

If anything fails, the pages that are already saved stay saved. The next run only does the pages
whose status is not 'done'. Fixing a 50-page document that failed on page 31 costs 20 pages, not 50.
"""

import time

import pymupdf

from loguru import logger

from app.core import db
from app.load import repository as repo
from app.services import llm
from app.extraction import vision
from app.core.config import settings
from app.models.schemas import DocProfile
from app.services.etl_prompts import PROFILE_PROMPT
from app.extraction.pdf_parser import extract_page
from app.transformation.chunking import transform_page


def vision_budget_left(doc_id: str) -> bool:
    """Free-tier guard: at most MAX_VISION_PAGES_PER_DOC Gemini page-reads per document."""
    used = db.fetch_one(
        "SELECT COUNT(*) AS n FROM llm_calls WHERE doc_id = ? AND purpose = 'vision' AND status = 'ok'",
        (doc_id,),
    )['n']
    return used < settings.MAX_VISION_PAGES_PER_DOC


def process_page(pdf: pymupdf.Document, doc: dict, page_no: int) -> None:
    """E + T + L for one page. On failure the page is marked 'failed' and the error is raised."""
    started = time.time()
    try:
        page = pdf[page_no - 1]
        data = extract_page(page, page_no)  # E: PyMuPDF (free)

        if data.kind == 'scanned' or data.figures:  # E: Gemini, only for scans and charts
            if vision_budget_left(doc['id']):
                vision.read_page_with_vision(page, data, doc['id'])
            else:
                data.issues.append((
                    'vision_skipped',
                    f'Not read by Gemini: this document used its {settings.MAX_VISION_PAGES_PER_DOC} page-reads budget',
                ))

        chunks = transform_page(data)  # T
        repo.save_page(
            doc['id'], doc['filename'], data, chunks, time.time() - started
        )  # L (checkpoint)
    except Exception as e:
        repo.mark_page_failed(doc['id'], page_no, str(e))
        raise


def build_profile(doc: dict) -> None:
    """Title, summary and key entities from the first text. Optional: failing here never fails the document."""
    if doc['title']:
        return  # already done in an earlier run, do not spend quota twice
    repo.set_stage(doc['id'], 'profiling')
    rows = db.fetch_all(
        "SELECT text FROM chunks WHERE doc_id=? AND kind='text' ORDER BY page_no, id LIMIT 6",
        (doc['id'],),
    )
    text = '\n'.join(r['text'] for r in rows)[:6000]
    if not text:
        return
    try:
        profile = llm.generate_structured(
            PROFILE_PROMPT.format(text=text), DocProfile, 'profile', doc_id=doc['id']
        )
    except llm.LLMError as e:
        repo.add_issue(doc['id'], None, 'profile_skipped', f'Title/summary not generated: {e}')
        return
    repo.save_profile(doc['id'], profile.title, profile.summary, profile.entities[:10])


def process_document(doc_id: str) -> None:
    doc = repo.get_document(doc_id)
    with pymupdf.open(doc['file_path']) as pdf:
        for page_no in repo.pending_pages(doc_id):
            repo.set_stage(doc_id, f'page {page_no}/{doc["page_count"]}')
            process_page(pdf, doc, page_no)

    repo.set_stage(doc_id, 'linking tables')
    repo.link_split_tables(doc_id, doc['filename'])
    build_profile(doc)


def run_job(doc_id: str) -> None:
    """Run a claimed document and decide what happens on failure."""
    started = time.time()
    try:
        process_document(doc_id)
        repo.mark_ready(doc_id, time.time() - started)
        logger.success(f'{doc_id}: ready')
    except llm.QuotaExceeded as e:
        # Our own daily budget: wait until it frees up. This is not a failure, so no attempt is counted.
        logger.warning(f'{doc_id}: {e}')
        repo.requeue(doc_id, e.delay, str(e), count_attempt=False, seconds=time.time() - started)
    except llm.RetryLater as e:
        attempts = repo.get_document(doc_id)['attempts'] + 1
        if attempts >= settings.MAX_ATTEMPTS:
            logger.error(f'{doc_id}: giving up after {attempts} attempts: {e}')
            repo.mark_failed(
                doc_id, f'Gave up after {attempts} attempts. Last error: {e}', time.time() - started
            )
        else:
            delay = max(
                e.delay, 10 * 2 ** (attempts - 1)
            )  # exponential backoff, at least what Gemini asked for
            logger.warning(f'{doc_id}: {e} - retrying in {delay:.0f}s (attempt {attempts})')
            repo.requeue(doc_id, delay, str(e), seconds=time.time() - started)
    except Exception as e:
        logger.exception(f'{doc_id}: failed')
        repo.mark_failed(doc_id, str(e), time.time() - started)
