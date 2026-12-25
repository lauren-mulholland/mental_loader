"""Exercise birthdays in an isolated local browser fixture; no model or Google calls."""

import os
import subprocess
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from mental_loader.accounts import provision_account
from mental_loader.storage import Household, database, digest

root = Path.cwd()
output = root / ".local/screenshots/categories"
output.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as temporary:
    url = f"sqlite:///{temporary}/browser.db"
    engine, sessions = database(url)
    with sessions.begin() as db:
        household = Household(name="Birthday test", access_hash=digest(str(uuid4())))
        db.add(household)
        db.flush()
        _, code = provision_account(db, household.id, "Birthday test owner", "owner")
    engine.dispose()
    env = {
        **os.environ,
        "DATABASE_URL": url,
        "PUBLIC_ORIGIN": "http://localhost:8013",
        "PYTHONPATH": str(root / "src"),
        "AI_ENABLED": "false",
    }
    process = subprocess.Popen(
        [
            os.sys.executable,
            "-m",
            "uvicorn",
            "mental_loader.app:create_app",
            "--factory",
            "--port",
            "8013",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                if httpx.get("http://localhost:8013/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError("Isolated browser fixture did not start")
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                headless=True,
            )
            for viewport in ({"width": 1440, "height": 1040}, {"width": 390, "height": 844}):
                context = browser.new_context(viewport=viewport)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto("http://localhost:8013")
                if page.locator("#access-code").is_hidden():
                    page.get_by_role("button", name="Use an access code").click()
                page.locator("#access-code").fill(code)
                page.locator("#login-form button[type=submit]").click()
                expect(page.locator("#send")).to_be_enabled()
                expect(page.locator("#planner-workspace")).to_be_visible()
                expect(page.locator("#planner-calendar .calendar-key")).to_contain_text("Task due")
                expect(page.locator("#planner-calendar #planner-add-event")).to_be_visible()
                page.locator("[data-view=events]").click()
                expect(page.locator("#events-panel")).to_be_visible()
                expect(page.locator("#assistant-panel")).to_be_hidden()
                expect(page.locator("#occasion-panel")).to_be_hidden()
                expect(page.locator("#birthday-sync-toggle")).to_be_hidden()
                page.locator("#calendar-sources-summary").click()
                page.locator("#birthday-sync-toggle").click()
                expect(page.locator("#birthday-sync-heading")).to_be_focused()
                expect(page.locator("#birthday-sync-heading")).to_be_in_viewport()
                expect(page.locator("#birthday-sync-toggle")).to_be_enabled()
                page.locator("#birthday-close-picker").click()
                expect(page.locator("#birthday-sync-toggle")).to_be_focused()
                page.locator("#event-add-birthday").click()
                expect(page.locator("#birthday-editor summary")).to_be_focused()
                form = page.locator("#birthday-form")
                recipient = "Sam" if viewport["width"] == 1440 else "Alex"
                form.locator("[name=recipient]").fill(recipient)
                form.locator("[name=birth_date]").fill("1987-01-20")
                form.locator("[name=preferences]").fill("Gardening")
                # A rejected save keeps the form and stable record identity for retry.
                page.route(
                    "**/api/events/birthdays/*",
                    lambda route: route.fulfill(
                        status=503, content_type="application/json", body='{"detail":"Try again"}'
                    ),
                    times=1,
                )
                form.locator("[type=submit]").click()
                expect(page.locator("#birthday-feedback")).to_contain_text(
                    "Your draft is still here"
                )
                expect(form.locator("[name=recipient]")).to_have_value(recipient)
                form.locator("[type=submit]").click()
                expect(page.locator("#birthdays")).to_contain_text(recipient)
                card = page.locator(".birthday-card").filter(
                    has=page.get_by_text(recipient, exact=True)
                )
                expect(card).to_contain_text("Age at celebration: 40 · Milestone birthday")
                expect(page.locator("#occasion-steps")).to_contain_text("Call or message")
                page.locator("[data-view=planner]").click()
                page.get_by_role("button", name="Agenda", exact=True).click()
                entry = page.locator("#calendar-day").get_by_role(
                    "button", name=f"{recipient}’s birthday", exact=True
                )
                expect(entry).to_be_visible()
                entry.click()
                expect(card).to_be_visible()
                expect(page.locator("#occasion-heading")).to_be_focused()
                expect(page.locator("#occasion-heading")).to_be_in_viewport()
                page.locator("[data-view=planner]").click()
                page.locator("[data-planner-tab=reminders]").click()
                expect(page.locator("#planner-lists")).to_contain_text(
                    f"Call or message: {recipient}"
                )
                page.locator("[data-view=events]").click()
                page.locator("#open-holiday-preferences").click()
                expect(page.locator("#holiday-preferences-heading")).to_be_focused()
                expect(page.locator("#holiday-preferences-heading")).to_be_in_viewport()
                new_year = page.locator(".holiday-option").filter(has_text="New Year’s Day")
                new_year.get_by_role("checkbox", name="Celebrate New Year’s Day").check()
                new_year.get_by_label("Give gifts", exact=True).check()
                new_year.get_by_label("Host a gathering", exact=True).check()
                new_year.get_by_label("Visit or attend", exact=True).check()
                page.get_by_role("button", name="Save holiday plans").click()
                expect(page.locator("#holiday-preferences")).to_be_hidden()
                page.locator("[data-view=planner]").click()
                page.locator("[data-planner-tab=calendar]").click()
                holiday = page.locator("#calendar-day").get_by_role(
                    "button", name="New Year’s Day", exact=True
                )
                expect(holiday).to_be_visible()
                expect(entry).to_be_visible()
                holiday.click()
                expect(page.locator("#holiday-plan")).to_contain_text("Host a gathering")
                expect(page.locator("#occasion-steps")).to_contain_text("Organise hosting")
                page.get_by_role("button", name="Edit holiday plan").click()
                new_year.get_by_label("Host a gathering", exact=True).uncheck()
                page.get_by_role("button", name="Save holiday plans").click()
                expect(page.locator("#occasion-steps")).not_to_contain_text("Organise hosting")
                expect(page.locator("#occasion-steps")).to_contain_text("Confirm visit plans")
                page.get_by_role("button", name="Back to birthdays").click()
                page.locator("[data-view=planner]").click()
                page.locator("[data-planner-tab=calendar]").click()
                page.get_by_role("button", name="Month", exact=True).click()
                expect(page.locator("#calendar-grid")).to_be_visible()
                page.locator("[data-view=events]").click()
                page.locator("#occasion-panel").scroll_into_view_if_needed()
                page.locator("#planning-settings > summary").click()
                for _ in range(2):
                    page.locator("#gift-idea-open").click()
                    expect(page.locator("#gift-idea-heading")).to_be_in_viewport()
                    expect(page.locator('#gift-idea-form [name="person"]')).to_be_focused()
                card.get_by_role("button", name="Gift ideas", exact=True).click()
                expect(page.locator("#gift-idea-panel")).to_be_visible()
                expect(page.locator("#gift-idea-form select option:checked")).to_have_text(
                    recipient
                )
                page.locator("#gift-idea-close").click()
                expect(page.locator("#gift-idea-open")).to_be_focused()
                card.get_by_role("button", name="Edit", exact=True).click()
                expect(page.locator("#birthday-editor summary")).to_be_focused()
                expect(page.locator("#birthday-editor summary")).to_be_in_viewport()
                expect(form.locator("[name=birth_date]")).to_have_value("1987-01-20")
                form.locator("[name=gift_status]").select_option("ready")
                form.locator("[type=submit]").click()
                expect(card).to_contain_text("ready")
                page.reload()
                expect(page.locator("#birthdays")).to_contain_text("ready")
                expect(page.locator("#events-panel")).to_be_visible()
                expect(page.locator("#occasion-panel")).to_be_hidden()
                page.locator("#planning-settings > summary").click()
                page.locator("#browse-birthday-plans").click()
                picker = page.locator("#occasion-picker")
                if picker.is_visible():
                    option = picker.locator("option").filter(has_text=recipient)
                    picker.select_option(value=option.get_attribute("value"))
                expect(card).to_be_visible()
                page.locator("#people-setup").click()
                expect(page.locator("#people-heading")).to_be_focused()
                expect(page.locator("#people-heading")).to_be_in_viewport()
                expect(
                    page.locator("#people-panel").get_by_label("Birthday card", exact=True)
                ).not_to_be_checked()
                page.locator("#people-next").click()
                expect(page.locator("#people-heading")).to_be_focused()
                expect(page.locator("#people-heading")).to_be_in_viewport()
                expect(page.locator("#people-fields")).to_contain_text(recipient)
                if viewport["width"] == 1440:
                    person = page.locator("#people-fields .person-default").filter(
                        has_text=recipient
                    )
                    person.get_by_label("Use my usual defaults").uncheck()
                    person.get_by_label("Gift budget (AUD)").fill("83")
                    response = page.request.post(
                        "http://localhost:8013/api/events/people",
                        headers={"Origin": "http://localhost:8013"},
                        data={
                            "conversation_id": page.evaluate("conversation"),
                            "person_id": str(uuid4()),
                            "name": "Newly synced person",
                        },
                    )
                    assert response.ok, response.text()
                    page.evaluate("refresh()")
                    expect(page.locator("#people-fields")).to_contain_text("Newly synced person")
                    expect(person.get_by_label("Gift budget (AUD)")).to_have_value("83")
                page.locator("#people-next").click()
                page.locator("#people-next").click()
                expect(page.locator("#people-panel")).to_be_hidden()
                for _ in range(2):
                    page.locator("#assistant-toggle").click()
                    expect(page.locator("#assistant-panel")).to_be_visible()
                    expect(page.locator("#chat-heading")).to_be_focused()
                    expect(page.locator("#chat-heading")).to_be_in_viewport()
                expect(page.locator("#events-panel")).to_be_visible()
                page.locator("#assistant-close").click()
                page.locator("#bulk-editor > summary").click()
                page.locator("#bulk-form [name=budget]").fill("45")
                page.locator("#bulk-form button[type=submit]").click()
                expect(page.locator("#assistant-previews")).to_contain_text("Review")
                page.locator("#assistant-previews summary").click()
                page.get_by_role("button", name="Apply these changes", exact=True).click()
                expect(page.locator("#assistant-receipt")).to_contain_text("Updated")
                page.locator("#assistant-receipt").get_by_role("button", name="Undo").click()
                expect(page.locator("#assistant-receipt")).to_contain_text("restored")
                page.locator("#assistant-close").click()
                page.locator("[data-view=planner]").click()
                page.locator("[data-planner-tab=tasks]").click()
                page.locator("#planner-lists").get_by_role("button", name="Add task").click()
                dialog = page.locator("#planner-dialog")
                dialog.get_by_label("Task", exact=True).fill("Book a birthday lunch")
                dialog.get_by_label("Reminder", exact=True).select_option("custom")
                dialog.get_by_label("First reminder · Australia/Sydney", exact=True).fill(
                    (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
                )
                dialog.get_by_role("button", name="Save task").click()
                expect(page.locator("#planner-lists")).to_contain_text("Book a birthday lunch")
                expect(dialog).to_be_hidden()
                for category in ("meals", "shopping", "stock"):
                    page.locator(f"[data-view={category}]").click()
                    expect(page.locator("#future-panel")).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.locator("[data-view=assistant]").click()
                page.locator("#message-input").fill("A draft to keep")
                page.locator("[data-view=events]").click()
                page.locator("[data-view=assistant]").click()
                expect(page.locator("#message-input")).to_have_value("A draft to keep")
                page.locator("[data-view=settings]").click()
                expect(page.locator("#notification-panel")).to_be_visible()
                expect(page.locator("#setup-panel")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.locator("[data-view=events]").click()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                page.screenshot(
                    path=str(output / f"events-{viewport['width']}.png"), full_page=True
                )
                page.locator("[data-view=planner]").click()
                page.locator("[data-planner-tab=tasks]").click()
                task = page.locator("#planner-lists .planner-panel > .planner-task-row").filter(
                    has_text="Book a birthday lunch"
                ).last
                task.get_by_role("button", name="Open task").click()
                dialog.get_by_role("button", name="Mark done").click()
                expect(dialog).to_contain_text("No upcoming reminders.")
                dialog.get_by_role("button", name="Close").click()
                page.locator("[data-planner-tab=reminders]").click()
                expect(page.locator("#planner-lists")).not_to_contain_text("Book a birthday lunch")
                page.locator("[data-view=assistant]").click()
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(
                    path=str(output / f"assistant-{viewport['width']}.png"), full_page=True
                )
                context.close()
            browser.close()
        print(
            "PASS: desktop/mobile birthday creation, editing, completion, reload; "
            "holiday planning and shared calendar, direct reminders, failed-save retry, "
            "category navigation, draft retention; "
            "no JS errors or horizontal overflow. Screenshots: .local/screenshots/categories/"
        )
    finally:
        process.terminate()
        process.wait(timeout=10)
