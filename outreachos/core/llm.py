"""
LLM wrapper — all AI calls go through here.
Backed by Google Gemini.

Defaults:
  SMART — gemini-2.5-flash-lite : scoring, email drafting, cover letters
  FAST  — gemini-2.5-flash-lite : ATS scoring, short Q&A, follow-ups, notes

Both can be overridden via GEMINI_SMART_MODEL / GEMINI_FAST_MODEL.
"""

from __future__ import annotations

import os
import logging
import signal
import time
import threading
from contextlib import contextmanager

import google.generativeai as genai
from tenacity import (
    retry, stop_after_attempt, wait_exponential,
    retry_if_exception_type, RetryError,
)

logger = logging.getLogger(__name__)

CALL_TIMEOUT_SEC = 60   # per-call wall-clock timeout (SIGALRM)

_configured = False


def _preferred_models(env_var: str, default: str) -> list[str]:
    raw = os.environ.get(env_var, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


SMART_MODELS = _preferred_models(
    "GEMINI_SMART_MODEL",
    "gemini-2.5-flash-lite,gemini-2.5-flash",
)
FAST_MODELS = _preferred_models(
    "GEMINI_FAST_MODEL",
    "gemini-2.5-flash-lite,gemini-2.5-flash",
)


def _configure():
    global _configured
    if not _configured:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY not set in .env")
        genai.configure(api_key=api_key)
        _configured = True


class _TimeoutError(Exception):
    pass


class _RateLimitError(Exception):
    """Raised on 429 quota-exceeded — no retry, just fail fast."""


@contextmanager
def _timeout(seconds: int):
    """SIGALRM-based hard timeout (Unix only)."""
    if threading.current_thread() is not threading.main_thread():
        # SIGALRM only works in the main interpreter thread.
        yield
        return

    def _handler(signum, frame):
        raise _TimeoutError(f"Gemini call timed out after {seconds}s")

    old = signal.signal(signal.SIGALRM, _handler)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _is_rate_limit(exc: Exception) -> bool:
    return "429" in str(exc) or "quota" in str(exc).lower()


def _is_model_unavailable(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "404" in msg and (
            "not found" in msg
            or "no longer available" in msg
            or "not supported for generatecontent" in msg
        )
    )


def _should_retry(exc: Exception) -> bool:
    """Retry on transient errors, NOT on quota errors."""
    return not _is_rate_limit(exc)


@retry(
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=2, min=5, max=20),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
def _call_gemini(model_name: str, prompt: str, max_tokens: int) -> str:
    """Inner call with timeout — retried by outer decorator (not on 429)."""
    with _timeout(CALL_TIMEOUT_SEC):
        model = genai.GenerativeModel(model_name)
        response = model.generate_content(
            prompt,
            generation_config=genai.GenerationConfig(
                max_output_tokens=max_tokens,
                temperature=0.7,
            ),
        )
    return response.text.strip()


def complete(prompt: str, fast: bool = False, max_tokens: int = 1024) -> str:
    """
    Send a prompt, get back a text response.

    Args:
        prompt:     The full prompt string.
        fast:       True → FAST_MODEL (same as SMART for now)
                    False → SMART_MODEL
        max_tokens: Max output tokens.

    Returns:
        Response text, stripped.

    Raises:
        _RateLimitError: if quota is exceeded (pipeline skips this job, keeps going)
        Exception: other errors after retries
    """
    _configure()
    model_names = FAST_MODELS if fast else SMART_MODELS
    last_exc: Exception | None = None

    for idx, model_name in enumerate(model_names):
        try:
            return _call_gemini(model_name, prompt, max_tokens)

        except _TimeoutError as e:
            logger.warning(f"Gemini timeout ({model_name}): {e}")
            raise

        except Exception as e:
            last_exc = e
            if _is_rate_limit(e):
                # Daily Gemini quota hit — wait once, then surface a typed error
                logger.warning(f"Gemini rate limit hit ({model_name}). Waiting 60s...")
                time.sleep(60)
                try:
                    return _call_gemini(model_name, prompt, max_tokens)
                except Exception:
                    raise _RateLimitError(f"Gemini quota exceeded for {model_name}: {e}")

            if _is_model_unavailable(e) and idx + 1 < len(model_names):
                next_model = model_names[idx + 1]
                logger.warning(
                    f"Gemini model unavailable ({model_name}): {e}. "
                    f"Falling back to {next_model}."
                )
                continue

            logger.error(f"Gemini call failed ({model_name}): {e}")
            raise

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini models configured")
