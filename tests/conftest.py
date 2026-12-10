"""Shared test setup. Tests NEVER call the real Gemini API: the key below is a dummy and every
Gemini function is replaced by a fake in the tests that need one."""

import os
import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['GEMINI_API_KEY'] = 'test-key-not-real'
os.environ['MODEL_NAME'] = 'test-model'

import pytest  # noqa: E402

from scripts import make_sample_docs  # noqa: E402
from app.core import db  # noqa: E402
from app.core.config import settings  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own empty database and upload folder."""
    (tmp_path / 'uploads').mkdir()
    monkeypatch.setattr(settings, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'test.db')
    db.init_db()


@pytest.fixture(scope='session')
def sample_dir(tmp_path_factory):
    """The three sample PDFs, generated once per test run."""
    folder = tmp_path_factory.mktemp('samples')
    make_sample_docs.make_acme_2022(folder / 'acme_corp_10k_2022.pdf')
    make_sample_docs.make_acme_2021(folder / 'acme_corp_10k_2021.pdf')
    make_sample_docs.make_beta_2022(folder / 'beta_systems_10k_2022.pdf')
    return folder
