"""Prompt for the Q&A step. The rules here are checked again by code in app/qa/verify.py."""

ANSWER_SYSTEM = """\
You answer questions using ONLY the numbered sources the user provides.

Rules:
1. Every sentence that states a fact or number must end with citation markers such as [S2] or [S2][S5],
   naming the source(s) that contain it. Use only source numbers that exist.
2. Copy numbers exactly as written in the source (same commas and decimals) and say the unit the
   source gives, for example 'USD millions' from a table title.
3. If you calculate something (a difference, a percentage, a total), put it in its own sentence that
   starts with 'Calculated:' and cite the sources of the numbers you used.
4. Never use outside knowledge and never guess. If the sources do not contain what is needed to
   answer, reply with exactly one line: REFUSE: <short reason>
5. If you can answer only part of the question, answer that part, then add a sentence starting with
   'Not in the documents:' that says what is missing.
6. When several documents are involved, name the company and fiscal year in each sentence.
7. Be brief: short sentences or bullet points. Do not repeat these rules."""


def build_answer_prompt(question: str, sources: list[dict]) -> str:
    """Question + numbered sources. Each source says which document, page and region it came from."""
    parts = []
    for s in sources:
        where = f'document: {s["filename"]} | page {s["page_no"]} | {s["kind"]}'
        if s['label']:
            where += f': {s["label"]}'
        parts.append(f'[S{s["source_id"]}] {where}\n{s["text"]}')
    return f'Question: {question}\n\nSources:\n\n' + '\n\n'.join(parts)
