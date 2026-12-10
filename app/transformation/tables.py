"""TRANSFORM (tables): clean up rows, parse numbers, spot tables that continue on the next page."""

import re

from app.models.page import Table

PAGE_BOTTOM = 0.8  # a table that ends below 80% of the page height may continue on the next page
PAGE_TOP = 0.2  # ...and the continuation starts in the top 20% of the next page


def parse_number(text: str) -> float | None:
    """'$1,234.5' -> 1234.5   '(1,234)' -> -1234.0   '12.5%' -> 12.5   'n/a' -> None."""
    text = text.strip()
    if re.search(r'[A-Za-z]{2,}', text):  # words like 'Total' or 'FY2022' are labels, not values
        return None
    digits = re.sub(r'[^\d.]', '', text)
    if not re.fullmatch(r'\d+(\.\d+)?', digits):
        return None
    is_negative = (text.startswith('(') and text.endswith(')')) or text.startswith(('-', '−'))
    return -float(digits) if is_negative else float(digits)


def clean_table(table: Table) -> str | None:
    """Make every row the same width and drop empty rows/columns. Returns a warning if rows were ragged."""
    width = max(len(row) for row in table.rows)
    was_ragged = any(len(row) != width for row in table.rows)

    rows = [row + [''] * (width - len(row)) for row in table.rows]
    boxes = table.cell_boxes if len(table.cell_boxes) == len(rows) else [[None] * width] * len(rows)
    boxes = [row + [None] * (width - len(row)) for row in boxes]

    keep_rows = [i for i, row in enumerate(rows) if any(cell.strip() for cell in row)]
    keep_cols = [j for j in range(width) if any(rows[i][j].strip() for i in keep_rows)]
    table.rows = [[rows[i][j] for j in keep_cols] for i in keep_rows]
    table.cell_boxes = [[boxes[i][j] for j in keep_cols] for i in keep_rows]

    if was_ragged:
        return 'Some table rows had a different number of cells and were padded - check the numbers'
    return None


def table_to_markdown(header: list[str], rows: list[list[str]]) -> str:
    """Markdown is how the table is shown to Gemini: compact, and the column names stay with the numbers."""

    def line(cells: list[str]) -> str:
        return '| ' + ' | '.join(cell.replace('|', '/') for cell in cells) + ' |'

    lines = [line(header), line(['---'] * len(header))]
    lines += [line(row) for row in rows]
    return '\n'.join(lines)


def looks_like_continuation(previous: dict, following: dict) -> bool:
    """True if `following` (first table of a page) looks like the rest of `previous` (last table of the page before).

    Heuristic: same column count, the first ends at the bottom of its page and the second
    starts at the top of the next one.
    """
    return (
        following['page_no'] == previous['page_no'] + 1
        and previous['n_cols'] == following['n_cols']
        and previous['bbox'][3] > PAGE_BOTTOM
        and following['bbox'][1] < PAGE_TOP
    )
