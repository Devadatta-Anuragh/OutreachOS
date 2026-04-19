"""
Lever job board scraper — uses public JSON API (no auth needed).

API: GET https://api.lever.co/v0/postings/{company}?mode=json
Returns all open positions for a company using Lever ATS.
"""

from __future__ import annotations

import logging
import time

import requests

from outreachos.scrapers.base import RawJob, COMMON_HEADERS

logger = logging.getLogger(__name__)

API_BASE    = "https://api.lever.co/v0/postings/{company}?mode=json"
APPLY_URL   = "https://jobs.lever.co/{company}/{job_id}"


def scrape(company_slugs: list[str], keywords: list[str],
           max_jobs: int = 20) -> list[RawJob]:
    results = []
    kw_lower = [k.lower() for k in keywords]

    for slug in company_slugs:
        try:
            resp = requests.get(
                API_BASE.format(company=slug),
                headers=COMMON_HEADERS, timeout=15,
            )
            resp.raise_for_status()
            jobs = resp.json()  # Lever returns a list directly
        except Exception as e:
            logger.warning(f"Lever: failed to fetch {slug}: {e}")
            continue

        if not isinstance(jobs, list):
            continue

        for job in jobs:
            try:
                title = job.get("text", "")
                title_lower = title.lower()

                if not any(kw in title_lower for kw in kw_lower):
                    continue

                job_id  = job.get("id", "")
                url     = APPLY_URL.format(company=slug, job_id=job_id)
                categories = job.get("categories", {})
                location = categories.get("location", "India")
                commitment = categories.get("commitment", "")  # "Full-time", "Part-time"

                # Skip non-full-time
                if commitment and "full" not in commitment.lower():
                    continue

                # Description from lists
                desc_parts = []
                for section in job.get("lists", []):
                    desc_parts.append(section.get("text", ""))
                    items = section.get("content", "")
                    if items:
                        import re
                        desc_parts.append(re.sub(r"<[^>]+>", " ", items))
                description = " ".join(desc_parts).strip()

                raw = RawJob(
                    source="lever",
                    title=title,
                    company=slug.replace("-", " ").title(),
                    url=url,
                    location=location,
                    description=description,
                    posted_at=str(job.get("createdAt", "")),
                )
                raw.applicant_count  = -1
                raw.posted_hours_ago = -1
                raw.is_easy_apply    = False

                results.append(raw)

                if len(results) >= max_jobs:
                    break

            except Exception as e:
                logger.debug(f"Lever job parse error ({slug}): {e}")
                continue

        time.sleep(1)
        if len(results) >= max_jobs:
            break

    logger.info(f"Lever: scraped {len(results)} jobs from {len(company_slugs)} companies")
    return results
