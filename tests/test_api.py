"""API tests: a web page on another site must not be able to change anything through this app."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, base_url='http://localhost')  # used without `with`: the background worker is not started
EVIL = {'Origin': 'https://evil.example'}


def test_cross_site_writes_are_blocked():
    assert client.post('/api/v1/documents/abc/retry', headers=EVIL).status_code == 403
    assert client.delete('/api/v1/documents/abc', headers=EVIL).status_code == 403
    assert client.post('/api/v1/query', headers=EVIL, json={'question': 'hi'}).status_code == 403


def test_same_site_and_non_browser_requests_still_work():
    same_site = client.post('/api/v1/documents/abc/retry', headers={'Origin': 'http://localhost'})
    no_origin = client.post('/api/v1/documents/abc/retry')  # curl, scripts
    assert same_site.status_code == no_origin.status_code == 404  # got through to the endpoint: no such document


def test_reading_is_not_restricted():
    assert client.get('/api/v1/documents', headers=EVIL).status_code == 200


def test_foreign_host_header_is_refused():
    """DNS rebinding: evil.example resolves to 127.0.0.1, so Origin and Host would match each other."""
    headers = {'Host': 'evil.example', 'Origin': 'http://evil.example'}
    assert client.post('/api/v1/documents/abc/retry', headers=headers).status_code == 400
    assert client.get('/health', headers={'Host': 'evil.example'}).status_code == 400
