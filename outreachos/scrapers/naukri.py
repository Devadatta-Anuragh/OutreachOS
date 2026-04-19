"""
Naukri.com scraper — uses Playwright persistent session to bypass Akamai bot protection.

Naukri uses Akamai Bot Manager which blocks headless browsers and curl-cffi.
Solution: persistent Chromium profile (same pattern as LinkedIn session).

First run: opens a VISIBLE browser, navigates to Naukri. Akamai's JS challenge
runs in the real browser, setting persistent cookies. You just press ENTER.

Subsequent runs: reuses the Chromium profile with valid Akamai cookies — no
block, no challenge, works headlessly.

Data extraction: intercepts the internal JSON API response from the browser,
which gives structured job data without needing to scrape HTML.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Optional

from outreachos.scrapers.base import RawJob

logger = logging.getLogger(__name__)

NAUKRI_BASE   = "https://www.naukri.com"
SESSION_DIR   = Path("data/naukri_session")
SEARCH_URL_T  = "{base}/{kw}-jobs-in-{loc}-{exp}"
SEARCH_URL_NL = "{base}/{kw}-jobs-{exp}"


def _build_url(keyword: str, location: str, experience: int = 2) -> str:
    kw = keyword.lower().replace(" ", "-")
    if location:
        loc = location.lower().replace(" ", "-")
        return SEARCH_URL_T.format(base=NAUKRI_BASE, kw=kw, loc=loc, exp=experience)
    return SEARCH_URL_NL.format(base=NAUKRI_BASE, kw=kw, exp=experience)


def _as_dict_list(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _labels_from_entries(value, *, type_filter: str | None = None) -> list[str]:
    labels: list[str] = []
    for item in _as_dict_list(value):
        if type_filter and item.get("type") != type_filter:
            continue
        label = item.get("label")
        if label:
            labels.append(str(label).strip())
    return labels


class NaukriSession:
    """Persistent Playwright session for Naukri (bypasses Akamai bot protection)."""

    def __init__(self, session_dir: str | Path = SESSION_DIR):
        self.session_dir = Path(session_dir)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = None
        self._context = None

    def _launch(self, headless: bool = False):
        from playwright.sync_api import sync_playwright
        self._playwright = sync_playwright().start()
        ctx = self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.session_dir),
            headless=headless,
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            locale="en-US",
            timezone_id="Asia/Kolkata",
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        )
        ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
        )
        return ctx

    def _naukri_accessible(self, page) -> bool:
        try:
            page.goto(f"{NAUKRI_BASE}/", wait_until="domcontentloaded", timeout=20000)
            time.sleep(2)
            return "Access Denied" not in page.title() and page.title() != ""
        except Exception:
            return False

    def get_context(self):
        if self._context:
            return self._context

        # Try headless first
        ctx = self._launch(headless=True)
        page = ctx.new_page()
        if self._naukri_accessible(page):
            logger.info("Naukri: session resumed (headless)")
            page.close()
            self._context = ctx
            return ctx

        page.close()
        ctx.close()
        self._playwright.stop()

        # Need visible browser to solve Akamai challenge
        logger.warning(
            "Naukri session not ready. Opening browser to initialize. "
            "Wait for the homepage to fully load, then press ENTER."
        )
        ctx = self._launch(headless=False)
        page = ctx.new_page()
        page.goto(f"{NAUKRI_BASE}/", wait_until="domcontentloaded", timeout=20000)
        time.sleep(4)
        input(">>> Naukri loaded in browser. Press ENTER to continue...")

        page.close()
        self._context = ctx
        return ctx

    def close(self):
        if self._context:
            self._context.close()
            self._context = None
        if self._playwright:
            self._playwright.stop()
            self._playwright = None


def _scrape_with_session(ctx, keyword: str, location: str,
                          experience: int, max_per_query: int) -> list[dict]:
    """Navigate to Naukri search page and capture JSON API response."""
    captured: list[dict] = []
    url = _build_url(keyword, location, experience)

    def _on_response(response):
        if "naukri.com/jobapi/" in response.url and response.status == 200:
            try:
                data = response.json()
                if not isinstance(data, dict):
                    return
                jobs = data.get("jobDetails", [])
                # Only extend with actual dicts — guard against malformed entries
                captured.extend(j for j in jobs if isinstance(j, dict))
            except Exception:
                pass

    page = ctx.new_page()
    try:
        page.on("response", _on_response)
        page.goto(url, wait_until="networkidle", timeout=30000)
        time.sleep(4)  # wait for XHR to complete
    except Exception as e:
        logger.warning(f"Naukri page load failed ({keyword}/{location}): {e}")
    finally:
        page.close()

    return captured[:max_per_query]


_global_session: Optional[NaukriSession] = None


def scrape(keywords: list[str], locations: list[str],
           experience_min: int = 2, experience_max: int = 4,
           max_jobs: int = 20,
           session_dir: str = "data/naukri_session") -> list[RawJob]:
    global _global_session
    results: list[RawJob] = []
    seen_ids: set[str] = set()

    if _global_session is None:
        _global_session = NaukriSession(session_dir=session_dir)

    try:
        ctx = _global_session.get_context()
    except Exception as e:
        logger.error(f"Naukri session failed: {e}")
        return results

    naukri_locations = []
    for loc in locations:
        if loc.lower() in ("remote", "work from home"):
            naukri_locations.append("")
        else:
            naukri_locations.append(loc)

    per_query = max(5, max_jobs // (len(keywords[:3]) * max(1, len(naukri_locations))))

    for keyword in keywords[:3]:
        for location in naukri_locations:
            raw_jobs = _scrape_with_session(ctx, keyword, location,
                                             experience_min, per_query)
            if not raw_jobs:
                logger.debug(f"Naukri: 0 jobs for '{keyword}'/'{location or 'all India'}'")
                continue

            for job in raw_jobs:
                if not isinstance(job, dict):
                    continue
                job_id = str(job.get("jobId", ""))
                if not job_id or job_id in seen_ids:
                    continue
                seen_ids.add(job_id)

                title   = (job.get("title") or "").strip()
                company = (job.get("companyName") or "").strip()
                jd_url  = job.get("jdURL", "")
                full_url = jd_url if jd_url.startswith("http") else f"{NAUKRI_BASE}{jd_url}"

                location_text = ", ".join(
                    _labels_from_entries(job.get("placeholders"), type_filter="location")
                ) or location or "India"

                skills = ", ".join(_labels_from_entries(job.get("tagsAndSkills")))
                description = f"{title} at {company}. Skills: {skills}"

                results.append(RawJob(
                    source="naukri",
                    title=title,
                    company=company,
                    url=full_url,
                    location=location_text,
                    description=description,
                    posted_at=job.get("createdDate", ""),
                ))

                if len(results) >= max_jobs:
                    break

            time.sleep(2)
            if len(results) >= max_jobs:
                break

    logger.info(f"Naukri: scraped {len(results)} jobs")
    return results
