# Document Processing ETL & Citation-Verified Q&A

Upload multi-page PDFs (text, tables, charts, scanned pages). They are processed in the background with
page-level checkpoints, stored in SQLite, and you can ask questions. Every sentence of an answer is checked
against the source it cites, and clicking a citation opens the page with the supporting table / cell highlighted.
If the documents do not contain the answer, the system says so instead of guessing.

Design, failure modes and trade-offs: **[ARCHITECTURE.md](ARCHITECTURE.md)**.

## Run it

```bash
uv sync                                   # install dependencies
cp .env.example .env                      # then put your key in it (GEMINI_API_KEY, MODEL_NAME)
python scripts/make_sample_docs.py        # optional: 3 sample 10-K style PDFs in data/samples/
uv run uvicorn app.main:app               # open http://127.0.0.1:8000
```

The web UI has three tabs: **Library** (upload, status per page, tables, flagged issues, Retry), **Ask**
(split screen: streamed answer on the left, page viewer with highlights on the right) and **Usage**
(Gemini calls, tokens, time, failure rate per document and per question).

For more ingestion throughput, run extra workers in other terminals (they share the queue and the Gemini budget):

```bash
RUN_WORKER=false uv run uvicorn app.main:app     # API only
uv run python -m app.pipeline.worker             # start as many of these as you like
```

## Free-tier safety (Gemini)

* Uses the official `google-genai` SDK with `genai.Client(api_key=...)`, structured output (`response_schema`)
  and `generate_content_stream`. The model comes from `MODEL_NAME` in `.env`.
* Gemini is called only for scanned pages / charts, one profile per document, and **one call per question**.
  Text, tables and search cost nothing. Identical requests are cached, so repeating anything costs zero calls.
* A built-in limiter (default **8 requests/min, 150k tokens/min, 100 calls/day**) is shared by the API and all
  workers, and a circuit breaker pauses every call after a 429. Defaults are well under the free-tier limits;
  check yours in Google AI Studio before raising `GEMINI_RPM`, `GEMINI_TPM`, `GEMINI_DAILY_LIMIT`.
* The quota pill in the top bar turns amber at 70% and red at 90% of the daily budget.
* `pytest` never calls Gemini. `python -m evals.run_evals` checks the budget first and refuses to start if it is too low.

## Security notes

This is a single-user local tool: there is **no login**, so keep it on `127.0.0.1` (the default for `uvicorn`)
and do not expose it to a network.

* Cross-site requests are blocked: a web page on another site cannot upload files, retry or delete documents,
  or ask questions through your running app (and so cannot spend your Gemini quota). Only `localhost` and
  `127.0.0.1` are served (`ALLOWED_HOSTS`), which also stops DNS-rebinding tricks. If you deploy it under another
  hostname, add that name to `ALLOWED_HOSTS` in `.env`.
* Uploads are limited: 50 MB, 300 pages, 50 megapixels per image (`MAX_UPLOAD_MB`, `MAX_PAGES_PER_DOC`,
  `MAX_IMAGE_PIXELS`), and page images are never rendered larger than 2400 pixels.
* The Gemini API key is read only from `.env`, which is git-ignored.

## Tests and evaluation

```bash
uv run pytest                      # 17 offline tests (fake LLM): extraction, checkpoint resume, verification, quota guard
uv run python -m evals.run_evals   # 15 questions against the real Gemini API; writes evals/report.md
uv run python -m evals.run_evals T1 S1 R1   # only some questions
```

The evaluation questions cover table lookups, a table split over a page break, a chart that is only an image, a scanned
page, a narrative question, cross-document comparisons and "trap" questions that must be refused.

## Project layout

```
app/
  main.py                     FastAPI app, starts the background worker
  api/v1/endpoints/           documents.py  query.py (SSE stream)  stats.py
  core/                       config.py (.env settings)  db.py (SQLite schema)
  extraction/                 E: pdf_parser.py (PyMuPDF)  vision.py (Gemini, scans + charts)
  transformation/             T: tables.py  chunking.py
  load/                       L: repository.py (one transaction per page = checkpoint)
  pipeline/                   ingest.py  processor.py (stages, resume)  worker.py (job queue)
  qa/                         retrieval.py (FTS5)  answer.py  verify.py (citation check)
  services/llm.py            the only file that talks to Gemini (limiter, cache, circuit breaker)
  prompts/ models/ static/    prompts, schemas, the web UI (plain HTML/JS, no build step)
scripts/make_sample_docs.py   sample filings with known numbers
evals/                        questions.py  run_evals.py
tests/                        offline tests
```

## Using real datasets

Upload any PDF (for example SEC 10-K filings exported as PDF) or image (DocVQA / PubTabNet pages are converted to
one-page PDFs automatically) in the Library tab. The synthetic samples exist so the evaluation has known right answers.
