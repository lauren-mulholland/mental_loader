from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from conftest import login
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_accounts import account, subscription

from mental_loader.birthday_notifications import delivery_window
from mental_loader.birthdays import preparation_deadline
from mental_loader.migrations.v016_birthday_heads_ups import retire_automatic_heads_ups
from mental_loader.planner import Planner
from mental_loader.storage import BirthdayHeadsUpDelivery, Delivery, Message, Run, Task, now
from mental_loader.worker import deliver_pending, enqueue_due


def test_city_delivery_windows_use_the_recipient_date_and_daylight_saving():
    sydney = ZoneInfo("Australia/Sydney")
    january = date(2027, 1, 10)
    assert delivery_window(january, 0, sydney, "Europe/London") == (
        datetime(2027, 1, 10, 9, tzinfo=UTC),
        datetime(2027, 1, 10, 18, tzinfo=UTC),
    )
    assert delivery_window(january, 0, sydney, "America/Toronto")[0] == datetime(
        2027, 1, 10, 21, tzinfo=UTC
    )
    assert delivery_window(january, 2, sydney, "America/Toronto")[0] == datetime(
        2027, 1, 8, 21, tzinfo=UTC
    )
    assert delivery_window(date(2027, 7, 10), 0, sydney, "Europe/London")[0] == datetime(
        2027, 7, 10, 8, tzinfo=UTC
    )


def test_on_birthday_reminder_survives_sydney_date_rollover(context):
    app, client, households, settings = context
    _, code = account(app, households[0][0])
    settings.vapid_public_key = "fixture"
    login(client, code)
    scope = client.post("/api/conversations").json()["id"]
    device = subscription("birthday-toronto")
    assert client.post("/api/push-subscriptions", json=device).status_code == 200
    occasion = (now() + timedelta(days=30)).date()
    birthday = client.put(
        f"/api/events/birthdays/{uuid4()}",
        json={"conversation_id": scope, "recipient": "In Toronto", "occasion_date": str(occasion)},
    ).json()
    path = f"/api/events/birthdays/{birthday['id']}/heads-up"
    assert client.put(
        path, json={"days_before": 0, "birthday_timezone": "America/Toronto"}
    ).json() == {
        "days_before": 0,
    }
    preview = client.get(path, params={"preview_days": 0}).json()
    due = datetime.fromisoformat(preview["due_at"])
    assert due.astimezone(ZoneInfo("Australia/Sydney")).date() == occasion + timedelta(days=1)
    assert due.astimezone(ZoneInfo("America/Toronto")).date() == occasion
    planner = Planner(app.state.sessions, settings, None, None)
    enqueue_due(app.state.sessions, due - timedelta(minutes=1), planner=planner)
    with app.state.sessions() as db:
        assert db.scalar(select(BirthdayHeadsUpDelivery)) is None
    enqueue_due(app.state.sessions, due, planner=planner)
    sent = []

    def send(subscription_data, birthday_id, tag, settings):
        sent.append((subscription_data, birthday_id))
        return "sent"

    deliver_pending(app.state.sessions, settings, clock=due, birthday_sender=send, planner=planner)
    assert sent == [(device, birthday["id"])]


def test_heads_up_reaches_only_opted_in_user_and_never_becomes_a_task(context, monkeypatch):
    app, owner, households, settings = context
    household_id = households[0][0]
    _, owner_code = account(app, household_id)
    _, member_code = account(app, household_id, "Member", "member")
    settings.vapid_public_key = "fixture"
    login(owner, owner_code)
    scope = owner.post("/api/conversations").json()["id"]
    owner_device = subscription("birthday-owner")
    assert owner.post("/api/push-subscriptions", json=owner_device).status_code == 200
    occasion = (now() + timedelta(days=30)).date()
    birthdays = {}
    for name in (
        "Private alert",
        "Same-day gift reminder",
        "Opt-in too late",
        "Linked reminder",
        "Stopped alert",
    ):
        birthday = owner.put(
            f"/api/events/birthdays/{uuid4()}",
            json={
                "conversation_id": scope,
                "recipient": name,
                "occasion_date": occasion.isoformat(),
            },
        ).json()
        birthdays[name] = f"/api/events/birthdays/{birthday['id']}/heads-up"
    clock = preparation_deadline(occasion, 10, "Australia/Sydney")
    linked_birthday = next(
        birthday
        for birthday in owner.get("/api/birthdays").json()
        if birthday["recipient"] == "Linked reminder"
    )
    linked_task = owner.put(
        "/api/planner/tasks",
        json={
            "id": str(uuid4()),
            "conversation_id": scope,
            "section": "events",
            "title": "Make a birthday cake",
            "event_kind": "birthday",
            "event_id": linked_birthday["id"],
            "reminder_mode": "custom",
            "schedule": {
                "first_at": (occasion - timedelta(days=10)).isoformat() + "T14:00:00",
                "repeat": "once",
            },
        },
    )
    assert linked_task.status_code == 200, linked_task.text
    endpoint = birthdays["Private alert"]
    assert owner.get(endpoint).json() == {"days_before": None}
    planner = Planner(app.state.sessions, settings, None, None)
    for name, days in (
        ("Private alert", 10),
        ("Same-day gift reminder", 7),
        ("Linked reminder", 10),
        ("Stopped alert", 9),
    ):
        assert owner.put(birthdays[name], json={"days_before": days}).status_code == 200

    with TestClient(app) as member:
        member.headers["origin"] = "http://localhost:8000"
        login(member, member_code)
        assert (
            member.post("/api/push-subscriptions", json=subscription("birthday-member")).status_code
            == 200
        )
        assert member.get(endpoint).json() == {"days_before": None}

    with monkeypatch.context() as patch:
        patch.setattr(
            "mental_loader.birthday_notifications.now", lambda: clock + timedelta(minutes=1)
        )
        assert owner.put(birthdays["Opt-in too late"], json={"days_before": 10}).status_code == 200
    for _ in range(2):
        enqueue_due(app.state.sessions, clock + timedelta(minutes=2), planner=planner)
    with app.state.sessions() as db:
        delivery = db.scalar(select(BirthdayHeadsUpDelivery))
        assert delivery.birthday_id == endpoint.split("/")[-2]
        assert len(list(db.scalars(select(BirthdayHeadsUpDelivery)))) == 1
    sent = []

    def send(device, birthday_id, tag, settings):
        sent.append((device, birthday_id, tag))
        return "sent"

    for _ in range(2):
        deliver_pending(
            app.state.sessions,
            settings,
            clock=clock + timedelta(minutes=2),
            birthday_sender=send,
            planner=planner,
        )
    assert sent == [(owner_device, delivery.birthday_id, delivery.id)]
    with app.state.sessions() as db:
        assert not list(db.scalars(select(Message)))
    tasks = owner.get("/api/tasks").json()
    assert not any("Upcoming birthday" in task["title"] for task in tasks)
    assert any(task["title"].startswith("Prepare birthday gift") for task in tasks)
    assert owner.put(endpoint, json={"days_before": None}).json() == {"days_before": None}
    stopped = birthdays["Stopped alert"]
    stopped_time = preparation_deadline(occasion, 9, "Australia/Sydney")
    enqueue_due(app.state.sessions, stopped_time, planner=planner)
    assert owner.put(stopped, json={"days_before": None}).json() == {"days_before": None}
    deliver_pending(
        app.state.sessions,
        settings,
        sender=lambda *args: "sent",
        clock=stopped_time,
        birthday_sender=send,
        planner=planner,
    )
    assert len(sent) == 1
    with app.state.sessions() as db:
        receipt = db.scalar(
            select(BirthdayHeadsUpDelivery).where(
                BirthdayHeadsUpDelivery.birthday_id == stopped.split("/")[-2]
            )
        )
        assert receipt.status == "cancelled"
    enqueue_due(
        app.state.sessions, preparation_deadline(occasion, 7, "Australia/Sydney"), planner=planner
    )
    with app.state.sessions() as db:
        assert len(list(db.scalars(select(BirthdayHeadsUpDelivery)))) == 2


def test_retire_legacy_heads_up_cancels_pending_push_only(context):
    app, client, households, _ = context
    login(client, households[0][1])
    scope = client.post("/api/conversations").json()["id"]
    birthday = client.put(
        f"/api/events/birthdays/{uuid4()}",
        json={
            "conversation_id": scope,
            "recipient": "Alex",
            "occasion_date": (date.today() + timedelta(days=30)).isoformat(),
        },
    ).json()
    with app.state.sessions.begin() as db:
        run = Run(
            household_id=households[0][0],
            conversation_id=scope,
            request_id=str(uuid4()),
            input="Birthday nudge:" + birthday["id"],
            status="completed",
        )
        db.add(run)
        db.flush()
        task = Task(
            household_id=run.household_id,
            conversation_id=scope,
            run_id=run.id,
            title="Upcoming birthday: Alex",
            due_at=now(),
        )
        db.add(task)
        db.flush()
        task_id = task.id
        delivery = Delivery(
            household_id=run.household_id, task_id=task_id, subscription_id=str(uuid4())
        )
        db.add(delivery)
        db.flush()
        delivery_id = delivery.id
    with app.state.sessions.begin() as db:
        retire_automatic_heads_ups(db)
    with app.state.sessions() as db:
        assert db.get(Task, task_id).status == "cancelled"
        assert db.get(Delivery, delivery_id).status == "cancelled"
        assert db.get(Task, birthday["task_id"]).status == "open"
    assert all(task["id"] != task_id for task in client.get("/api/tasks").json())
