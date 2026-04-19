"""
Indeed India scraper — uses curl-cffi to bypass bot protection.

Indeed India's RSS feed is now 404. We scrape the HTML search results page
at https://in.indeed.com/jobs which renders job cards server-side.
curl-cffi uses Chrome's TLS fingerprint so the security check passes.
"""

from __future__ import annotations

import logging
import re
import time

from bs4 import BeautifulSoup

from outreachos.scrapers.base import RawJob

logger = logging.getLogger(__name__)

SEARCH_URL = "https://in.indeed.com/jobs"


def _make_session():
    from curl_cffi import requests as cffi_requests
    session = cffi_requests.Session(impersonate="chrome120")
    session.headers.update({
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://in.indeed.com/",
    })
    return session


def scrape(keywords: list[str], locations: list[str],
           max_jobs: int = 20) -> list[RawJob]:
    results: list[RawJob] = []
    seen_jks: set[str] = set()

    try:
        session = _make_session()
    except ImportError:
        logger.error("curl-cffi not installed. Run: uv add curl-cffi")
        return results

    for keyword in keywords[:3]:
        for location in locations:
            loc_query = "" if location.lower() in ("remote", "work from home") else location

            try:
                params = {
                    "q": keyword,
                    "sort": "date",
                    "jt": "fulltime",
                }
                if loc_query:
                    params["l"] = loc_query
                if location.lower() in ("remote", "work from home"):
                    params["remotejob"] = "1"

                resp = session.get(SEARCH_URL, params=params, timeout=20)
                if resp.status_code != 200:
                    logger.warning(f"Indeed: HTTP {resp.status_code} for '{keyword}'/'{location}'")
                    continue

            except Exception as e:
                logger.warning(f"Indeed request failed ({keyword}/{location}): {e}")
                continue

            soup = BeautifulSoup(resp.text, "lxml")
            cards = soup.find_all("div", class_="job_seen_beacon")

            if not cards:
                logger.debug(f"Indeed: no cards for '{keyword}' / '{location}'")
                continue

            for card in cards:
                try:
                    # Job key is on the <a> tag inside the title
                    title_link = card.find("a", attrs={"data-jk": True})
                    if not title_link:
                        continue

                    jk = title_link.get("data-jk", "")
                    if not jk or jk in seen_jks:
                        continue
                    seen_jks.add(jk)

                    # Title
                    title_span = title_link.find("span", id=re.compile(r"^jobTitle-"))
                    title = title_span.get_text(strip=True) if title_span else title_link.get_text(strip=True)

                    # Company
                    company_el = (
                        card.find("span", attrs={"data-testid": "company-name"}) or
                        card.find(class_=re.compile(r"companyName"))
                    )
                    company = company_el.get_text(strip=True) if company_el else "Unknown"

                    # Location
                    loc_el = (
                        card.find("div", attrs={"data-testid": "text-location"}) or
                        card.find(class_=re.compile(r"companyLocation"))
                    )
                    location_text = loc_el.get_text(strip=True) if loc_el else location

                    # Description snippet
                    desc_el = card.find("div", class_=re.compile(r"job-snippet|result-snippet"))
                    description = desc_el.get_text(separator=" ", strip=True) if desc_el else ""

                    url = f"https://in.indeed.com/viewjob?jk={jk}"

                    raw = RawJob(
                        source="indeed",
                        title=title,
                        company=company,
                        url=url,
                        location=location_text,
                        description=description,
                        posted_at="",
                    )
                    # Indeed doesn't expose applicant count or Easy Apply via HTML
                    raw.applicant_count  = -1
                    raw.posted_hours_ago = -1
                    raw.is_easy_apply    = False

                    results.append(raw)

                    if len(results) >= max_jobs:
                        break

                except Exception as e:
                    logger.debug(f"Indeed card parse error: {e}")
                    continue

            time.sleep(3)
            if len(results) >= max_jobs:
                break

    logger.info(f"Indeed: scraped {len(results)} jobs")
    return results
