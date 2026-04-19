"""
Job fit scorer — rates a job 0-100 against Devadatta's resume using Gemini.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from outreachos.core.llm import complete

# Stay under free-tier 15 req/min limit → 1 call per 5 seconds max
_INTER_CALL_DELAY = 5.0

logger = logging.getLogger(__name__)

_RESUME_TEXT: str | None = None


def _resume() -> str:
    global _RESUME_TEXT
    if _RESUME_TEXT is None:
        _RESUME_TEXT = (Path(__file__).parent.parent.parent / "config" / "resume.md").read_text()
    return _RESUME_TEXT


SCORE_PROMPT = """\
You are a technical recruiter evaluating job fit.

## Candidate Resume
{resume}

## Job Posting
Title: {title}
Company: {company}
Location: {location}
Description:
{description}

## Task
Score how well this candidate fits this specific job on a scale of 0-100.

Consider:
- Technical skill overlap (languages, frameworks, tools)
- Years of experience match (candidate has ~2.5 years)
- Project relevance
- Location: candidate accepts Remote (anywhere) or Hyderabad onsite only
- Full-time roles only

Penalise heavily if:
- Role requires significantly more experience than candidate has
- Core tech stack is completely different
- Onsite location is not Hyderabad

Respond ONLY with valid JSON:
{{"score": <integer 0-100>, "reason": "<one or two sentences>"}}
"""


def score_job(title: str, company: str, location: str,
              description: str) -> tuple[int, str]:
    time.sleep(_INTER_CALL_DELAY)  # respect 15 req/min free-tier limit
    prompt = SCORE_PROMPT.format(
        resume=_resume(),
        title=title, company=company,
        location=location, description=description[:3000],
    )
    try:
        raw = complete(prompt, fast=False, max_tokens=300)
        # Strip markdown fences if present
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw)
        score  = int(data["score"])
        reason = str(data["reason"])
        logger.info(f"Scored '{title}' @ {company}: {score}/100")
        return score, reason
    except Exception as e:
        logger.error(f"Scorer failed for '{title}' @ {company}: {e}")
        return 0, f"Scoring error: {e}"
