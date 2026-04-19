"""
Database models for OutreachOS.

Tables:
  jobs       — every job listing seen, with fit/urgency/ATS scores and status
  contacts   — recruiter/HR emails or LinkedIn profiles discovered per job
  outreach   — emails and LinkedIn connection requests sent
  follow_ups — follow-up emails sent when no reply after N days
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, String, Text, Float, Boolean,
    DateTime, ForeignKey, create_engine
)
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True)           # sha256[:16] of url

    # Source metadata
    source = Column(String, nullable=False)         # linkedin|indeed|naukri|greenhouse|lever|ashby
    title = Column(String, nullable=False)
    company = Column(String, nullable=False)
    location = Column(String)
    url = Column(String, unique=True, nullable=False)
    description = Column(Text)
    posted_at = Column(String)                      # raw string from source
    scraped_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    # Hot job signals (B)
    applicant_count = Column(Integer, default=-1)   # -1 = unknown
    posted_hours_ago = Column(Float, default=-1)    # -1 = unknown
    is_easy_apply = Column(Boolean, default=False)
    urgency_score = Column(Float, default=0.0)      # computed: fit × recency × 1/applicants

    # Claude fit score (existing)
    fit_score = Column(Integer, default=0)          # 0-100
    fit_reason = Column(Text)

    # ATS keyword score (J)
    ats_score = Column(Integer, default=-1)         # -1 = not yet scored, 0-100
    ats_highlights = Column(Text)                   # Claude-generated gap-bridging paragraph

    # Application tracking
    # email | easy_apply | ats_direct | linkedin_connect | none
    application_type = Column(String, default="none")
    applied_at = Column(DateTime)

    # Follow-up tracking (F)
    follow_up_count = Column(Integer, default=0)    # how many follow-ups sent
    last_follow_up_at = Column(DateTime)

    # State machine:
    # new → scored → contact_found | no_contact
    #   contact_found  → sent (email)
    #   is_easy_apply  → applying → applied | apply_failed
    #   ats_direct     → ats_applying → ats_applied | ats_failed
    #   sent/applied   → followed_up | ghosted | replied
    #   no_contact     → linkedin_sent | referral_sent
    status = Column(String, default="new")

    contacts = relationship("Contact", back_populates="job", cascade="all, delete-orphan")
    outreach  = relationship("Outreach", back_populates="job", cascade="all, delete-orphan")
    follow_ups = relationship("FollowUp", back_populates="job", cascade="all, delete-orphan")

    def __repr__(self):
        return (
            f"<Job '{self.title}' @ {self.company} "
            f"[{self.status}] fit={self.fit_score} urgency={self.urgency_score:.2f}>"
        )


class Contact(Base):
    __tablename__ = "contacts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String, ForeignKey("jobs.id"), nullable=False)
    name = Column(String)
    email = Column(String)                          # nullable — LinkedIn contacts may have no email
    linkedin_url = Column(String)
    title = Column(String)                          # "Technical Recruiter", "HR Manager", etc.
    connection_degree = Column(String)              # "1st", "2nd", "unknown" — for referral finder
    found_via = Column(String)                      # hunter | linkedin_search | referral_search
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    job = relationship("Job", back_populates="contacts")
    outreach = relationship("Outreach", back_populates="contact")

    def __repr__(self):
        return f"<Contact {self.name} email={self.email} li={self.linkedin_url}>"


class Outreach(Base):
    __tablename__ = "outreach"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String, ForeignKey("jobs.id"), nullable=False)
    contact_id = Column(Integer, ForeignKey("contacts.id"), nullable=True)

    # channel: email | linkedin | easy_apply | ats_direct | referral
    channel = Column(String, default="email")

    subject = Column(String)                        # email subject or description
    body = Column(Text)                             # email body / linkedin note / cover letter
    followup = Column(Text)                         # linkedin follow-up DM text

    drafted_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    sent_at = Column(DateTime)

    # draft | sent | bounced | replied (email)
    # linkedin_sent | linkedin_connected (linkedin)
    # submitted | failed (easy_apply / ats_direct)
    status = Column(String, default="draft")
    gmail_message_id = Column(String)
    sent_from = Column(String)                      # which Gmail account

    job     = relationship("Job",     back_populates="outreach")
    contact = relationship("Contact", back_populates="outreach")

    def __repr__(self):
        return f"<Outreach channel={self.channel} status={self.status} job={self.job_id}>"


class FollowUp(Base):
    __tablename__ = "follow_ups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String, ForeignKey("jobs.id"), nullable=False)
    contact_email = Column(String)
    subject = Column(String)
    body = Column(Text)
    sent_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    sent_from = Column(String)
    status = Column(String, default="sent")         # sent | bounced

    job = relationship("Job", back_populates="follow_ups")

    def __repr__(self):
        return f"<FollowUp job={self.job_id} sent={self.sent_at}>"


def init_db(db_path: str):
    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    Base.metadata.create_all(engine)
    return engine
