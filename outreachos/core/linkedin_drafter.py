"""
LinkedIn connection note + follow-up DM drafter using Gemini.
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


CONNECTION_NOTE_PROMPT = """\
Write a LinkedIn connection request note for Devadatta Anuragh Gaje.

Resume summary: Full Stack Developer, 2.5 years, React + Python (Flask/FastAPI) + AWS + Docker.

Target Job: {title} at {company} ({location})
Recipient: {contact_name}

Rules:
- MAXIMUM 300 characters (LinkedIn hard limit — count every character)
- Reference the specific role at {company}
- Mention one relevant skill or project
- End with a soft ask
- No hashtags, no emoji, natural professional tone
- First person from Devadatta

Respond with ONLY the note text.
"""

DM_FOLLOWUP_PROMPT = """\
Write a LinkedIn follow-up DM from Devadatta Anuragh Gaje to send AFTER
the recruiter accepts the connection request.

Target Job: {title} at {company} ({location})
Recipient: {contact_name}

Devadatta's background:
{resume_snippet}

Rules:
- 80-120 words
- Warm opener referencing the connection they just accepted
- 2 specific resume points relevant to this job
- Clear CTA: 15-min call or ask to send resume
- Sign off with name + LinkedIn URL
- Natural, not salesy

Respond with ONLY the DM text.
"""


def draft_linkedin_outreach(title: str, company: str, location: str,
                             description: str, contact_name: str,
                             linkedin_url: str = "") -> tuple[str, str]:
    """Returns (connection_note ≤300 chars, followup_dm)."""
    common = dict(title=title, company=company, location=location,
                  contact_name=contact_name or "Hiring Manager")

    note = complete(
        CONNECTION_NOTE_PROMPT.format(**common),
        fast=True, max_tokens=120,
    )
    if len(note) > 300:
        note = note[:297] + "..."

    dm = complete(
        DM_FOLLOWUP_PROMPT.format(**common, resume_snippet=_resume()[:800]),
        fast=True, max_tokens=250,
    )

    logger.info(f"LinkedIn drafts ready for '{title}' @ {company} | note={len(note)}chars")
    return note, dm
