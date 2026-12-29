"""Personal Planner transport and private calendar import."""

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from test_accounts import account
from test_care_mcp import call, rpc, tools
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader import integrations
from mental_loader.accounts import revoke_account_access
from mental_loader.appointments import appointment_snapshot
from mental_loader.care_mcp_access import issue_token
from mental_loader.storage import AppointmentAccount, IntegrationConnection, PlannerEvent, User, now

PLANNER = "/mcp/planner"
CARE = "/mcp/care"


def test_planner_event_scopes_and_retries(secured):
    app, client, households, _ = secured
    household, shared_token = households[0]
    owner, owner_code = account(app, household)
    _, other_code = account(app, household, "Other member", "member")
    sign_in(client, owner_code)
    shared = client.post("/api/conversations", json={"visibility": "household"}).json()["id"]
    chat = client.post("/api/conversations", json={"visibility": "private"}).json()["id"]
    with app.state.sessions.begin() as db:
        token, _ = issue_token(db, household, owner, scope="planner")
        care_token, _ = issue_token(db, household, owner)

    assert rpc(client, PLANNER, care_token, "tools/list").status_code == 401
    assert rpc(client, PLANNER, shared_token, "tools/list").status_code == 401
    assert rpc(client, CARE, token, "tools/list").status_code == 401
    assert rpc(client, "/mcp", token, "tools/list").status_code == 401
    initialized = rpc(client, PLANNER, token, "initialize", {"protocolVersion": "2025-11-25"})
    assert initialized.json()["result"]["protocolVersion"] == "2025-11-25"
    assert initialized.headers["cache-control"] == "no-store"
    assert tools(client, PLANNER, token) == {
        "list_planner_event_scopes",
        "list_planner_events",
        "create_planner_event",
        "import_past_appointments",
    }
    scopes = call(client, PLANNER, token, "list_planner_event_scopes")["structuredContent"]
    assert shared in scopes["shared_conversation_ids"]
    assert chat not in scopes["shared_conversation_ids"]

    event = {
        "request_id": str(uuid4()),
        "kind": "family",
        "title": "Personal event",
        "day": "2026-01-01",
    }
    private = call(client, PLANNER, token, "create_planner_event", **event)
    assert private["structuredContent"]["event"]["private"] is True
    assert call(client, PLANNER, token, "create_planner_event", **event) == private
    assert (
        call(client, PLANNER, token, "create_planner_event", **{**event, "title": "Changed"})[
            "structuredContent"
        ]["status"]
        == 409
    )
    assert (
        call(
            client,
            PLANNER,
            token,
            "create_planner_event",
            **{**event, "request_id": str(uuid4()), "shared_conversation_id": chat},
        )["structuredContent"]["status"]
        == 404
    )
    assert not call(
        client,
        PLANNER,
        token,
        "create_planner_event",
        **{
            **event,
            "request_id": str(uuid4()),
            "shared_conversation_id": shared,
            "title": "Shared",
        },
    )["isError"]
    events = call(
        client, PLANNER, token, "list_planner_events", start_on=event["day"], end_on=event["day"]
    )["structuredContent"]["events"]
    assert {item["title"] for item in events} == {"Personal event", "Shared"}

    sign_in(client, other_code)
    assert [item["title"] for item in client.get("/api/planner").json()["events"]] == ["Shared"]
    with app.state.sessions.begin() as db:
        revoke_account_access(db, db.get(User, owner))
    assert rpc(client, PLANNER, token, "tools/list").status_code == 401


def test_private_calendar_history_import(secured, monkeypatch):
    app, client, households, _ = secured
    household = households[0][0]
    owner, code = account(app, household)
    _, other_code = account(app, household, "Other member", "member")
    clock = now().astimezone(ZoneInfo("Australia/Sydney"))
    past = clock.date() - timedelta(days=7)
    day = past.isoformat()
    end = (past + timedelta(days=1)).isoformat()
    booking = {
        "id": "occurrence-id",
        "summary": "Synthetic dental booking",
        "start": {"date": day},
        "end": {"date": end},
    }
    with app.state.sessions.begin() as db:
        planner_token, _ = issue_token(db, household, owner, scope="planner")
        care_token, _ = issue_token(db, household, owner)
        db.add(
            IntegrationConnection(
                household_id=household,
                user_id=owner,
                provider="google-calendar",
                encrypted_credentials="synthetic",
            )
        )
        db.add(
            AppointmentAccount(
                household_id=household,
                user_id=owner,
                data={
                    "calendar": {"id": "health", "name": "Synthetic calendar"},
                    "events": appointment_snapshot([booking], clock.tzinfo.key),
                },
            )
        )

    def events(_sessions, _settings, household_id, user_id, calendar_id, *, start_at, end_at):
        assert (household_id, user_id, calendar_id) == (household, owner, "health")
        assert (start_at.date().isoformat(), end_at.date().isoformat()) == (day, end)
        return [booking, {**booking, "id": "cancelled", "status": "cancelled"}]

    monkeypatch.setattr(integrations, "appointment_events", events)
    window = {"start_on": day, "end_on": day}
    assert (
        call(
            client, CARE, care_token, "list_past_calendar_bookings", calendar_id="other", **window
        )["structuredContent"]["status"]
        == 404
    )
    history = call(
        client, CARE, care_token, "list_past_calendar_bookings", calendar_id="health", **window
    )["structuredContent"]["events"]
    assert len(history) == 1 and history[0]["all_day"] and history[0]["day"] == day

    appointment = {"source_event_id": history[0]["id"], "title": history[0]["title"], "day": day}
    source = {"source": "google", "calendar_id": "health"}
    future = {
        **appointment,
        "day": (clock.date() + timedelta(days=1)).isoformat(),
        "source_event_id": "future",
    }
    assert call(
        client,
        PLANNER,
        planner_token,
        "import_past_appointments",
        appointments=[appointment, future],
        **source,
    )["isError"]
    with app.state.sessions() as db:
        assert db.query(PlannerEvent).count() == 0

    def import_one(item):
        return call(
            client,
            PLANNER,
            planner_token,
            "import_past_appointments",
            appointments=[item],
            **source,
        )["structuredContent"]["appointments"][0]

    saved = import_one(appointment)
    assert saved["status"] == "created" and saved["event"]["private"] is True
    retry = import_one({**appointment, "title": "Updated in Google"})
    assert retry["event"] == saved["event"] and retry["status"] == "already_saved"
    with app.state.sessions() as db:
        assert appointment["title"] not in db.get(PlannerEvent, saved["event"]["id"]).content

    sign_in(client, code)
    assert client.get("/api/planner").json()["events"] == []
    assert len(client.get("/api/appointments").json()["events"]) == 1
    assert client.delete("/api/appointments/calendar").is_success
    assert client.get("/api/planner").json()["events"][0]["id"] == saved["event"]["id"]
    sign_in(client, other_code)
    assert client.get("/api/planner").json()["events"] == []
