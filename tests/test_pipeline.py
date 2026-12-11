"""ETL tests: extraction of hard pages, split tables, and resuming from a checkpoint."""

import json

import pytest
import pymupdf

from app.core import db
from app.load import repository as repo
from app.pipeline import processor
from app.services import llm
from app.extraction import vision
from app.core.config import settings
from app.models.schemas import DocProfile, PageVision, VisionBlock
from app.pipeline.ingest import ingest_file


def fake_generate_structured(prompt, schema, purpose, image=None, doc_id=None):
    """Stands in for Gemini: one canned answer that works for scans, charts and the doc profile."""
    if schema is DocProfile:
        return DocProfile(title='Acme 10-K', summary='A test summary.', entities=['Acme'])
    return PageVision(blocks=[
        VisionBlock(kind='text', text='Appendix B: Facility Leases', box=[50, 100, 100, 900]),
        VisionBlock(kind='table', title='Leases', box=[200, 100, 400, 900],
                    rows=[['Location', 'Lease expiry'], ['Singapore', '2027']]),
        VisionBlock(kind='figure', title='Revenue by Region', text='Asia Pacific 867.6', box=[300, 100, 700, 900]),
    ])  # fmt: skip


@pytest.fixture
def acme_2022(sample_dir, monkeypatch):
    monkeypatch.setattr(llm, 'generate_structured', fake_generate_structured)
    doc, _ = ingest_file(
        'acme_corp_10k_2022.pdf', (sample_dir / 'acme_corp_10k_2022.pdf').read_bytes()
    )
    return doc


def test_pipeline_runs_and_links_the_split_table(acme_2022):
    processor.run_job(acme_2022['id'])

    doc = repo.get_document(acme_2022['id'])
    assert doc['status'] == 'ready'
    assert doc['title'] == 'Acme 10-K'  # profile step ran
    assert [p['status'] for p in db.fetch_all('SELECT status FROM pages')] == ['done'] * 7

    # the continuation (page 6) got the header of the first part (page 5) ...
    chunk = db.fetch_one("SELECT text FROM chunks WHERE page_no = 6 AND kind = 'table'")
    assert '| Segment | Q1 | Q2 | Q3 | Q4 | Full Year |' in chunk['text']
    assert '| Licensing | 121.0 | 127.4 | 133.2 | 139.3 | 520.9 |' in chunk['text']
    # ... and the split was flagged for the UI, not hidden
    codes = [i['code'] for i in db.fetch_all('SELECT code FROM issues')]
    assert codes.count('split_table') == 2  # one flag on each of the two pages
    # the scanned page was read by "Gemini" and its table is stored
    assert db.fetch_one("SELECT text FROM table_cells WHERE text = '2027'") is not None


def test_failed_page_resumes_without_redoing_finished_pages(acme_2022, monkeypatch):
    """The assignment's key requirement: a failure on page 6 of 7 must not restart from page 1."""
    extracted_pages = []
    real_extract = processor.extract_page
    monkeypatch.setattr(
        processor,
        'extract_page',
        lambda page, no: (extracted_pages.append(no), real_extract(page, no))[1],
    )

    # First run: Gemini is rate limited when it reads the chart on page 6.
    real_vision = vision.read_page_with_vision

    def rate_limited(page, data, doc_id):
        raise llm.RetryLater('429 rate limit', delay=0)

    monkeypatch.setattr(vision, 'read_page_with_vision', rate_limited)
    processor.run_job(acme_2022['id'])

    doc = repo.get_document(acme_2022['id'])
    assert doc['status'] == 'queued' and doc['attempts'] == 1  # scheduled for another try, not lost
    statuses = {
        p['page_no']: p['status'] for p in db.fetch_all('SELECT page_no, status FROM pages')
    }
    assert statuses == {
        1: 'done',
        2: 'done',
        3: 'done',
        4: 'done',
        5: 'done',
        6: 'failed',
        7: 'pending',
    }
    assert extracted_pages == [1, 2, 3, 4, 5, 6]

    # Second run: Gemini works again. Only pages 6 and 7 are processed.
    monkeypatch.setattr(vision, 'read_page_with_vision', real_vision)
    db.run('UPDATE documents SET not_before = 0')
    extracted_pages.clear()
    assert repo.claim_next_document() == acme_2022['id']
    processor.run_job(acme_2022['id'])

    assert extracted_pages == [6, 7]  # pages 1-5 were NOT redone
    assert repo.get_document(acme_2022['id'])['status'] == 'ready'


def test_permanent_error_marks_document_failed_and_retry_button_requeues_it(acme_2022, monkeypatch):
    def broken(*args, **kwargs):
        raise llm.LLMError('Gemini error 400: bad request')

    monkeypatch.setattr(vision, 'read_page_with_vision', broken)
    processor.run_job(acme_2022['id'])
    doc = repo.get_document(acme_2022['id'])
    assert doc['status'] == 'failed' and 'bad request' in doc['error']

    repo.retry_document(acme_2022['id'])
    assert repo.get_document(acme_2022['id'])['status'] == 'queued'
    assert db.fetch_one('SELECT status FROM pages WHERE page_no = 6')['status'] == 'pending'
    assert db.fetch_one('SELECT status FROM pages WHERE page_no = 1')['status'] == 'done'  # kept


def test_same_file_uploaded_twice_is_not_processed_twice(sample_dir):
    content = (sample_dir / 'beta_systems_10k_2022.pdf').read_bytes()
    first, is_new_1 = ingest_file('beta.pdf', content)
    second, is_new_2 = ingest_file('beta_copy.pdf', content)
    assert is_new_1 and not is_new_2 and first['id'] == second['id']


def test_bad_uploads_are_rejected():
    with pytest.raises(ValueError):
        ingest_file('notes.txt', b'hello')
    with pytest.raises(ValueError):
        ingest_file('broken.pdf', b'this is not a pdf')


def test_oversized_uploads_are_rejected(sample_dir, monkeypatch):
    small_png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20)).tobytes('png')
    monkeypatch.setattr(settings, 'MAX_IMAGE_PIXELS', 100)  # this image has 20 x 20 = 400 pixels
    with pytest.raises(ValueError, match='pixels'):
        ingest_file('scan.png', small_png)

    monkeypatch.setattr(settings, 'MAX_PAGES_PER_DOC', 3)  # the sample filing has 7 pages
    with pytest.raises(ValueError, match='pages'):
        ingest_file('acme_corp_10k_2022.pdf', (sample_dir / 'acme_corp_10k_2022.pdf').read_bytes())


def test_vision_budget_is_enforced_and_flagged(acme_2022, monkeypatch):
    monkeypatch.setattr(processor.settings, 'MAX_VISION_PAGES_PER_DOC', 0)
    processor.run_job(acme_2022['id'])
    codes = [i['code'] for i in db.fetch_all('SELECT code FROM issues')]
    assert (
        codes.count('vision_skipped') == 2
    )  # the chart page and the scanned page: flagged, not silent
    assert json.loads(json.dumps(codes))  # (just to be sure the codes are plain strings)
