"""
Ashby job board scraper — uses public GraphQL API (no auth needed).

GraphQL: POST https://jobs.ashbyhq.com/api/non-user-graphql
Query:   jobBoard + jobPostings
"""

from __future__ import annotations

import logging
import re
import time

import requests

from outreachos.scrapers.base import RawJob, COMMON_HEADERS

logger = logging.getLogger(__name__)

GRAPHQL_URL = "https://jobs.ashbyhq.com/api/non-user-graphql"
APPLY_URL   = "https://jobs.ashbyhq.com/{company}/{job_id}"

POSTINGS_QUERY = """
query ApiJobBoardWithTeams($organizationHostedJobsPageName: String!) {
  jobBoard: publishedJobBoard(
    organizationHostedJobsPageName: $organizationHostedJobsPageName
  ) {
    jobPostings {
      id
      title
      employmentType
      locationName
      descriptionHtml
      publishedDate
    }
  }
}
"""


def _strip_html(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html or "").strip()


def scrape(company_slugs: list[str], keywords: list[str],
           max_jobs: int = 20) -> list[RawJob]:
    results = []
    kw_lower = [k.lower() for k in keywords]

    headers = {**COMMON_HEADERS, "Content-Type": "application/json"}

    for slug in company_slugs:
        try:
            resp = requests.post(
                GRAPHQL_URL,
                json={
                    "operationName": "ApiJobBoardWithTeams",
                    "query": POSTINGS_QUERY,
                    "variables": {"organizationHostedJobsPageName": slug},
                },
                headers=headers, timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"Ashby: failed to fetch {slug}: {e}")
            continue

        job_board = (data.get("data") or {}).get("jobBoard") or {}
        jobs = job_board.get("jobPostings", [])

        for job in jobs:
            try:
                title = job.get("title", "")
                title_lower = title.lower()

                if not any(kw in title_lower for kw in kw_lower):
                    continue

                emp_type = (job.get("employmentType") or "").lower()
                if emp_type and "full" not in emp_type:
                    continue

                job_id    = job.get("id", "")
                location  = job.get("locationName", "India")
                description = _strip_html(job.get("descriptionHtml", ""))
                url       = APPLY_URL.format(company=slug, job_id=job_id)

                raw = RawJob(
                    source="ashby",
                    title=title,
                    company=slug.replace("-", " ").title(),
                    url=url,
                    location=location,
                    description=description,
                    posted_at=job.get("publishedDate", ""),
                )
                raw.applicant_count  = -1
                raw.posted_hours_ago = -1
                raw.is_easy_apply    = False

                results.append(raw)

                if len(results) >= max_jobs:
                    break

            except Exception as e:
                logger.debug(f"Ashby job parse error ({slug}): {e}")
                continue

        time.sleep(1)
        if len(results) >= max_jobs:
            break

    logger.info(f"Ashby: scraped {len(results)} jobs from {len(company_slugs)} companies")
    return results
