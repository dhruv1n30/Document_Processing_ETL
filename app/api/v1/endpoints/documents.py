import os
import json

import pymupdf

from fastapi import File, Response, APIRouter, UploadFile, HTTPException
from fastapi.responses import FileResponse

from app.core import db
from app.load import repository as repo
from app.pipeline.ingest import ingest_file
from app.extraction.pdf_parser import render_png

router = APIRouter()


def get_document_or_404(doc_id: str) -> dict:
    doc = repo.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail='Document not found')
    return doc


def with_entities(doc: dict) -> dict:
    """The entities are stored as JSON text; the API returns a real list."""
    doc['entities'] = json.loads(doc['entities']) if doc.get('entities') else []
    return doc


@router.post('')
def upload_documents(files: list[UploadFile] = File(...)):
    """Upload one or more PDFs/images. They are queued and processed in the background."""
    results = []
    for upload in files:
        try:
            doc, is_new = ingest_file(upload.filename, upload.file.read())
            results.append({'id': doc['id'], 'filename': doc['filename'], 'is_new': is_new, 'error': None})
        except ValueError as e:
            results.append({'id': None, 'filename': upload.filename, 'is_new': False, 'error': str(e)})
    return results


@router.get('')
def list_documents():
    """The document library: status, stage, page counts, tables, issues, token use, failure counts."""
    return [with_entities(doc) for doc in repo.list_documents()]


@router.get('/{doc_id}')
def document_detail(doc_id: str):
    """Everything about one document: pages, extracted tables, and every flagged problem."""
    doc = with_entities(get_document_or_404(doc_id))
    pages = db.fetch_all('SELECT page_no, status, kind, error, seconds FROM pages WHERE doc_id = ? ORDER BY page_no', (doc_id,))
    tables = db.fetch_all(
        'SELECT id, page_no, title, n_rows, n_cols, source, continued_from, continues_on_next '
        'FROM doc_tables WHERE doc_id = ? ORDER BY page_no, idx',
        (doc_id,),
    )
    issues = db.fetch_all('SELECT page_no, code, message FROM issues WHERE doc_id = ? ORDER BY page_no, id', (doc_id,))
    return {'document': doc, 'pages': pages, 'tables': tables, 'issues': issues}


@router.get('/{doc_id}/tables/{table_id}')
def table_rows(doc_id: str, table_id: int):
    """The cells of one extracted table, as rows."""
    table = db.fetch_one('SELECT * FROM doc_tables WHERE id = ? AND doc_id = ?', (table_id, doc_id))
    if table is None:
        raise HTTPException(status_code=404, detail='Table not found')
    cells = db.fetch_all('SELECT row_idx, col_idx, text FROM table_cells WHERE table_id = ? ORDER BY row_idx, col_idx', (table_id,))
    rows: list[list[str]] = [[] for _ in range(table['n_rows'])]
    for cell in cells:
        rows[cell['row_idx']].append(cell['text'])
    return {'id': table_id, 'title': table['title'], 'page_no': table['page_no'], 'header': json.loads(table['header']), 'rows': rows}


@router.post('/{doc_id}/retry')
def retry_document(doc_id: str):
    """Retry a failed document. It resumes at the page that failed; finished pages are not redone."""
    doc = get_document_or_404(doc_id)
    if doc['status'] not in ('failed', 'queued'):
        raise HTTPException(status_code=409, detail=f'Document is {doc["status"]}, nothing to retry')
    repo.retry_document(doc_id)
    return {'id': doc_id, 'status': 'queued'}


@router.delete('/{doc_id}')
def delete_document(doc_id: str):
    doc = get_document_or_404(doc_id)
    repo.delete_document(doc_id)
    try:
        os.remove(doc['file_path'])
    except OSError:
        pass
    return {'deleted': doc_id}


@router.get('/{doc_id}/file')
def download_file(doc_id: str):
    doc = get_document_or_404(doc_id)
    return FileResponse(doc['file_path'], media_type='application/pdf', filename=doc['filename'])


@router.get('/{doc_id}/pages/{page_no}/image')
def page_image(doc_id: str, page_no: int):
    """One page rendered as a PNG for the viewer. Highlights are drawn on top by the browser."""
    doc = get_document_or_404(doc_id)
    if not 1 <= page_no <= doc['page_count']:
        raise HTTPException(status_code=404, detail='Page not found')
    with pymupdf.open(doc['file_path']) as pdf:
        png = render_png(pdf[page_no - 1], dpi=110)
    return Response(content=png, media_type='image/png', headers={'Cache-Control': 'public, max-age=3600'})
