"""
LinkedIn scraper — scrapes the public jobs search page (no auth required).

URL: https://www.linkedin.com/jobs/search/?keywords=...&location=...
Returns 316KB HTML with job cards (div.base-search-card) rendered server-side.
No auth needed — LinkedIn renders this page for all visitors.

Extracts per job:
  - title, company, location, url, description
  - applicant_count  — parsed from detail page badge text
  - posted_hours_ago — parsed from <time datetime="..."> element
  - is_easy_apply    — True if the detail page shows the Easy Apply badge
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_fixed

from outreachos.scrapers.base import RawJob, COMMON_HEADERS

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.linkedin.com/jobs/search/"
DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"

_HEADERS = {
    **COMMON_HEADERS,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.google.com/",
    "Cache-Control": "no-cache",
}


def _parse_applicant_count(text: str) -> int:
    if not text:
        return -1
    text = text.lower()
    m = re.search(r"first\s+(\d+)", text)
    if m:
        return int(m.group(1))
    m = re.search(r"over\s+(\d+)|(\d+)\+", text)
    if m:
        return int(m.group(1) or m.group(2))
    m = re.search(r"(\d+)\s+applicant", text)
    if m:
        return int(m.group(1))
    return -1


def _parse_posted_hours(datetime_attr: str) -> float:
    if not datetime_attr:
        return -1
    try:
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(datetime_attr, fmt).replace(tzinfo=timezone.utc)
                delta = datetime.now(timezone.utc) - dt
                return max(0.0, delta.total_seconds() / 3600)
            except ValueError:
                continue
    except Exception:
        pass
    return -1


@retry(stop=stop_after_attempt(2), wait=wait_fixed(5))
def _fetch_job_detail(job_id: str) -> dict:
    """Fetch job detail from guest API to get description + applicant count + Easy Apply."""
    result = {"description": "", "applicant_count": -1, "is_easy_apply": False}
    try:
        resp = requests.get(
            DETAIL_URL.format(job_id=job_id),
            headers=_HEADERS, timeout=15,
        )
        if resp.status_code != 200:
            return result
        soup = BeautifulSoup(resp.text, "lxml")

        for sel in ["div.description__text", "div.show-more-less-html__markup"]:
            tag, cls = sel.split(".", 1)
            el = soup.find(tag, {"class": cls})
            if el:
                result["description"] = el.get_text(separator=" ", strip=True)
                break

        for sel in ["span.num-applicants__caption", "figcaption.num-applicants__caption"]:
            tag, cls = sel.split(".", 1)
            el = soup.find(tag, {"class": cls})
            if el:
                count = _parse_applicant_count(el.get_text())
                if count >= 0:
                    result["applicant_count"] = count
                    break

        if result["applicant_count"] < 0:
            result["applicant_count"] = _parse_applicant_count(soup.get_text())

        result["is_easy_apply"] = bool(
            soup.find(string=re.compile(r"easy apply", re.I))
        )

    except Exception as e:
        logger.debug(f"LinkedIn detail fetch failed for {job_id}: {e}")

    return result


def _scrape_search_page(keyword: str, location: str, start: int = 0) -> list[dict]:
    """Scrape one page of LinkedIn public job search results."""
    try:
        resp = requests.get(
            SEARCH_URL,
            headers=_HEADERS,
            params={
                "keywords":  keyword,
                "location":  location,
                "start":     start,
                "f_JT":      "F",          # Full-time only
                "f_TPR":     "r604800",    # Last 7 days
                "sortBy":    "DD",         # Date posted (newest first)
            },
            timeout=20,
        )
    except Exception as e:
        logger.warning(f"LinkedIn search request failed ({keyword}/{location}): {e}")
        return []

    if resp.status_code != 200:
        logger.warning(f"LinkedIn search returned {resp.status_code} for '{keyword}'/'{location}'")
        return []

    soup = BeautifulSoup(resp.text, "lxml")

    # Cards are <div class="base-search-card"> with data-entity-urn
    cards = soup.find_all("div", class_="base-search-card")
    results = []

    for card in cards:
        try:
            # Job ID from entity URN: "urn:li:jobPosting:1234567890"
            entity_urn = card.get("data-entity-urn", "")
            job_id = entity_urn.split(":")[-1] if entity_urn else None

            if not job_id:
                # Fallback: extract from link href
                link = card.find("a", class_="base-card__full-link")
                if link:
                    m = re.search(r"-(\d{10,})/?", link.get("href", ""))
                    if m:
                        job_id = m.group(1)

            title_el   = card.find("h3", class_="base-search-card__title")
            company_el = card.find("h4", class_="base-search-card__subtitle")
            loc_el     = card.find("span", class_="job-search-card__location")
            link_el    = card.find("a", class_="base-card__full-link")
            time_el    = card.find("time")

            if not (title_el and company_el and job_id):
                continue

            href = (link_el.get("href", "") if link_el else "").split("?")[0]

            results.append({
                "job_id":    job_id,
                "title":     title_el.get_text(strip=True),
                "company":   company_el.get_text(strip=True),
                "url":       href or f"https://www.linkedin.com/jobs/view/{job_id}",
                "location":  loc_el.get_text(strip=True) if loc_el else location,
                "posted_at": time_el.get("datetime", "") if time_el else "",
            })

        except Exception:
            continue

    return results


def scrape(keywords: list[str], locations: list[str],
           max_jobs: int = 30) -> list[RawJob]:
    results: list[RawJob] = []
    seen_ids: set[str] = set()

    for keyword in keywords:
        for location in locations:
            for start in range(0, max_jobs, 25):
                if len(results) >= max_jobs:
                    break

                page_cards = _scrape_search_page(keyword, location, start)

                if not page_cards:
                    logger.debug(f"LinkedIn: no cards for '{keyword}'/'{location}' start={start}")
                    break

                new_this_page = 0
                for card in page_cards:
                    if len(results) >= max_jobs:
                        break

                    job_id = card["job_id"]
                    if job_id in seen_ids:
                        continue
                    seen_ids.add(job_id)

                    detail = _fetch_job_detail(job_id)
                    time.sleep(1.2)

                    raw = RawJob(
                        source="linkedin",
                        title=card["title"],
                        company=card["company"],
                        url=card["url"],
                        location=card["location"],
                        description=detail["description"],
                        posted_at=card["posted_at"],
                    )
                    raw.applicant_count  = detail["applicant_count"]
                    raw.posted_hours_ago = _parse_posted_hours(card["posted_at"])
                    raw.is_easy_apply    = detail["is_easy_apply"]

                    results.append(raw)
                    new_this_page += 1

                if new_this_page == 0:
                    break  # No new cards on this page — stop paginating

                time.sleep(4)

    logger.info(f"LinkedIn: scraped {len(results)} jobs")
    return results
