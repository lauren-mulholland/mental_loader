"""Verify the approved calendar handoffs against an isolated app and simulated Google."""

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

ORIGIN = "http://localhost:8016"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
MOCK_GOOGLE = """
from datetime import timedelta
import uvicorn
from mental_loader import birthday_sync, integrations
from mental_loader.app import create_app
from mental_loader.storage import now

birthday_sync.calendar_events = lambda *args, **kwargs: [{
    "id": "birthday-instance", "recurringEventId": "alex", "eventType": "birthday",
    "summary": "Alex", "start": {"date": (now() + timedelta(days=20)).date().isoformat()},
}]
integrations.appointment_calendars = lambda *args: [{
    "id": "primary", "name": "Personal calendar", "primary": True,
}, {
    "id": "work", "name": "Work, travel and longer calendar names stay beside the checkbox",
    "primary": False,
}]
integrations.appointment_events = lambda *args: []
uvicorn.run(create_app(start_worker=False), port=8016, access_log=False)
"""


def open_settings(page):
    more = page.locator("#mobile-more-button")
    if more.is_visible():
        more.click()
    page.locator("[data-view=settings]").click()


def check_handoffs(page, code, width):
    page.set_default_timeout(7000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(ORIGIN)
    if page.locator("#access-code").is_hidden():
        page.get_by_role("button", name="Use an access code").click()
    page.locator("#access-code").fill(code)
    page.locator("#login-form button[type=submit]").click()
    expect(page.locator("#send")).to_be_enabled()
    open_settings(page)
    expect(page.locator("#calendar-status")).to_contain_text("Google connected")
    expect(page.locator("#settings-birthday-status")).to_contain_text("Ready to review")
    page.locator("#manage-calendar").click()
    picker = page.locator("#appointment-sources")
    expect(picker.get_by_role("heading", name="Choose Google calendars")).to_be_visible()
    short = picker.get_by_label("Personal calendar", exact=False)
    short.check()
    row = short.locator("..")
    box = short.bounding_box()
    name = row.locator(".appointment-calendar-name").bounding_box()
    assert box["x"] + box["width"] <= name["x"]
    assert box["y"] < name["y"] + name["height"] and name["y"] < box["y"] + box["height"]
    picker.get_by_role("button", name="Sync selected calendars").click()
    expect(picker.locator("#appointment-source-feedback")).to_contain_text("Synced")
    picker.get_by_role("button", name="Manage birthdays").click()
    expect(page.locator("#birthday-source-heading")).to_be_focused()

    # The callback uses the same Events draft shown after real Google consent.
    page.evaluate("""() => sessionStorage.setItem('mental-loader-google-calendar-return',
      JSON.stringify({view: 'events', conversation, household: me.household_id}))""")
    page.goto(ORIGIN + "/?google_calendar=connected")
    expect(page.locator("#birthday-sync-heading")).to_be_focused()
    page.locator("#birthday-import-edit-defaults").click()
    defaults = page.locator("#people-panel")
    defaults.get_by_label("Gift budget (AUD)").fill("25")
    defaults.get_by_role("button", name="Save household defaults").click()
    expect(page.locator("#birthday-sync-heading")).to_be_focused()
    alex = page.locator("#birthday-sync-people").get_by_label("Alex", exact=False)
    expect(alex).not_to_be_checked()
    alex.check()
    page.locator("#birthday-review-selection").click()
    expect(page.locator("#birthday-import-summary")).to_contain_text("AUD 25")
    expect(page.locator("#birthday-import-summary")).to_contain_text(
        "Off for newly imported people"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
    page.get_by_role("button", name="Import 1 birthday").click()
    page.locator("#birthday-import-done").click()
    page.get_by_role("button", name="View birthdays in Planner").click()
    expect(page.locator("#calendar-view")).to_have_attribute("aria-pressed", "true")
    month = page.locator("#calendar-month").inner_text()
    birthday = page.locator("#calendar-day").get_by_role("button", name="Alex’s birthday")
    birthday.click()
    expect(page.locator("#occasion-heading")).to_be_focused()
    advance = page.get_by_label("Notify me")
    expect(advance).to_be_enabled()
    expect(advance).to_have_value("off")
    advance.select_option("before")
    page.get_by_label("Days before", exact=True).fill("10")
    page.get_by_role("button", name="Save notification").click()
    expect(page.locator("#birthday-heads-up-status")).to_have_text("Private notification saved.")
    page.get_by_role("button", name="Preview notification").click()
    expect(page.locator("#birthday-notification-preview-heading")).to_be_focused()
    page.get_by_role("button", name="Dismiss", exact=True).click()
    page.get_by_role("button", name="Back to Planner").click()
    expect(birthday).to_be_focused()
    expect(page.locator("#calendar-month")).to_have_text(month)
    expect(page.locator("#calendar-view")).to_have_attribute("aria-pressed", "true")
    page.locator("#calendar-month-view").click()
    selected_date = page.locator('.calendar-cell[aria-pressed="true"]').get_attribute("aria-label")
    birthday.click()
    page.get_by_role("button", name="Back to Planner").click()
    expect(page.locator("#calendar-month-view")).to_have_attribute("aria-pressed", "true")
    expect(page.locator('.calendar-cell[aria-pressed="true"]')).to_have_attribute(
        "aria-label", selected_date
    )
    for tab in ("tasks", "reminders"):
        page.locator(f"[data-planner-tab={tab}]").click()
        expect(page.locator("#planner-lists")).not_to_contain_text("Upcoming birthday")
        expect(page.locator("#planner-lists")).to_contain_text("Call or message")
    birthday_id = page.request.get(ORIGIN + "/api/birthdays").json()[0]["id"]
    page.goto(ORIGIN + "/?view=events&birthday=" + birthday_id)
    expect(page.locator("#occasion-heading")).to_be_focused()
    expect(page.get_by_label("Days before", exact=True)).to_have_value("10")
    open_settings(page)
    expect(page.locator("#settings-private-calendar-status")).to_contain_text("1 calendar syncing")
    expect(page.locator("#settings-birthday-status")).to_contain_text("1 synced")
    page.locator("#settings-manage-birthdays").click()
    expect(page.locator("#birthday-source-heading")).to_be_focused()
    page.locator("#people-setup").click()
    page.locator("#people-fields").get_by_label("Gift budget (AUD)").fill("30")
    defaults.get_by_role("button", name="Save household defaults").click()
    expect(page.locator("[data-planner-tab=reminders]")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#planner-lists")).to_contain_text("Gift budget AUD 30")
    page.locator("[data-view=events]").click()
    expect(page.locator("#birthday-defaults-summary")).to_contain_text("AUD 30")
    assert page.request.get(ORIGIN + "/api/birthdays").json()[0]["budget"] == "30"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
    assert not errors, errors


def check_planner_layout(page, width):
    page.locator("[data-view=planner]:visible").click()
    page.locator("[data-planner-tab=calendar]").click()
    month = page.locator("#calendar-month")
    page.locator("#calendar-today").click()
    current_month = month.inner_text()
    page.locator("#calendar-next").click()
    assert month.inner_text() != current_month
    page.locator("#calendar-prev").click()
    expect(month).to_have_text(current_month)
    page.locator("#calendar-month-view").click()
    expect(page.locator("#calendar-grid")).to_be_visible()
    page.locator("#calendar-view").click()
    expect(page.locator("#calendar-view")).to_have_attribute("aria-pressed", "true")
    if width < 500:
        sources = page.locator("#appointment-manage").bounding_box()
        add = page.locator("#planner-add-event").bounding_box()
        assert sources["y"] == add["y"] and sources["x"] + sources["width"] <= add["x"]
        for selector in ("#calendar-prev", "#calendar-next", "#calendar-today"):
            box = page.locator(selector).bounding_box()
            assert min(box["width"], box["height"]) >= 44, (width, selector, box)
    page.locator("#planner-add-event").click()
    expect(page.locator("#planner-dialog")).to_be_visible()
    page.locator("#planner-close").click()

    page.evaluate("""async () => {
      const today = inHouseholdDay();
      const add = (title, due, reminder) => api('/api/planner/tasks', {
        method: 'PUT',
        body: JSON.stringify({
          id: crypto.randomUUID(), conversation_id: conversation, section: 'home', title,
          due_on: due === null ? null : plannerShift(today, due),
          reminder_mode: reminder ? 'custom' : 'none',
          schedule: reminder
            ? {first_at: plannerShift(today, reminder) + 'T09:00', repeat: 'once'}
            : null,
        }),
      });
      await add('Return library books', -2);
      await add('Prepare birthday gift', 40, 7);
      await add('Book a dentist appointment', null);
      await add('Service the car', 8);
      await add('Renew home insurance (family plan)', 368);
      await loadPlanner();
    }""")
    page.locator("[data-planner-tab=tasks]").click()
    tasks = page.locator("#planner-lists")
    expect(tasks.get_by_role("heading", name="Today & overdue")).to_be_visible()
    expect(tasks.get_by_role("heading", name="Next 7 days")).to_be_visible()
    expect(tasks.get_by_role("heading", name="No date")).to_be_visible()
    overdue = tasks.get_by_role("button", name="Return library books")
    expect(overdue).to_contain_text("Overdue ")
    expect(tasks.get_by_role("button", name="Prepare birthday gift")).to_contain_text("Reminder")
    later = tasks.locator('[data-task-group="later"]')
    expect(later.locator("summary").first).to_be_visible()
    expect(later.get_by_text("Service the car")).to_be_hidden()
    home = tasks.get_by_text("Renew home insurance (family plan)", exact=True)
    expect(home).to_be_hidden()
    later.locator("summary").first.click()
    expect(home).to_be_hidden()
    group = later.locator("details").filter(
        has=page.get_by_text("Renew home insurance (family plan)", exact=True)
    )
    group.locator("summary").click()
    expect(home).to_be_visible()
    home.click()
    expect(page.locator("#planner-dialog-title")).to_have_text("Renew home insurance (family plan)")
    page.get_by_role("button", name="Mark done", exact=True).click()
    expect(page.locator("#planner-dialog")).to_contain_text("Done")
    page.locator("#planner-close").click()
    history = tasks.locator('[data-task-group="history"]')
    history.locator("summary").click()
    expect(history.get_by_text("Renew home insurance (family plan)", exact=True)).to_be_visible()
    tasks.get_by_label("List", exact=True).select_option(label="Events")
    expect(tasks.get_by_text("Return library books", exact=True)).to_have_count(0)
    birthday = tasks.get_by_text("Call or message", exact=False).first
    expect(birthday).not_to_contain_text("(")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as temporary:
        url = f"sqlite:///{temporary}/browser.db"
        engine, sessions = database(url)
        codes = []
        with sessions.begin() as db:
            for width in (1440, 390, 320):
                household = Household(
                    name=f"Calendar fixture {width}", access_hash=digest(str(uuid4()))
                )
                db.add(household)
                db.flush()
                user, code = provision_account(db, household.id, "Owner", "owner")
                db.flush()
                codes.append((width, code))
                db.add(
                    IntegrationConnection(
                        household_id=household.id,
                        user_id=user.id,
                        provider="google-calendar",
                        encrypted_credentials="fixture",
                    )
                )
        engine.dispose()
        env = {
            **os.environ,
            "DATABASE_URL": url,
            "PUBLIC_ORIGIN": ORIGIN,
            "PYTHONPATH": str(root / "src"),
            "AI_ENABLED": "false",
        }
        with subprocess.Popen([os.sys.executable, "-c", MOCK_GOOGLE], cwd=root, env=env) as server:
            try:
                for _ in range(50):
                    try:
                        if httpx.get(ORIGIN + "/health").is_success:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Calendar fixture did not start")
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=CHROME)
                    for width, code in codes:
                        page = browser.new_page(
                            viewport={"width": width, "height": 900},
                            has_touch=width < 500,
                            is_mobile=width < 500,
                        )
                        check_handoffs(page, code, width)
                        check_planner_layout(page, width)
                        page.close()
                        print(f"PASS at {width}px: calendar handoffs, birthdays and Planner")
            finally:
                server.terminate()


if __name__ == "__main__":
    main()
