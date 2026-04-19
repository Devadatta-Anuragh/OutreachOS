"""
Base scraper contract. Every source adapter returns a list of RawJob dicts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class RawJob:
    source: str
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""
    posted_at: str = ""

    def is_remote(self) -> bool:
        loc = (self.location or "").lower()
        return any(k in loc for k in ("remote", "work from home", "wfh"))

    def is_hyderabad(self) -> bool:
        loc = (self.location or "").lower()
        return "hyderabad" in loc


COMMON_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
