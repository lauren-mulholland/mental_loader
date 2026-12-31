from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from test_accounts import account
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.planner import next_occurrence
from mental_loader.storage import (
    AppointmentAccount,
    Delivery,
    IntegrationConnection,
    Message,
    PlannerOccurrence,
    PlannerTask,
    PushSubscription,
    digest,
    now,
)
from mental_loader.worker import deliver_pending, enqueue_due

ZONE = ZoneInfo("Australia/Sydney")


def create_task(client, chat, **fields):
    return client.put(
        "/api/planner/tasks",
        json={"id": str(uuid4()), "conversation_id": chat, "title": "Get organized", **fields},
    )


def open_chat(client):
    response = client.post("/api/conversations")
    assert response.status_code == 200
    return response.json()["id"]


def test_deadlines_list_defaults_checklist_and_person_links(context):
    _, client, households, _ = context
    sign_in(client, households[0][1])
    chat = open_chat(client)
    person = str(uuid4())
    assert (
        client.post(
            "/api/events/people",
            json={"conversation_id": chat, "person_id": person, "name": "Alex"},
        ).status_code
        == 200
    )
    day = now().astimezone(ZONE).date() + timedelta(days=14)
    response = client.put(
        "/api/planner/lists",
        json={
            "conversation_id": chat,
            "section": "shopping",
            "name": "Groceries",
            "defaults": {"anchor": "due", "offset": 3, "time": "11:00", "repeat": "weekly"},
        },
    )
    assert response.status_code == 200, response.text
    task_list = response.json()
    response = create_task(
        client,
        chat,
        section="shopping",
        list_id=task_list["id"],
        due_on=day.isoformat(),
        person_id=person,
        reminder_mode="default",
    )
    assert response.status_code == 200, response.text
    task = response.json()
    assert task["person_id"] == person and task["due_on"] == day.isoformat()
    assert task["reminders"][0]["first_at"] == (day - timedelta(days=3)).isoformat() + "T11:00:00"
    path = f"/api/planner/tasks/{task['id']}"
    step = str(uuid4())
    assert client.put(
        path + "/checklist", json={"id": step, "title": "Find a gift", "person_id": person}
    ).is_success
    child = create_task(
        client,
        chat,
        section="shopping",
        list_id=task_list["id"],
        title="Find a gift",
        parent_id=task["id"],
        step_id=step,
    )
    assert child.is_success, child.text
    assert client.post(
        f"/api/planner/tasks/{child.json()['id']}/status", json={"status": "done"}
    ).is_success
    task = next(
        item for item in client.get("/api/planner").json()["tasks"] if item["id"] == task["id"]
    )
    assert task["status"] == "open"
    assert task["checklist"][0]["done"] is True
    assert client.post(path + "/status", json={"status": "done"}).is_success


def test_repeated_snoozed_delivery_is_claimed_once_and_stops(context):
    app, client, households, settings = context
    sign_in(client, households[0][1])
    chat = open_chat(client)
    endpoint = "https://fcm.googleapis.com/synthetic-planner"
    with app.state.sessions.begin() as db:
        db.add(
            PushSubscription(
                household_id=households[0][0],
                endpoint_hash=digest(endpoint),
                subscription={"endpoint": endpoint},
            )
        )
    first = (now().astimezone(ZONE) + timedelta(days=2)).replace(second=0, microsecond=0)
    response = create_task(
        client,
        chat,
        title="Buy gift",
        reminder_mode="custom",
        schedule={"first_at": first.replace(tzinfo=None).isoformat(), "repeat": "weekly"},
    )
    assert response.is_success, response.text
    task = response.json()
    path = f"/api/planner/tasks/{task['id']}"
    reminder = task["reminders"][0]
    action = path + f"/reminders/{reminder['id']}/action"
    snoozed = first + timedelta(days=9)
    assert client.post(action, json={"action": "snooze", "until": snoozed.isoformat()}).is_success
    for instant in [first, snoozed, snoozed]:
        enqueue_due(app.state.sessions, instant.astimezone(UTC), household_id=households[0][0])
    with app.state.sessions() as db:
        occurrences = list(db.scalars(select(PlannerOccurrence)))
        assert len(occurrences) == 1
        dispatch_id = occurrences[0].task_id
        assert list(db.scalars(select(Message.content))) == ["Reminder: Buy gift"]
    assert client.get("/api/planner/notifications/" + dispatch_id).json() == {"id": task["id"]}
    board = client.get("/api/planner").json()
    assert date_at(board["tasks"][0]["reminders"][0]["next_at"]) == first + timedelta(days=14)
    assert client.get("/api/tasks").json() == []
    assert client.post(action, json={"action": "stop"}).is_success
    with app.state.sessions() as db:
        delivery = db.scalar(select(Delivery).where(Delivery.task_id == dispatch_id))
        assert delivery.status == "cancelled"
    sent = []

    def sender(*args):
        sent.append(args)
        return "sent"

    deliver_pending(app.state.sessions, settings, sender=sender, clock=snoozed)
    assert not sent
    board = client.get("/api/planner").json()
    assert board["tasks"][0]["status"] == "open"
    assert board["tasks"][0]["reminders"][0]["next_at"] is None
    assert client.post(path + "/status", json={"status": "cancelled"}).is_success
    enqueue_due(app.state.sessions, (snoozed + timedelta(days=90)).astimezone(UTC))
    with app.state.sessions() as db:
        assert len(list(db.scalars(select(PlannerOccurrence)))) == 1


def date_at(value):
    return datetime.fromisoformat(value).astimezone(ZONE)


def test_monthly_schedule_keeps_wall_time_and_original_day():
    first = datetime(2027, 1, 31, 9, tzinfo=ZONE)
    february = next_occurrence(first, ZONE.key, "monthly", None, None, first)
    march = next_occurrence(first, ZONE.key, "monthly", None, None, february)
    april = next_occurrence(first, ZONE.key, "monthly", None, None, march)
    assert [value.astimezone(ZONE) for value in (february, march, april)] == [
        datetime(2027, 2, 28, 9, tzinfo=ZONE),
        datetime(2027, 3, 31, 9, tzinfo=ZONE),
        datetime(2027, 4, 30, 9, tzinfo=ZONE),
    ]


def test_care_tasks_are_encrypted_scoped_and_cancelled_on_profile_removal(secured):
    app, client, households, _ = secured
    _, owner_code = account(app, households[0][0])
    _, member_code = account(app, households[0][0], "Member", "member")
    sign_in(client, owner_code)
    chat = open_chat(client)
    profile_id = str(uuid4())
    profile_path = "/api/care/profiles/" + profile_id
    response = client.put(
        profile_path,
        json={
            "name": "Me",
            "kind": "self",
            "country": "AU",
            "conditions": [
                {
                    "id": str(uuid4()),
                    "name": "Private issue",
                    "review_day": (now().astimezone(ZONE).date() + timedelta(days=5)).isoformat(),
                }
            ],
        },
    )
    assert response.is_success, response.text
    suggestion = response.json()["profiles"][0]["suggestions"][0]
    response = create_task(
        client,
        chat,
        title=suggestion["title"],
        section="care",
        profile_id=profile_id,
        care_suggestion_id=suggestion["id"],
        reminder_mode="default",
    )
    assert response.is_success, response.text
    task = response.json()
    assert task["private"] and task["profile_id"] == profile_id
    assert task["reminders"][0]["repeat"] == "monthly"
    assert client.get("/api/care").json()["profiles"][0]["suggestions"] == []
    with app.state.sessions() as db:
        assert "Private issue" not in db.get(PlannerTask, task["id"]).content
    sign_in(client, member_code)
    assert client.get("/api/planner").json()["tasks"] == []
    assert (
        client.post(f"/api/planner/tasks/{task['id']}/status", json={"status": "done"}).status_code
        == 404
    )
    sign_in(client, owner_code)
    assert client.delete(profile_path).is_success
    updated = client.get("/api/planner").json()["tasks"][0]
    assert updated["status"] == "cancelled"
    assert updated["reminders"][0]["next_at"] is None


def test_medication_tasks_match_current_supply_cycle(secured):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    chat = open_chat(client)
    profile_id = str(uuid4())
    endpoint = f"/api/care/profiles/{profile_id}"
    due = now().astimezone(ZONE).date() + timedelta(days=20)
    medication = {"id": str(uuid4()), "name": "Example", "supply_end_on": due.isoformat()}
    profile = {"kind": "self", "name": "Owner", "medications": [medication]}
    response = client.put(endpoint, json=profile)
    assert response.is_success, response.text

    def care():
        return client.get("/api/care").json()["profiles"][0]

    def task(title, **fields):
        response = create_task(
            client, chat, title=title, section="care", profile_id=profile_id, **fields
        )
        assert response.is_success, response.text
        return response.json()

    def finish(saved, status):
        response = client.post(f"/api/planner/tasks/{saved['id']}/status", json={"status": status})
        assert response.is_success, response.text

    (suggestion,) = care()["suggestions"]
    assert care()["medication_tasks"][medication["id"]]["suggestion_id"] == suggestion["id"]
    title = care()["medication_tasks"][medication["id"]]["title"]
    task(title, due_on=(due + timedelta(days=1)).isoformat())
    assert care()["suggestions"] == [suggestion]
    legacy = task(title, due_on=due.isoformat())
    assert care()["suggestions"] == []
    assert care()["medication_tasks"][medication["id"]]["task_id"] == legacy["id"]
    another = task(title, due_on=due.isoformat())
    assert care()["suggestions"] == [suggestion]
    finish(legacy, "cancelled")
    finish(another, "cancelled")

    linked = task(
        "Pick up prescription", due_on=due.isoformat(), care_suggestion_id=suggestion["id"]
    )
    assert care()["suggestions"] == []
    assert care()["medication_tasks"][medication["id"]]["task_id"] == linked["id"]
    conflict = create_task(
        client, chat, section="care", profile_id=profile_id, care_suggestion_id=suggestion["id"]
    )
    assert conflict.status_code == 409
    finish(linked, "cancelled")
    assert care()["suggestions"] == [suggestion]

    linked = task(title, care_suggestion_id=suggestion["id"])
    finish(linked, "done")
    assert care()["suggestions"] == []
    assert "task_id" not in care()["medication_tasks"][medication["id"]]
    medication["supply_end_on"] = (due + timedelta(days=30)).isoformat()
    medication["repeats_remaining"] = 0
    assert client.put(endpoint, json=profile).is_success
    (renewal,) = care()["suggestions"]
    assert renewal["id"] != suggestion["id"]
    saved = task("Book prescription renewal", care_suggestion_id=renewal["id"])
    assert care()["medication_tasks"][medication["id"]]["task_id"] == saved["id"]
    assert care()["suggestions"] == []


def test_appointment_followups_create_and_complete_private_tasks(secured):
    app, client, households, _ = secured
    user_id, code = account(app, households[0][0])
    sign_in(client, code)
    chat = open_chat(client)
    clock = now().astimezone(ZONE)
    latest = clock + timedelta(days=12)

    def imported(identifier, title, starts):
        return {
            "id": identifier,
            "title": title,
            "day": starts.date().isoformat(),
            "starts_at": starts.isoformat(),
            "ends_at": (starts + timedelta(hours=1)).isoformat(),
            "all_day": False,
            "location": "",
        }

    with app.state.sessions.begin() as db:
        db.add(
            IntegrationConnection(
                household_id=households[0][0],
                user_id=user_id,
                provider="google-calendar",
                encrypted_credentials="synthetic",
            )
        )
        db.add(
            AppointmentAccount(
                household_id=households[0][0],
                user_id=user_id,
                data={
                    "calendar": {"id": "test", "name": "Family appointments"},
                    "events": [
                        imported("vet", "Vet visit", clock - timedelta(days=2)),
                        imported("dentist", "Dental check", latest),
                    ],
                },
            )
        )

    booking = create_task(client, chat, title="Book dental check", section="care")
    assert booking.is_success, booking.text
    suggestions = client.get("/api/appointments").json()["suggestions"]
    items = {item["kind"]: item["id"] for item in suggestions}
    recheck = create_task(
        client,
        chat,
        title="Book vet recheck",
        section="care",
        reminder_mode="custom",
        appointment_suggestion_id=items["recheck"],
        recheck_month=latest.date().isoformat()[:7],
        schedule={"first_at": latest.replace(tzinfo=None).isoformat(), "repeat": "once"},
    )
    assert recheck.is_success, recheck.text
    assert recheck.json()["private"]
    assert client.post(
        "/api/appointments/suggestions/" + items["booking"],
        json={"action": "confirm"},
    ).is_success
    tasks = {item["id"]: item for item in client.get("/api/planner").json()["tasks"]}
    assert tasks[booking.json()["id"]]["status"] == "done"
    assert tasks[recheck.json()["id"]]["status"] == "open"
    assert client.get("/api/appointments").json()["suggestions"] == []


def test_task_and_schedule_creation_can_retry(context):
    _, client, households, _ = context
    sign_in(client, households[0][1])
    chat = open_chat(client)
    body = {"id": str(uuid4()), "conversation_id": chat, "title": "Renew registration"}
    first = client.put("/api/planner/tasks", json=body)
    assert first.is_success, first.text
    assert client.put("/api/planner/tasks", json=body).json() == first.json()
    path = f"/api/planner/tasks/{body['id']}/reminders"
    day = now().astimezone(ZONE) + timedelta(days=2)
    schedule = {"id": str(uuid4()), "first_at": day.replace(tzinfo=None).isoformat()}
    saved = client.post(path, json=schedule)
    assert saved.is_success, saved.text
    assert client.post(path, json=schedule).json() == saved.json()
    tasks = client.get("/api/planner").json()["tasks"]
    assert len(tasks) == len(tasks[0]["reminders"]) == 1


def test_due_date_reminder_follows_due_date_and_can_be_stopped(context):
    _, client, households, _ = context
    sign_in(client, households[0][1])
    chat = open_chat(client)
    today = now().astimezone(ZONE).date()
    original = today + timedelta(days=15)
    replacement = today + timedelta(days=10)
    task = (
        create_task(
            client,
            chat,
            due_on=original.isoformat(),
            reminder_mode="custom",
            schedule={"first_at": f"{original}T09:00:00", "on_due": True, "due_only": True},
        )
        .raise_for_status()
        .json()
    )
    (reminder,) = task["reminders"]
    assert reminder["due_only"]
    assert datetime.fromisoformat(reminder["next_at"]).astimezone(ZONE).date() == original
    values = {"id": task["id"], "conversation_id": chat, "title": task["title"]}
    for due in (None, replacement):
        task = (
            client.put(
                "/api/planner/tasks",
                json={
                    **values,
                    "revision": task["revision"],
                    "due_on": due.isoformat() if due else None,
                },
            )
            .raise_for_status()
            .json()
        )
        (reminder,) = task["reminders"]
        if due is None:
            assert reminder["next_at"] is None
        else:
            assert datetime.fromisoformat(reminder["next_at"]).astimezone(ZONE).date() == due
    endpoint = f"/api/planner/tasks/{task['id']}/reminders/{reminder['id']}/action"
    stopped = client.post(endpoint, json={"action": "stop"}).raise_for_status().json()
    assert stopped["stopped"]
    assert stopped["next_at"] is None


def test_one_advance_reminder_can_also_run_on_due_date():
    from types import SimpleNamespace

    from mental_loader.planner import advance

    early = datetime(2027, 1, 1, 9, tzinfo=ZONE)
    due = early + timedelta(days=1)
    reminder = SimpleNamespace(
        first_at=early, timezone=ZONE.key, repeat="once", end_on=None, on_due=True, due_only=False
    )
    task = SimpleNamespace(due_on=due.date())
    assert advance(reminder, task, early - timedelta(minutes=1)) == early
    assert advance(reminder, task, early) == due
    assert advance(reminder, task, due) is None
