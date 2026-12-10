# Architecture & trade-offs

A fault-tolerant ETL pipeline that turns messy PDFs into a searchable knowledge base, and a Q&A system
where **every sentence is checked against the cited source** or the system refuses.

```
 Upload (PDF / image)                               Question
      |                                                |
      v                                                v
 ingest.py  --> documents + pages (SQLite)       retrieval.py  (SQLite FTS5, BM25, per document)
      |  queue                                         |  numbered sources S1..Sn
      v                                                v
 worker.py  (one thread, atomic claim)           answer.py --> ONE Gemini call (streamed)
      |                                                |
      v   per page, one checkpoint each                v
 EXTRACT   pdf_parser.py  (PyMuPDF: text, tables, figure regions)   verify.py  (plain code, no LLM)
           vision.py      (Gemini: scans and charts only)             |  every sentence: verified / flagged
 TRANSFORM tables.py, chunking.py (clean, parse numbers, chunk)       v
 LOAD      repository.py  (one transaction per page = checkpoint)  result + citations -> page + region highlight
```

## 1. Storage and retrieval design: a hybrid

| Content | Stored as | Used for |
|---|---|---|
| Prose | `chunks` (about 800 characters, a page and a region each) | narrative questions |
| Tables | `doc_tables` + `table_cells` (one row per cell, with its number parsed into `num` and its box) **and** a markdown `chunk` | exact numbers, cell highlight, number verification |
| Charts / scans | Gemini's reading turned into the same `chunks` / `table_cells` | the same queries |
| Search | one SQLite FTS5 index (porter stemmer) over all chunks, BM25 ranking | retrieval, scoped per document |

**Why hybrid and not one of the two pure options?** The question types are different:

*Pure relational + generated SQL (text-to-SQL).* Failure modes: every filing names its rows differently
("Research and development" vs "R&D expense"), so the model has to guess a schema it has not seen; a wrong
`WHERE` returns a confident but wrong number with no sign that anything is off; it costs a second Gemini call per
question (the free tier is the scarce resource); and it cannot answer "what risks were disclosed?".

*Pure chunk + vector retrieval.* Failure modes: a chunker that cuts through a table separates numbers from their
column headers (the model then reads "612.4" without knowing it is FY2022); a table split over a page break loses its header
on page 2; embeddings treat `612.4` and `621.4` as the same thing; and it needs an embedding call for every chunk at
ingestion, which burns free quota.

*The hybrid used here.* Tables are cut **as whole tables** (long ones in row groups with the header repeated), kept
next to their column names, and also stored cell by cell. BM25 finds them by words and numbers. The cell table is not
queried by generated SQL; it is used to **verify** numbers and to **highlight the exact cell**. We take the best
3 tables and the best 5 text/figure chunks *per selected document*, so a cross-document comparison always gets evidence
from every document and the prompt size stays bounded.

Known ceiling: BM25 is lexical ("R&D" is expanded by hand, "outlays" would not match "spending"). The upgrade path is to add
`gemini-embedding` vectors and merge with BM25 by reciprocal rank fusion. It is left out because it costs one call
per chunk at ingestion.

## 2. Checkpointing, retry and resume

* **Unit of work = one page.** `pipeline/processor.py` runs Extract, Transform and Load for a page, and
  `repository.save_page` writes *everything* about the page (tables, cells, chunks, search rows, issues, and
  `pages.status = 'done'`) in **one SQLite transaction**. A page is either completely saved or not at all.
* **Resume.** The next run starts with `pending_pages()`, which is every page whose status is not `done`. A failure on
  page 31 of 50 costs 20 pages on retry, not 50. This is tested in `tests/test_pipeline.py`
  (`test_failed_page_resumes_without_redoing_finished_pages`: pages 1-5 are saved, page 6 hits a 429, the retry only runs pages 6-7).
* **What happens on an error** (`run_job`):

  | Error | Reaction |
  |---|---|
  | `RetryLater` (429, 500/502/503/504, timeout) | document goes back to `queued` with `not_before = now + max(Gemini's retryDelay, 10s * 2^n)`; after `MAX_ATTEMPTS` (5) it is `failed` |
  | `QuotaExceeded` (our own daily budget, or cooldown after a 429) | requeued until the budget frees up; **not counted as an attempt** |
  | anything else (corrupt PDF, bad schema) | `failed` with the message shown in the UI |

  The Retry button (`POST /documents/{id}/retry`) resets the attempts and the failed pages; finished pages stay finished.
* **Worker crash.** A worker owns a document through a *lease* (`lease_until`, renewed after every page). If the process
  dies, the lease expires and another worker claims the document and resumes at the first unfinished page.
* **Stage tracking.** `documents.stage` shows `page N/M`, `linking tables`, `profiling`, `ready`; `pages.status` shows the
  checkpoint of every page (green / red chips in the UI).

## 3. Citation verification (`qa/verify.py`)

Gemini is asked to end every factual sentence with markers like `[S3]` (the numbered sources it was given). Then plain code,
**with no second LLM call**, checks each sentence:

| Status | Meaning |
|---|---|
| `verified` | every cited source number exists, and **every number in the sentence appears in the cited sources** |
| `number_not_found` | cites a real source, but a number is not in it (a hallucinated or mis-copied number) |
| `uncited` / `invalid_citation` | no citation, or a source number that does not exist |
| `calculated` | a `Calculated:` sentence (the model's own arithmetic; shown as such, not as a quote) |
| `note` | "Not in the documents: ..." or an introduction that ends in `:` (no claim made) |

A citation is resolved to the **document, page, region** (`chunks.bbox`) and, for tables, to the **exact cells**
(`table_cells.bbox`, matched by the sentence's numbers). The browser draws these boxes on the page image, so clicking
a citation jumps to the page and highlights the supporting table and cell.

Limits (honest): the check proves a number is *in* the cited passage, not that the sentence *means* what the passage
says. Unit changes ("$1.2 billion" vs "1,200 in millions") are flagged, not silently accepted, which is why the prompt tells
the model to copy numbers exactly as printed.

### Refusal
1. Nothing in the selected documents matches the question: refused **without calling Gemini**.
2. The model is told to answer `REFUSE: <reason>` when the sources are not enough (it is told never to use outside knowledge).
3. If an answer has **no** verified sentence, it is withheld and replaced by a refusal that says why.

## 4. Free-tier awareness and cost tracking

* **Where Gemini is used at all:** scanned pages and chart pages (one call per page, capped by `MAX_VISION_PAGES_PER_DOC`,
  and pages over the cap are *flagged*, not skipped silently), one optional profile call per document, and **one call per question**.
  Text, tables and search use no Gemini calls.
* **One shared limiter.** Every call is a row in `llm_calls`. Before each call the code counts the rows of the last minute (RPM, TPM) and
  the last 24 hours (daily budget) *in the database*, so the API and any number of workers share one budget. Defaults
  (8 RPM, 150k TPM, 100 calls/day) are far below the reported free-tier limits; Google does not guarantee a number and it is
  per project, so raise them only after checking AI Studio.
* **Circuit breaker.** After any 429, a cooldown (at least an hour if it is the *daily* quota) is stored in the database and
  every process stops calling Gemini until it ends.
* **No retries inside the SDK** (its retry option is off by default). Retrying a 429 immediately spends quota for nothing, so a
  failure is handed to the checkpoint mechanism above.
* **Cache.** Identical requests (same prompt, same image) are answered from `llm_cache`: re-uploading a file, re-running the
  evaluation or repeating a question costs zero calls. Uploading the same bytes twice is detected by SHA-256.
* **Tracking.** `llm_calls` stores prompt/output tokens, seconds and status of every call. The Usage tab (`GET /stats` and
  `GET /documents`) shows tokens, time and **failure rate per document and per query**, and the quota used.

## 5. No silent data loss

Every problem is a row in `issues` and is shown in the library: `split_table`, `table_ignored`, `ragged_table`, `empty_table`,
`blank_page`, `ocr_empty`, `malformed_ocr` (garbled text), `region_unknown` (Gemini gave no valid position),
`figure_not_read`, `vision_skipped` (budget), `profile_skipped`. A grid too small to be a table stays in the prose instead
of being dropped. **Tables split across pages** are detected (same column count, ends at the bottom of one page, starts at the top of
the next), linked (`continued_from`), given the first part's header so every number keeps its column name, and flagged on both pages.

## 6. Scalability

* **Ingestion can scale out.** The app runs one worker thread, but the queue allows more: `claim_next_document`
  is one atomic `UPDATE ... RETURNING`, so no two workers (threads or processes) take the same document, and all of them share the Gemini budget through `llm_calls`.
  Throughput is then limited by the API quota, not by the code. Pages of one document could also be fanned out, because the unit of work is already the page.
* **Query latency stays predictable.** A question reads at most `(3 tables + 5 chunks) x selected documents` chunks through an FTS index
  (`O(log n)` lookups per document), builds a bounded prompt, makes one Gemini call, and verifies with a few small queries. The corpus
  can grow without changing the work done per question; only the selected documents matter.
* **Going beyond one machine.** SQLite (WAL) is right for a local single-host deployment. For many hosts, move the same schema to
  PostgreSQL (`FOR UPDATE SKIP LOCKED` for the claim, `tsvector` or pgvector for search) and keep the files in object storage. Nothing else changes, because all SQL lives in
  `load/repository.py`, `qa/retrieval.py` and `core/db.py`.

## 7. Trade-offs we accepted

| Decision | Gain | Cost / when to revisit |
|---|---|---|
| SQLite + FTS5 | zero setup, atomic page checkpoints, shared quota | single host; move to Postgres for a cluster |
| BM25 instead of embeddings | no ingestion calls, exact numbers match | weaker on paraphrases; add embeddings + RRF |
| PyMuPDF ruled-table detection | free, instant, cell boxes | borderless tables are missed; add `strategy='text'` or a Gemini pass for such pages |
| Heuristic split-table detection | simple, deterministic | a continued table with a different column count is not linked |
| Rule-based verification | free, deterministic | checks numbers, not meaning |
| No authentication, localhost only | no login to build; cross-site writes are refused by an Origin check, uploads are size/page/pixel limited | anyone who can reach the port can use it (and your quota); add API-key auth before exposing it |
| Plain-text streaming with `[S#]` markers | real token streaming, citations inline | the model can forget a marker; such a sentence is flagged `uncited` |

## 8. Evaluation

`python -m evals.run_evals` runs 15 questions on the synthetic sample filings (`scripts/make_sample_docs.py`: two-column prose, ruled tables,
a table split over a page break, a chart that is only an image, an image-only scanned page): 3 table lookups, 2 split-table, 1 chart, 1 scan,
1 narrative, 3 cross-document, 4 traps. Pass/fail is automatic: required values in the answer, required `(file, page)` citations,
at least 80% of sentences verified, a refusal for traps, and a Gemini-call ceiling (the "no match" trap must use **zero** calls).
`pytest` runs 17 offline tests with a fake LLM (including checkpoint resume and the quota guard).
