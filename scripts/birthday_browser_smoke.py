"""Exercise Events and Planner with an isolated database and fixture Google birthdays."""

import os
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from mental_loader.accounts import provision_account
from mental_loader.storage import Household, IntegrationConnection, database, digest

ORIGIN = "http://localhost:8013"
SERVER = """
from datetime import timedelta
from zoneinfo import ZoneInfo

import uvicorn

from mental_loader import birthday_sync
from mental_loader.app import create_app
from mental_loader.storage import now


def fixture_calendar(*args, **kwargs):
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    return [
        {
            "id": name,
            "summary": name,
            "eventType": "birthday",
            "start": {"date": (today + timedelta(days=days)).isoformat()},
        }
        for name, days in [("Avery", 14), ("Robin", 20)]
    ]


birthday_sync.calendar_events = fixture_calendar
uvicorn.run(create_app(), port=8013, access_log=False)
"""


def exercise(page, code):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(ORIGIN)
    if page.locator("#access-code").is_hidden():
        page.get_by_role("button", name="Use an access code").click()
    page.locator("#access-code").fill(code)
    page.locator("#login-form button[type=submit]").click()
    expect(page.locator("#send")).to_be_enabled()

    events = page.locator("[data-view=events]")
    page.locator("#appointment-manage").click()
    page.locator("#planner-manage-birthdays").click()
    expect(page.locator("#birthday-source-heading")).to_be_focused()

    page.locator("#birthday-sync-toggle").click()
    expect(page.locator("#birthday-sync-heading")).to_be_focused()
    imported = page.locator("#birthday-sync-people").get_by_role("checkbox", name="Avery")
    expect(imported).not_to_be_checked()
    imported.check()
    page.locator("#birthday-import-edit-defaults").click()
    defaults = page.locator("#people-panel")
    defaults.get_by_label("Gift budget (AUD)").fill("60")
    defaults.get_by_label("Call or message reminder timing").select_option("3")
    defaults.get_by_label("Birthday card", exact=True).check()
    defaults.get_by_role("button", name="Save household defaults").click()
    expect(imported).to_be_checked()
    page.locator("#birthday-review-selection").click()
    expect(page.locator("#birthday-import-summary")).to_contain_text("Avery")
    expect(page.locator("#birthday-import-summary")).not_to_contain_text("Robin")
    expect(page.locator("#birthday-import-summary")).to_contain_text("AUD 60")
    page.locator("#birthday-save-selection").click()
    expect(page.locator("#birthday-import-done-heading")).to_have_text("1 birthday imported")
    page.locator("#birthday-import-timezones").click()
    bulk = page.locator("#bulk-form")
    expect(bulk.get_by_label("Avery", exact=True)).not_to_be_checked()
    expect(bulk.get_by_label("Robin", exact=True)).to_have_count(0)
    bulk.get_by_label("Avery", exact=True).check()
    bulk.get_by_label("Birthday time zone").select_option("Europe/London")
    bulk.get_by_role("button", name="Review changes").click()
    expect(page.locator("#bulk-review-changes")).to_contain_text("Use my time zone → London")
    page.locator("#bulk-apply").click()
    expect(page.locator("#bulk-timezone-receipt")).to_contain_text("Time zone updated for 1 person")
    page.locator("#bulk-people").get_by_role("button", name="Reminder for Avery").click()
    reminder = page.locator("#birthday-heads-up")
    expect(reminder.get_by_label("Birthday time zone")).to_have_value("Europe/London")
    expect(reminder.get_by_label("Notify me")).to_have_value("off")
    reminder.get_by_label("Notify me").select_option("on")
    expect(reminder.locator("#birthday-heads-up-delivery")).to_contain_text("London for them")
    reminder.get_by_role("button", name="Save notification").click()
    expect(reminder.locator("#birthday-heads-up-status")).to_contain_text(
        "Private notification saved"
    )
    reminder.get_by_label("Notify me").select_option("before")
    reminder.get_by_label("Days before", exact=True).fill("2")
    expect(reminder.locator("#birthday-heads-up-delivery")).to_contain_text("London for them")
    page.locator("#events-back").click()
    expect(page.locator("#bulk-import-filter")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#events-back").click()
    page.locator("#birthday-view-in-planner").click()
    agenda = page.locator("#calendar-day")
    avery = agenda.get_by_role("button", name="Avery’s birthday", exact=True)
    avery.click()
    expect(page.locator("#birthdays")).to_contain_text("AUD 60")
    expect(page.locator("#occasion-steps")).to_contain_text("Send a birthday card")
    expect(page.locator("#occasion-steps")).to_contain_text("Call or message")
    expect(page.locator("#birthday-heads-up")).to_be_visible()
    page.locator("#occasion-back-planner").click()
    expect(avery).to_be_focused()

    events.click()
    page.locator("#birthday-manage-sync").click()
    page.locator("#birthday-sync-now").click()
    expect(page.locator("#notice")).to_contain_text("Calendar resynced.")
    page.locator("#birthday-pause-sync").click()
    expect(page.locator("#birthday-resume-sync")).to_be_visible()
    page.locator("#birthday-resume-sync").click()
    expect(imported).to_be_checked()
    page.locator("#events-back").click()

    page.locator("#event-add-birthday").click()
    expect(page.locator("#birthday-editor-heading")).to_be_focused()
    manual = page.locator("#birthday-form")
    manual.get_by_label("Name", exact=True).fill("Jamie")
    manual.get_by_label("Date of birth").fill("1987-01-20")
    page.route(
        "**/api/events/birthdays/*",
        lambda route: route.fulfill(
            status=503, content_type="application/json", body='{"detail":"Try again"}'
        ),
        times=1,
    )
    manual.get_by_role("button", name="Add birthday").click()
    expect(page.locator("#birthday-feedback")).to_contain_text("Try again")
    expect(manual.get_by_label("Name", exact=True)).to_have_value("Jamie")
    manual.get_by_role("button", name="Add birthday").click()
    jamie = agenda.get_by_role("button", name="Jamie’s birthday", exact=True)
    jamie.click()
    birthday = page.locator("#birthdays")
    birthday.get_by_label("Notes for this birthday").fill("Already wrapped")
    birthday.get_by_label("Gift progress").select_option("ready")
    birthday.get_by_role("button", name="Save progress").click()
    expect(page.locator("#notice")).to_contain_text("Birthday progress saved.")
    birthday.get_by_role("button", name="Change birthday settings").click()
    expect(page.locator("#events-person option:checked")).to_have_text("Jamie")
    person = page.locator("#events-people")
    person.get_by_label("Birthday settings").select_option("custom")
    person.get_by_label("Gift budget (AUD)").fill("85")
    person.get_by_label("Birthday card", exact=True).uncheck()
    person.get_by_role("button", name="Save birthday settings").click()
    expect(page.locator("#notice")).to_contain_text("Planner updated")
    page.locator("#events-back").click()
    expect(birthday).to_contain_text("AUD 85")
    expect(birthday.get_by_label("Gift progress")).to_have_value("ready")
    expect(birthday.get_by_label("Notes for this birthday")).to_have_value("Already wrapped")
    birthday.get_by_role("button", name="Gift ideas", exact=True).click()
    expect(page.locator("#gift-idea-heading")).to_be_focused()
    page.locator("#gift-idea-form").get_by_label("New idea").fill("Bookshop voucher")
    page.get_by_role("button", name="Save gift idea").click()
    expect(page.locator("#saved-ideas")).to_contain_text("Bookshop voucher")
    page.locator("#events-back").click()
    page.locator("#occasion-back-planner").click()
    expect(jamie).to_be_focused()

    events.click()
    page.locator("#planner-bulk-gifts").click()
    bulk.get_by_label("Search names").fill("Av")
    bulk.get_by_label("Avery", exact=True).check()
    bulk.get_by_label("Search names").fill("Jam")
    bulk.get_by_label("Jamie", exact=True).check()
    bulk.get_by_text("Change birthday tasks", exact=True).click()
    card = bulk.get_by_label("Birthday card", exact=True)
    assert card.evaluate("(input) => input.indeterminate")
    expect(bulk.get_by_role("button", name="Review changes")).to_be_disabled()
    bulk.get_by_label("Call or message", exact=True).uncheck()
    bulk.get_by_label("Cake or treats", exact=True).check()
    bulk.get_by_role("button", name="Review changes").click()
    review = page.locator("#bulk-review-changes")
    expect(review).to_contain_text("Avery")
    expect(review).to_contain_text("Jamie")
    expect(review).to_contain_text("Call or message · Included → Skipped")
    expect(review).not_to_contain_text("Birthday card")
    page.locator("#bulk-back").click()
    expect(bulk.get_by_label("Cake or treats")).to_be_checked()
    bulk.get_by_role("button", name="Review changes").click()
    page.locator("#bulk-apply").click()
    expect(page.locator("#notice")).to_contain_text("updated for 2 people")
    expect(page.locator("#assistant-panel")).to_be_hidden()

    page.locator("#people-setup").click()
    defaults.get_by_label("Gift reminder timing", exact=True).select_option("14")
    defaults.get_by_label("Gift budget (AUD)").fill("65")
    defaults.get_by_role("button", name="Save household defaults").click()
    expect(page.locator("[data-planner-tab=reminders]")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#planner-lists")).to_contain_text("Gift budget AUD 65")
    events.click()

    page.locator("#events-open-people").click()
    page.locator("#events-person").select_option(label="Avery")
    person.get_by_role("button", name="View birthday in Planner").click()
    avery.click()
    expect(page.locator("#occasion-steps")).to_contain_text("Arrange a birthday cake")
    expect(page.locator("#occasion-steps")).to_contain_text("Send a birthday card")
    expect(page.locator("#occasion-steps")).not_to_contain_text("Call or message")
    page.get_by_role("button", name="Add linked task").click()
    expect(page.locator("#planner-dialog")).to_be_visible()
    page.locator("#planner-close").click()
    page.locator("#occasion-back-planner").click()

    page.locator("[data-view=settings]").click()
    page.locator("#settings-manage-birthdays").click()
    expect(page.locator("#birthday-source-heading")).to_be_focused()
    page.locator("#open-holiday-preferences").click()
    expect(page.locator("#holiday-preferences-heading")).to_be_focused()
    page.locator("#holiday-options").get_by_role("button", name="New Year’s Day").click()
    page.get_by_role("checkbox", name="I celebrate this").check()
    page.get_by_role("button", name="Save holidays").click()
    expect(page.locator("#holiday-summary")).to_contain_text("New Year’s Day")
    page.reload()
    expect(page.locator("#events-open-people")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors


def main():
    with tempfile.TemporaryDirectory() as temporary:
        url = f"sqlite:///{temporary}/browser.db"
        engine, sessions = database(url)
        codes = []
        with sessions.begin() as db:
            for width in (1440, 390, 320):
                household = Household(name="Birthday test", access_hash=digest(str(uuid4())))
                db.add(household)
                db.flush()
                user, code = provision_account(db, household.id, "Birthday test owner", "owner")
                db.flush()
                db.add(
                    IntegrationConnection(
                        household_id=household.id,
                        user_id=user.id,
                        provider="google-calendar",
                        encrypted_credentials="fixture",
                    )
                )
                codes.append((width, code))
        engine.dispose()
        env = {
            **os.environ,
            "DATABASE_URL": url,
            "PUBLIC_ORIGIN": ORIGIN,
            "PYTHONPATH": str(Path.cwd() / "src"),
            "AI_ENABLED": "false",
        }
        process = subprocess.Popen([os.sys.executable, "-c", SERVER], env=env)
        try:
            for _ in range(50):
                try:
                    if httpx.get(ORIGIN + "/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError("Isolated browser fixture did not start")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    executable_path="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                    headless=True,
                )
                for width, code in codes:
                    page = browser.new_page(viewport={"width": width, "height": 920})
                    page.set_default_timeout(6000)
                    exercise(page, code)
                    page.context.close()
                    print(f"PASS: Events and Planner birthday flows at {width}px", flush=True)
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
