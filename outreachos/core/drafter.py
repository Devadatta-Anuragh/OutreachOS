"""
Cold email drafter — generates personalized recruiter emails using Gemini.
"""

from __future__ import annotations

import logging
from pathlib import Path

from outreachos.core.llm import complete

logger = logging.getLogger(__name__)

_RESUME_TEXT: str | None = None


def _resume() -> str:
    global _RESUME_TEXT
    if _RESUME_TEXT is None:
        _RESUME_TEXT = (Path(__file__).parent.parent.parent / "config" / "resume.md").read_text()
    return _RESUME_TEXT


DRAFT_PROMPT = """\
You are writing a cold outreach email on behalf of Devadatta Anuragh Gaje,
a full-stack developer with ~2.5 years of experience based in Bengaluru, India.

## Candidate Resume
{resume}

## Target Job
Title: {title}
Company: {company}
Location: {location}
Description:
{description}

## Recruiter
Name: {recruiter_name}

## Instructions
Write a concise, professional cold email from Devadatta to this recruiter.

Rules:
- Subject line: punchy, under 10 words, references the role + company
- Body: 100-150 words maximum
- Open with the specific role and company
- Mention 2-3 skills/experiences from the resume DIRECTLY relevant to this job
- End with a clear CTA: asking for a brief call or to review his profile
- Tone: confident, professional, and natural
- Avoid stiff or overly polished AI phrasing
- Do not add any extra summary paragraph after the sign-off
- Sign off with: full name, LinkedIn URL, GitHub URL
- Do NOT say "attach resume" — just reference the profile links

Respond ONLY as:
SUBJECT: <subject line>
BODY:
<email body>
"""


def draft_email(title: str, company: str, location: str, description: str,
                recruiter_name: str, recruiter_email: str) -> tuple[str, str]:
    prompt = DRAFT_PROMPT.format(
        resume=_resume(), title=title, company=company,
        location=location, description=description[:2000],
        recruiter_name=recruiter_name or "Hiring Team",
    )
    try:
        raw = complete(prompt, fast=False, max_tokens=600)
        lines = raw.split("\n")
        subject, body_lines, in_body = "", [], False
        for line in lines:
            if line.upper().startswith("SUBJECT:"):
                subject = line.split(":", 1)[1].strip()
            elif line.upper().strip() == "BODY:":
                in_body = True
            elif in_body:
                body_lines.append(line)
        body = "\n".join(body_lines).strip()
        if not subject or not body:
            raise ValueError(f"Bad draft format: {raw[:200]}")
        logger.info(f"Drafted email for '{title}' @ {company}: \"{subject}\"")
        return subject, body
    except Exception as e:
        logger.error(f"Drafter failed for '{title}' @ {company}: {e}")
        raise
