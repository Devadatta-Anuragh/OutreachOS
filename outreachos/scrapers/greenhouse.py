"""
Greenhouse job board scraper — uses public JSON API (no auth needed).

API: GET https://boards.greenhouse.io/v1/boards/{company}/jobs
Returns all open positions for a company using Greenhouse ATS.

To discover company slugs: check if a target company's careers page
redirects to boards.greenhouse.io/{slug} — if yes, add the slug to
config/settings.yaml under ats_direct.greenhouse_companies.
"""

from __future__ import annotations

import logging
import time

import requests

from outreachos.scrapers.base import RawJob, COMMON_HEADERS

logger = logging.getLogger(__name__)

API_BASE = "https://boards.greenhouse.io/v1/boards/{company}/jobs"
JOB_DETAIL_URL = "https://boards.greenhouse.io/v1/boards/{company}/jobs/{job_id}"
APPLY_URL = "https://boards.greenhouse.io/{company}/jobs/{job_id}"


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
            data = resp.json()
        except Exception as e:
            logger.warning(f"Greenhouse: failed to fetch {slug}: {e}")
            continue

        jobs = data.get("jobs", [])
        for job in jobs:
            try:
                title = job.get("title", "")
                title_lower = title.lower()

                # Filter by keyword relevance
                if not any(kw in title_lower for kw in kw_lower):
                    continue

                job_id  = str(job.get("id", ""))
                url     = APPLY_URL.format(company=slug, job_id=job_id)
                location_info = job.get("location", {})
                location = location_info.get("name", "India") if isinstance(location_info, dict) else str(location_info)

                # Fetch full description
                description = ""
                try:
                    detail = requests.get(
                        JOB_DETAIL_URL.format(company=slug, job_id=job_id),
                        headers=COMMON_HEADERS, timeout=10,
                    ).json()
                    content = detail.get("content", "")
                    # Strip HTML tags simply
                    import re
                    description = re.sub(r"<[^>]+>", " ", content).strip()
                except Exception:
                    pass

                raw = RawJob(
                    source="greenhouse",
                    title=title,
                    company=slug.replace("-", " ").title(),
                    url=url,
                    location=location,
                    description=description,
                    posted_at=job.get("updated_at", ""),
                )
                raw.applicant_count  = -1
                raw.posted_hours_ago = -1
                raw.is_easy_apply    = False    # will use ats_apply flow

                results.append(raw)

                if len(results) >= max_jobs:
                    break

            except Exception as e:
                logger.debug(f"Greenhouse job parse error ({slug}): {e}")
                continue

        time.sleep(1)
        if len(results) >= max_jobs:
            break

    logger.info(f"Greenhouse: scraped {len(results)} jobs from {len(company_slugs)} companies")
    return results
