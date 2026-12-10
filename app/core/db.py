import sqlite3

from contextlib import contextmanager

from app.core.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    file_path TEXT NOT NULL,
    page_count INTEGER DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',   -- queued | processing | ready | failed
    stage TEXT DEFAULT 'queued',             -- what the worker is doing right now
    error TEXT,
    attempts INTEGER DEFAULT 0,
    not_before REAL DEFAULT 0,               -- do not start before this time (retry backoff)
    lease_until REAL DEFAULT 0,              -- a worker owns the job until this time
    title TEXT,
    summary TEXT,
    entities TEXT,                           -- JSON list
    created_at REAL,
    processing_seconds REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pages (
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | done | failed   (the checkpoint)
    kind TEXT,                               -- digital | scanned | blank
    error TEXT,
    seconds REAL,
    PRIMARY KEY (doc_id, page_no)
);

CREATE TABLE IF NOT EXISTS doc_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    idx INTEGER NOT NULL,                    -- position of the table on its page
    title TEXT,
    bbox TEXT,                               -- JSON [x0, y0, x1, y1], fractions of the page
    n_rows INTEGER,
    n_cols INTEGER,
    header TEXT,                             -- JSON list
    source TEXT,                             -- pymupdf | vision
    continued_from INTEGER,                  -- id of the table on the previous page
    continues_on_next INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS table_cells (
    table_id INTEGER NOT NULL REFERENCES doc_tables(id) ON DELETE CASCADE,
    row_idx INTEGER NOT NULL,
    col_idx INTEGER NOT NULL,
    text TEXT,
    num REAL,                                -- parsed number, NULL if the cell is not numeric
    bbox TEXT,
    PRIMARY KEY (table_id, row_idx, col_idx)
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    kind TEXT NOT NULL,                      -- text | table | figure
    table_id INTEGER,
    label TEXT,
    text TEXT NOT NULL,
    bbox TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, chunk_id UNINDEXED, doc_id UNINDEXED, kind UNINDEXED,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS issues (          -- nothing is dropped silently: problems are recorded here
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no INTEGER,
    code TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_calls (       -- every Gemini call: used for quota limits and usage stats
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    purpose TEXT,
    doc_id TEXT,
    query_id INTEGER,
    model TEXT,
    prompt_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    seconds REAL,
    status TEXT,                             -- started | ok | error
    error TEXT
);

CREATE TABLE IF NOT EXISTS llm_cache (       -- same request twice = zero quota used
    key TEXT PRIMARY KEY,
    response TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL,
    question TEXT,
    doc_ids TEXT,
    status TEXT,                             -- answered | refused | error
    answer TEXT,
    reason TEXT,
    claims TEXT,                             -- JSON, the verified sentences
    verified_ratio REAL,
    llm_calls INTEGER DEFAULT 0,
    prompt_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    seconds REAL
);

CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id, page_no);
CREATE INDEX IF NOT EXISTS idx_pages_doc ON pages(doc_id, status);
CREATE INDEX IF NOT EXISTS idx_calls_ts ON llm_calls(ts);
"""


def connect() -> sqlite3.Connection:
    """Open a new connection. One per call keeps threads (API + worker) safe."""
    conn = sqlite3.connect(settings.DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def init_db() -> None:
    """Create the tables if they do not exist yet."""
    conn = connect()
    conn.execute('PRAGMA journal_mode = WAL')  # readers do not block the worker's writes
    conn.executescript(SCHEMA)
    conn.close()


def fetch_all(sql: str, args: tuple = ()) -> list[dict]:
    conn = connect()
    try:
        return [dict(row) for row in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def fetch_one(sql: str, args: tuple = ()) -> dict | None:
    rows = fetch_all(sql, args)
    return rows[0] if rows else None


def run(sql: str, args: tuple = ()) -> int:
    """Run one write statement. Returns the last inserted row id."""
    conn = connect()
    try:
        return conn.execute(sql, args).lastrowid
    finally:
        conn.close()


@contextmanager
def transaction():
    """Several writes that succeed or fail together (this is how a page checkpoint is saved)."""
    conn = connect()
    try:
        conn.execute('BEGIN IMMEDIATE')
        yield conn
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.close()
