"""
Auto Follow-Up Engine (Feature F) — Gemini drafts follow-up emails.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from outreachos.core.llm import complete
from outreachos.db.store import Store
from outreachos.core.sender import load_accounts, AccountRotator, send_email

logger = logging.getLogger(__name__)

FOLLOWUP_PROMPT = """\
Write a short follow-up email from Devadatta Anuragh Gaje.

He applied for: {title} at {company}
Original subject: {original_subject}
Days since application: {days_since}

Rules:
- 70-90 words MAX
- Warm, not desperate
- Reference the original application briefly
- Give them an easy out: "happy to share more or jump on a quick call"
- Don't repeat the entire pitch

Respond ONLY as:
SUBJECT: Re: {original_subject}
BODY:
<email body>
"""


def _draft_followup(title: str, company: str,
                    original_subject: str, days_since: int) -> tuple[str, str]:
    try:
        raw = complete(
            FOLLOWUP_PROMPT.format(title=title, company=company,
                                   original_subject=original_subject,
                                   days_since=days_since),
            fast=True, max_tokens=250,
        )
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
        if not subject:
            subject = f"Re: {original_subject}"
        return subject, body
    except Exception as e:
        logger.error(f"Follow-up draft failed: {e}")
        return (
            f"Re: {original_subject}",
            f"Hi,\n\nFollowing up on my application for the {title} role at {company} "
            f"from {days_since} days ago.\n\nHappy to share more context or jump on "
            f"a quick call if the timing works.\n\nBest,\nDevadatta Anuragh Gaje"
        )


def run_follow_ups(store: Store, email_cfg: dict,
                   first_follow_up_days: int = 7,
                   ghost_days: int = 14) -> dict:
    stats = {"follow_ups_sent": 0, "ghosted": 0, "errors": 0}

    # Mark ghosts
    for job in store.jobs_to_ghost(after_days=ghost_days):
        store.update_job(job.id, status="ghosted")
        stats["ghosted"] += 1
        logger.info(f"Ghosted: '{job.title}' @ {job.company}")

    jobs = store.jobs_needing_follow_up(after_days=first_follow_up_days)
    if not jobs:
        return stats

    try:
        accounts = load_accounts()
        rotator  = AccountRotator(accounts, daily_limit_per_account=email_cfg.get("daily_limit_per_account", 25))
    except RuntimeError as e:
        logger.error(str(e)); return stats

    for job in jobs:
        account = rotator.pick()
        if not account:
            break

        contact = store.get_contact_for_job(job.id)
        if not contact or not contact.email:
            continue

        with store.session() as s:
            from outreachos.db.models import Outreach
            orig = s.query(Outreach).filter(
                Outreach.job_id == job.id, Outreach.channel == "email"
            ).first()
            original_subject = orig.subject if orig else f"{job.title} Application"

        days_since = 0
        if job.applied_at:
            days_since = (datetime.now(timezone.utc) - job.applied_at.replace(tzinfo=timezone.utc)).days

        try:
            subject, body = _draft_followup(job.title, job.company, original_subject, days_since)
            send_email(
                to_address=contact.email, subject=subject, body=body,
                from_name=email_cfg.get("from_name", "Devadatta Anuragh Gaje"),
                account=account,
                smtp_host=email_cfg.get("smtp_host", "smtp.gmail.com"),
                smtp_port=email_cfg.get("smtp_port", 587),
            )
            store.add_follow_up(job_id=job.id, contact_email=contact.email,
                                subject=subject, body=body, sent_from=account.address)
            store.increment_follow_up(job.id)
            rotator.record_sent(account.address)
            stats["follow_ups_sent"] += 1
            logger.info(f"Follow-up sent → {contact.email} | '{job.title}' @ {job.company}")
        except Exception as e:
            logger.error(f"Follow-up failed {job.id}: {e}")
            stats["errors"] += 1

    return stats
