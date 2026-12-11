"""The only file that talks to Gemini (official `google-genai` SDK, Gemini Developer API).

Free-tier protections:
  * every call is logged in the `llm_calls` table, and that table is also our rate limiter
    (requests/minute, tokens/minute, calls/day) - so API and workers share one budget;
  * identical requests are answered from `llm_cache` and cost no quota;
  * 429 / 5xx errors are NOT retried here. We raise `RetryLater` and the pipeline
    resumes later from its last checkpoint (the SDK's own retry is off by default).
"""

import re
import time
import hashlib

from collections.abc import Iterator

import httpx

from google import genai
from loguru import logger
from pydantic import BaseModel
from google.genai import types, errors

from app.core import db
from app.core.config import settings

client = genai.Client(api_key=settings.GEMINI_API_KEY)

EXTRACT_SYSTEM = (
    'You are a precise document extraction engine. '
    'Do not hallucinate values - return null for unclear fields.'
)


class LLMError(Exception):
    """Gemini failed in a way that retrying will not fix."""


class RetryLater(LLMError):
    """Rate limit, overload or timeout: try again after `delay` seconds."""

    def __init__(self, message: str, delay: float = 60):
        super().__init__(message)
        self.delay = delay


class QuotaExceeded(RetryLater):
    """Our own daily call budget is used up (we stop before Gemini says 429)."""


# ---------------------------------------------------------------- quota guard


COOLDOWN_KEY = 'cooldown_until'  # stored in llm_cache, so every process sees it


def _check_cooldown() -> None:
    """Circuit breaker: after a 429 from Gemini, make NO calls until the cooldown is over."""
    row = db.fetch_one('SELECT response FROM llm_cache WHERE key = ?', (COOLDOWN_KEY,))
    remaining = float(row['response']) - time.time() if row else 0
    if remaining > 0:
        raise QuotaExceeded(
            f'Gemini rate limit hit earlier, cooling down ({remaining:.0f}s left)', delay=remaining
        )


def _reserve_call(purpose: str, doc_id: str | None, query_id: int | None, est_tokens: int) -> int:
    """Wait until we are inside the RPM/TPM limits, then log the call. Returns the log row id."""
    _check_cooldown()
    while True:
        with db.transaction() as conn:
            now = time.time()
            day = conn.execute(
                'SELECT COUNT(*) AS n, MIN(ts) AS first FROM llm_calls WHERE ts > ?', (now - 86400,)
            ).fetchone()
            if day['n'] >= settings.GEMINI_DAILY_LIMIT:
                raise QuotaExceeded(
                    f'Daily Gemini budget of {settings.GEMINI_DAILY_LIMIT} calls is used up',
                    delay=day['first'] + 86400 - now,
                )

            minute = conn.execute(
                'SELECT COUNT(*) AS n, COALESCE(SUM(total_tokens), 0) AS tokens, MIN(ts) AS first '
                'FROM llm_calls WHERE ts > ?',
                (now - 60,),
            ).fetchone()
            has_room = minute['n'] < settings.GEMINI_RPM and (
                minute['tokens'] + est_tokens <= settings.GEMINI_TPM or minute['n'] == 0
            )
            if has_room:
                return conn.execute(
                    'INSERT INTO llm_calls (ts, purpose, doc_id, query_id, model, total_tokens, status) '
                    "VALUES (?, ?, ?, ?, ?, ?, 'started')",
                    (now, purpose, doc_id, query_id, settings.MODEL_NAME, est_tokens),
                ).lastrowid
            wait = minute['first'] + 60 - now

        logger.info(f'Gemini per-minute limit reached, waiting {wait:.0f}s')
        time.sleep(max(wait, 0.5))


def _finish_call(call_id: int, started: float, usage=None, error: Exception | None = None) -> dict:
    """Store tokens / time / outcome of a call. Returns the token numbers."""
    prompt = (usage.prompt_token_count or 0) if usage else 0
    output = (
        ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0
    )
    db.run(
        'UPDATE llm_calls SET prompt_tokens=?, output_tokens=?, total_tokens=?, seconds=?, '
        'status=?, error=? WHERE id=?',
        (prompt, output, prompt + output, round(time.time() - started, 2),
         'error' if error else 'ok', str(error)[:500] if error else None, call_id),
    )  # fmt: skip
    return {'prompt_tokens': prompt, 'output_tokens': output}


def quota_status() -> dict:
    """How much of our own Gemini budget is used (shown in the UI)."""
    now = time.time()
    day = db.fetch_one('SELECT COUNT(*) AS n FROM llm_calls WHERE ts > ?', (now - 86400,))
    minute = db.fetch_one('SELECT COUNT(*) AS n FROM llm_calls WHERE ts > ?', (now - 60,))
    return {
        'model': settings.MODEL_NAME,
        'calls_last_24h': day['n'],
        'daily_limit': settings.GEMINI_DAILY_LIMIT,
        'calls_last_minute': minute['n'],
        'rpm_limit': settings.GEMINI_RPM,
    }


# ---------------------------------------------------------------- error handling


def _retry_delay(error: Exception) -> float | None:
    """Gemini says how long to wait in 429 errors, e.g. 'Please retry in 34.5s'."""
    match = re.search(r'retry(?:Delay|\s+in)\W+([\d.]+)\s*s', str(error), re.IGNORECASE)
    return float(match.group(1)) if match else None


def _translate(error: Exception) -> Exception:
    """Turn SDK / network errors into our two kinds: RetryLater or LLMError."""
    if isinstance(error, errors.APIError):
        if error.code == 429:
            delay = _retry_delay(error) or 60
            if 'perday' in str(error).lower().replace(' ', ''):  # the DAILY quota is gone: waiting a minute is useless
                delay = max(delay, 3600)
            _cache_put(COOLDOWN_KEY, str(time.time() + delay))  # stop ALL further calls until then
            return RetryLater(f'Gemini rate limit hit: {error.message}', delay)
        if error.code in (500, 502, 503, 504):
            return RetryLater(f'Gemini temporarily unavailable ({error.code})', 30)
        return LLMError(f'Gemini error {error.code}: {error.message}')
    if isinstance(error, httpx.TransportError | TimeoutError):
        return RetryLater(f'Network problem talking to Gemini: {error}', 20)
    return error


# ---------------------------------------------------------------- cache


def _cache_key(*parts: str | bytes) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part if isinstance(part, bytes) else part.encode())
        digest.update(b'\x00')
    return digest.hexdigest()


def _cache_get(key: str) -> str | None:
    row = db.fetch_one('SELECT response FROM llm_cache WHERE key = ?', (key,))
    return row['response'] if row else None


def _cache_put(key: str, response: str) -> None:
    db.run('INSERT OR REPLACE INTO llm_cache (key, response) VALUES (?, ?)', (key, response))


# ---------------------------------------------------------------- the two calls we make


def generate_structured(
    prompt: str,
    schema: type[BaseModel],
    purpose: str,
    image: bytes | None = None,
    doc_id: str | None = None,
) -> BaseModel:
    """One Gemini call that returns a validated pydantic object (page reading, doc profile)."""
    key = _cache_key(settings.MODEL_NAME, purpose, schema.__name__, prompt, image or b'')
    cached = _cache_get(key)
    if cached:
        logger.info(f'Gemini cache hit ({purpose}) - no quota used')
        return schema.model_validate_json(cached)

    contents: list = [prompt]
    if image:
        contents.append(types.Part.from_bytes(data=image, mime_type='image/png'))

    call_id = _reserve_call(purpose, doc_id, None, len(prompt) // 4 + (1500 if image else 0))
    started = time.time()
    try:
        response = client.models.generate_content(
            model=settings.MODEL_NAME,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=EXTRACT_SYSTEM,
                temperature=0.0,
                thinking_config=types.ThinkingConfig(thinking_budget=settings.THINKING_BUDGET),
                response_mime_type='application/json',
                response_schema=schema,
            ),
        )
    except Exception as e:
        _finish_call(call_id, started, error=e)
        raise _translate(e) from e

    _finish_call(call_id, started, response.usage_metadata)
    if response.parsed is None:
        raise LLMError(f'Gemini response did not match the {schema.__name__} schema')

    _cache_put(key, response.parsed.model_dump_json())
    return response.parsed


def stream_text(
    prompt: str,
    system: str,
    purpose: str,
    query_id: int | None = None,
    usage: dict | None = None,
) -> Iterator[str]:
    """Yield the answer piece by piece. Token numbers are written into `usage` when done."""
    usage = usage if usage is not None else {}
    key = _cache_key(settings.MODEL_NAME, purpose, system, prompt)
    cached = _cache_get(key)
    if cached:
        logger.info(f'Gemini cache hit ({purpose}) - no quota used')
        usage['cached'] = True  # ask() starts `usage` with zero tokens and zero calls
        yield cached
        return

    call_id = _reserve_call(purpose, None, query_id, len(prompt) // 4 + len(system) // 4)
    started = time.time()
    last_usage = None
    full_text = ''
    try:
        stream = client.models.generate_content_stream(
            model=settings.MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system,
                temperature=0.0,
                thinking_config=types.ThinkingConfig(thinking_budget=settings.THINKING_BUDGET),
            ),
        )
        for chunk in stream:
            last_usage = chunk.usage_metadata or last_usage
            if chunk.text:
                full_text += chunk.text
                yield chunk.text
    except Exception as e:
        _finish_call(call_id, started, last_usage, error=e)
        raise _translate(e) from e

    usage.update(_finish_call(call_id, started, last_usage), calls=1, cached=False)
    _cache_put(key, full_text)
