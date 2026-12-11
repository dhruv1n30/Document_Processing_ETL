"""Citation verification: check the model's answer against the sources, with plain code (no LLM call).

Every sentence of the answer gets one status:
  verified          cites existing sources, and every number in the sentence appears in them
  number_not_found  cites sources, but a number in the sentence is NOT in any cited source
  uncited           states something without a citation
  invalid_citation  cites a source number that does not exist
  calculated        a 'Calculated:' sentence (the model's own arithmetic; operands are cited)
  note              a 'Not in the documents:' sentence (no claim is made)
"""

import re
import json

from app.core import db

MARKER = re.compile(r'\[S(\d+)\]')
# A number such as 1,929.3 or 18 or 5. Not part of a word (Q3, 10-K) and not a year.
NUMBER = re.compile(r'(?<![\w.])\d[\d,]*(?:\.\d+)?(?!-?[A-Za-z])')
YEAR = re.compile(r'(19|20)\d\d')
GOOD_STATUSES = ('verified', 'calculated', 'note')


def numbers_in(text: str) -> set[float]:
    """All numbers in a text as floats ('1,929.3' -> 1929.3). Years are skipped."""
    found = set()
    for token in NUMBER.findall(MARKER.sub('', text)):
        token = token.strip(',')
        if not YEAR.fullmatch(token):
            found.add(float(token.replace(',', '')))
    return found


def split_sentences(answer: str) -> list[str]:
    """One item per bullet line or sentence. Citation markers stay attached to their sentence."""
    sentences = []
    for line in answer.splitlines():
        line = line.strip().lstrip('-*• ').strip()
        if line:
            # split after . ! ? (and any [S1] markers that follow), but not inside numbers like 4.5
            sentences += [
                s.strip()
                for s in re.split(r'(?<=[.!?])(?:\s*(?:\[S\d+\])+)?\s+(?=[A-Z])', line)
                if s.strip()
            ]
    return sentences


def check_sentence(sentence: str, sources: dict[int, dict]) -> dict:
    ids = [int(n) for n in MARKER.findall(sentence)]
    plain = MARKER.sub('', sentence).strip()
    claim = {
        'text': sentence,
        'status': 'verified',
        'note': None,
        'citations': [i for i in ids if i in sources],
    }

    if plain.lower().startswith('not in the documents') or plain.endswith(':'):
        claim['status'] = (
            'note'  # a missing-info remark or an introduction ('The risks are:') makes no claim
        )
    elif any(i not in sources for i in ids):
        claim.update(status='invalid_citation', note='Cites a source that was not provided')
    elif not ids:
        claim.update(status='uncited', note='No citation for this statement')
    elif plain.lower().startswith('calculated'):
        claim.update(
            status='calculated',
            note='Computed by the model from the cited numbers; it is not quoted from a source',
        )
    else:
        cited_numbers = set().union(*(numbers_in(sources[i]['text']) for i in ids))
        missing = sorted(numbers_in(plain) - cited_numbers)
        if missing:
            shown = ', '.join(f'{n:,.2f}'.rstrip('0').rstrip('.') for n in missing)
            claim.update(
                status='number_not_found', note=f'Not found in the cited source(s): {shown}'
            )
    return claim


def find_cells(table_id: int, numbers: set[float]) -> list[list[float]]:
    """Boxes of the table cells that hold the sentence's numbers, so the viewer can highlight them."""
    if not numbers:
        return []
    marks = ','.join('?' * len(numbers))
    rows = db.fetch_all(
        f'SELECT bbox FROM table_cells WHERE table_id = ? AND bbox IS NOT NULL AND ABS(num) IN ({marks})',  # noqa: S608
        (table_id, *(abs(n) for n in numbers)),
    )
    return [json.loads(r['bbox']) for r in rows]


def verify_answer(answer: str, sources: list[dict]) -> dict:
    """Check every sentence. Returns {'claims': [...], 'verified': n, 'failed': n}."""
    by_id = {s['source_id']: s for s in sources}
    claims = []
    for sentence in split_sentences(answer):
        claim = check_sentence(sentence, by_id)

        claim['cells'] = {}  # source_id -> boxes of the cited numbers inside a cited table
        if claim['status'] == 'verified':
            numbers = numbers_in(sentence)
            for i in claim['citations']:
                if by_id[i]['table_id']:
                    claim['cells'][i] = find_cells(by_id[i]['table_id'], numbers)
        claims.append(claim)

    return {
        'claims': claims,
        'verified': sum(c['status'] == 'verified' for c in claims),
        'failed': sum(c['status'] not in GOOD_STATUSES for c in claims),
    }
