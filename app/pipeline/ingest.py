"""Accept an upload: validate it, store the file, and put it in the queue for the worker."""

import os
import re
import uuid
import hashlib

import pymupdf

from pymupdf import mupdf

from app.core import db
from app.load import repository as repo
from app.core.config import settings

IMAGE_EXTENSIONS = {
    '.png',
    '.jpg',
    '.jpeg',
    '.bmp',
    '.tif',
    '.tiff',
    '.webp',
}  # e.g. DocVQA / PubTabNet images
ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS | {'.pdf'}


def sanitize_filename(filename: str | None) -> str:
    """Keep only safe characters (no path tricks, no HTML in the UI)."""
    if not filename:
        return 'unknown.pdf'
    name = re.sub(r'[^\w\s\-.]', '_', os.path.basename(filename))
    return name[:200]


def check_image_size(content: bytes) -> None:
    """Reject images with too many pixels. Only the file header is read, so a small file that expands
    into a huge bitmap is caught before anything is decoded. (Uses MuPDF directly: pymupdf.image_profile
    raised a TypeError with PyMuPDF 2.2.)"""
    image = mupdf.fz_new_image_from_buffer(mupdf.fz_new_buffer_from_copied_data(content))
    if image.w() * image.h() > settings.MAX_IMAGE_PIXELS:
        raise ValueError(f'The image is too large ({image.w()} x {image.h()} pixels).')


def ingest_file(filename: str, content: bytes) -> tuple[dict, bool]:
    """Store an upload and queue it. Returns (document row, is_new).

    Uploading the same bytes twice returns the existing document instead of processing it again,
    which saves Gemini quota. Raises ValueError for files we cannot accept.
    """
    filename = sanitize_filename(filename)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f'Unsupported file type {ext!r}. Use a PDF or an image ({", ".join(sorted(IMAGE_EXTENSIONS))}).'
        )
    if len(content) > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f'File is larger than {settings.MAX_UPLOAD_MB} MB.')

    try:
        if ext in IMAGE_EXTENSIONS:  # an image becomes a one-page PDF, so everything after is the same
            check_image_size(content)
            with pymupdf.open(stream=content, filetype=ext.lstrip('.')) as image:
                if image.page_count != 1:  # e.g. a multi-page TIFF: only its first frame was size-checked
                    raise ValueError('Multi-frame images are not supported. Upload them as a PDF instead.')
                content = image.convert_to_pdf()
            filename = os.path.splitext(filename)[0] + '.pdf'
        with pymupdf.open(stream=content, filetype='pdf') as pdf:
            if pdf.needs_pass:
                raise ValueError('The PDF is password protected.')
            page_count = pdf.page_count
            if page_count > settings.MAX_PAGES_PER_DOC:
                raise ValueError(
                    f'The file has {page_count} pages; the limit is {settings.MAX_PAGES_PER_DOC}.'
                )
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f'Could not read the file as a PDF or image: {e}') from e
    if page_count == 0:
        raise ValueError('The PDF has no pages.')

    sha256 = hashlib.sha256(content).hexdigest()
    existing = db.fetch_one('SELECT * FROM documents WHERE sha256 = ?', (sha256,))
    if existing:
        return existing, False

    doc_id = uuid.uuid4().hex
    path = settings.DATA_DIR / 'uploads' / f'{doc_id}.pdf'
    path.write_bytes(content)
    repo.create_document(doc_id, filename, sha256, str(path), page_count)
    return repo.get_document(doc_id), True
