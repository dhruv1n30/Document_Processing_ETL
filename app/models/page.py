"""Plain data holders that travel through Extract -> Transform -> Load.

Every bbox is [x0, y0, x1, y1] as fractions (0..1) of the page width/height.
That way the frontend can draw a highlight on a page image of any size.
"""

from dataclasses import field, dataclass


@dataclass
class Block:
    text: str
    bbox: list[float]


@dataclass
class Table:
    rows: list[list[str]]  # first row = header (for a table that continues, see transformation)
    bbox: list[float]
    cell_boxes: list[list[list[float] | None]] = field(default_factory=list)  # same shape as rows
    title: str | None = None
    source: str = 'pymupdf'  # pymupdf | vision


@dataclass
class Figure:
    bbox: list[float]
    description: str = ''
    title: str | None = None


@dataclass
class PageData:
    page_no: int  # 1-based
    kind: str = 'digital'  # digital | scanned | blank
    blocks: list[Block] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    issues: list[tuple[str, str]] = field(default_factory=list)  # (code, message)
