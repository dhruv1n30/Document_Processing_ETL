"""Answer a question: search -> ask Gemini (streamed) -> verify every sentence -> result.

`ask` is a generator of small event dicts:
    {'event': 'sources', 'data': [...]}   the passages we found (sent before Gemini starts writing)
    {'event': 'token',   'data': 'text'}  a piece of the answer as it is written
    {'event': 'result',  'data': {...}}   final: status, verified sentences, usage
    {'event': 'error',   'data': 'text'}  Gemini failed (rate limit, ...)
The API sends them to the browser as Server-Sent Events; the evaluation script reads them to the end.

Gemini is called at most ONCE per question, and not at all when nothing in the documents matches.
"""

import json
import time

from collections.abc import Iterator

from app.qa import retrieval
from app.core import db
from app.services import llm
from app.qa.verify import verify_answer
from app.services.qa_prompt import ANSWER_SYSTEM, build_answer_prompt

REFUSAL_TEXT = 'I cannot answer this from the uploaded documents.'


def public_source(source: dict) -> dict:
    """What the browser needs to show a citation and highlight its region."""
    return {
        'source_id': source['source_id'],
        'doc_id': source['doc_id'],
        'doc_name': source['filename'],
        'page_no': source['page_no'],
        'kind': source['kind'],
        'label': source['label'],
        'bbox': source['bbox'],
    }


def refusal(reason: str, claims: list[dict] | None = None, ratio: float | None = None) -> dict:
    return {
        'status': 'refused',
        'answer': REFUSAL_TEXT,
        'reason': reason,
        'claims': claims or [],
        'verified_ratio': ratio,
    }


def judge(answer: str, sources: list[dict]) -> dict:
    """Decide: refused (by the model, or because nothing could be verified) or answered."""
    text = answer.strip()
    if text.upper().startswith('REFUSE'):
        return refusal(
            text.split(':', 1)[1].strip()
            if ':' in text
            else 'The documents do not contain enough information.'
        )

    report = verify_answer(text, sources)
    if report['verified'] == 0:
        return refusal(
            'The drafted answer could not be verified against the cited sources, so it was withheld.',
            report['claims'],
            0.0,
        )

    ratio = report['verified'] / (report['verified'] + report['failed'])
    return {
        'status': 'answered',
        'answer': text,
        'reason': None,
        'claims': report['claims'],
        'verified_ratio': round(ratio, 2),
    }


def save_query(query_id: int, result: dict, usage: dict, started: float) -> None:
    db.run(
        'UPDATE queries SET status=?, answer=?, reason=?, claims=?, verified_ratio=?, llm_calls=?, '
        'prompt_tokens=?, output_tokens=?, seconds=? WHERE id=?',
        (result['status'], result['answer'], result['reason'], json.dumps(result['claims']), result['verified_ratio'],
         usage.get('calls', 0), usage.get('prompt_tokens', 0), usage.get('output_tokens', 0),
         round(time.time() - started, 2), query_id),
    )  # fmt: skip


def finish(query_id: int, result: dict, sources: list[dict], usage: dict, started: float) -> dict:
    """Complete the result with usage numbers and the sources that were actually cited."""
    cited = {i for claim in result['claims'] for i in claim['citations']}
    result['sources'] = [public_source(s) for s in sources if s['source_id'] in cited]
    result['usage'] = {**usage, 'seconds': round(time.time() - started, 2)}
    result['query_id'] = query_id
    save_query(query_id, result, usage, started)
    return {'event': 'result', 'data': result}


def ask(question: str, doc_ids: list[str] | None = None) -> Iterator[dict]:
    started = time.time()
    query_id = db.run(
        "INSERT INTO queries (created_at, question, doc_ids, status) VALUES (?, ?, ?, 'running')",
        (started, question, json.dumps(doc_ids)),
    )
    usage = {'prompt_tokens': 0, 'output_tokens': 0, 'calls': 0, 'cached': False}

    searchable = retrieval.ready_document_ids(doc_ids)
    sources = retrieval.search(question, searchable) if searchable else []
    if not sources:  # nothing to base an answer on: refuse without spending any Gemini quota
        reason = (
            'There is no ready document to search.'
            if not searchable
            else 'No passage in the documents matches this question.'
        )
        yield finish(query_id, refusal(reason), [], usage, started)
        return

    yield {'event': 'sources', 'data': [public_source(s) for s in sources]}

    answer = ''
    try:
        for piece in llm.stream_text(
            build_answer_prompt(question, sources), ANSWER_SYSTEM, 'answer', query_id, usage
        ):
            answer += piece
            yield {'event': 'token', 'data': piece}
    except llm.LLMError as e:
        db.run(
            "UPDATE queries SET status='error', reason=?, seconds=? WHERE id=?",
            (str(e)[:500], round(time.time() - started, 2), query_id),
        )
        yield {'event': 'error', 'data': str(e)}
        return

    yield finish(query_id, judge(answer, sources), sources, usage, started)


def answer_question(question: str, doc_ids: list[str] | None = None) -> dict:
    """Run `ask` to the end and return its last event (used by the evaluation suite)."""
    last = {}
    for event in ask(question, doc_ids):
        if event['event'] in ('result', 'error'):
            last = event
    return last
