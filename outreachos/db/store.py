"""
Store — all DB operations the pipeline needs. Single source of truth.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone, date, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, sessionmaker

from outreachos.db.models import Job, Contact, Outreach, FollowUp, init_db


class Store:
    def __init__(self, db_path: str = "data/outreachos.db"):
        engine = init_db(db_path)
        self._Session = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def session(self):
        s = self._Session()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    # ── Jobs ──────────────────────────────────────────────────────────────

    @staticmethod
    def job_id(url: str) -> str:
        return hashlib.sha256(url.encode()).hexdigest()[:16]

    def upsert_job(self, **kwargs) -> tuple[Job, bool]:
        url = kwargs["url"]
        job_id = self.job_id(url)
        with self.session() as s:
            existing = s.get(Job, job_id)
            if existing:
                return existing, False
            job = Job(id=job_id, **kwargs)
            s.add(job)
        return job, True

    def get_job(self, job_id: str) -> Optional[Job]:
        with self.session() as s:
            return s.get(Job, job_id)

    def update_job(self, job_id: str, **kwargs) -> None:
        with self.session() as s:
            s.query(Job).filter(Job.id == job_id).update(kwargs)

    def jobs_by_status(self, status: str) -> list[Job]:
        with self.session() as s:
            return s.query(Job).filter(Job.status == status).all()

    def jobs_by_statuses(self, statuses: list[str] | tuple[str, ...] | set[str]) -> list[Job]:
        with self.session() as s:
            return s.query(Job).filter(Job.status.in_(list(statuses))).all()

    def jobs_above_threshold(self, threshold: int) -> list[Job]:
        """Scored jobs above fit threshold, not yet acted on."""
        with self.session() as s:
            return (
                s.query(Job)
                .filter(Job.status == "scored", Job.fit_score >= threshold)
                .all()
            )

    def easy_apply_jobs_pending(self) -> list[Job]:
        """
        All scored LinkedIn Easy Apply jobs not yet applied to.
        Ordered by urgency_score descending (higher fit + fewer applicants = first).
        No time or applicant-count gate — apply to everything that matched scoring.
        """
        with self.session() as s:
            return (
                s.query(Job)
                .filter(
                    Job.status == "scored",
                    Job.is_easy_apply == True,
                )
                .order_by(Job.urgency_score.desc())
                .all()
            )

    def jobs_for_ats_apply(self) -> list[Job]:
        """Jobs discovered from Greenhouse/Lever/Ashby that are scored and ready to apply."""
        with self.session() as s:
            return (
                s.query(Job)
                .filter(
                    Job.status == "scored",
                    Job.source.in_(["greenhouse", "lever", "ashby"]),
                )
                .order_by(Job.urgency_score.desc())
                .all()
            )

    def jobs_needing_follow_up(self, after_days: int = 7) -> list[Job]:
        """
        Applications sent > after_days ago, follow_up_count == 0, not ghosted/replied.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=after_days)
        with self.session() as s:
            return (
                s.query(Job)
                .filter(
                    Job.status.in_(["sent", "applied", "ats_applied"]),
                    Job.applied_at <= cutoff,
                    Job.follow_up_count == 0,
                )
                .all()
            )

    def jobs_to_ghost(self, after_days: int = 14) -> list[Job]:
        """Applications with no response after after_days → mark ghosted."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=after_days)
        with self.session() as s:
            return (
                s.query(Job)
                .filter(
                    Job.status.in_(["sent", "applied", "ats_applied", "followed_up"]),
                    Job.applied_at <= cutoff,
                )
                .all()
            )

    # ── Contacts ─────────────────────────────────────────────────────────

    def add_contact(self, job_id: str, email: str = "", **kwargs) -> Contact:
        with self.session() as s:
            contact = Contact(job_id=job_id, email=email, **kwargs)
            s.add(contact)
        return contact

    def get_contact_for_job(self, job_id: str) -> Optional[Contact]:
        with self.session() as s:
            return s.query(Contact).filter(Contact.job_id == job_id).first()

    # ── Outreach ─────────────────────────────────────────────────────────

    def add_outreach(self, job_id: str, contact_id: int,
                     subject: str, body: str,
                     channel: str = "email", followup: str = "") -> Outreach:
        with self.session() as s:
            record = Outreach(
                job_id=job_id, contact_id=contact_id,
                subject=subject, body=body,
                channel=channel, followup=followup,
            )
            s.add(record)
        return record

    def has_outreach_channel(self, job_id: str, channel: str) -> bool:
        with self.session() as s:
            return (
                s.query(func.count(Outreach.id))
                .filter(Outreach.job_id == job_id, Outreach.channel == channel)
                .scalar() or 0
            ) > 0

    def mark_sent(self, outreach_id: int, gmail_message_id: str = "",
                  sent_from: str = "", status: str = "sent") -> None:
        with self.session() as s:
            s.query(Outreach).filter(Outreach.id == outreach_id).update({
                "status": status,
                "sent_at": datetime.now(timezone.utc),
                "gmail_message_id": gmail_message_id or "",
                "sent_from": sent_from or "",
            })

    def emails_sent_today(self) -> int:
        today = date.today()
        with self.session() as s:
            return (
                s.query(func.count(Outreach.id))
                .filter(
                    Outreach.channel == "email",
                    Outreach.status == "sent",
                    func.date(Outreach.sent_at) == today.isoformat(),
                )
                .scalar() or 0
            )

    def linkedin_connections_sent_today(self) -> int:
        today = date.today()
        with self.session() as s:
            return (
                s.query(func.count(Outreach.id))
                .filter(
                    Outreach.channel.in_(["linkedin", "referral"]),
                    Outreach.status == "sent",
                    func.date(Outreach.sent_at) == today.isoformat(),
                )
                .scalar() or 0
            )

    def easy_apply_sent_today(self) -> int:
        today = date.today()
        with self.session() as s:
            return (
                s.query(func.count(Outreach.id))
                .filter(
                    Outreach.channel == "easy_apply",
                    Outreach.status == "submitted",
                    func.date(Outreach.sent_at) == today.isoformat(),
                )
                .scalar() or 0
            )

    # ── Follow-ups ────────────────────────────────────────────────────────

    def add_follow_up(self, job_id: str, contact_email: str,
                      subject: str, body: str, sent_from: str) -> FollowUp:
        with self.session() as s:
            fu = FollowUp(
                job_id=job_id, contact_email=contact_email,
                subject=subject, body=body, sent_from=sent_from,
            )
            s.add(fu)
        return fu

    def increment_follow_up(self, job_id: str) -> None:
        with self.session() as s:
            job = s.get(Job, job_id)
            if job:
                job.follow_up_count = (job.follow_up_count or 0) + 1
                job.last_follow_up_at = datetime.now(timezone.utc)
                job.status = "followed_up"
