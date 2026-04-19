"""
Email sender — rotates across multiple Gmail accounts to reach 100 emails/day.

Gmail SMTP limit: 100/day per account (hard ceiling).
Cold email deliverability best practice: 25/account/day to avoid spam filters.

With 4 accounts @ 25/day = 100/day safely.
With 1 account (current): up to 25/day safely, 100 absolute max.

Setup: each account needs an App Password.
  Google Account → Security → 2-Step Verification → App Passwords → Mail
"""

from __future__ import annotations

import logging
import os
import smtplib
import time
from dataclasses import dataclass
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

SAFE_DAILY_PER_ACCOUNT = 25   # conservative for deliverability
MAX_DAILY_PER_ACCOUNT = 100   # Gmail SMTP hard ceiling


@dataclass
class GmailAccount:
    address: str
    app_password: str


def load_accounts() -> list[GmailAccount]:
    """Load all configured Gmail accounts from environment."""
    accounts = []
    i = 1
    while True:
        addr = os.environ.get(f"GMAIL_ACCOUNT_{i}_ADDRESS")
        pwd = os.environ.get(f"GMAIL_ACCOUNT_{i}_APP_PASSWORD")
        if not addr or not pwd:
            break
        accounts.append(GmailAccount(address=addr.strip(), app_password=pwd.strip()))
        i += 1

    # Fallback: legacy single-account env vars
    if not accounts:
        addr = os.environ.get("GMAIL_ADDRESS")
        pwd = os.environ.get("GMAIL_APP_PASSWORD")
        if addr and pwd:
            accounts.append(GmailAccount(address=addr.strip(), app_password=pwd.strip()))

    if not accounts:
        raise RuntimeError(
            "No Gmail accounts configured. "
            "Set GMAIL_ACCOUNT_1_ADDRESS and GMAIL_ACCOUNT_1_APP_PASSWORD in .env"
        )

    logger.info(f"Loaded {len(accounts)} Gmail account(s)")
    return accounts


class AccountRotator:
    """
    Picks which account to send from based on how many emails each has
    sent today. Distributes evenly up to per-account daily limit.
    """

    def __init__(self, accounts: list[GmailAccount],
                 daily_limit_per_account: int = SAFE_DAILY_PER_ACCOUNT):
        self.accounts = accounts
        self.daily_limit = daily_limit_per_account
        self._sent_counts: dict[str, int] = {a.address: 0 for a in accounts}

    def pick(self) -> Optional[GmailAccount]:
        """Return the account with the fewest sends today, or None if all maxed."""
        for account in sorted(self.accounts,
                               key=lambda a: self._sent_counts[a.address]):
            if self._sent_counts[account.address] < self.daily_limit:
                return account
        return None  # all accounts at daily limit

    def record_sent(self, address: str) -> None:
        self._sent_counts[address] = self._sent_counts.get(address, 0) + 1

    @property
    def total_sent_today(self) -> int:
        return sum(self._sent_counts.values())

    @property
    def total_capacity_today(self) -> int:
        return len(self.accounts) * self.daily_limit


def send_email(
    to_address: str,
    subject: str,
    body: str,
    from_name: str,
    account: GmailAccount,
    smtp_host: str = "smtp.gmail.com",
    smtp_port: int = 587,
    attachment_path: str | None = None,
) -> str:
    """
    Send one email from the given Gmail account.
    Returns a pseudo message-id. Raises on failure.
    """
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{account.address}>"
    msg["To"] = to_address

    # Plain text — better deliverability than HTML for cold outreach
    msg.attach(MIMEText(body, "plain", "utf-8"))

    if attachment_path:
        path = Path(attachment_path)
        with path.open("rb") as f:
            part = MIMEApplication(f.read(), _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=path.name)
        msg.attach(part)

    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(account.address, account.app_password)
        server.send_message(msg)

    pseudo_id = f"{int(time.time())}-{to_address.split('@')[0]}"
    logger.info(
        f"Sent from {account.address} → {to_address} | \"{subject}\" | "
        f"attachment={'yes' if attachment_path else 'no'} | id={pseudo_id}"
    )
    return pseudo_id
