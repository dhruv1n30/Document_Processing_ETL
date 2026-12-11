"""EXTRACT, step 2: let Gemini read what PyMuPDF cannot (scanned pages and charts).

This is the only place ingestion spends Gemini quota. One call per page, and only when needed:
  * scanned page  -> Gemini reads all text, tables and figures on it (OCR);
  * page with charts -> Gemini only describes the chart regions that PyMuPDF already located.
"""

import pymupdf

from app.services import llm
from app.models.page import Block, Table, Figure, PageData
from app.models.schemas import PageVision
from app.services.etl_prompts import SCAN_PROMPT, FIGURE_PROMPT
from app.extraction.pdf_parser import render_png

MIN_ALNUM_RATIO = 0.6  # less readable characters than this = the OCR text looks broken


def to_box_1000(bbox: list[float]) -> list[int]:
    """[x0, y0, x1, y1] fractions -> Gemini's [ymin, xmin, ymax, xmax] on a 0-1000 scale."""
    x0, y0, x1, y1 = bbox
    return [round(y0 * 1000), round(x0 * 1000), round(y1 * 1000), round(x1 * 1000)]


def from_box_1000(box: list[int] | None) -> list[float] | None:
    """Gemini box -> [x0, y0, x1, y1] fractions. Returns None if the box makes no sense."""
    if not box or len(box) != 4:
        return None
    ymin, xmin, ymax, xmax = (min(max(v, 0), 1000) / 1000 for v in box)
    if ymin >= ymax or xmin >= xmax:
        return None
    return [xmin, ymin, xmax, ymax]


def read_scanned_page(result: PageVision, data: PageData) -> None:
    """Turn Gemini's blocks into the same Block / Table / Figure objects a digital page produces."""
    for block in result.blocks:
        bbox = from_box_1000(block.box)
        if bbox is None:
            bbox = [0.0, 0.0, 1.0, 1.0]
            if not any(code == 'region_unknown' for code, _ in data.issues):
                data.issues.append((
                    'region_unknown',
                    'Gemini gave no valid position, so the whole page is highlighted',
                ))

        if block.kind == 'table' and block.rows:
            data.tables.append(
                Table(rows=block.rows, bbox=bbox, title=block.title, source='vision')
            )
        elif block.kind == 'figure':
            data.figures.append(Figure(bbox=bbox, description=block.text or '', title=block.title))
        elif block.text:
            data.blocks.append(Block(text=block.text, bbox=bbox))

    text = ' '.join(b.text for b in data.blocks)
    if not text and not data.tables and not data.figures:
        data.issues.append(('ocr_empty', 'Scanned page: Gemini could not read any text'))
    elif text and sum(c.isalnum() or c.isspace() for c in text) / len(text) < MIN_ALNUM_RATIO:
        data.issues.append((
            'malformed_ocr',
            'Scanned page: the OCR text looks garbled, check it against the page image',
        ))


def read_figures(result: PageVision, data: PageData) -> None:
    """Gemini returns one 'figure' block per region, in the order we gave them."""
    described = [b for b in result.blocks if b.kind == 'figure']
    for i, figure in enumerate(data.figures):
        if i < len(described) and described[i].text:
            figure.description = described[i].text
            figure.title = described[i].title
        else:
            data.issues.append(('figure_not_read', f'Figure {i + 1} was not described by Gemini'))


def read_page_with_vision(page: pymupdf.Page, data: PageData, doc_id: str) -> None:
    """One Gemini call for this page. Raises llm.RetryLater on rate limits (the caller handles it)."""
    image = render_png(page, dpi=150)

    if data.kind == 'scanned':
        result = llm.generate_structured(SCAN_PROMPT, PageVision, 'vision', image, doc_id)
        read_scanned_page(result, data)
    else:
        regions = '\n'.join(f'{i + 1}: {to_box_1000(f.bbox)}' for i, f in enumerate(data.figures))
        prompt = FIGURE_PROMPT.format(count=len(data.figures), regions=regions)
        result = llm.generate_structured(prompt, PageVision, 'vision', image, doc_id)
        read_figures(result, data)
