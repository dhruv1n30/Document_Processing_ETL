"""TRANSFORM (chunks): cut a page into pieces that can be searched and cited.

Every chunk keeps its page and its region (bbox), so an answer can point back to the exact spot.
Chunk kinds:
  text    a few neighbouring paragraphs
  table   a whole table written as markdown (long tables are cut into row groups)
  figure  Gemini's description of a chart
"""

from app.models.page import Block, PageData
from app.transformation.tables import clean_table, table_to_markdown

MAX_TEXT_CHARS = 800
ROWS_PER_TABLE_CHUNK = 40


def union_bbox(boxes: list[list[float]]) -> list[float]:
    """The smallest box that covers all the given boxes."""
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def text_chunks(blocks: list[Block]) -> list[dict]:
    """Join neighbouring paragraphs until a chunk is about 800 characters long."""
    chunks: list[dict] = []
    group: list[Block] = []

    def close_group() -> None:
        if group:
            text = ' '.join(b.text for b in group)
            chunks.append({
                'kind': 'text',
                'label': None,
                'text': text,
                'bbox': union_bbox([b.bbox for b in group]),
                'table_idx': None,
            })
            group.clear()

    for block in blocks:
        if group and sum(len(b.text) for b in group) + len(block.text) > MAX_TEXT_CHARS:
            close_group()
        group.append(block)
    close_group()
    return chunks


def table_chunks(
    title: str | None, header: list[str], rows: list[list[str]], bbox: list[float]
) -> list[dict]:
    """One chunk per table. A very long table is cut into row groups, each with the header repeated."""
    chunks = []
    for start in range(0, max(len(rows), 1), ROWS_PER_TABLE_CHUNK):
        part = rows[start : start + ROWS_PER_TABLE_CHUNK]
        label = title or 'Table'
        if len(rows) > ROWS_PER_TABLE_CHUNK:
            label += f' (rows {start + 1}-{start + len(part)})'
        text = (f'Table: {title}\n' if title else 'Table\n') + table_to_markdown(header, part)
        chunks.append({
            'kind': 'table',
            'label': label,
            'text': text,
            'bbox': bbox,
            'table_idx': None,
        })
    return chunks


def make_chunks(data: PageData) -> list[dict]:
    """All chunks of one page. Table chunks remember which table (position on the page) they came from."""
    chunks = text_chunks(data.blocks)

    for index, table in enumerate(data.tables):
        for chunk in table_chunks(table.title, table.rows[0], table.rows[1:], table.bbox):
            chunk['table_idx'] = index
            chunks.append(chunk)

    for figure in data.figures:
        if figure.description:
            title = figure.title or 'Figure'
            chunks.append({
                'kind': 'figure',
                'label': title,
                'text': f'Figure: {title}\n{figure.description}',
                'bbox': figure.bbox,
                'table_idx': None,
            })
    return chunks


def transform_page(data: PageData) -> list[dict]:
    """Clean the tables of a page, then cut the page into chunks. Problems are recorded, not hidden."""
    good_tables = []
    for table in data.tables:
        warning = clean_table(table)
        if warning:
            data.issues.append(('ragged_table', warning))
        if table.rows:
            good_tables.append(table)
        else:
            data.issues.append(('empty_table', 'A table had no readable cells'))
    data.tables = good_tables
    return make_chunks(data)
