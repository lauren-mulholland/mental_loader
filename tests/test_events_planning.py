import json
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from conftest import login
from test_accounts import account

from mental_loader.migrations.v017_google_birthday_names import repair_names
from mental_loader.storage import Birthday, IntegrationConnection, OccasionSettings, now


def rpc(client, headers, method, params=None):
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        },
    )
    return response.json()["result"]


def call(client, headers, name, **arguments):
    return rpc(client, headers, "tools/call", {"name": name, "arguments": arguments})


def seed(client, households):
    login(client, households[0][1])
    chat = client.post("/api/conversations").json()["id"]
    body = {"conversation_id": chat}
    birthday = client.put(
        f"/api/events/birthdays/{uuid4()}",
        json={
            **body,
            "recipient": "Alex",
            "occasion_date": (now() + timedelta(days=35)).date().isoformat(),
        },
    )
    assert birthday.status_code == 200
    return body, birthday.json()


def test_annual_birthday_rolls_forward_with_independent_tasks_and_mcp_ages(context, monkeypatch):
    _, client, households, _ = context
    login(client, households[0][1])
    scope = {"conversation_id": client.post("/api/conversations").json()["id"]}
    headers = {"Authorization": "Bearer " + households[0][1]}
    clock = datetime(2026, 11, 29, 22, tzinfo=UTC)
    monkeypatch.setattr("mental_loader.birthdays.now", lambda: clock)
    monkeypatch.setattr("mental_loader.planning.now", lambda: clock)
    monkeypatch.setattr("mental_loader.worker.now", lambda: clock)
    response = client.put(
        f"/api/events/birthdays/{uuid4()}",
        json={**scope, "recipient": "Alex", "birth_date": "1987-06-10"},
    )
    assert response.status_code == 200
    first = response.json()
    assert first["birth_date"] == "1987-06-10"
    assert first["occasion_date"] == "2027-06-10"
    assert first["age_at_occasion"] == 40 and first["milestone"]
    tasks = client.get("/api/tasks").json()
    assert len(tasks) == 2 and all("Upcoming" not in task["title"] for task in tasks)
    assert client.post(f"/api/tasks/{first['task_id']}/complete").status_code == 200
    board = client.get("/api/events/" + scope["conversation_id"]).json()
    updated = client.put(
        "/api/events/people",
        json={
            **scope,
            "revision": board["revision"],
            "defaults": {
                **board["defaults"],
                "budget": 75,
                "reminder_days": {**board["defaults"]["reminder_days"], "call": 2},
            },
            "overrides": {},
        },
    )
    assert updated.status_code == 200, updated.text

    clock = datetime(2027, 6, 10, 14, tzinfo=UTC)  # Midnight on 11 June in Sydney.
    for _ in range(2):
        assert client.post("/api/tool/dispatch-reminders", headers=headers).status_code == 200
    birthday_reads = call(client, headers, "list_people", **scope)
    assert not birthday_reads["isError"]
    previous, upcoming = birthday_reads["structuredContent"]["birthdays"]
    assert previous["id"] == first["id"] and previous["gift_status"] == "ready"
    assert upcoming["birth_date"] == first["birth_date"]
    assert upcoming["person_id"] == first["person_id"]
    assert upcoming["occasion_date"] == "2028-06-10"
    assert upcoming["age_at_occasion"] == 41 and not upcoming["milestone"]
    assert upcoming["task_id"] != previous["task_id"]
    assert upcoming["budget"] == "75"
    assert upcoming["plan"]["reminder_days"]["call"] == 2
    tasks = client.get("/api/tasks").json()
    assert all(task["status"] != "open" for task in tasks if task["birthday_id"] == first["id"])
    upcoming_tasks = [task for task in tasks if task["birthday_id"] == upcoming["id"]]
    assert len(upcoming_tasks) == 2
    assert all(task["status"] == "open" and task["notified_at"] is None for task in upcoming_tasks)
    assert all(datetime.fromisoformat(task["due_at"]) > clock for task in upcoming_tasks)
    call_task = next(task for task in upcoming_tasks if task["title"].startswith("Call or message"))
    assert datetime.fromisoformat(call_task["due_at"]).astimezone(
        ZoneInfo("Australia/Sydney")
    ).date() == date(2028, 6, 8)

    correction = {
        **scope,
        "recipient": "Alex",
        "birth_date": "1988-06-10",
        "budget": upcoming["budget"],
        "lead_days": upcoming["lead_days"],
    }
    assert client.put(f"/api/birthdays/{upcoming['id']}", json=correction).status_code == 200
    past, future = client.get("/api/birthdays").json()
    assert past["age_at_occasion"] == 39
    assert future["birth_date"] == "1988-06-10"
    assert future["age_at_occasion"] == 40 and future["milestone"]


def test_reviewed_mcp_workflow(context):
    _, client, households, _ = context
    body, birthday = seed(client, households)
    headers = {"Authorization": "Bearer " + households[0][1]}
    assert client.post("/mcp").status_code == 401
    assert (
        rpc(client, headers, "initialize", {"protocolVersion": "2025-11-25"})["protocolVersion"]
        == "2025-11-25"
    )
    assert {item["name"] for item in rpc(client, headers, "tools/list")["tools"]} >= {
        "list_people",
        "save_gift_idea",
        "preview_bulk_gift_settings",
    }
    person = birthday["person_id"]
    assert set(birthday["plan"]["actions"]) == {"gift", "call"}
    idea = {**body, "person_id": person, "idea": "Pottery class", "request_id": str(uuid4())}
    assert not call(client, headers, "save_gift_idea", **idea)["isError"]
    assert not call(client, headers, "save_gift_idea", **idea)["isError"]
    board = client.get("/api/events/" + body["conversation_id"]).json()
    assert len(board["people"][0]["ideas"]) == 1
    assert call(client, {"Authorization": "Bearer " + households[1][1]}, "list_people", **body)[
        "isError"
    ]

    proposal = call(
        client,
        headers,
        "preview_bulk_gift_settings",
        **body,
        person_ids=[person],
        budget=40,
        actions={"card": True},
    )["structuredContent"]
    assert len(proposal["changes"]) == 1
    assert (
        client.post(
            "/api/events/apply",
            headers={"Origin": "https://invalid.test"},
            json={
                **body,
                "preview_id": proposal["preview_id"],
                "request_id": str(uuid4()),
            },
        ).status_code
        == 403
    )
    # An intervening direct edit invalidates the exact reviewed snapshot.
    payload = {
        **body,
        "defaults": {**board["defaults"], "budget": 70},
        "overrides": {},
        "revision": board["revision"],
    }
    assert client.put("/api/events/people", json=payload).status_code == 200
    apply = {**body, "preview_id": proposal["preview_id"], "request_id": str(uuid4())}
    assert client.post("/api/events/apply", json=apply).status_code == 409

    proposal = client.post(
        "/api/events/preview",
        json={
            **body,
            "budget": 45,
            "person_ids": [person],
            "actions": {"card": True, "call": False, "cake": True},
        },
    ).json()
    apply["preview_id"] = proposal["preview_id"]
    assert (
        call(client, headers, "get_gift_edit_receipt", **body, preview_id=apply["preview_id"])[
            "structuredContent"
        ]["state"]
        == "awaiting_review"
    )
    result = client.post("/api/events/apply", json=apply)
    assert result.status_code == 200 and result.json()["updated"] == 1
    assert client.post("/api/events/apply", json=apply).json() == result.json()
    assert (
        call(client, headers, "get_gift_edit_receipt", **body, preview_id=apply["preview_id"])[
            "structuredContent"
        ]
        == result.json()
    )
    tasks = client.get("/api/tasks").json()
    assert any("birthday card" in task["title"] and task["status"] == "open" for task in tasks)
    assert any("birthday cake" in task["title"] and task["status"] == "open" for task in tasks)
    assert not any(
        "Call or message" in task["title"] and task["status"] == "open" for task in tasks
    )

    undo = client.post("/api/events/undo", json={**body, "preview_id": apply["preview_id"]})
    assert undo.status_code == 200 and undo.json()["state"] == "undone"
    restored = client.get("/api/events/" + body["conversation_id"]).json()["people"][0]
    assert restored["override"] is None and restored["effective"]["budget"] == 70
    assert all(
        "birthday card" not in task["title"] or task["status"] != "open"
        for task in client.get("/api/tasks").json()
    )


def test_calendar_sync_is_opt_in_scoped_and_idempotent(context, monkeypatch):
    app, client, households, _ = context
    owner_id, code = account(app, households[0][0])
    login(client, code)
    chat = client.post("/api/conversations").json()["id"]
    scope = {"conversation_id": chat}
    with app.state.sessions.begin() as db:
        db.add(
            IntegrationConnection(
                household_id=households[0][0],
                user_id=owner_id,
                provider="google-calendar",
                encrypted_credentials="fixture",
            )
        )
    occasion = (now() + timedelta(days=20)).date()
    day = occasion.isoformat()
    next_occasion = date(occasion.year + 1, occasion.month, min(occasion.day, 28))
    next_day = next_occasion.isoformat()
    events = [
        {
            "id": "instance-1",
            "recurringEventId": "stable",
            "eventType": "birthday",
            "summary": "Sam’s birthday",
            "start": {"date": day},
        },
        {
            "id": "meeting",
            "eventType": "default",
            "summary": "Private meeting",
            "start": {"date": day},
        },
    ]
    next_occurrence = {**events[0], "id": "instance-2", "start": {"date": next_day}}
    events.insert(1, next_occurrence)
    seen = []

    def fetch(sessions, settings, household_id, user_id, *, birthdays):
        seen.append((household_id, user_id, birthdays))
        return events

    monkeypatch.setattr("mental_loader.birthday_sync.calendar_events", fetch)
    assert client.post("/api/events/sync", json=scope).status_code == 422
    assert client.put("/api/events/sync", json={**scope, "enabled": True}).status_code == 409
    review = client.post("/api/events/sync/people", json=scope).json()
    assert review["people"] == [{"name": "Sam", "date": day, "selected": False, "new": False}]
    assert client.get("/api/birthdays").json() == []
    defaults = client.get("/api/events/" + chat).json()["defaults"]
    selection = {
        **scope,
        "enabled": True,
        "review_id": review["review_id"],
        "selected": [0],
    }
    assert (
        client.put(
            "/api/events/sync",
            json={
                **selection,
                "expected_defaults": {**defaults, "budget": 10},
            },
        ).status_code
        == 409
    )
    assert client.get("/api/birthdays").json() == []
    assert (
        client.put(
            "/api/events/sync",
            json={
                **selection,
                "expected_defaults": defaults,
            },
        ).status_code
        == 200
    )
    configured = client.get("/api/events/" + chat).json()
    later = {
        **configured["defaults"],
        "budget": 35,
        "lead_days": 5,
        "reminder_days": {**configured["defaults"]["reminder_days"], "call": 2},
    }
    assert (
        client.put(
            "/api/events/people",
            json={
                **scope,
                "revision": configured["revision"],
                "defaults": later,
                "overrides": {},
            },
        ).status_code
        == 200
    )
    imported = client.post("/api/events/sync", json=scope).json()
    assert imported["count"] == 1
    board = client.get("/api/events/" + chat).json()
    assert len(board["people"]) == len(board["birthdays"]) == 1
    synced = board["birthdays"][0]
    person = board["people"][0]
    assert imported["imported_person_ids"] == [person["id"]]
    assert person["birthday_timezone"] is None
    assert synced["recipient"] == "Sam" and synced["age_at_occasion"] is None
    assert person["name"] == "Sam"
    assert synced["birth_date"] is None
    assert synced["budget"] == "35" and synced["lead_days"] == 5
    assert synced["plan"]["reminder_days"]["call"] == 2
    call_task = next(
        task
        for task in client.get("/api/tasks").json()
        if task["birthday_id"] == synced["id"] and task["title"].startswith("Call or message")
    )
    assert datetime.fromisoformat(call_task["due_at"]).astimezone(
        ZoneInfo("Australia/Sydney")
    ).date() == occasion - timedelta(days=2)
    assert board["defaults"] == {**later, "actions": sorted(later["actions"])}
    assert client.get(f"/api/events/birthdays/{synced['id']}/heads-up").json() == {
        "days_before": None
    }
    assert all(day not in task["title"] for task in client.get("/api/tasks").json())

    # Simulate an existing import from before Calendar summaries were cleaned.
    manual_id = str(uuid4())
    assert client.post(
        "/api/events/people",
        json={**scope, "person_id": manual_id, "name": "O'Neil's birthday"},
    ).is_success
    with app.state.sessions.begin() as db:
        db.get(Birthday, synced["id"]).recipient = "Sam's birthday"
        row = db.get(OccasionSettings, chat)
        doc = json.loads(row.document)
        doc["people"][person["id"]]["name"] = "Sam's birthday"
        row.document = json.dumps(doc)
    with app.state.sessions.begin() as db:
        repair_names(db)
    repaired = client.get("/api/events/" + chat).json()
    assert {entry["id"]: entry["name"] for entry in repaired["people"]} == {
        person["id"]: "Sam",
        manual_id: "O'Neil's birthday",
    }
    assert repaired["birthdays"][0]["id"] == synced["id"]
    assert repaired["birthdays"][0]["recipient"] == "Sam"

    zone_update = {**scope, "person_ids": [person["id"]], "birthday_timezone": "Europe/London"}
    invalid = client.post("/api/events/preview", json={**zone_update, "birthday_timezone": "Mars"})
    assert invalid.status_code == 422
    proposal = client.post("/api/events/preview", json=zone_update).json()
    change = proposal["changes"][0]
    assert change["before_timezone"] is None
    assert change["after_timezone"] == "Europe/London"
    assert change["before_override"] == change["after_override"]
    apply = {**scope, "preview_id": proposal["preview_id"], "request_id": str(uuid4())}
    assert client.post("/api/events/apply", json=apply).json()["updated"] == 1
    assert (
        client.post("/api/events/undo", json=scope | {"preview_id": apply["preview_id"]}).json()[
            "state"
        ]
        == "undone"
    )
    assert client.get("/api/events/" + chat).json()["people"][0]["birthday_timezone"] is None
    proposal = client.post("/api/events/preview", json=zone_update).json()
    assert (
        client.post(
            "/api/events/apply",
            json={**scope, "preview_id": proposal["preview_id"], "request_id": str(uuid4())},
        ).status_code
        == 200
    )

    # Simulate a later occurrence imported before sync kept only the nearest one.
    duplicate_id = str(uuid4())
    with app.state.sessions.begin() as db:
        original = db.get(Birthday, synced["id"])
        db.add(
            Birthday(
                id=duplicate_id,
                household_id=original.household_id,
                conversation_id=chat,
                recipient=original.recipient,
                occasion_date=next_occasion,
                calendar_id=original.calendar_id,
                calendar_key=original.calendar_key,
                event_id=next_occurrence["id"],
            )
        )
    assert client.post("/api/events/sync", json=scope).json() == {
        "state": "synced",
        "count": 1,
        "imported_person_ids": [],
    }
    assert (
        client.get("/api/events/" + chat).json()["people"][0]["birthday_timezone"]
        == "Europe/London"
    )
    assert [row["id"] for row in client.get("/api/birthdays").json()] == [synced["id"]]
    assert not any(
        task["birthday_id"] == duplicate_id and task["status"] == "open"
        for task in client.get("/api/tasks").json()
    )

    assert seen == [(households[0][0], owner_id, True)] * 3
    birth_date = date(occasion.year - 40, occasion.month, min(occasion.day, 28)).isoformat()
    response = client.put(
        f"/api/birthdays/{synced['id']}",
        json={
            **scope,
            "recipient": "Sam",
            "birth_date": birth_date,
            "budget": synced["budget"],
            "lead_days": synced["lead_days"],
        },
    )
    assert response.status_code == 200
    assert response.json()["age_at_occasion"] == 40 and response.json()["occasion_date"] == day
    assert (
        len([task for task in client.get("/api/tasks").json() if task["status"] != "cancelled"])
        == 2
    )

    events[:] = [{"id": "instance-1", "status": "cancelled"}]
    assert client.post("/api/events/sync", json=scope).status_code == 200
    assert client.get("/api/birthdays").json()[0]["gift_status"] == "cancelled"
    assert all(t["status"] != "open" for t in client.get("/api/tasks").json())
    events[:] = [next_occurrence]
    next_sync = now() + timedelta(days=8)
    monkeypatch.setattr("mental_loader.birthday_sync.now", lambda: next_sync)
    headers = {"Authorization": "Bearer " + households[0][1]}
    assert client.post("/api/tool/dispatch-reminders", headers=headers).status_code == 200
    future = client.get("/api/birthdays").json()[-1]
    assert future["id"] == duplicate_id
    assert future["occasion_date"] == next_day and future["birth_date"] == birth_date
    assert future["age_at_occasion"] == 41 and future["person_id"] == synced["person_id"]


def test_birthday_gift_task_queues_at_most_one_model_request(context):
    from sqlalchemy import select

    from mental_loader.storage import Run
    from mental_loader.worker import enqueue_due

    app, client, households, _ = context
    body, birthday = seed(client, households)
    clock = now() + timedelta(days=29)
    for _ in range(2):
        enqueue_due(
            app.state.sessions, clock=clock, household_id=households[0][0], suggest_gifts=True
        )
    with app.state.sessions() as db:
        pending = list(db.scalars(select(Run).where(Run.status == "pending")))
        assert len(pending) == 1 and birthday["id"] in pending[0].input
        assert pending[0].conversation_id == body["conversation_id"]


def test_shared_mcp_cannot_use_private_people(context):
    app, client, households, _ = context
    _, code = account(app, households[0][0])
    login(client, code)
    private = client.post("/api/conversations", json={"visibility": "private"}).json()["id"]
    result = client.post(
        "/api/events/people",
        json={
            "conversation_id": private,
            "name": "Private person",
            "person_id": str(uuid4()),
        },
    )
    assert result.status_code == 200
    headers = {"Authorization": "Bearer " + households[0][1]}
    denied = call(client, headers, "list_people", conversation_id=private)
    assert denied["isError"] and denied["structuredContent"]["status"] == 404


def test_weekly_sync_surfaces_new_birthdays_without_importing_until_selected(context, monkeypatch):
    from mental_loader import birthday_sync

    app, client, households, _ = context
    household_id, tool_code = households[0]
    owner_id, code = account(app, household_id)
    _, member_code = account(app, household_id, "Another member", "member")
    login(client, code)
    chat = client.post("/api/conversations").json()["id"]
    scope = {"conversation_id": chat}
    with app.state.sessions.begin() as db:
        db.add(
            IntegrationConnection(
                household_id=household_id,
                user_id=owner_id,
                provider="google-calendar",
                encrypted_credentials="fixture",
            )
        )
    start = now()
    stamp = [start]
    monkeypatch.setattr(birthday_sync, "now", lambda: stamp[0])
    date = (start + timedelta(days=30)).date().isoformat()

    def item(id_, name):
        return {
            "id": id_,
            "recurringEventId": id_ + "-annual",
            "eventType": "birthday",
            "summary": name,
            "start": {"date": date},
        }

    events = [item("alex", "Alex"), item("sam", "Sam")]
    monkeypatch.setattr(birthday_sync, "calendar_events", lambda *args, **kwargs: list(events))
    status_url = "/api/events/" + chat + "/sync"

    def discover():
        reply = client.post("/api/events/sync/people", json=scope)
        assert reply.status_code == 200
        return reply.json()

    def save(review, names):
        positions = [i for i, person in enumerate(review["people"]) if person["name"] in names]
        return client.put(
            "/api/events/sync",
            json={
                **scope,
                "enabled": True,
                "review_id": review["review_id"],
                "selected": positions,
            },
        )

    assert save(discover(), {"Alex"}).status_code == 200
    assert client.post("/api/events/sync", json=scope).json()["count"] == 1
    original = client.get("/api/birthdays").json()[0]
    assert original["recipient"] == "Alex"

    events.extend([item("jo", "Jo"), item("kim", "Kim")])
    entry = "/api/tool/dispatch-reminders"
    headers = {"Authorization": "Bearer " + tool_code}
    stamp[0] = start + timedelta(days=6)
    assert client.post(entry, headers=headers).status_code == 200
    assert client.get(status_url).json()["new_count"] == 0

    stamp[0] = start + timedelta(days=7, seconds=1)
    assert client.post(entry, headers=headers).status_code == 200
    assert client.get(status_url).json()["new_count"] == 2
    assert [b["recipient"] for b in client.get("/api/birthdays").json()] == ["Alex"]
    login(client, member_code)
    assert client.get(status_url).json()["new_count"] == 0
    assert client.post("/api/events/sync/people", json=scope).status_code == 403

    login(client, code)
    review = discover()
    assert {p["name"] for p in review["people"] if p["new"]} == {"Jo", "Kim"}
    assert {p["name"] for p in review["people"] if p["selected"]} == {"Alex"}
    assert save(review, set()).status_code == 200
    assert client.get("/api/birthdays").json() == []
    assert all(task["status"] != "open" for task in client.get("/api/tasks").json())
    assert client.get(status_url).json()["new_count"] == 0
    assert save(review, {"Sam"}).status_code == 409

    assert save(discover(), {"Alex", "Jo"}).status_code == 200
    assert client.post("/api/events/sync", json=scope).json()["count"] == 2
    imported = {b["recipient"]: b for b in client.get("/api/birthdays").json()}
    assert set(imported) == {"Alex", "Jo"}
    assert imported["Alex"]["id"] == original["id"]
    assert imported["Alex"]["task_id"] == original["task_id"]

    assert client.put("/api/events/sync", json={**scope, "enabled": False}).status_code == 200
    paused = client.get(status_url).json()
    assert paused["paused"] is True
    assert paused["enabled"] is False
    assert paused["selected_count"] == 2
    selection = discover()
    selected = {person["name"] for person in selection["people"] if person["selected"]}
    assert selected == {"Alex", "Jo"}
    assert save(selection, {"Alex", "Jo"}).status_code == 200
    assert client.get(status_url).json()["paused"] is False


def test_person_overrides_update_upcoming_plans_and_preserve_occurrence_progress(context):
    app, client, households, _ = context
    scope, upcoming = seed(client, households)
    person_id = upcoming["person_id"]
    with app.state.sessions.begin() as db:
        past = Birthday(
            household_id=households[0][0],
            conversation_id=scope["conversation_id"],
            person_id=person_id,
            recipient="Alex",
            occasion_date=(now() - timedelta(days=30)).date(),
            gift_status="ready",
            budget="25",
        )
        db.add(past)
        db.flush()
        past_id = past.id

    occurrence = f"/api/events/birthdays/{upcoming['id']}/progress"
    progress = {"preferences": "Already wrapped", "gift_status": "ready"}
    assert client.put(occurrence, json={**scope, **progress}).status_code == 200
    board_url = "/api/events/" + scope["conversation_id"]
    board = client.get(board_url).json()
    assert (
        client.put(
            "/api/events/people",
            json={
                **scope,
                "revision": board["revision"],
                "defaults": {**board["defaults"], "budget": 60, "lead_days": 12},
                "overrides": {person_id: {"budget": 95, "actions": {"cake": True}}},
            },
        ).status_code
        == 200
    )
    board = client.get(board_url).json()
    birthdays = {item["id"]: item for item in board["birthdays"]}
    assert birthdays[past_id]["budget"] == "25"
    future = birthdays[upcoming["id"]]
    assert future["budget"] == "95"
    assert future["lead_days"] == 12
    assert set(future["plan"]["actions"]) == {"gift", "call", "cake"}
    assert all(future[key] == value for key, value in progress.items())
    assert all(
        task["status"] == "done"
        for task in client.get("/api/tasks").json()
        if task["id"] == future["task_id"]
    )

    assert (
        client.put(
            "/api/events/people",
            json={
                **scope,
                "revision": board["revision"],
                "defaults": {**board["defaults"], "lead_days": 20},
                "overrides": {person_id: None},
            },
        ).status_code
        == 200
    )
    future = next(
        item for item in client.get(board_url).json()["birthdays"] if item["id"] == upcoming["id"]
    )
    assert future["budget"] == "60" and future["lead_days"] == 20
    assert "cake" not in future["plan"]["actions"]
    assert all(future[key] == value for key, value in progress.items())


def test_birthday_task_timing_and_budget_reach_existing_planner_tasks(context):
    _, client, households, _ = context
    scope, inherited = seed(client, households)
    custom = client.put(
        f"/api/events/birthdays/{uuid4()}",
        json={**scope, "recipient": "Jamie", "occasion_date": inherited["occasion_date"]},
    ).json()
    board_url = "/api/events/" + scope["conversation_id"]
    board = client.get(board_url).json()
    local_zone = ZoneInfo("Australia/Sydney")
    birthday_day = date.fromisoformat(inherited["occasion_date"])

    def read_tasks(birthday):
        tasks = [
            task
            for task in client.get("/api/tasks").json()
            if task["birthday_id"] == birthday["id"] and task["status"] == "open"
        ]
        return {
            "gift" if task["id"] == birthday["task_id"] else "call": (
                task["id"],
                datetime.fromisoformat(task["due_at"]).astimezone(local_zone),
            )
            for task in tasks
        }

    original = read_tasks(inherited)
    updated_defaults = {
        **board["defaults"],
        "budget": 65,
        "lead_days": 14,
        "reminder_days": {**board["defaults"]["reminder_days"], "call": 3},
    }
    response = client.put(
        "/api/events/people",
        json={
            **scope,
            "revision": board["revision"],
            "defaults": updated_defaults,
            "overrides": {custom["person_id"]: {"budget": 95, "reminder_days": {"call": 1}}},
        },
    )
    assert response.status_code == 200, response.text

    inherited_tasks = read_tasks(inherited)
    custom_tasks = read_tasks(custom)
    assert inherited_tasks["call"][0] == original["call"][0]
    assert inherited_tasks["gift"][0] == original["gift"][0]
    for actual, days in (
        (inherited_tasks["call"][1], 3),
        (inherited_tasks["gift"][1], 14),
        (custom_tasks["call"][1], 1),
        (custom_tasks["gift"][1], 14),
    ):
        assert actual.date() == birthday_day - timedelta(days=days)
        assert (actual.hour, actual.minute) == (9, 0)

    upcoming = {row["id"]: row for row in client.get(board_url).json()["birthdays"]}
    assert upcoming[inherited["id"]]["budget"] == "65"
    assert upcoming[custom["id"]]["budget"] == "95"
    gift_id, gift_due = inherited_tasks["gift"]
    snoozed = gift_due + timedelta(days=1)
    response = client.post(
        f"/api/planner/legacy/{gift_id}/reminder",
        json={"action": "snooze", "until": snoozed.isoformat()},
    )
    assert response.status_code == 200, response.text
    board = client.get(board_url).json()
    response = client.put(
        "/api/events/people",
        json={
            **scope,
            "revision": board["revision"],
            "defaults": {
                **updated_defaults,
                "budget": 70,
                "reminder_days": {**updated_defaults["reminder_days"], "call": 5},
            },
            "overrides": {},
        },
    )
    assert response.status_code == 200, response.text
    assert read_tasks(inherited)["call"][1].date() == birthday_day - timedelta(days=5)
    assert read_tasks(inherited)["gift"] == (gift_id, snoozed)
    assert read_tasks(custom)["call"] == custom_tasks["call"]
    upcoming = {row["id"]: row for row in client.get(board_url).json()["birthdays"]}
    assert upcoming[inherited["id"]]["budget"] == "70"
    assert upcoming[custom["id"]]["budget"] == "95"
