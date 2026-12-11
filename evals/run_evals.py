"""Run the evaluation suite against the real Gemini API.

    python -m evals.run_evals                 # all questions
    python -m evals.run_evals T1 S1 R1        # only these question ids
    DB_PATH=data/eval.db python -m evals.run_evals   # use a separate database

Quota use: documents that are already in the database are not processed again, and answers are
cached, so a second run costs almost no Gemini calls. A first run uses about one call per question
(the "no match" trap uses none) plus the ingestion calls (~5) if the sample documents are new.
Exit code is 1 if any question fails, so this can run in CI.
"""

import sys
import time

from pathlib import Path

from app.core import db
from app.load import repository as repo
from app.services import llm
from app.qa.answer import answer_question
from evals.questions import QUESTIONS
from app.pipeline.ingest import ingest_file
from app.pipeline.processor import run_job

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / 'data' / 'samples'
SAMPLE_FILES = ['acme_corp_10k_2022.pdf', 'acme_corp_10k_2021.pdf', 'beta_systems_10k_2022.pdf']


def prepare_documents() -> None:
    """Make sure the three sample documents are ingested and ready."""
    if not all((SAMPLE_DIR / name).exists() for name in SAMPLE_FILES):
        from scripts import make_sample_docs

        make_sample_docs.main()

    for name in SAMPLE_FILES:
        _, is_new = ingest_file(name, (SAMPLE_DIR / name).read_bytes())
        print(f'  {name}: {"ingested" if is_new else "already in the database"}')

    while (
        doc_id := repo.claim_next_document()
    ):  # atomic claim: safe even if the server's worker is running
        run_job(doc_id)

    not_ready = [
        d['filename']
        for d in repo.list_documents()
        if d['status'] != 'ready' and d['filename'] in SAMPLE_FILES
    ]
    if not_ready:
        sys.exit(
            f'Sample documents are not ready (rate limit or error?): {not_ready}. Run again later.'
        )


def check(question: dict, event: dict) -> list[str]:
    """Return a list of reasons why the answer is wrong. An empty list = pass."""
    if event.get('event') != 'result':
        return [f'Gemini error: {event.get("data")}']
    result = event['data']
    problems = []

    if question.get('refuse'):
        if result['status'] != 'refused':
            problems.append(f'should have refused but answered: {result["answer"][:100]!r}')
    else:
        text = result['answer'].replace(',', '').lower()
        if result['status'] != 'answered':
            problems.append(f'refused ({result["reason"]})')
        problems += [
            f'answer is missing {s!r}'
            for s in question.get('expect', [])
            if s.replace(',', '').lower() not in text
        ]
        if question.get('expect_any') and not any(s in text for s in question['expect_any']):
            problems.append(f'answer has none of {question["expect_any"]}')

        cited = {(s['doc_name'], s['page_no']) for s in result['sources']}
        for alternatives in question.get('cite', []):
            if not cited.intersection(alternatives):
                problems.append(f'does not cite any of {alternatives} (cited: {sorted(cited)})')
        if result['verified_ratio'] is not None and result['verified_ratio'] < 0.8:
            problems.append(f'only {result["verified_ratio"]:.0%} of statements verified')

    if 'max_calls' in question and result['usage']['calls'] > question['max_calls']:
        problems.append(
            f'used {result["usage"]["calls"]} Gemini call(s), at most {question["max_calls"]} allowed'
        )
    return problems


def main() -> None:
    db.init_db()
    wanted = set(sys.argv[1:])
    questions = [q for q in QUESTIONS if not wanted or q['id'] in wanted]

    # Quota pre-flight: never start a run that could use up the Gemini budget.
    quota = llm.quota_status()
    remaining = quota['daily_limit'] - quota['calls_last_24h']
    worst_case = (
        sum(q.get('max_calls', 1) for q in questions) + 5
    )  # one call per question + ingestion
    print(
        f'Gemini budget: {quota["calls_last_24h"]}/{quota["daily_limit"]} used in 24h, this run needs at most {worst_case}'
    )
    if remaining < worst_case + 10:  # keep a safety margin of 10 calls
        sys.exit(
            'Not enough Gemini budget left for a safe run. Wait, or run fewer questions: python -m evals.run_evals T1 S1'
        )

    print('Preparing documents...')
    prepare_documents()

    print(f'\nRunning {len(questions)} questions...\n')
    rows, failures, total_calls, total_tokens = [], 0, 0, 0
    started = time.time()
    for q in questions:
        event = answer_question(q['question'])
        problems = check(q, event)
        usage = event.get('data', {}).get('usage', {}) if event.get('event') == 'result' else {}
        total_calls += usage.get('calls', 0)
        total_tokens += usage.get('prompt_tokens', 0) + usage.get('output_tokens', 0)
        failures += bool(problems)
        status = 'PASS' if not problems else 'FAIL'
        print(f'[{status}] {q["id"]:3} {q["kind"]:15} {q["question"]}')
        for problem in problems:
            print(f'         - {problem}')
        rows.append((q, status, problems))

    passed = len(rows) - failures
    print(
        f'\n{passed}/{len(rows)} passed | {total_calls} Gemini call(s) | {total_tokens:,} tokens | {time.time() - started:.0f}s'
    )

    report = ['# Evaluation report', '', f'**{passed}/{len(rows)} passed** - {total_calls} Gemini calls, {total_tokens:,} tokens', '',
              '| Id | Kind | Question | Result |', '|---|---|---|---|']  # fmt: skip
    for q, status, problems in rows:
        report.append(
            f'| {q["id"]} | {q["kind"]} | {q["question"]} | {status}{" - " + "; ".join(problems) if problems else ""} |'
        )
    (ROOT / 'evals' / 'report.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
