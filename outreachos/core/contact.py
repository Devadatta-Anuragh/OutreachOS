"""
Contact finder — discovers recruiter/HR email for a given company.

Strategy (in order):
  1. Hunter.io domain search — finds the most common email pattern + known contacts
  2. Hunter.io email finder — tries to find a specific HR/recruiter contact
  3. Fallback: skip (return None, job marked 'no_contact')

Hunter.io free tier: 25 searches/month.
Paid plans start at $49/month for more volume.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Optional
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

HUNTER_BASE = "https://api.hunter.io/v2"

# Titles Hunter should prioritise when picking a contact
HR_TITLES = [
    "recruiter", "talent", "hr", "human resources",
    "hiring", "people", "technical recruiter",
]


def _hunter_key() -> Optional[str]:
    return os.environ.get("HUNTER_API_KEY")


def _extract_domain_from_url(url: str) -> Optional[str]:
    """Try to pull company domain from a job URL (e.g. LinkedIn shows company page)."""
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        # Remove job-board domains
        for board in ("linkedin.com", "indeed.com", "naukri.com", "glassdoor.com"):
            if board in host:
                return None
        return host.lstrip("www.")
    except Exception:
        return None


def _hunter_domain_search(company_name: str) -> Optional[str]:
    """Use Hunter.io company-name → domain lookup, then pick best HR contact."""
    key = _hunter_key()
    if not key:
        return None

    try:
        # Step 1: find domain for company name
        resp = requests.get(
            f"{HUNTER_BASE}/domain-search",
            params={"company": company_name, "limit": 10, "api_key": key},
            timeout=10,
        )
        data = resp.json().get("data", {})
        domain = data.get("domain")
        emails = data.get("emails", [])

        if not domain and not emails:
            logger.debug(f"Hunter: no domain found for '{company_name}'")
            return None

        # Step 2: pick the best HR/recruiter contact
        def hr_score(email_obj: dict) -> int:
            pos = (email_obj.get("position") or "").lower()
            dept = (email_obj.get("department") or "").lower()
            combined = pos + " " + dept
            return sum(1 for kw in HR_TITLES if kw in combined)

        if emails:
            # Sort by HR relevance, fall back to first result
            emails.sort(key=hr_score, reverse=True)
            best = emails[0]
            email = best.get("value")
            name = f"{best.get('first_name', '')} {best.get('last_name', '')}".strip()
            title = best.get("position", "")
            logger.info(f"Hunter found: {name} <{email}> at {company_name}")
            return email, name, title

        # Step 3: if domain known but no contacts, try email finder with generic HR guess
        if domain:
            return _hunter_email_finder(domain, "hr", "recruiter")

    except Exception as e:
        logger.warning(f"Hunter domain search failed for '{company_name}': {e}")

    return None


def _hunter_email_finder(domain: str, first: str, last: str
                          ) -> Optional[tuple[str, str, str]]:
    key = _hunter_key()
    if not key:
        return None
    try:
        resp = requests.get(
            f"{HUNTER_BASE}/email-finder",
            params={"domain": domain, "first_name": first,
                    "last_name": last, "api_key": key},
            timeout=10,
        )
        data = resp.json().get("data", {})
        email = data.get("email")
        if email:
            return email, f"{first} {last}".title(), "Recruiter"
    except Exception as e:
        logger.debug(f"Hunter email finder failed: {e}")
    return None


def find_contact(company: str, job_url: str) -> Optional[tuple[str, str, str]]:
    """
    Return (email, name, title) or None.

    Tries Hunter.io. If no key configured, returns None immediately.
    """
    if not _hunter_key():
        logger.warning("HUNTER_API_KEY not set — skipping contact lookup")
        return None

    result = _hunter_domain_search(company)
    if result and isinstance(result, tuple):
        return result  # (email, name, title)

    logger.info(f"No contact found for '{company}'")
    return None
