"""
LinkedIn Easy Apply — autonomous form submission via Playwright persistent session.

Reuses the same persistent browser context from linkedin_connect.py so
we stay logged in across all LinkedIn actions (connect requests + Easy Apply).

Flow per job:
  1. Navigate to job URL (LinkedIn)
  2. Find and click "Easy Apply" button
  3. Step through the multi-page form:
     - Contact info: pre-filled by LinkedIn, fill phone if missing
     - Resume: select uploaded resume or accept default
     - Open questions: Claude answers them based on resume context
     - Review: submit
  4. Confirm "Application submitted" toast
  5. Return success/failure

Daily limit: configurable (default 20/day) — LinkedIn flags excessive apply volume.
"""

from __future__ import annotations

import logging
import os
import random
import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page, TimeoutError as PWTimeout

from outreachos.core.linkedin_connect import LinkedInSession, _delay, _human_type

logger = logging.getLogger(__name__)

# Answers to common Easy Apply questions
PHONE_NUMBER = os.environ.get("PHONE_NUMBER", "+918019316662")


def _answer_custom_question(question_text: str, resume_text: str) -> str:
    """Use Gemini to answer a custom application question."""
    from outreachos.core.llm import complete
    prompt = f"""Answer this job application question concisely and professionally.
Base the answer on the candidate's resume. Keep it under 150 words.

Resume summary:
{resume_text[:2000]}

Question: {question_text}

Answer:"""
    try:
        return complete(prompt, fast=True, max_tokens=200)
    except Exception as e:
        logger.warning(f"Gemini failed to answer question '{question_text[:50]}': {e}")
        return "Please refer to my resume for details."


def _load_resume_text() -> str:
    path = Path(__file__).parent.parent.parent / "config" / "resume.md"
    return path.read_text() if path.exists() else ""


def _handle_contact_info_step(page: Page) -> None:
    """Fill in contact info if any fields are empty."""
    try:
        # Phone — often left empty by LinkedIn
        phone_field = page.query_selector("input[id*='phoneNumber'], input[name*='phone']")
        if phone_field:
            current = phone_field.input_value()
            if not current.strip():
                phone_field.fill(PHONE_NUMBER)
                _delay(0.5, 1.0)
    except Exception as e:
        logger.debug(f"Contact info step: {e}")


def _handle_resume_step(page: Page) -> None:
    """Select the first available resume (LinkedIn-stored) or skip."""
    try:
        # If there's a resume selection, pick the first one
        resume_options = page.query_selector_all("label[for*='resume']")
        if resume_options:
            resume_options[0].click()
            _delay(0.5, 1.0)
    except Exception as e:
        logger.debug(f"Resume step: {e}")


def _handle_questions_step(page: Page, resume_text: str) -> None:
    """
    Handle open-ended and dropdown questions.
    Common types:
      - textarea (open text) → Claude answers
      - select (dropdown) → pick numeric/experience option
      - radio (yes/no) → pick "Yes" for work authorization, etc.
      - number input → fill years of experience
    """
    # Text areas — open questions
    textareas = page.query_selector_all("textarea")
    for ta in textareas:
        try:
            label_id = ta.get_attribute("id") or ""
            # Try to find associated label text
            label_el = page.query_selector(f"label[for='{label_id}']")
            question = label_el.inner_text().strip() if label_el else "Tell us about yourself"

            if ta.input_value().strip():
                continue  # already filled

            answer = _answer_custom_question(question, resume_text)
            ta.click()
            _delay(0.3, 0.7)
            ta.fill(answer)
            _delay(0.5, 1.5)
        except Exception as e:
            logger.debug(f"Textarea question error: {e}")

    # Number inputs (years of experience, salary etc.)
    number_inputs = page.query_selector_all("input[type='number'], input[type='text'][id*='year'], input[type='text'][id*='experience']")
    for ni in number_inputs:
        try:
            if ni.input_value().strip():
                continue
            label_id = ni.get_attribute("id") or ""
            label_el = page.query_selector(f"label[for='{label_id}']")
            label_text = (label_el.inner_text() if label_el else "").lower()

            if "year" in label_text or "experience" in label_text:
                ni.fill("2")   # 2.5 years — use "2" for numeric fields
            elif "salary" in label_text or "ctc" in label_text or "lpa" in label_text:
                ni.fill("1200000")  # 12 LPA expected
            _delay(0.3, 0.7)
        except Exception as e:
            logger.debug(f"Number input error: {e}")

    # Select dropdowns
    selects = page.query_selector_all("select")
    for sel in selects:
        try:
            options = sel.query_selector_all("option")
            if len(options) > 1 and not sel.input_value():
                # Pick first non-empty option
                for opt in options[1:]:
                    val = opt.get_attribute("value") or ""
                    if val:
                        sel.select_option(val)
                        break
            _delay(0.2, 0.5)
        except Exception as e:
            logger.debug(f"Select error: {e}")

    # Radio buttons — "Yes" for work authorization / willing to relocate
    radios = page.query_selector_all("input[type='radio']")
    for radio in radios:
        try:
            label_id = radio.get_attribute("id") or ""
            label_el = page.query_selector(f"label[for='{label_id}']")
            label_text = (label_el.inner_text() if label_el else "").lower()
            if "yes" in label_text or "authorized" in label_text:
                if not radio.is_checked():
                    radio.click()
                    _delay(0.3, 0.7)
                    break
        except Exception as e:
            logger.debug(f"Radio error: {e}")


def _click_next_or_submit(page: Page) -> str:
    """
    Click the primary action button.
    Returns: "next" | "review" | "submit" | "done" | "error"
    """
    for label, action in [
        ("Submit application", "submit"),
        ("Submit", "submit"),
        ("Review", "review"),
        ("Next", "next"),
        ("Continue", "next"),
        ("Done", "done"),
    ]:
        try:
            btn = page.query_selector(f'button:has-text("{label}")')
            if btn and btn.is_visible() and btn.is_enabled():
                btn.click()
                _delay(1.5, 3.0)
                return action
        except Exception:
            continue
    return "error"


def apply_easy_apply(page: Page, job_url: str,
                     max_steps: int = 8) -> bool:
    """
    Navigate to a LinkedIn job and submit an Easy Apply application.
    Returns True on success.
    """
    resume_text = _load_resume_text()

    try:
        page.goto(job_url, wait_until="domcontentloaded", timeout=20000)
        _delay(3, 5)

        # Find Easy Apply button
        easy_apply_btn = None
        for selector in [
            'button:has-text("Easy Apply")',
            'a:has-text("Easy Apply")',
            '[data-control-name="jobdetails_topcard_inapply"]',
        ]:
            try:
                btn = page.query_selector(selector)
                if btn and btn.is_visible():
                    easy_apply_btn = btn
                    break
            except Exception:
                continue

        if not easy_apply_btn:
            logger.info(f"No Easy Apply button at {job_url}")
            return False

        easy_apply_btn.click()
        _delay(2, 4)

        # Multi-step form loop
        step = 0
        while step < max_steps:
            step += 1
            _delay(1, 2)

            # Detect current step type and handle it
            page_text = page.inner_text("body").lower()

            if "contact info" in page_text or "phone" in page_text:
                _handle_contact_info_step(page)
            elif "resume" in page_text or "cv" in page_text:
                _handle_resume_step(page)
            elif any(kw in page_text for kw in ["experience", "question", "additional"]):
                _handle_questions_step(page, resume_text)

            action = _click_next_or_submit(page)

            if action == "submit":
                _delay(2, 4)
                # Check for confirmation
                if any(kw in page.inner_text("body").lower()
                       for kw in ["application submitted", "applied", "you applied"]):
                    logger.info(f"Easy Apply submitted: {job_url}")
                    return True
                # May need one more click
                confirm_btn = page.query_selector('button:has-text("Done")')
                if confirm_btn:
                    confirm_btn.click()
                return True  # assume success if no error shown

            elif action == "done":
                return True

            elif action == "error":
                logger.warning(f"Easy Apply: could not find action button at step {step}")
                break

            # Check for "Dismiss" / error modals
            dismiss = page.query_selector('button:has-text("Dismiss")')
            if dismiss:
                logger.warning(f"Easy Apply dismissed at step {step} for {job_url}")
                dismiss.click()
                return False

        logger.warning(f"Easy Apply hit max steps ({max_steps}) for {job_url}")
        return False

    except Exception as e:
        logger.error(f"Easy Apply crashed for {job_url}: {e}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def run_easy_apply_batch(
    jobs: list[dict],
    applied_today: int,
    daily_limit: int = 20,
    session_dir: str = "data/linkedin_session",
    action_delay_min: float = 5.0,
    action_delay_max: float = 12.0,
) -> list[dict]:
    """
    Apply to a batch of Easy Apply jobs.

    Args:
        jobs: list of dicts with keys: id, url, title, company
        applied_today: count already applied today (from DB)
        daily_limit: max Easy Apply submissions per day

    Returns:
        list of {job_id, success}
    """
    results = []

    if applied_today >= daily_limit:
        logger.info(f"Easy Apply daily limit ({daily_limit}) reached")
        return results

    session = LinkedInSession(session_dir=session_dir)
    try:
        ctx = session.get_context()
        page = ctx.new_page()

        for job in jobs:
            if applied_today >= daily_limit:
                logger.info(f"Easy Apply daily limit reached mid-batch")
                break

            success = apply_easy_apply(page, job["url"])
            results.append({"job_id": job["id"], "success": success})

            if success:
                applied_today += 1

            _delay(action_delay_min, action_delay_max)

        page.close()

    except Exception as e:
        logger.error(f"Easy Apply session error: {e}")
    finally:
        session.close()

    return results
