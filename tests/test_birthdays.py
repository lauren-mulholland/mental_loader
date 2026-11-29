from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from conftest import login
from sqlalchemy import func, select

from mental_loader.birthdays import import_calendar_event, next_birthday_date, preparation_deadline
from mental_loader.migrations.v009_birthday_dates import repair_birth_dates
from mental_loader.storage import (
    Birthday,
    Delivery,
    Household,
    Message,
    PushSubscription,
    Run,
    Task,
)
from mental_loader.worker import deliver_pending, enqueue_due


def setup_birthday(context):
    app, client, households, _ = context
    login(client, households[0][1])
    conversation = client.post("/api/conversations").json()["id"]
    body = dict(
        conversation_id=conversation,
        recipient="Sam",
        occasion_date="2027-01-20",
        budget="40.00",
        preferences="Gardening",
        lead_days=14,
    )
    return app, client, households, body


def test_lifecycle_retry_and_isolation(context):
    app, client, households, body = setup_birthday(context)
    birthday_id = str(uuid4())
    path = f"/api/birthdays/{birthday_id}"
    first = client.put(path, json=body)
    assert first.status_code == 200
    assert client.put(path, json=body).json()["task_id"] == first.json()["task_id"]
    task_id = first.json()["task_id"]
    with app.state.sessions.begin() as db:
        assert db.scalar(select(func.count()).select_from(Task)) == 1
        assert len(db.scalar(select(Run)).request_id) == 36
        db.add(Delivery(household_id=households[0][0], task_id=task_id, subscription_id="test"))
    assert client.put(path, json={**body, "gift_status": "purchased"}).status_code == 200
    assert client.get("/api/tasks").json()[0]["status"] == "open"
    assert client.put(path, json={**body, "gift_status": "ready"}).status_code == 200
    enqueue_due(app.state.sessions, datetime(2028, 1, 1, tzinfo=UTC))
    with app.state.sessions() as db:
        assert db.get(Task, task_id).status == "done"
        assert db.scalar(select(Delivery)).status == "cancelled"
        assert db.get(Task, task_id).notified_at is None
    login(client, households[1][1])
    assert client.get("/api/birthdays").json() == []
    assert client.put(path, json=body).status_code == 404
    assert client.put(f"/api/birthdays/{uuid4()}", json=body).status_code == 404


def test_calendar_update_cancel_and_replay(context):
    app, client, households, body = setup_birthday(context)
    with app.state.sessions.begin() as db:
        tenant = db.get(Household, households[0][0])
        event = {"id": "event-one", "summary": "Sam", "start": {"date": "2027-01-20"}}
        row = import_calendar_event(db, tenant, body["conversation_id"], "primary", event)
        task_id = row.task_id
        row.budget = "40.00"
        event["start"]["date"] = "2027-02-20"
        assert (
            import_calendar_event(db, tenant, body["conversation_id"], "primary", event).id
            == row.id
        )
        assert db.get(Task, task_id).due_at.day == 5  # Sydney 09:00 = previous UTC day
        assert row.budget == "40.00"
        cancelled = {"id": event["id"], "status": "cancelled"}
        import_calendar_event(db, tenant, body["conversation_id"], "primary", cancelled)
        import_calendar_event(db, tenant, body["conversation_id"], "primary", cancelled)
        assert db.get(Task, task_id).status == "done"
        assert db.scalar(select(func.count()).select_from(Birthday)) == 1
    enqueue_due(app.state.sessions, datetime(2028, 1, 1, tzinfo=UTC))
    assert client.get("/api/tasks").json()[0]["notified_at"] is None


def test_deadline_dst_and_leap_day():
    assert preparation_deadline(date(2026, 10, 5), 2, "Australia/Sydney") == datetime(
        2026, 10, 2, 23, tzinfo=UTC
    )
    assert preparation_deadline(date(2028, 2, 29), 1, "Pacific/Honolulu") == datetime(
        2028, 2, 28, 19, tzinfo=UTC
    )


def test_next_birthday_date_uses_local_day_and_keeps_explicit_future_dates():
    assert next_birthday_date(date(1990, 11, 30), date(2026, 11, 30)) == date(2026, 11, 30)
    assert next_birthday_date(date(1992, 2, 29), date(2027, 1, 1)) == date(2027, 2, 28)
    assert next_birthday_date(date(1992, 2, 29), date(2027, 3, 1)) == date(2028, 2, 29)
    assert next_birthday_date(date(2030, 6, 10), date(2026, 11, 30)) == date(2030, 6, 10)


@pytest.mark.parametrize("endpoint", ["/api/events/birthdays/", "/api/birthdays/"])
def test_past_birth_date_schedules_next_celebration(context, monkeypatch, endpoint):
    app, client, _, body = setup_birthday(context)
    clock = datetime(2026, 11, 29, 22, tzinfo=UTC)
    monkeypatch.setattr("mental_loader.birthdays.now", lambda: clock)
    response = client.put(endpoint + str(uuid4()), json={**body, "occasion_date": "1993-06-10"})
    assert response.status_code == 200
    assert response.json()["occasion_date"] == "2027-06-10"
    assert response.json()["birth_date"] == "1993-06-10"
    assert response.json()["age_at_occasion"] == 34
    enqueue_due(app.state.sessions, clock)
    tasks = client.get("/api/tasks").json()
    assert len(tasks) == (3 if "events" in endpoint else 1)
    assert all("2027-06-10" in task["title"] and task["notified_at"] is None for task in tasks)
    assert all(datetime.fromisoformat(task["due_at"]) > clock for task in tasks)


def test_migration_repairs_old_birthday_and_reschedules_push(context, monkeypatch):
    app, client, households, body = setup_birthday(context)
    settings = context[3]
    clock = datetime(2026, 11, 29, 22, tzinfo=UTC)
    monkeypatch.setattr("mental_loader.storage.now", lambda: clock)
    birthday_id = str(uuid4())
    path = f"/api/events/birthdays/{birthday_id}"
    assert client.put(path, json={**body, "occasion_date": "2027-06-10"}).status_code == 200
    with app.state.sessions.begin() as db:
        birthday = db.get(Birthday, birthday_id)
        birthday.occasion_date = date(1993, 6, 10)
        tasks = list(db.scalars(select(Task).order_by(Task.due_at)))
        nudge_id = tasks[0].id
        subscription = PushSubscription(
            household_id=households[0][0], endpoint_hash="fixture", subscription={}
        )
        db.add(subscription)
        db.flush()
        for task in tasks:
            task.due_at = task.due_at.replace(year=1993)
            task.title = task.title.replace("2027", "1993")
            task.notified_at = clock
            db.get(Run, task.run_id).created_at = clock
            db.add(
                Delivery(
                    household_id=households[0][0],
                    task_id=task.id,
                    subscription_id=subscription.id,
                    status="sent" if task.id == nudge_id else "pending",
                    next_attempt_at=clock,
                )
            )

    with app.state.sessions.kw["bind"].begin() as connection:
        repair_birth_dates(connection)
    repaired = client.get("/api/birthdays").json()[0]
    assert repaired["occasion_date"] == "2027-06-10"
    assert repaired["birth_date"] == "1993-06-10"
    assert all(task["notified_at"] is None for task in client.get("/api/tasks").json())
    enqueue_due(app.state.sessions, clock)
    sent = []

    def sender(subscription, task_id, conversation, settings):
        sent.append(task_id)
        return "sent"

    deliver_pending(app.state.sessions, settings, sender=sender, clock=clock)
    assert sent == []
    due = preparation_deadline(date(2027, 6, 10), 14, "Australia/Sydney")
    enqueue_due(app.state.sessions, due - timedelta(seconds=1))
    enqueue_due(app.state.sessions, due)
    enqueue_due(app.state.sessions, due)
    deliver_pending(app.state.sessions, settings, sender=sender, clock=due)
    assert sent == [nudge_id]
    with app.state.sessions() as db:
        assert len(list(db.scalars(select(Message).where(Message.content.like("Reminder:%"))))) == 1


def test_validation_and_tool_credentials(context):
    _, client, households, body = setup_birthday(context)
    path = f"/api/birthdays/{uuid4()}"
    for invalid in (
        {"budget": "-1"},
        {"recipient": "  "},
        {"occasion_date": "2027-02-29"},
        {"lead_days": -1},
    ):
        assert client.put(path, json={**body, **invalid}).status_code == 422
    assert client.get("/api/tool/birthdays").status_code == 401
    client.headers["authorization"] = f"Bearer {households[0][1]}"
    assert client.put(path.replace("/api/", "/api/tool/"), json=body).status_code == 200
    assert len(client.get("/api/tool/birthdays").json()) == 1


def test_upcoming_complete_marks_birthday_ready(context):
    app, client, _, body = setup_birthday(context)
    birthday_id = str(uuid4())
    result = client.put(f"/api/birthdays/{birthday_id}", json=body).json()
    assert client.post(f"/api/tasks/{result['task_id']}/complete").status_code == 200
    assert client.get("/api/birthdays").json()[0]["gift_status"] == "ready"
    with app.state.sessions.begin() as db:
        tenant = db.get(Household, context[2][0][0])
        # A refreshed source event must never reopen preparation after completion.
        row = db.get(Birthday, birthday_id)
        row.calendar_id, row.event_id = "primary", "completed-event"
        import_calendar_event(
            db,
            tenant,
            body["conversation_id"],
            "primary",
            {
                "id": "completed-event",
                "start": {"date": "2027-02-20"},
            },
        )
        assert db.get(Task, result["task_id"]).status == "done"
