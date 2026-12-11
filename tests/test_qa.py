"""Q&A tests: citation verification, refusal behaviour and the free-tier quota guard."""

import time

import pytest

from google.genai import errors

from app.qa import answer, retrieval
from app.core import db
from app.pipeline import processor
from app.services import llm
from app.qa.verify import verify_answer
from app.core.config import settings
from app.models.schemas import DocProfile, PageVision
from app.pipeline.ingest import ingest_file

SOURCES = [
    {
        'source_id': 1,
        'text': 'Table: Statements\n| Item | Fiscal 2022 |\n| R&D | 612.4 |',
        'table_id': None,
    },
    {
        'source_id': 2,
        'text': 'We depend on a single supplier in Taiwan. Lead times grew from 12 weeks to 26 weeks.',
        'table_id': None,
    },
]


def statuses(text):
    return [c['status'] for c in verify_answer(text, SOURCES)['claims']]


def test_verification_statuses():
    assert statuses('R&D was 612.4 in fiscal 2022 [S1].') == ['verified']
    assert statuses('R&D was 999.9 in fiscal 2022 [S1].') == ['number_not_found']  # invented number
    assert statuses('R&D was 612.4 in fiscal 2022.') == ['uncited']
    assert statuses('R&D was 612.4 [S9].') == ['invalid_citation']
    assert statuses('Calculated: growth was 18% [S1].') == ['calculated']
    assert statuses('Not in the documents: dividends.') == ['note']
    assert statuses('Lead times grew from 12 to 26 weeks [S2].') == [
        'verified'
    ]  # small numbers are checked too
    assert statuses('Lead times grew to 30 weeks [S2].') == ['number_not_found']


def test_numbers_with_commas_and_markers_are_compared_correctly():
    report = verify_answer(
        'Revenue was 4,820.5. Costs were 2,891.2 [S1].',
        [{'source_id': 1, 'text': '| Revenue | 4,820.5 | 2,891.2 |', 'table_id': None}],
    )
    assert [c['status'] for c in report['claims']] == ['uncited', 'verified']


@pytest.fixture
def ready_docs(sample_dir, monkeypatch):
    monkeypatch.setattr(
        llm,
        'generate_structured',
        lambda *a, **k: DocProfile(title='t') if a[1] is DocProfile else PageVision(blocks=[]),
    )
    for name in ['acme_corp_10k_2022.pdf', 'beta_systems_10k_2022.pdf']:
        doc, _ = ingest_file(name, (sample_dir / name).read_bytes())
        processor.run_job(doc['id'])


def fake_stream(text):
    def stream(prompt, system, purpose, query_id=None, usage=None):
        usage.update(prompt_tokens=100, output_tokens=20, calls=1, cached=False)
        yield text

    return stream


def test_grounded_answer_is_verified_and_cites_the_table_region(ready_docs, monkeypatch):
    monkeypatch.setattr(
        llm,
        'stream_text',
        fake_stream('Acme spent 612.4 on research and development in fiscal 2022 [S1].'),
    )
    # find which source number the income statement of Acme got, then cite exactly that
    sources = retrieval.search(
        'Acme research and development 2022', retrieval.ready_document_ids(None)
    )
    table = next(
        s for s in sources if s['kind'] == 'table' and 'acme' in s['filename'] and s['page_no'] == 4
    )
    monkeypatch.setattr(
        llm,
        'stream_text',
        fake_stream(
            f'Acme spent 612.4 on research and development in fiscal 2022 [S{table["source_id"]}].'
        ),
    )

    result = answer.answer_question('How much did Acme spend on research and development in 2022?')[
        'data'
    ]

    assert result['status'] == 'answered' and result['verified_ratio'] == 1.0
    cited = result['sources'][0]
    assert (cited['doc_name'], cited['page_no'], cited['kind']) == (
        'acme_corp_10k_2022.pdf',
        4,
        'table',
    )
    assert (
        len(result['claims'][0]['cells'][table['source_id']]) >= 1
    )  # the exact 612.4 cell can be highlighted
    assert result['usage']['prompt_tokens'] == 100


def test_unverifiable_answer_is_withheld(ready_docs, monkeypatch):
    monkeypatch.setattr(
        llm, 'stream_text', fake_stream('Acme paid a dividend of 4.2 per share [S1].')
    )
    result = answer.answer_question('How much did Acme spend on research and development in 2022?')[
        'data'
    ]
    assert result['status'] == 'refused' and 'could not be verified' in result['reason']


def test_model_refusal_is_passed_on(ready_docs, monkeypatch):
    monkeypatch.setattr(
        llm, 'stream_text', fake_stream('REFUSE: the documents do not mention dividends.')
    )
    result = answer.answer_question('What dividend per share did Acme pay?')['data']
    assert result['status'] == 'refused' and 'dividends' in result['reason']


def test_nothing_matching_refuses_without_calling_gemini(ready_docs, monkeypatch):
    def must_not_be_called(*args, **kwargs):
        raise AssertionError('Gemini was called although nothing matched')

    monkeypatch.setattr(llm, 'stream_text', must_not_be_called)
    result = answer.answer_question('xyzzy plugh quux')['data']
    assert result['status'] == 'refused' and result['usage']['calls'] == 0


def test_intro_sentence_is_not_counted_as_an_unverified_claim():
    assert statuses('Acme disclosed these supply chain risks:') == ['note']


def test_a_429_starts_a_cooldown_that_blocks_every_further_call():
    error = errors.APIError(
        429,
        {
            'error': {
                'code': 429,
                'status': 'RESOURCE_EXHAUSTED',
                'message': 'Quota exceeded. Please retry in 30s.',
            }
        },
    )
    translated = llm._translate(error)
    assert isinstance(translated, llm.RetryLater) and translated.delay == 30
    with pytest.raises(
        llm.QuotaExceeded
    ):  # raised BEFORE any request is sent: no more quota is spent
        llm._reserve_call('answer', None, None, 100)


def test_a_daily_quota_429_cools_down_for_at_least_an_hour():
    error = errors.APIError(
        429,
        {
            'error': {
                'code': 429,
                'message': 'Quota exceeded for GenerateRequestsPerDayPerProjectPerModel. Please retry in 5s.',
            }
        },
    )
    assert llm._translate(error).delay >= 3600


def test_daily_quota_guard_stops_calls_before_gemini_does(monkeypatch):
    monkeypatch.setattr(settings, 'GEMINI_DAILY_LIMIT', 2)
    for _ in range(2):
        db.run(
            "INSERT INTO llm_calls (ts, purpose, status) VALUES (?, 'test', 'ok')", (time.time(),)
        )
    with pytest.raises(llm.QuotaExceeded):
        llm._reserve_call('test', None, None, 10)
