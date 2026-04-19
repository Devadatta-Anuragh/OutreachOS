"""
OutreachOS Scheduler — two recurring jobs:

  1. Main pipeline  — every 4 hours (scrape → score → apply → email → LinkedIn → referral)
  2. Follow-up job  — every day at 09:00 IST (check for no-reply applications, send follow-ups)

Start:
  python scheduler.py

Keep alive:
  nohup python scheduler.py > logs/scheduler.log 2>&1 &
  echo $! > scheduler.pid

Stop:
  kill $(cat scheduler.pid)
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler
from dotenv import load_dotenv
from rich.console import Console

load_dotenv()

LOG_DIR = Path("logs")
LOG_DIR.mkdir(exist_ok=True)
Path("data").mkdir(exist_ok=True)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_DIR / "outreachos.log"),
    ],
)

logger = logging.getLogger(__name__)
console = Console()


def run_pipeline():
    import yaml
    from outreachos.pipeline import load_config, run_pipeline as _run, print_summary
    from outreachos.db.store import Store

    cfg   = load_config()
    store = Store("data/outreachos.db")
    console.rule("[bold cyan]Pipeline Run[/bold cyan]")
    try:
        stats = _run(cfg, store)
        print_summary(stats)
    except Exception as e:
        logger.exception(f"Pipeline run failed: {e}")


def run_follow_ups():
    import yaml
    from outreachos.pipeline import load_config
    from outreachos.db.store import Store
    from outreachos.core.followup import run_follow_ups as _followup

    cfg   = load_config()
    store = Store("data/outreachos.db")
    fu_cfg  = cfg.get("follow_up", {})
    email_cfg = cfg["email"]

    console.rule("[bold yellow]Follow-Up Check[/bold yellow]")
    try:
        stats = _followup(
            store=store,
            email_cfg=email_cfg,
            first_follow_up_days=fu_cfg.get("first_follow_up_days", 7),
            ghost_days=fu_cfg.get("ghost_days", 14),
        )
        console.print(
            f"[green]Follow-ups: sent={stats['follow_ups_sent']} "
            f"ghosted={stats['ghosted']} errors={stats['errors']}[/green]"
        )
    except Exception as e:
        logger.exception(f"Follow-up job failed: {e}")


def main():
    import yaml
    cfg_path = Path("config/settings.yaml")
    with open(cfg_path) as f:
        cfg = yaml.safe_load(f)

    interval_hours  = cfg.get("schedule", {}).get("pipeline_interval_hours", 4)
    followup_time   = cfg.get("schedule", {}).get("followup_time", "09:00")
    followup_h, followup_m = map(int, followup_time.split(":"))

    console.print(f"[bold green]OutreachOS starting[/bold green]")
    console.print(f"  Pipeline:  every {interval_hours}h")
    console.print(f"  Follow-up: daily at {followup_time} IST")

    scheduler = BlockingScheduler(timezone="Asia/Kolkata")

    scheduler.add_job(
        run_pipeline, "interval", hours=interval_hours,
        id="pipeline", max_instances=1,
    )
    scheduler.add_job(
        run_follow_ups, "cron", hour=followup_h, minute=followup_m,
        id="follow_up", max_instances=1,
    )

    def handle_signal(sig, frame):
        console.print("\n[yellow]Shutting down...[/yellow]")
        scheduler.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    # Run pipeline immediately on start
    console.print("[cyan]Running initial pipeline pass now...[/cyan]")
    run_pipeline()

    console.print(f"[green]Scheduler active. Next pipeline in {interval_hours}h.[/green]")
    scheduler.start()


if __name__ == "__main__":
    main()
