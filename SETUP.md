# OutreachOS — Setup & Run Guide

## Step 1: Install uv (if not already)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Verify:
```bash
uv --version
```

## Step 2: Install dependencies

```bash
cd /Users/increscotechnologysolutionsprivatelimited/private/OutreachOS

uv sync                        # creates .venv + installs all deps from pyproject.toml
uv run playwright install chromium   # install Playwright browser
```

That's it. No `pip install`, no manual venv activation needed.

## Step 3: Configure secrets

Your `.env` is already partially filled. Complete it:

```bash
# Open .env and fill:
GEMINI_API_KEY=...             # already set
HUNTER_API_KEY=...             # hunter.io → free signup → API → copy key
GMAIL_ACCOUNT_1_ADDRESS=...    # already set
GMAIL_ACCOUNT_1_APP_PASSWORD=... # already set
GMAIL_ACCOUNT_2_ADDRESS=...    # already set
GMAIL_ACCOUNT_2_APP_PASSWORD=... # already set
LINKEDIN_EMAIL=...             # already set
LINKEDIN_PASSWORD=...          # already set
```

## Step 4: Test run (one-shot)

```bash
uv run python -m outreachos.pipeline
```

First run opens a browser window for LinkedIn login — complete it once,
session is saved permanently to `data/linkedin_session/`.

## Step 5: Run 24/7

```bash
nohup uv run python scheduler.py > logs/scheduler.log 2>&1 &
echo $! > scheduler.pid
```

Stop:
```bash
kill $(cat scheduler.pid)
```

## Day-to-day uv commands

| Task | Command |
|------|---------|
| Add a new package | `uv add <package>` |
| Remove a package | `uv remove <package>` |
| Update all packages | `uv sync --upgrade` |
| Run any script | `uv run python <script>` |
| Show installed packages | `uv pip list` |
| Check what's outdated | `uv pip list --outdated` |

## Inspect the database

```bash
uv run python -c "
from outreachos.db.store import Store
from outreachos.db.models import Job
s = Store('data/outreachos.db')
with s.session() as db:
    jobs = db.query(Job).order_by(Job.fit_score.desc()).limit(20).all()
    for j in jobs:
        print(f'{j.fit_score:3d} | {j.status:15s} | {j.title} @ {j.company}')
"
```

## File layout

```
OutreachOS/
├── pyproject.toml     ← dep management (uv sync)
├── .venv/             ← auto-created by uv sync
├── config/
│   ├── resume.md      ← your resume
│   ├── resume.pdf     ← needed for ATS uploads (Greenhouse/Lever/Ashby)
│   └── settings.yaml  ← all tunable settings
├── outreachos/
│   ├── scrapers/      ← LinkedIn, Indeed, Naukri, Greenhouse, Lever, Ashby
│   ├── core/          ← scorer, ATS scorer, easy_apply, ats_apply,
│   │                     contact, drafter, sender, linkedin_*, referral, followup
│   ├── db/            ← SQLite models + store
│   └── pipeline.py    ← main orchestrator
├── scheduler.py       ← entry point for 24/7 mode
├── data/              ← SQLite DB + LinkedIn session (auto-created)
└── logs/              ← log files (auto-created)
```
