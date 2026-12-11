"""Create the sample 10-K style PDFs used by the demo and the evaluation suite.

    python scripts/make_sample_docs.py        # writes data/samples/*.pdf

Why synthetic files? The evaluation needs questions with a known right answer. These PDFs contain
exactly the hard cases from the assignment, and every number below is the ground truth for evals/:
  * two-column prose, ruled tables
  * a table that is split across a page break (acme 2022, pages 5-6)
  * a chart that is only an image (acme 2022, page 6)
  * a scanned page: image only, no text layer (acme 2022, page 7)
Real SEC filings can be uploaded in the UI the same way.
"""

import sys

from pathlib import Path

import pymupdf

OUT_DIR = Path(__file__).resolve().parents[1] / 'data' / 'samples'
PAGE_W, PAGE_H = 612, 792
INCOME_ROWS = ['Revenue', 'Cost of revenue', 'Gross profit', 'Research and development',
               'Selling, general and administrative', 'Operating income', 'Net income']  # fmt: skip


# ------------------------------------------------------------------ drawing helpers


def write(page, rect, content, size=10, bold=False, align=0):
    """Write text in a box. Fails loudly if the text does not fit (so samples never silently break)."""
    box = pymupdf.Rect(
        rect.x0, rect.y0, rect.x1, rect.y1 + size
    )  # a line is taller than its font size
    left = page.insert_textbox(
        box, content, fontsize=size, fontname='hebo' if bold else 'helv', align=align
    )
    assert left >= 0, f'text does not fit: {content[:40]!r}'


def new_page(doc, footer):
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    write(page, pymupdf.Rect(72, 755, 540, 775), footer, size=8)
    return page


def draw_table(page, x, y, widths, rows, bold_first_row=True, row_h=24):
    """A ruled table: every cell has a border, so PyMuPDF's table finder can see it. Returns the bottom y."""
    for r, row in enumerate(rows):
        cx = x
        for c, text in enumerate(row):
            cell = pymupdf.Rect(cx, y, cx + widths[c], y + row_h)
            page.draw_rect(cell, width=0.8)
            write(
                page,
                cell + (4, 6, -4, 0),
                text,
                size=9.5,
                bold=(r == 0 and bold_first_row),
                align=0 if c == 0 else 2,
            )
            cx += widths[c]
        y += row_h
    return y


def income_statement(page, title, columns, values):
    """values: one list per row of INCOME_ROWS, one number per column."""
    write(page, pymupdf.Rect(72, 72, 540, 92), title, size=13, bold=True)
    write(page, pymupdf.Rect(72, 94, 540, 110), '(In millions of U.S. dollars)', size=9)
    write(
        page,
        pymupdf.Rect(72, 128, 540, 146),
        'Consolidated Statements of Operations',
        size=11,
        bold=True,
    )
    rows = [['Item', *columns]] + [
        [name, *(f'{v:,.1f}' for v in vals)]
        for name, vals in zip(INCOME_ROWS, values, strict=False)
    ]
    return draw_table(page, 72, 150, [240, 114, 114], rows)


def picture_page(page, draw):
    """Make a page that is ONE image and has no text layer: a 'scan'."""
    temp = pymupdf.open()
    draw(temp.new_page(width=PAGE_W, height=PAGE_H))
    page.insert_image(page.rect, pixmap=temp[0].get_pixmap(dpi=150))


# ------------------------------------------------------------------ Acme Corporation, fiscal 2022 (7 pages)


def make_acme_2022(path):
    doc = pymupdf.open()
    foot = 'Acme Corporation | Form 10-K | Fiscal 2022 | Page '

    page = new_page(doc, foot + '1')
    write(page, pymupdf.Rect(72, 200, 540, 250), 'ACME CORPORATION', size=28, bold=True, align=1)
    write(page, pymupdf.Rect(72, 270, 540, 300), 'ANNUAL REPORT ON FORM 10-K', size=16, align=1)
    write(
        page,
        pymupdf.Rect(72, 310, 540, 335),
        'For the fiscal year ended December 31, 2022',
        size=12,
        align=1,
    )
    write(page, pymupdf.Rect(72, 380, 540, 440),
          'Acme Corporation designs and sells cloud software, connected devices and professional '
          'services to enterprise customers in more than 40 countries.', size=11, align=1)  # fmt: skip

    page = new_page(doc, foot + '2')  # two-column prose
    write(page, pymupdf.Rect(72, 72, 540, 95), 'Item 1. Business', size=14, bold=True)
    write(page, pymupdf.Rect(72, 110, 300, 400),
          'Overview. Acme Corporation was founded in 2004 and is headquartered in Austin, Texas. '
          'We employed approximately 9,800 people at December 31, 2022. Our mission is to make '
          'enterprise operations simpler through software that connects people, devices and data.\n\n'
          'Cloud Platform. Our largest segment provides subscription software for workflow '
          'automation, analytics and security. Customers sign annual or multi-year contracts.', size=10)  # fmt: skip
    write(page, pymupdf.Rect(320, 110, 540, 400),
          'Devices. We design connected sensors and gateways that are manufactured by contract '
          'partners and sold directly and through distributors.\n\n'
          'Professional Services. Our consultants help customers deploy and integrate our products. '
          'Licensing. We license selected technology to partners for a royalty.', size=10)  # fmt: skip

    page = new_page(doc, foot + '3')
    write(page, pymupdf.Rect(72, 72, 540, 95), 'Item 1A. Risk Factors', size=14, bold=True)
    write(page, pymupdf.Rect(72, 110, 540, 520),
          'Supply chain risks. We depend on a single-source supplier in Taiwan for the lithium '
          'battery cells used in our Devices segment. In 2022, port congestion and shipping delays '
          'lengthened our component lead times from 12 weeks to 26 weeks. A continued shortage of '
          'semiconductors could prevent us from meeting customer demand and would reduce revenue.\n\n'
          'Foreign exchange risk. About 50% of our revenue is earned outside the United States, so '
          'changes in the value of the euro and the yen affect our reported results.\n\n'
          'Competition. We compete with larger companies that have greater financial resources.', size=10.5)  # fmt: skip

    page = new_page(doc, foot + '4')
    bottom = income_statement(page, 'Item 8. Financial Statements', ['Fiscal 2022', 'Fiscal 2021'],
                              [[4820.5, 4215.7], [2891.2, 2590.4], [1929.3, 1625.3], [612.4, 518.9],
                               [705.8, 640.2], [611.1, 466.2], [478.3, 352.6]])  # fmt: skip
    write(page, pymupdf.Rect(72, bottom + 20, 540, bottom + 100),
          'Research and development expense increased 18.0% in fiscal 2022, mainly because we hired '
          'additional engineers for the Cloud Platform segment.', size=10)  # fmt: skip

    page = new_page(doc, foot + '5')  # the segment table STARTS at the bottom of this page ...
    write(
        page,
        pymupdf.Rect(72, 72, 540, 95),
        'Item 7. Management Discussion and Analysis',
        size=14,
        bold=True,
    )
    write(page, pymupdf.Rect(72, 110, 540, 400),
          'Revenue grew 14.3% to $4,820.5 million in fiscal 2022. Growth was led by the Cloud '
          'Platform segment, which benefited from new multi-year contracts. The table below shows '
          'revenue by segment for each quarter of fiscal 2022.', size=10.5)  # fmt: skip
    write(
        page,
        pymupdf.Rect(72, 560, 540, 578),
        'Revenue by Segment and Quarter (USD millions)',
        size=11,
        bold=True,
    )
    header = ['Segment', 'Q1', 'Q2', 'Q3', 'Q4', 'Full Year']
    widths = [150, 66, 66, 66, 66, 54]
    draw_table(page, 72, 582, widths,
               [header,
                ['Cloud Platform', '440.1', '468.3', '492.5', '524.1', '1,925.0'],
                ['Devices', '301.2', '318.6', '335.9', '354.7', '1,310.4'],
                ['Professional Services', '198.4', '205.1', '214.0', '225.1', '842.6']])  # fmt: skip

    page = new_page(doc, foot + '6')  # ... and CONTINUES here, without a header row
    draw_table(page, 72, 80, widths,
               [['Licensing', '121.0', '127.4', '133.2', '139.3', '520.9'],
                ['Other', '50.3', '53.9', '56.8', '60.6', '221.6'],
                ['Total', '1,111.0', '1,173.3', '1,232.4', '1,303.8', '4,820.5']],
               bold_first_row=False)  # fmt: skip

    def chart(p):  # the chart exists only as a picture; the numbers are printed on the bars
        write(
            p,
            pymupdf.Rect(40, 20, 400, 40),
            'Revenue by Region, Fiscal 2022 (USD millions)',
            size=12,
            bold=True,
        )
        p.draw_line((50, 330), (440, 330), width=1.5)
        for i, (name, value) in enumerate([('North America', 2410.3), ('Europe', 1205.1),
                                           ('Asia Pacific', 867.6), ('Rest of World', 337.5)]):  # fmt: skip
            height = value / 2410.3 * 240
            x = 70 + i * 92
            p.draw_rect(pymupdf.Rect(x, 330 - height, x + 60, 330), fill=(0.2, 0.4, 0.8))
            write(
                p,
                pymupdf.Rect(x - 10, 330 - height - 18, x + 70, 330 - height - 2),
                f'{value:,.1f}',
                size=10,
                bold=True,
                align=1,
            )
            write(p, pymupdf.Rect(x - 15, 336, x + 75, 370), name, size=9, align=1)

    temp = pymupdf.open()
    chart(temp.new_page(width=480, height=380))
    page.insert_image(
        pymupdf.Rect(72, 220, 540, 220 + 468 * 380 / 480), pixmap=temp[0].get_pixmap(dpi=200)
    )
    write(page, pymupdf.Rect(72, 200, 540, 218), 'Figure 1: Revenue by region', size=10, bold=True)
    write(page, pymupdf.Rect(72, 640, 540, 740),
          'North America remained our largest region. Revenue is attributed to a region based on '
          'the location of the customer.', size=10)  # fmt: skip

    page = doc.new_page(
        width=PAGE_W, height=PAGE_H
    )  # scanned appendix: picture only, no text layer

    def appendix(p):
        write(p, pymupdf.Rect(72, 72, 540, 95), 'Appendix B: Facility Leases', size=15, bold=True)
        write(p, pymupdf.Rect(72, 105, 540, 160), 'The company leases the following principal facilities. '
              'Annual rent is shown in thousands of U.S. dollars.', size=10.5)  # fmt: skip
        draw_table(p, 72, 170, [150, 100, 110, 108],
                   [['Location', 'Square feet', 'Annual rent', 'Lease expiry'],
                    ['Austin, Texas (headquarters)', '420,000', '18,750', '2031'],
                    ['Dublin, Ireland', '150,000', '6,200', '2028'],
                    ['Singapore', '90,000', '4,980', '2027']])  # fmt: skip

    picture_page(page, appendix)
    doc.save(path)


# ------------------------------------------------------------------ Acme Corporation, fiscal 2021 (4 pages)


def make_acme_2021(path):
    doc = pymupdf.open()
    foot = 'Acme Corporation | Form 10-K | Fiscal 2021 | Page '

    page = new_page(doc, foot + '1')
    write(page, pymupdf.Rect(72, 200, 540, 250), 'ACME CORPORATION', size=28, bold=True, align=1)
    write(page, pymupdf.Rect(72, 270, 540, 300), 'ANNUAL REPORT ON FORM 10-K', size=16, align=1)
    write(
        page,
        pymupdf.Rect(72, 310, 540, 335),
        'For the fiscal year ended December 31, 2021',
        size=12,
        align=1,
    )

    page = new_page(doc, foot + '2')
    write(page, pymupdf.Rect(72, 72, 540, 95), 'Item 1. Business', size=14, bold=True)
    write(page, pymupdf.Rect(72, 110, 540, 300),
          'Acme Corporation was founded in 2004 and is headquartered in Austin, Texas. We employed '
          'approximately 8,900 people at December 31, 2021.', size=10.5)  # fmt: skip

    page = new_page(doc, foot + '3')
    income_statement(page, 'Item 8. Financial Statements', ['Fiscal 2021', 'Fiscal 2020'],
                     [[4215.7, 3720.4], [2590.4, 2310.9], [1625.3, 1409.5], [518.9, 455.2],
                      [640.2, 575.1], [466.2, 379.2], [352.6, 281.0]])  # fmt: skip

    page = new_page(doc, foot + '4')
    write(page, pymupdf.Rect(72, 72, 540, 95), 'Item 1A. Risk Factors', size=14, bold=True)
    write(page, pymupdf.Rect(72, 110, 540, 400),
          'Supply constraints. Some components for our Devices segment are available from a limited '
          'number of suppliers, and shortages could delay product shipments.', size=10.5)  # fmt: skip
    doc.save(path)


# ------------------------------------------------------------------ Beta Systems, fiscal 2022 (4 pages)


def make_beta_2022(path):
    doc = pymupdf.open()
    foot = 'Beta Systems, Inc. | Form 10-K | Fiscal 2022 | Page '

    page = new_page(doc, foot + '1')
    write(page, pymupdf.Rect(72, 200, 540, 250), 'BETA SYSTEMS, INC.', size=28, bold=True, align=1)
    write(page, pymupdf.Rect(72, 270, 540, 300), 'ANNUAL REPORT ON FORM 10-K', size=16, align=1)
    write(
        page,
        pymupdf.Rect(72, 310, 540, 335),
        'For the fiscal year ended December 31, 2022',
        size=12,
        align=1,
    )

    page = new_page(doc, foot + '2')
    write(page, pymupdf.Rect(72, 72, 540, 95), 'Item 1. Business', size=14, bold=True)
    write(page, pymupdf.Rect(72, 110, 540, 300),
          'Beta Systems, Inc. provides cybersecurity software delivered as a subscription service. '
          'We are headquartered in Denver, Colorado and employed about 3,100 people in 2022.', size=10.5)  # fmt: skip

    page = new_page(doc, foot + '3')
    write(page, pymupdf.Rect(72, 72, 540, 95), 'Item 1A. Risk Factors', size=14, bold=True)
    write(page, pymupdf.Rect(72, 110, 540, 400),
          'Security incidents. A breach of our own systems could harm our reputation and customers.\n\n'
          'Talent. Competition for experienced security engineers is intense and our growth depends '
          'on hiring and keeping them.\n\n'
          'Customer concentration. Our ten largest customers produced 31% of revenue.', size=10.5)  # fmt: skip

    page = new_page(doc, foot + '4')
    income_statement(page, 'Item 8. Financial Statements', ['Fiscal 2022', 'Fiscal 2021'],
                     [[2310.0, 2044.3], [1372.4, 1247.0], [937.6, 797.3], [301.7, 270.3],
                      [402.9, 371.6], [233.0, 155.4], [171.5, 112.8]])  # fmt: skip
    doc.save(path)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, maker in [('acme_corp_10k_2022.pdf', make_acme_2022),
                        ('acme_corp_10k_2021.pdf', make_acme_2021),
                        ('beta_systems_10k_2022.pdf', make_beta_2022)]:  # fmt: skip
        maker(OUT_DIR / name)
        print('wrote', OUT_DIR / name)


if __name__ == '__main__':
    sys.exit(main())
