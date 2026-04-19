"""
ATS Keyword Scorer (Feature J) — keyword match between JD and resume using Gemini.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from outreachos.core.llm import complete

logger = logging.getLogger(__name__)

_resume_text: str | None = None
LOW_MATCH_THRESHOLD = 60


def _resume() -> str:
    global _resume_text
    if _resume_text is None:
        _resume_text = (Path(__file__).parent.parent.parent / "config" / "resume.md").read_text()
    return _resume_text


SCORE_PROMPT = """\
You are an ATS (Applicant Tracking System) evaluator.

## Candidate Resume
{resume}

## Job Description
{jd}

## Task
1. Extract the top 15 required technical skills/keywords from the job description.
2. Check which appear in the resume (exact or near match).
3. Score: (matched / total) × 100, rounded to integer.
4. List missing keywords.
5. If score < {threshold}: write a 40-60 word highlights paragraph that bridges
   the gap using Devadatta's real experience. Weave in the missing keywords naturally.
   If score >= {threshold}: set highlights to null.

Respond ONLY with valid JSON:
{{
  "keywords_required": ["..."],
  "keywords_matched": ["..."],
  "keywords_missing": ["..."],
  "score": <integer 0-100>,
  "highlights": "<paragraph or null>"
}}
"""


def score(job_description: str, title: str = "", company: str = "") -> tuple[int, str]:
    prompt = SCORE_PROMPT.format(
        resume=_resume(), jd=job_description[:3000],
        threshold=LOW_MATCH_THRESHOLD,
    )
    try:
        raw = complete(prompt, fast=True, max_tokens=600)
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data    = json.loads(raw)
        ats_val = int(data["score"])
        highlights = data.get("highlights") or ""
        missing = data.get("keywords_missing", [])
        logger.info(f"ATS score '{title}' @ {company}: {ats_val}/100 | missing: {', '.join(missing[:5])}")
        return ats_val, highlights
    except Exception as e:
        logger.error(f"ATS scorer failed for '{title}': {e}")
        return -1, ""
