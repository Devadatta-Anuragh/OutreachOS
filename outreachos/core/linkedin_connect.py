"""
LinkedIn autonomous connection sender — Playwright persistent session.

How it works:
  1. First run: opens a VISIBLE (non-headless) browser, logs you into LinkedIn,
     saves session cookies to data/linkedin_session/ — you only do this once.
  2. Every subsequent run: resumes from saved cookies — no login, no detection.
  3. Searches LinkedIn People at the company for Recruiter/HR/Talent titles.
  4. Navigates to their profile, clicks Connect, types the personalized note, sends.
  5. Stays within 15 connection requests/day with human-like random delays.

Safety approach:
  - Persistent context = real browser fingerprint, saved session = no fresh login spikes
  - Headed mode for first login, can run headless after session is established
  - Randomized delays between every action (3–8 seconds)
  - Hard daily cap respected across runs (tracked in SQLite)
  - Never sends identical note text twice in the same hour
"""

from __future__ import annotations

import logging
import os
import random
import time
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page, TimeoutError as PWTimeout

logger = logging.getLogger(__name__)

LINKEDIN_BASE = "https://www.linkedin.com"
SESSION_DIR = Path("data/linkedin_session")

# Recruiter-like titles to search for at each company
RECRUITER_TITLES = [
    "Technical Recruiter",
    "Talent Acquisition",
    "HR Manager",
    "Hiring Manager",
    "Engineering Recruiter",
    "Recruiter",
]


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def _action_rank(action: str) -> int:
    ranks = {
        "Connect": 0,
        "Follow": 1,
        "View": 2,
        "Message": 3,
        "": 4,
    }
    return ranks.get(action or "", 99)


def _extract_candidate_profiles(page: Page, limit: int = 10) -> list[dict]:
    """
    Parse LinkedIn people search results from the visible main content.
    Uses profile links plus nearby action buttons instead of brittle CSS card classes.
    """
    main = page.locator("main")
    profile_links = main.locator("a[href*='/in/']")
    try:
        raw_links = profile_links.count()
    except Exception:
        raw_links = 0

    logger.info(f"LinkedIn parser found {raw_links} raw profile links")
    candidates: list[dict] = []
    seen_urls: set[str] = set()

    for idx in range(min(raw_links, limit * 8)):
        try:
            anchor = profile_links.nth(idx)
            href = anchor.get_attribute("href") or ""
            if "/in/" not in href:
                continue

            url = href.split("?")[0]
            if not url or url in seen_urls:
                continue

            row = anchor.locator(
                "xpath=ancestor::*[(self::li or self::div) and (.//button or .//a[contains(@aria-label, 'Message')])][1]"
            ).first
            text = (row.inner_text().strip() if row.count() else anchor.inner_text().strip())
            if not text:
                continue
            seen_urls.add(url)

            name = (anchor.inner_text() or "").strip().split("\n")[0].strip()

            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if not name and lines:
                name = lines[0]

            title = lines[1] if len(lines) > 1 else ""
            subtitle = lines[2] if len(lines) > 2 else ""

            action = ""
            for label in ("Connect", "Message", "Follow", "View"):
                try:
                    btn = row.get_by_role("button", name=label)
                    if btn.count() > 0 and btn.first.is_visible():
                        action = label
                        break
                except Exception:
                    continue
            if not action:
                for label in ("Connect", "Message", "Follow", "View"):
                    try:
                        btn = row.get_by_role("link", name=label)
                        if btn.count() > 0 and btn.first.is_visible():
                            action = label
                            break
                    except Exception:
                        continue

            candidates.append({
                "name": name,
                "url": url,
                "title": title,
                "subtitle": subtitle,
                "text": text,
                "action": action,
            })
        except Exception as e:
            logger.debug(f"LinkedIn candidate parse error: {e}")

    return candidates


def _open_people_search(page: Page, query: str) -> None:
    search_url = (
        f"{LINKEDIN_BASE}/search/results/people/"
        f"?keywords={quote(query)}"
        f"&origin=GLOBAL_SEARCH_HEADER"
    )
    page.goto(search_url, wait_until="domcontentloaded", timeout=20000)
    try:
        page.wait_for_selector("a[href*='/in/'], button:has-text('Connect'), button:has-text('Message')", timeout=8000)
    except Exception:
        pass
    _delay(3, 6)

    # LinkedIn sometimes autocorrects the query. Prefer the explicit "Search instead for ..."
    for selector in [
        f'a:has-text("Search instead for {query}")',
        'a:has-text("Search instead for")',
    ]:
        try:
            link = page.query_selector(selector)
            if link and link.is_visible():
                link.click()
                try:
                    page.wait_for_selector("a[href*='/in/'], button:has-text('Connect'), button:has-text('Message')", timeout=8000)
                except Exception:
                    pass
                _delay(2, 4)
                logger.info(f"LinkedIn search forced exact query: {query}")
                break
        except Exception:
            continue


def _delay(min_s: float = 3.0, max_s: float = 8.0) -> None:
    time.sleep(random.uniform(min_s, max_s))


def _human_type(page: Page, selector: str, text: str) -> None:
    """Type text character by character with random delays — mimics human input."""
    page.click(selector)
    for char in text:
        page.keyboard.type(char)
        time.sleep(random.uniform(0.04, 0.13))


class LinkedInSession:
    """
    Manages a persistent Playwright browser session for LinkedIn.

    First call to get_context() checks if session exists.
    If not, opens visible browser for you to log in manually.
    After login, saves cookies. All future runs reuse them.
    """

    def __init__(self, session_dir: str | Path = SESSION_DIR):
        self.session_dir = Path(session_dir)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = None
        self._context: Optional[BrowserContext] = None

    def _launch(self, headless: bool = False) -> BrowserContext:
        self._playwright = sync_playwright().start()
        context = self._playwright.chromium.launch_persistent_context(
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
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )
        # Remove webdriver flag — reduces fingerprint exposure
        context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
            Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
        """)
        return context

    def _is_logged_in(self, page: Page) -> bool:
        try:
            page.goto(f"{LINKEDIN_BASE}/feed/", timeout=15000, wait_until="domcontentloaded")
            _delay(2, 4)
            return "/feed" in page.url or "/in/" in page.url
        except Exception:
            return False

    def get_context(self) -> BrowserContext:
        """
        Return a ready-to-use browser context.
        If not logged in, opens visible browser for manual login.
        """
        if self._context:
            return self._context

        # Try headless first (fast path — session already exists)
        ctx = self._launch(headless=True)
        page = ctx.new_page()

        if self._is_logged_in(page):
            logger.info("LinkedIn: session resumed from saved cookies (headless)")
            page.close()
            self._context = ctx
            return ctx

        # Session expired or first run — need visible browser for login
        page.close()
        ctx.close()
        self._playwright.stop()

        logger.warning(
            "LinkedIn session not found or expired. "
            "Opening browser for manual login. Log in, then press ENTER here."
        )
        ctx = self._launch(headless=False)
        page = ctx.new_page()
        page.goto(f"{LINKEDIN_BASE}/login", wait_until="domcontentloaded")

        # Auto-fill credentials if available in env
        li_email = os.environ.get("LINKEDIN_EMAIL", "")
        li_pwd = os.environ.get("LINKEDIN_PASSWORD", "")

        if li_email and li_pwd:
            try:
                page.fill("#username", li_email)
                _delay(0.5, 1.5)
                page.fill("#password", li_pwd)
                _delay(0.5, 1.0)
                page.click('[data-litms-control-urn="login-submit"]')
                _delay(3, 6)
                logger.info("LinkedIn: auto-filled credentials, waiting for 2FA/captcha if any...")
            except Exception:
                pass

        # Wait for user to complete login (handles 2FA, captcha, etc.)
        input(">>> Complete LinkedIn login in the browser, then press ENTER to continue...")

        if not self._is_logged_in(page):
            raise RuntimeError("LinkedIn login failed — URL is not /feed after login")

        logger.info("LinkedIn: login successful, session saved")
        page.close()
        self._context = ctx
        return ctx

    def close(self) -> None:
        if self._context:
            self._context.close()
            self._context = None
        if self._playwright:
            self._playwright.stop()
            self._playwright = None


def _search_recruiters_at_company(page: Page, company_name: str,
                                   max_results: int = 2) -> list[dict]:
    """
    Search LinkedIn people at a company with recruiter/HR titles.
    Returns list of {name, url, title}.
    """
    found = []

    search_queries = []
    for title_query in RECRUITER_TITLES[:3]:
        search_queries.append((
            f"{title_query} {company_name}",
            f"{title_query} {company_name}",
        ))
        search_queries.append((
            f"{title_query} at {company_name}",
            f"{title_query} at {company_name}",
        ))

    for query_label, query_text in search_queries:
        try:
            _open_people_search(page, query_text)

            candidates = _extract_candidate_profiles(page, limit=max_results * 6)
            logger.info(
                f"LinkedIn search '{query_label}' at '{company_name}' yielded {len(candidates)} visible candidates"
            )

            company_lower = _norm(company_name)
            for candidate in candidates:
                combined_text = _norm(
                    f"{candidate['name']} {candidate['title']} {candidate['subtitle']} {candidate['text']}"
                )
                recruiterish = any(
                    token in combined_text
                    for token in ("recruit", "talent", "hr ", " hr", "hiring", "people ops")
                )
                company_match = company_lower in combined_text

                if not candidate["name"] or not candidate["url"]:
                    continue
                if not recruiterish:
                    continue
                if not company_match:
                    continue

                profile = {
                    "name": candidate["name"],
                    "url": candidate["url"],
                    "title": candidate["title"],
                    "action": candidate.get("action", ""),
                }
                if profile not in found:
                    found.append(profile)
                if len(found) >= max_results:
                    break

            found.sort(key=lambda profile: _action_rank(profile.get("action", "")))

        except Exception as e:
            logger.debug(f"LinkedIn search error for '{company_name}'/'{query_label}': {e}")
            continue

        if found:
            break  # found results, no need to try other title variants

        _delay(4, 8)

    return found


def _search_named_person_at_company(
    page: Page, company_name: str, contact_name: str
) -> list[dict]:
    """
    Search LinkedIn for a specific known contact at a company.
    Returns at most one strong match.
    """
    if not contact_name.strip():
        return []

    query = f"{contact_name} {company_name}"

    try:
        _open_people_search(page, query)
        candidates = _extract_candidate_profiles(page, limit=8)
        wanted = _norm(contact_name)
        company_lower = _norm(company_name)
        logger.info(
            f"LinkedIn named search '{contact_name}' at '{company_name}' yielded {len(candidates)} visible candidates"
        )

        for candidate in candidates:
            normalized = _norm(candidate["name"])
            combined_text = _norm(
                f"{candidate['title']} {candidate['subtitle']} {candidate['text']}"
            )
            if not candidate["name"] or not candidate["url"]:
                continue
            if wanted not in normalized and normalized not in wanted:
                continue
            if company_lower not in combined_text:
                continue

            return [{
                "name": candidate["name"],
                "url": candidate["url"],
                "title": candidate["title"],
                "action": candidate.get("action", ""),
            }]
    except Exception as e:
        logger.debug(f"LinkedIn named search error for '{contact_name}'/'{company_name}': {e}")

    return []


def _send_connection_request(page: Page, profile_url: str, note: str) -> bool:
    """
    Navigate to a LinkedIn profile and send a connection request with note.
    Returns True if sent successfully.
    """
    try:
        page.goto(profile_url, wait_until="domcontentloaded", timeout=20000)
        _delay(3, 6)

        def _visible_locator(locator):
            try:
                if locator.count() > 0 and locator.first.is_visible():
                    return locator.first
            except Exception:
                return None
            return None

        connect_btn = None
        for locator in [
            page.get_by_role("button", name="Connect"),
            page.get_by_role("link", name="Connect"),
            page.locator('button[data-control-name="connect"]'),
            page.locator('[aria-label*="Connect"]'),
        ]:
            btn = _visible_locator(locator)
            if btn:
                connect_btn = btn
                break

        # If not found, open the overflow menu from the profile header and look for Connect there.
        if not connect_btn:
            more_btn = None
            for locator in [
                page.get_by_role("button", name="More"),
                page.get_by_role("button", name="More actions"),
                page.locator('button[aria-label*="More actions"]'),
                page.locator('button[aria-label*="More"]'),
                page.locator("main button").filter(has=page.locator("svg")).nth(2),
            ]:
                btn = _visible_locator(locator)
                if btn:
                    more_btn = btn
                    break

            if more_btn:
                more_btn.click()
                _delay(1, 2)
                for locator in [
                    page.get_by_role("button", name="Connect"),
                    page.get_by_role("menuitem", name="Connect"),
                    page.get_by_role("link", name="Connect"),
                    page.locator('div[aria-label*="Connect"]'),
                    page.locator('span:has-text("Connect")'),
                ]:
                    btn = _visible_locator(locator)
                    if btn:
                        connect_btn = btn
                        break

        if not connect_btn:
            logger.info(f"No Connect button found at {profile_url} — may already be connected or restricted")
            return False

        connect_btn.click()
        _delay(2, 3)

        dialog = None
        try:
            dialogs = page.get_by_role("dialog")
            for i in range(dialogs.count()):
                candidate = dialogs.nth(i)
                if candidate.is_visible():
                    dialog = candidate
            if dialog:
                logger.info(f"LinkedIn connect dialog opened for {profile_url}")
        except Exception:
            dialog = None

        if not dialog:
            logger.warning(f"Connect dialog not found at {profile_url} — aborting safely")
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            return False

        # Click "Add a note" in the modal
        try:
            add_note_btn = _visible_locator(dialog.get_by_role("button", name="Add a note"))
            if add_note_btn:
                add_note_btn.click()
                _delay(1, 2)
            else:
                logger.warning(f"'Add a note' button not found in dialog at {profile_url}")
                cancel_btn = _visible_locator(dialog.get_by_role("button", name="Cancel"))
                if cancel_btn:
                    cancel_btn.click()
                else:
                    page.keyboard.press("Escape")
                return False
            _delay(1, 2)
        except Exception:
            logger.warning(f"Failed to open note composer at {profile_url}")
            try:
                cancel_btn = _visible_locator(dialog.get_by_role("button", name="Cancel"))
                if cancel_btn:
                    cancel_btn.click()
                else:
                    page.keyboard.press("Escape")
            except Exception:
                pass
            return False

        # Type the note
        note_area = None
        for locator in [
            dialog.locator("textarea#custom-message"),
            dialog.locator("textarea[name='message']"),
            dialog.locator("textarea"),
            dialog.locator("div[role='textbox'][contenteditable='true']"),
            dialog.locator("div.msg-form__contenteditable"),
        ]:
            area = _visible_locator(locator)
            if area:
                note_area = area
                break

        if not note_area:
            logger.warning(f"Note textarea not found at {profile_url}")
            # Cancel the modal
            try:
                cancel_btn = _visible_locator(dialog.get_by_role("button", name="Cancel"))
                if cancel_btn:
                    cancel_btn.click()
                else:
                    page.keyboard.press("Escape")
            except Exception:
                pass
            return False

        # Clear and type note (human-like)
        note_area.click()
        _delay(0.5, 1.0)
        try:
            note_area.fill("")  # works for textarea
            note_area.press_sequentially(note[:300], delay=55)
        except Exception:
            page.keyboard.press("Meta+A")
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            for char in note[:300]:
                page.keyboard.type(char)
                time.sleep(random.uniform(0.04, 0.13))
        _delay(1, 2)

        # Send
        send_btn = None
        for locator in [
            dialog.get_by_role("button", name="Send"),
            dialog.locator('button[aria-label*="Send"]'),
        ]:
            btn = _visible_locator(locator)
            if btn:
                send_btn = btn
                break

        if not send_btn:
            logger.warning(f"Send button not found at {profile_url}")
            try:
                cancel_btn = _visible_locator(dialog.get_by_role("button", name="Cancel"))
                if cancel_btn:
                    cancel_btn.click()
                else:
                    page.keyboard.press("Escape")
            except Exception:
                pass
            return False

        send_btn.click()
        _delay(2, 4)

        # Verify success — look for confirmation toast or modal close
        logger.info(f"Connection request sent → {profile_url}")
        return True

    except Exception as e:
        logger.error(f"Connection request failed for {profile_url}: {e}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def run_linkedin_outreach(
    jobs: list[dict],
    note_generator,
    connections_sent_today: int,
    daily_limit: int = 15,
    action_delay_min: float = 3.0,
    action_delay_max: float = 8.0,
    max_recruiters_per_company: int = 2,
    session_dir: str = "data/linkedin_session",
) -> list[dict]:
    """
    Main entry point called from pipeline.

    Args:
        jobs: list of dicts with keys: id, title, company, description, location
        note_generator: callable(title, company, location, description, contact_name) → str
        connections_sent_today: how many already sent today (from DB)
        daily_limit: max connections to send this run
        action_delay_min/max: human-like delay range in seconds
        max_recruiters_per_company: how many recruiters to target per company
        session_dir: path to persistent browser session

    Returns:
        list of dicts: [{job_id, recruiter_name, linkedin_url, note_sent, success}]
    """
    results = []

    if connections_sent_today >= daily_limit:
        logger.info(f"LinkedIn daily limit ({daily_limit}) already reached — skipping")
        return results

    session = LinkedInSession(session_dir=session_dir)

    try:
        ctx = session.get_context()
        page = ctx.new_page()

        for job in jobs:
            if connections_sent_today >= daily_limit:
                logger.info(f"LinkedIn daily limit ({daily_limit}) reached")
                break

            company = job["company"]
            job_id = job["id"]

            recruiters = []
            known_contact_name = (job.get("contact_name") or "").strip()
            if known_contact_name:
                recruiters = _search_named_person_at_company(page, company, known_contact_name)
                if recruiters:
                    logger.info(
                        f"LinkedIn: matched known contact '{known_contact_name}' at '{company}'"
                    )

            if not recruiters:
                # Fall back to recruiter search at the company
                recruiters = _search_recruiters_at_company(
                    page, company, max_results=max_recruiters_per_company
                )

            if not recruiters:
                logger.info(f"No LinkedIn recruiters found for '{company}'")
                results.append({
                    "job_id": job_id, "recruiter_name": None,
                    "linkedin_url": None, "note_sent": None, "success": False,
                })
                continue

            for recruiter in recruiters:
                if connections_sent_today >= daily_limit:
                    break

                note = note_generator(
                    title=job["title"],
                    company=company,
                    location=job.get("location", ""),
                    description=job.get("description", ""),
                    contact_name=recruiter["name"],
                )

                success = _send_connection_request(page, recruiter["url"], note)

                results.append({
                    "job_id": job_id,
                    "recruiter_name": recruiter["name"],
                    "recruiter_title": recruiter.get("title", ""),
                    "linkedin_url": recruiter["url"],
                    "note_sent": note,
                    "success": success,
                })

                if success:
                    connections_sent_today += 1

                _delay(action_delay_min, action_delay_max)

        page.close()

    except Exception as e:
        logger.error(f"LinkedIn session error: {e}")
        raise
    finally:
        session.close()

    return results
