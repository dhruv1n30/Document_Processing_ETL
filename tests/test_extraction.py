"""Extraction tests: PyMuPDF must find the hard parts of the sample filings without any Gemini call."""

import pymupdf

from app.extraction.pdf_parser import MAX_IMAGE_SIDE, render_png, extract_page


def test_extraction_finds_tables_figures_and_scans(sample_dir):
    pdf = pymupdf.open(sample_dir / 'acme_corp_10k_2022.pdf')
    pages = [extract_page(pdf[i], i + 1) for i in range(pdf.page_count)]

    assert [(len(t.rows), len(t.rows[0])) for t in pages[3].tables] == [(8, 3)]  # income statement
    assert pages[3].tables[0].title == 'Consolidated Statements of Operations'
    assert len(pages[4].tables[0].rows) == 4  # segment table starts here...
    assert len(pages[5].tables[0].rows) == 3  # ...and continues here, without a header
    assert len(pages[5].figures) == 1  # the chart (an image)
    assert pages[6].kind == 'scanned'  # image-only page: needs Gemini
    assert 'Taiwan' in ' '.join(b.text for b in pages[2].blocks)


def test_page_images_are_capped_but_normal_pages_are_untouched(sample_dir):
    pdf = pymupdf.open()
    huge = pdf.new_page(
        width=14400, height=14400
    )  # uncapped, 150 dpi would be a 30000 x 30000 bitmap
    image = pymupdf.Pixmap(render_png(huge, dpi=150))
    assert max(image.width, image.height) <= MAX_IMAGE_SIDE

    page = pymupdf.open(sample_dir / 'acme_corp_10k_2022.pdf')[
        6
    ]  # a normal page keeps its exact dpi,
    assert render_png(page, dpi=150) == page.get_pixmap(dpi=150).tobytes(
        'png'
    )  # so cached Gemini answers still match
