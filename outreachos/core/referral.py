"""
Referral Finder (Feature E) — finds LinkedIn connections at target companies
and sends a personalised referral request.

Flow:
  1. For a target company, search LinkedIn People with 1st/2nd degree filter
  2. Classify each result by connection degree
  3. If 1st degree → send a LinkedIn DM (direct message) asking for referral
  4. If 2nd degree → send a connection request with a referral-ask note
  5. Store contact + outreach in DB

Why referrals matter: referred candidates are 5-10x more likely to get an interview
than cold applications. One good referral outweighs 50 cold emails.

Safety: uses the same persistent LinkedIn session — no fresh login fingerprint.
Max 5 referral messages per day (separate from connection request limit).
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page, TimeoutError as PWTimeout

from outreachos.core.llm import complete
from outreachos.core.linkedin_connect import LinkedInSession, _delay, _human_type

logger = logging.getLogger(__name__)

LINKEDIN_BASE = "https://www.linkedin.com"

_resume_text: Optional[str] = None


def _resume() -> str:
    global _resume_text
    if _resume_text is None:
        p = Path("config/resume.md")
        _resume_text = p.read_text() if p.exists() else ""
    return _resume_text


# ── Message drafters ──────────────────────────────────────────────────────────

REFERRAL_NOTE_PROMPT = """\
Write a LinkedIn connection request note from Devadatta Anuragh Gaje to a
2nd-degree connection at a company he's applying to.

Target company: {company}
Job role: {title}
Recipient: {name} ({their_title})
Devadatta's background (brief): Full Stack Developer, 2.5 years, React + Python + AWS

Rules:
- MAX 300 characters (LinkedIn hard limit — count carefully)
- Acknowledge the mutual connection context briefly
- Ask softly for a referral or just to connect and chat
- Natural, not pushy, not generic
- First person from Devadatta

Respond with ONLY the note text.
"""

REFERRAL_DM_PROMPT = """\
Write a short LinkedIn DM from Devadatta Anuragh Gaje to a 1st-degree connection
at a company where there's an open role he wants to apply for.

Target company: {company}
Job role: {title}
Recipient name: {name}
Their role at company: {their_title}

Devadatta's background:
{resume_snippet}

Rules:
- 80-120 words
- Warm, friendly opener acknowledging the existing connection
- One sentence on the specific role he's excited about
- Ask if they'd be comfortable referring him or sharing his profile internally
- Clear CTA: "Would you be open to a quick chat or referring me?"
- Sign off with name
- Natural tone — not copy-paste corporate

Respond with ONLY the DM text.
"""


def _draft_referral_note(company: str, title: str,
                          name: str, their_title: str) -> str:
    try:
        note = complete(
            REFERRAL_NOTE_PROMPT.format(company=company, title=title,
                                        name=name, their_title=their_title),
            fast=True, max_tokens=120,
        )
        return note[:300]
    except Exception as e:
        logger.warning(f"Referral note draft failed: {e}")
        return (
            f"Hi {name.split()[0]}, I'm applying for the {title} role at {company} "
            f"and would love to connect. Full stack dev, 2.5 years exp. Quick chat?"
        )[:300]


def _draft_referral_dm(company: str, title: str,
                        name: str, their_title: str) -> str:
    try:
        return complete(
            REFERRAL_DM_PROMPT.format(company=company, title=title,
                                       name=name, their_title=their_title,
                                       resume_snippet=_resume()[:800]),
            fast=True, max_tokens=200,
        )
    except Exception as e:
        logger.warning(f"Referral DM draft failed: {e}")
        return (
            f"Hi {name.split()[0]}! I see you're at {company} — "
            f"I'm applying for the {title} role and would love your perspective. "
            f"Would you be open to referring me or a quick chat? — Devadatta"
        )


# ── LinkedIn search ───────────────────────────────────────────────────────────

def _search_connections_at_company(page: Page, company_name: str,
                                    max_results: int = 5) -> list[dict]:
    """
    Search LinkedIn for 1st and 2nd degree connections at a company.
    Returns list of {name, url, title, degree}.
    """
    results = []
    try:
        # Search people at company, filter by 1st and 2nd degree network
        encoded_company = company_name.replace(" ", "%20")
        search_url = (
            f"{LINKEDIN_BASE}/search/results/people/"
            f"?keywords={encoded_company}"
            f'&network=["F","S"]'   # F=1st, S=2nd
            f"&origin=GLOBAL_SEARCH_HEADER"
        )
        page.goto(search_url, wait_until="domcontentloaded", timeout=20000)
        _delay(3, 6)

        cards = page.query_selector_all("li.reusable-search__result-container")
        for card in cards[:max_results * 2]:  # fetch extra, filter below
            try:
                name_el   = card.query_selector("span.entity-result__title-text a span[aria-hidden='true']")
                link_el   = card.query_selector("a.app-aware-link")
                title_el  = card.query_selector(".entity-result__primary-subtitle")
                degree_el = card.query_selector(".dist-value")  # "1st", "2nd"

                if not (name_el and link_el):
                    continue

                name    = name_el.inner_text().strip()
                url     = link_el.get_attribute("href", "").split("?")[0]
                title   = title_el.inner_text().strip() if title_el else ""
                degree  = degree_el.inner_text().strip() if degree_el else "unknown"
                degree  = re.sub(r"\s+", "", degree).replace("•", "").strip()

                if not ("/in/" in url and name):
                    continue

                # Only include if they actually work at the company
                title_lower = title.lower()
                company_lower = company_name.lower()
                if company_lower not in title_lower and company_lower not in url.lower():
                    # LinkedIn search isn't precise — filter by subtitle containing company name
                    subtitle2_el = card.query_selector(".entity-result__secondary-subtitle")
                    subtitle2 = (subtitle2_el.inner_text() if subtitle2_el else "").lower()
                    if company_lower not in subtitle2:
                        continue

                results.append({
                    "name": name,
                    "url": url,
                    "title": title,
                    "degree": degree,
                })

                if len(results) >= max_results:
                    break

            except Exception as e:
                logger.debug(f"Referral card parse error: {e}")
                continue

    except Exception as e:
        logger.warning(f"Referral search failed for '{company_name}': {e}")

    return results


def _send_dm(page: Page, profile_url: str, message: str) -> bool:
    """Send a LinkedIn DM to a 1st-degree connection."""
    try:
        page.goto(profile_url, wait_until="domcontentloaded", timeout=20000)
        _delay(3, 5)

        msg_btn = page.query_selector('button:has-text("Message"), a:has-text("Message")')
        if not msg_btn:
            logger.info(f"No Message button at {profile_url}")
            return False

        msg_btn.click()
        _delay(2, 3)

        msg_area = page.query_selector("div[role='textbox'], textarea.msg-form__contenteditable")
        if not msg_area:
            logger.warning(f"No message textarea found at {profile_url}")
            return False

        msg_area.click()
        _delay(0.5, 1.0)
        for char in message:
            page.keyboard.type(char)
            import time as _time
            _time.sleep(0.03 + 0.08 * __import__('random').random())

        _delay(1, 2)

        send_btn = page.query_selector('button.msg-form__send-button, button:has-text("Send")')
        if send_btn:
            send_btn.click()
            _delay(1, 2)
            return True

        return False

    except Exception as e:
        logger.error(f"DM send failed for {profile_url}: {e}")
        return False


def _send_connection_with_note(page: Page, profile_url: str, note: str) -> bool:
    """Send a connection request with a note to a 2nd-degree connection."""
    from outreachos.core.linkedin_connect import _send_connection_request
    return _send_connection_request(page, profile_url, note)


# ── Main entry point ──────────────────────────────────────────────────────────

def run_referral_finder(
    jobs: list[dict],
    referrals_sent_today: int,
    daily_limit: int = 5,
    max_connections_per_company: int = 2,
    session_dir: str = "data/linkedin_session",
) -> list[dict]:
    """
    Find connections at job companies and send referral messages.

    Args:
        jobs: list of dicts: id, title, company
        referrals_sent_today: from DB
        daily_limit: max referral messages per day

    Returns:
        list of {job_id, contact_name, linkedin_url, degree, message, success}
    """
    results = []

    if referrals_sent_today >= daily_limit:
        logger.info(f"Referral daily limit ({daily_limit}) reached")
        return results

    session = LinkedInSession(session_dir=session_dir)
    try:
        ctx = session.get_context()
        page = ctx.new_page()

        for job in jobs:
            if referrals_sent_today >= daily_limit:
                break

            company = job["company"]
            title   = job["title"]

            connections = _search_connections_at_company(
                page, company, max_results=max_connections_per_company
            )

            if not connections:
                logger.info(f"No connections found at '{company}'")
                results.append({
                    "job_id": job["id"], "contact_name": None,
                    "linkedin_url": None, "degree": None,
                    "message": None, "success": False,
                })
                continue

            for conn in connections:
                if referrals_sent_today >= daily_limit:
                    break

                degree = conn["degree"]
                success = False
                message = ""

                if degree in ("1st", "1"):
                    message = _draft_referral_dm(company, title, conn["name"], conn["title"])
                    success = _send_dm(page, conn["url"], message)
                elif degree in ("2nd", "2"):
                    message = _draft_referral_note(company, title, conn["name"], conn["title"])
                    success = _send_connection_with_note(page, conn["url"], message)
                else:
                    logger.debug(f"Unknown degree '{degree}' for {conn['name']} — skipping")
                    continue

                results.append({
                    "job_id":       job["id"],
                    "contact_name": conn["name"],
                    "contact_title": conn["title"],
                    "linkedin_url": conn["url"],
                    "degree":       degree,
                    "message":      message,
                    "success":      success,
                })

                if success:
                    referrals_sent_today += 1
                    logger.info(
                        f"Referral sent → {conn['name']} ({degree}°) at {company} "
                        f"for '{title}'"
                    )

                _delay(5, 10)

        page.close()

    except Exception as e:
        logger.error(f"Referral finder session error: {e}")
    finally:
        session.close()

    return results
