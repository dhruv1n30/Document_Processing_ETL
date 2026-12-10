"""Prompts used while ingesting documents (the Q&A prompt lives in qa_prompt.py)."""

SCAN_PROMPT = """\
This is a scanned page of a document. Read everything on it.
Return the blocks in reading order:
- kind 'text': a heading or paragraph. Put the exact text in `text`.
- kind 'table': put every row in `rows` (the first row is the header). Copy each cell exactly as
  printed, keeping numbers, signs, currency symbols and brackets.
- kind 'figure': a chart, diagram or photo. Describe it in `text` and include every number or
  label you can read.
For every block set `box` to [ymin, xmin, ymax, xmax] on a 0-1000 scale (0,0 is the top-left corner).
Do not invent text. If something is unreadable, leave it out instead of guessing."""

FIGURE_PROMPT = """\
This page contains {count} chart or figure region(s). Their positions, as
[ymin, xmin, ymax, xmax] on a 0-1000 scale, are:
{regions}
For each region, in the same order, return one block with kind 'figure':
- title: the chart title or caption if visible
- text: what the figure shows: the chart type, the axes, and EVERY data value or label you can
  read (for example 'Americas: 4,500; Europe: 3,200').
Ignore everything outside these regions. Never guess a value you cannot read."""

PROFILE_PROMPT = """\
Below is the beginning of a document. Fill in the profile fields from it.
Use null when the text does not say.
The title must name the company and the period, for example 'Acme Corporation 10-K, fiscal 2022'
(not just the form name).

--- DOCUMENT START ---
{text}
--- DOCUMENT END ---"""
