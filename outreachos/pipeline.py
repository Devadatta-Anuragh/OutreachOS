"""
OutreachOS pipeline — full run with all features.

Priority order per run:
  1.  Scrape all sources (LinkedIn, Indeed, Naukri, Greenhouse, Lever, Ashby)
  2.  Dedup + location filter
  3.  Score fit (Claude) + ATS keyword score (Claude) + urgency score (hot_scorer)
  4.  HOT JOBS (B): Easy Apply immediately, highest urgency first
  5.  ATS DIRECT (C): Apply to Greenhouse/Lever/Ashby jobs
  6.  EMAIL (existing): cold email to recruiter for jobs with Hunter contact
  7.  LINKEDIN CONNECT (existing): connection request for no-email jobs
  8.  REFERRAL (E): find connections at companies, send referral requests
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import yaml
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from outreachos.db.store import Store
from outreachos.scrapers import linkedin as linkedin_scraper, indeed, naukri
from outreachos.scrapers import greenhouse, lever, ashby
from outreachos.core import scorer, contact as contact_finder, drafter
from outreachos.core import ats_scorer, hot_scorer
from outreachos.core.easy_apply import run_easy_apply_batch
from outreachos.core.ats_apply import run_ats_apply_batch
from outreachos.core.linkedin_drafter import draft_linkedin_outreach
from outreachos.core.linkedin_connect import run_linkedin_outreach
from outreachos.core.referral import run_referral_finder
from outreachos.core.sender import load_accounts, AccountRotator, send_email

load_dotenv()

logger = logging.getLogger(__name__)
console = Console()

CONFIG_PATH = Path(__file__).parent.parent / "config" / "settings.yaml"
DB_PATH     = Path(__file__).parent.parent / "data" / "outreachos.db"


def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


def _run_in_worker_thread(fn, *args, **kwargs):
    """Run sync Playwright code off the main thread to avoid asyncio-loop conflicts."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(fn, *args, **kwargs).result()


def _resume_only_mode() -> bool:
    return os.environ.get("OUTREACHOS_RESUME_ONLY", "").strip().lower() in {"1", "true", "yes"}


def _resolve_resume_attachment(cfg: dict) -> str | None:
    candidates: list[Path] = []

    configured = cfg.get("ats_direct", {}).get("resume_pdf")
    if configured:
        candidates.append(Path(configured))

    candidates.extend([
        Path("data/Devadatta Resume.pdf"),
        Path("data/resume.pdf"),
        Path("config/resume.pdf"),
    ])

    for path in candidates:
        if path.exists() and path.is_file():
            return str(path)
    return None


def _usable_contact_name(name: str | None) -> str:
    cleaned = " ".join((name or "").split()).strip()
    if not cleaned:
        return ""
    if cleaned.lower() in {"none", "none none", "null", "null null"}:
        return ""
    return cleaned


def _build_scrape_locations(cfg: dict) -> list[str]:
    loc = cfg["job_search"]["locations"]
    return list(loc.get("remote", [])) + list(loc.get("onsite", []))


def _location_passes(location: str, cfg: dict) -> bool:
    loc = (location or "").lower()
    remote_ok = (
        any(r.lower() in loc for r in cfg["job_search"]["locations"].get("remote", []))
        or "remote" in loc or "work from home" in loc or "wfh" in loc
    )
    return remote_ok or "hyderabad" in loc


def run_pipeline(cfg: dict, store: Store) -> dict:
    stats = {
        "scraped": 0, "new": 0, "scored": 0,
        "hot_applied": 0, "ats_applied": 0,
        "emails_sent": 0, "linkedin_sent": 0,
        "referrals_sent": 0, "errors": 0,
    }

    keywords   = cfg["job_search"]["keywords"]
    locations  = _build_scrape_locations(cfg)
    threshold  = cfg["job_search"]["fit_score_threshold"]
    hot_cfg    = cfg.get("hot_jobs", {})
    ats_cfg    = cfg.get("ats_direct", {})
    li_cfg     = cfg.get("linkedin", {})
    email_cfg  = cfg["email"]
    ref_cfg    = cfg.get("referral", {})
    scorer_cfg = cfg.get("ats_scorer", {})
    resume_only = _resume_only_mode()
    resume_attachment = _resolve_resume_attachment(cfg)

    # ── 1. Scrape all sources ─────────────────────────────────────────────
    raw_jobs = []

    if resume_only:
        console.print("[yellow]▶ Resume-only mode: skipping scrape and scoring, continuing pending outreach[/yellow]")

    if not resume_only and cfg["sources"]["linkedin"]["enabled"]:
        console.print("[cyan]▶ LinkedIn...[/cyan]")
        try:
            raw_jobs += linkedin_scraper.scrape(
                keywords=keywords, locations=locations,
                max_jobs=cfg["sources"]["linkedin"]["max_jobs_per_run"],
            )
        except Exception as e:
            logger.error(f"LinkedIn scraper: {e}"); stats["errors"] += 1

    if not resume_only and cfg["sources"]["indeed"]["enabled"]:
        console.print("[cyan]▶ Indeed...[/cyan]")
        try:
            raw_jobs += indeed.scrape(
                keywords=keywords, locations=locations,
                max_jobs=cfg["sources"]["indeed"]["max_jobs_per_run"],
            )
        except Exception as e:
            logger.error(f"Indeed scraper: {e}"); stats["errors"] += 1

    if not resume_only and cfg["sources"]["naukri"]["enabled"]:
        console.print("[cyan]▶ Naukri...[/cyan]")
        try:
            raw_jobs += _run_in_worker_thread(
                naukri.scrape,
                keywords=keywords,
                locations=cfg["job_search"]["locations"].get("onsite", []),
                experience_min=cfg["job_search"]["experience_min_years"],
                experience_max=cfg["job_search"]["experience_max_years"],
                max_jobs=cfg["sources"]["naukri"]["max_jobs_per_run"],
                session_dir="data/naukri_session",
            )
        except Exception as e:
            logger.error(f"Naukri scraper: {e}"); stats["errors"] += 1

    if not resume_only and ats_cfg.get("enabled"):
        console.print("[cyan]▶ Greenhouse / Lever / Ashby...[/cyan]")
        for scraper_fn, company_key in [
            (greenhouse.scrape, "greenhouse_companies"),
            (lever.scrape,      "lever_companies"),
            (ashby.scrape,      "ashby_companies"),
        ]:
            slugs = ats_cfg.get(company_key, [])
            if slugs:
                try:
                    raw_jobs += scraper_fn(
                        company_slugs=slugs, keywords=keywords,
                        max_jobs=ats_cfg.get("max_jobs_per_run", 15),
                    )
                except Exception as e:
                    logger.error(f"{company_key} scraper: {e}"); stats["errors"] += 1

    stats["scraped"] = len(raw_jobs)
    console.print(f"[green]Scraped {stats['scraped']} total listings[/green]")

    # ── 2. Dedup + location filter ────────────────────────────────────────
    new_jobs = []
    for raw in raw_jobs:
        if not _location_passes(raw.location, cfg):
            continue

        extra = {
            "applicant_count":  getattr(raw, "applicant_count", -1),
            "posted_hours_ago": getattr(raw, "posted_hours_ago", -1),
            "is_easy_apply":    getattr(raw, "is_easy_apply", False),
        }
        job, is_new = store.upsert_job(
            source=raw.source, title=raw.title, company=raw.company,
            url=raw.url, location=raw.location,
            description=raw.description, posted_at=raw.posted_at,
            **extra,
        )
        if is_new:
            new_jobs.append(job)

    stats["new"] = len(new_jobs)
    console.print(f"[green]{stats['new']} new jobs after dedup[/green]")

    # ── 3. Score: fit + ATS keywords + urgency ────────────────────────────
    from outreachos.core.llm import _RateLimitError
    quota_hit = False

    for job in new_jobs:
        if quota_hit:
            # Daily Gemini quota hit — skip remaining scoring for this run
            logger.warning(f"Quota hit — skipping scoring for remaining {len(new_jobs)} jobs")
            break

        try:
            # Fit score
            fit, reason = scorer.score_job(
                title=job.title, company=job.company,
                location=job.location, description=job.description or "",
            )

            # ATS keyword score (J) — only if fit is promising
            ats_score_val, ats_highlights = -1, ""
            if fit >= threshold and scorer_cfg.get("enabled", True):
                ats_score_val, ats_highlights = ats_scorer.score(
                    job_description=job.description or "",
                    title=job.title, company=job.company,
                )

            # Urgency score (B)
            urgency = hot_scorer.urgency_score(
                fit_score=fit,
                applicant_count=job.applicant_count,
                posted_hours_ago=job.posted_hours_ago,
            )

            store.update_job(job.id,
                fit_score=fit, fit_reason=reason,
                ats_score=ats_score_val, ats_highlights=ats_highlights,
                urgency_score=urgency,
                status="scored",
            )
            stats["scored"] += 1

        except _RateLimitError as e:
            logger.warning(f"Gemini daily quota hit — will resume next pipeline run: {e}")
            quota_hit = True
            stats["errors"] += 1
        except Exception as e:
            logger.error(f"Score failed {job.id}: {e}"); stats["errors"] += 1

    # ── 4. Easy Apply — every scored LinkedIn Easy Apply job above threshold ─
    easy_daily_lim = hot_cfg.get("easy_apply_daily_limit", 20)

    ea_candidates = store.easy_apply_jobs_pending()
    hot_jobs_qualified = [j for j in ea_candidates if j.fit_score >= threshold]

    if hot_jobs_qualified:
        console.print(f"[bold yellow]⚡ {len(hot_jobs_qualified)} Easy Apply jobs → submitting...[/bold yellow]")
        applied_today = store.easy_apply_sent_today()

        ea_results = run_easy_apply_batch(
            jobs=[{"id": j.id, "url": j.url, "title": j.title, "company": j.company}
                  for j in hot_jobs_qualified],
            applied_today=applied_today,
            daily_limit=easy_daily_lim,
            session_dir=li_cfg.get("session_dir", "data/linkedin_session"),
            action_delay_min=hot_cfg.get("easy_apply_delay_min_sec", 5),
            action_delay_max=hot_cfg.get("easy_apply_delay_max_sec", 12),
        )

        for r in ea_results:
            status = "applied" if r["success"] else "apply_failed"
            store.update_job(r["job_id"], status=status,
                             application_type="easy_apply",
                             applied_at=datetime.now(timezone.utc) if r["success"] else None)
            if r["success"]:
                outreach = store.add_outreach(
                    job_id=r["job_id"], contact_id=0,
                    subject="LinkedIn Easy Apply", body="Submitted via LinkedIn Easy Apply",
                    channel="easy_apply",
                )
                store.mark_sent(outreach.id, status="submitted")
                stats["hot_applied"] += 1
                console.print(
                    f"[bold green]✓ Easy Applied[/bold green] → "
                    f"'{next(j.title for j in hot_jobs_qualified if j.id == r['job_id'])}'"
                )

    # ── 5. ATS DIRECT APPLY (C) ───────────────────────────────────────────
    if ats_cfg.get("enabled"):
        ats_jobs = store.jobs_for_ats_apply()
        ats_qualified = [j for j in ats_jobs if j.fit_score >= threshold]

        if ats_qualified:
            console.print(f"[cyan]▶ ATS Direct Apply: {len(ats_qualified)} jobs...[/cyan]")
            ats_results = run_ats_apply_batch(
                jobs=[{
                    "id": j.id, "url": j.url, "title": j.title,
                    "company": j.company, "description": j.description or "",
                    "ats_highlights": j.ats_highlights or "",
                } for j in ats_qualified],
                session_dir=li_cfg.get("session_dir", "data/linkedin_session"),
            )
            for r in ats_results:
                if r["success"]:
                    store.update_job(r["job_id"], status="ats_applied",
                                     application_type="ats_direct",
                                     applied_at=datetime.now(timezone.utc))
                    outreach = store.add_outreach(
                        job_id=r["job_id"], contact_id=0,
                        subject=f"ATS Apply ({r['ats_type']})",
                        body="Submitted via ATS direct apply",
                        channel="ats_direct",
                    )
                    store.mark_sent(outreach.id, status="submitted")
                    stats["ats_applied"] += 1
                else:
                    store.update_job(r["job_id"], status="ats_failed")

    # ── 6. Contact discovery + email (existing, for non-applied qualifying jobs) ──
    qualifying = store.jobs_above_threshold(threshold)

    for job in qualifying:
        try:
            result = contact_finder.find_contact(job.company, job.url)
            if result:
                email, name, title = result
                store.add_contact(job.id, email=email, name=name,
                                  title=title, found_via="hunter")
                store.update_job(job.id, status="contact_found")
            else:
                store.update_job(job.id, status="no_contact")
        except Exception as e:
            logger.error(f"Contact lookup {job.id}: {e}"); stats["errors"] += 1

    try:
        accounts = load_accounts()
        rotator = AccountRotator(accounts, daily_limit_per_account=email_cfg["daily_limit_per_account"])
    except RuntimeError as e:
        logger.error(str(e)); rotator = None

    emails_sent_today = store.emails_sent_today()

    for job in store.jobs_by_status("contact_found"):
        if emails_sent_today >= email_cfg["daily_limit_total"] or rotator is None:
            break
        account = rotator.pick()
        if not account:
            break

        contact = store.get_contact_for_job(job.id)
        if not contact or not contact.email:
            continue

        try:
            subject, body = drafter.draft_email(
                title=job.title, company=job.company,
                location=job.location, description=job.description or "",
                recruiter_name=contact.name or "Hiring Team",
                recruiter_email=contact.email,
            )
            outreach = store.add_outreach(
                job_id=job.id, contact_id=contact.id,
                subject=subject, body=body, channel="email",
            )
            msg_id = send_email(
                to_address=contact.email, subject=subject, body=body,
                from_name=email_cfg["from_name"], account=account,
                smtp_host=email_cfg["smtp_host"], smtp_port=email_cfg["smtp_port"],
                attachment_path=resume_attachment,
            )
            store.mark_sent(outreach.id, gmail_message_id=msg_id, sent_from=account.address)
            store.update_job(job.id, status="sent", application_type="email",
                             applied_at=datetime.now(timezone.utc))
            rotator.record_sent(account.address)
            emails_sent_today += 1
            stats["emails_sent"] += 1

            console.print(
                f"[green]✓ Email[/green] → {contact.email} | "
                f"'{job.title}' @ {job.company}"
            )
            time.sleep(email_cfg["delay_between_emails_sec"])

        except Exception as e:
            logger.error(f"Email send {job.id}: {e}"); stats["errors"] += 1

    # ── 7. LinkedIn connection requests for no-email jobs ─────────────────
    if li_cfg.get("enabled"):
        qualifying_ids = {j.id for j in qualifying}
        li_targets = []

        for j in store.jobs_by_status("no_contact"):
            if j.id not in qualifying_ids or store.has_outreach_channel(j.id, "linkedin"):
                continue
            li_targets.append({
                "id": j.id,
                "title": j.title,
                "company": j.company,
                "location": j.location,
                "description": j.description or "",
                "contact_name": "",
            })

        for j in store.jobs_by_status("sent"):
            if j.fit_score < threshold or store.has_outreach_channel(j.id, "linkedin"):
                continue
            contact = store.get_contact_for_job(j.id)
            contact_name = _usable_contact_name(contact.name if contact else "")
            if not contact or not contact_name:
                continue
            li_targets.append({
                "id": j.id,
                "title": j.title,
                "company": j.company,
                "location": j.location,
                "description": j.description or "",
                "contact_name": contact_name,
            })

        if li_targets:
            li_today = store.linkedin_connections_sent_today()
            li_results = _run_in_worker_thread(
                run_linkedin_outreach,
                jobs=li_targets,
                note_generator=lambda title, company, location, description, contact_name: (
                    draft_linkedin_outreach(title, company, location, description, contact_name)[0]
                ),
                connections_sent_today=li_today,
                daily_limit=li_cfg.get("daily_connection_limit", 15),
                action_delay_min=li_cfg.get("action_delay_min", 3),
                action_delay_max=li_cfg.get("action_delay_max", 8),
                max_recruiters_per_company=li_cfg.get("max_recruiters_per_company", 2),
                session_dir=li_cfg.get("session_dir", "data/linkedin_session"),
            )
            for r in li_results:
                if r["success"]:
                    c = store.add_contact(
                        job_id=r["job_id"], name=r["recruiter_name"],
                        title=r.get("recruiter_title", ""),
                        linkedin_url=r["linkedin_url"], found_via="linkedin_search",
                    )
                    out = store.add_outreach(
                        job_id=r["job_id"], contact_id=c.id,
                        subject=f"LinkedIn: {r['recruiter_name']}",
                        body=r["note_sent"], channel="linkedin",
                    )
                    store.mark_sent(out.id)
                    current_job = store.get_job(r["job_id"])
                    if current_job and current_job.status == "no_contact":
                        store.update_job(r["job_id"], status="linkedin_sent",
                                         application_type="linkedin_connect")
                    stats["linkedin_sent"] += 1

    # ── 8. Referral finder (E) ────────────────────────────────────────────
    if ref_cfg.get("enabled"):
        ref_target_statuses = {"sent", "applied", "ats_applied", "linkedin_sent"}
        # Re-read from DB here so statuses updated earlier in this run are visible.
        ref_targets = [
            {"id": j.id, "title": j.title, "company": j.company}
            for j in store.jobs_by_statuses(ref_target_statuses)
            if j.fit_score >= threshold
        ]

        if ref_targets:
            referrals_today = store.linkedin_connections_sent_today()
            ref_results = _run_in_worker_thread(
                run_referral_finder,
                jobs=ref_targets,
                referrals_sent_today=referrals_today,
                daily_limit=ref_cfg.get("daily_limit", 5),
                max_connections_per_company=ref_cfg.get("max_connections_per_company", 2),
                session_dir=li_cfg.get("session_dir", "data/linkedin_session"),
            )
            for r in ref_results:
                if r["success"]:
                    c = store.add_contact(
                        job_id=r["job_id"], name=r["contact_name"],
                        title=r.get("contact_title", ""),
                        linkedin_url=r["linkedin_url"],
                        connection_degree=r["degree"],
                        found_via="referral_search",
                    )
                    out = store.add_outreach(
                        job_id=r["job_id"], contact_id=c.id,
                        subject=f"Referral ask: {r['contact_name']} ({r['degree']}°)",
                        body=r["message"], channel="referral",
                    )
                    store.mark_sent(out.id)
                    stats["referrals_sent"] += 1
                    console.print(
                        f"[blue]✓ Referral[/blue] → {r['contact_name']} "
                        f"({r['degree']}°) at {next((j['company'] for j in ref_targets if j['id'] == r['job_id']), '?')}"
                    )

    return stats


def print_summary(stats: dict) -> None:
    table = Table(title="OutreachOS Run Summary")
    table.add_column("Stage", style="cyan")
    table.add_column("Count", justify="right")
    labels = {
        "scraped":        "Jobs Scraped",
        "new":            "New (unseen)",
        "scored":         "Scored (fit + ATS + urgency)",
        "hot_applied":    "🔥 Easy Applied (HOT)",
        "ats_applied":    "ATS Direct Applied",
        "emails_sent":    "Cold Emails Sent",
        "linkedin_sent":  "LinkedIn Connects Sent",
        "referrals_sent": "Referral Messages Sent",
        "errors":         "Errors",
    }
    for k, label in labels.items():
        color = "red" if k == "errors" and stats.get(k, 0) > 0 else "green"
        table.add_row(label, f"[{color}]{stats.get(k, 0)}[/{color}]")
    console.print(table)


def _ensure_linkedin_session(cfg: dict) -> None:
    """
    Pre-initialize the LinkedIn browser session BEFORE pipeline scraping.
    Opens browser for login on first run. Subsequent runs reuse saved session.
    """
    li_cfg = cfg.get("linkedin", {})
    if not li_cfg.get("enabled", True):
        return

    session_dir = li_cfg.get("session_dir", "data/linkedin_session")
    from outreachos.core.linkedin_connect import LinkedInSession

    console.print("[yellow]▶ Checking LinkedIn session...[/yellow]")
    try:
        def _warm_session():
            session = LinkedInSession(session_dir=session_dir)
            try:
                ctx = session.get_context()
                page = ctx.new_page()
                page.close()
            finally:
                session.close()

        _run_in_worker_thread(_warm_session)
        console.print("[green]✓ LinkedIn session ready[/green]")
    except Exception as e:
        logger.warning(f"LinkedIn session setup failed (will retry during pipeline): {e}")


def _ensure_naukri_session(cfg: dict) -> None:
    """
    Pre-initialize the Naukri browser session before scraping.
    Naukri uses Akamai bot protection — persistent session bypasses it.
    Opens visible browser on first run for user to wait for page load.
    """
    if not cfg.get("sources", {}).get("naukri", {}).get("enabled", True):
        return

    from outreachos.scrapers.naukri import NaukriSession

    console.print("[yellow]▶ Checking Naukri session...[/yellow]")
    try:
        def _warm_session():
            session = NaukriSession(session_dir="data/naukri_session")
            try:
                session.get_context()
            finally:
                session.close()

        _run_in_worker_thread(_warm_session)
        console.print("[green]✓ Naukri session ready[/green]")
    except Exception as e:
        logger.warning(f"Naukri session setup failed (Naukri jobs will be skipped): {e}")


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    cfg = load_config()
    DB_PATH.parent.mkdir(exist_ok=True)
    store = Store(str(DB_PATH))
    console.print("[bold]OutreachOS — Pipeline starting[/bold]")

    # Open browser(s) for session setup before anything else (handles first-run login)
    _ensure_linkedin_session(cfg)
    _ensure_naukri_session(cfg)

    stats = run_pipeline(cfg, store)
    print_summary(stats)


if __name__ == "__main__":
    main()
