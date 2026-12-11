"""EXTRACT, step 1: read a digital PDF page with PyMuPDF (no LLM, so it costs no quota).

Finds three things on every page: text blocks, tables and figure regions.
All positions are returned as page fractions (see app/models/page.py).
"""

import pymupdf

from app.models.page import Block, Table, Figure, PageData

MIN_FIGURE_WIDTH = 100  # points. Smaller drawings are logos, rules or bullets, not charts
MIN_FIGURE_HEIGHT = 80
MIN_TEXT_CHARS = 40  # fewer characters than this on a page = scanned or blank page
MAX_IMAGE_SIDE = 2400  # pixels. Longest side of a rendered page image, so a huge page cannot exhaust memory


def render_png(page: pymupdf.Page, dpi: int) -> bytes:
    """Render a page as a PNG. Normal pages get the dpi asked for; oversized pages are scaled down."""
    longest_side = max(page.rect.width, page.rect.height, 1)  # in points (1/72 inch)
    scale = min(dpi / 72, MAX_IMAGE_SIDE / longest_side)  # no lower limit: any page size ends up <= MAX_IMAGE_SIDE
    if scale == dpi / 72:  # a normal page: render exactly as asked, so cached Gemini answers keep matching
        return page.get_pixmap(dpi=dpi).tobytes('png')
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes('png')


def to_fractions(rect, page_rect) -> list[float]:
    """PyMuPDF rectangle (in points) -> [x0, y0, x1, y1] as fractions of the page."""
    w, h = page_rect.width, page_rect.height
    x0, y0, x1, y1 = rect
    return [
        round((x0 - page_rect.x0) / w, 4),
        round((y0 - page_rect.y0) / h, 4),
        round((x1 - page_rect.x0) / w, 4),
        round((y1 - page_rect.y0) / h, 4),
    ]


def mostly_inside(rect: pymupdf.Rect, outer: pymupdf.Rect) -> bool:
    """True if more than 60% of `rect` lies inside `outer`."""
    area = rect.get_area()
    return area > 0 and (rect & outer).get_area() / area > 0.6


def read_tables(page: pymupdf.Page, data: PageData) -> list[pymupdf.Rect]:
    """Find ruled tables. Returns their rectangles so the text inside is not read twice."""
    table_rects = []
    for found in page.find_tables().tables:
        rows = [[' '.join((cell or '').split()) for cell in row] for row in found.extract()]
        if len(rows) < 2 or len(rows[0]) < 2:
            # Too small to be a real table. Leave its text in the prose instead of losing it.
            data.issues.append((
                'table_ignored',
                'A 1-row or 1-column grid was treated as plain text',
            ))
            continue

        rect = pymupdf.Rect(found.bbox)
        cell_boxes = [
            [to_fractions(cell, page.rect) if cell else None for cell in row.cells]
            for row in found.rows
        ]
        data.tables.append(
            Table(rows=rows, bbox=to_fractions(rect, page.rect), cell_boxes=cell_boxes)
        )
        table_rects.append(rect)
    return table_rects


def read_text_blocks(page: pymupdf.Page, data: PageData, table_rects: list[pymupdf.Rect]) -> None:
    """Paragraph-sized text blocks in reading order (PyMuPDF keeps column order from the file)."""
    for x0, y0, x1, y1, text, _, block_type in page.get_text('blocks'):
        text = ' '.join(text.split())
        if block_type != 0 or not text:  # type 1 = image
            continue
        rect = pymupdf.Rect(x0, y0, x1, y1)
        if any(mostly_inside(rect, table_rect) for table_rect in table_rects):
            continue  # this text is already part of a table
        data.blocks.append(Block(text=text, bbox=to_fractions(rect, page.rect)))


def add_table_titles(data: PageData) -> None:
    """A table's title is the short text block just above it, e.g. 'Consolidated Statements of Operations'."""
    for table in data.tables:
        above = [
            b for b in data.blocks
            if b.bbox[3] <= table.bbox[1] + 0.005 and table.bbox[1] - b.bbox[3] < 0.05 and len(b.text) < 120
        ]  # fmt: skip
        if above:
            table.title = max(above, key=lambda b: b.bbox[3]).text


def find_figures(page: pymupdf.Page, table_rects: list[pymupdf.Rect]) -> tuple[list[Figure], bool]:
    """Charts are embedded images or clusters of vector drawings. Also tells if the page is one big scan."""
    page_area = page.rect.get_area()
    candidates = [pymupdf.Rect(info['bbox']) for info in page.get_image_info()]
    is_big_image = any(r.get_area() > 0.5 * page_area for r in candidates)
    candidates += page.cluster_drawings()

    kept: list[pymupdf.Rect] = []
    for rect in candidates:
        too_small = rect.width < MIN_FIGURE_WIDTH or rect.height < MIN_FIGURE_HEIGHT
        too_big = rect.get_area() > 0.85 * page_area  # a page background, not a chart
        is_table_grid = any(mostly_inside(rect, t) for t in table_rects)
        is_duplicate = any(mostly_inside(rect, k) for k in kept)
        if not (too_small or too_big or is_table_grid or is_duplicate):
            kept.append(rect)

    kept.sort(key=lambda r: (r.y0, r.x0))
    return [Figure(bbox=to_fractions(r, page.rect)) for r in kept], is_big_image


def extract_page(page: pymupdf.Page, page_no: int) -> PageData:
    """Read one page. `page_no` is 1-based."""
    data = PageData(page_no=page_no)

    table_rects = read_tables(page, data)
    read_text_blocks(page, data, table_rects)
    add_table_titles(data)
    data.figures, is_big_image = find_figures(page, table_rects)

    text_chars = sum(len(b.text) for b in data.blocks)
    text_chars += sum(len(cell) for t in data.tables for row in t.rows for cell in row)
    if text_chars < MIN_TEXT_CHARS:
        if is_big_image:
            data.kind = 'scanned'  # needs Gemini to read it (see vision.py)
        elif not data.figures:
            data.kind = 'blank'
            data.issues.append(('blank_page', 'Page has almost no text and no image'))
    return data
