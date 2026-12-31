"""Care MCP capture, isolation and browser parity."""

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from test_accounts import account
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.care import add_months
from mental_loader.care_mcp_access import enable_private_runtime, issue_token, revoke_token
from mental_loader.storage import CareAccount, RuntimeBinding, digest, now


def rpc(client, url, token, method, params=None):
    return client.post(
        url,
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


def tools(client, url, token):
    reply = rpc(client, url, token, "tools/list")
    assert reply.is_success, reply.text
    return {entry["name"] for entry in reply.json()["result"]["tools"]}


def call(client, url, token, tool, **arguments):
    reply = rpc(client, url, token, "tools/call", {"name": tool, "arguments": arguments})
    assert reply.is_success, reply.text
    return reply.json()["result"]


def test_personal_care_mcp_capture_is_idempotent_and_isolated(secured):
    app, client, households, _ = secured
    household_id, shared = households[0]
    owner_id, owner_code = account(app, household_id)
    member_id, member_code = account(app, household_id, "Another member", "member")
    with app.state.sessions.begin() as db:
        token, _ = issue_token(db, household_id, owner_id)
        other_token, _ = issue_token(db, household_id, member_id)
    url = "/mcp/care"
    assert rpc(client, url, shared, "tools/list").status_code == 401
    assert rpc(client, "/mcp", token, "tools/list").status_code == 401
    assert "add_care_medication" not in tools(client, "/mcp", shared)
    assert tools(client, url, token) == {
        "list_care_profiles",
        "list_care_records",
        "add_care_medication",
        "add_care_test",
        "log_completed_care_visit",
        "list_appointment_calendars",
        "list_past_calendar_bookings",
    }

    sign_in(client, owner_code)
    profile_id = str(uuid4())
    payload = {"name": "Private profile", "kind": "self", "medication_status": "unknown"}
    endpoint = "/api/care/profiles/" + profile_id
    created = client.put(endpoint, json=payload).json()["profiles"][0]
    identity = call(client, url, token, "list_care_profiles")["structuredContent"]
    assert identity["profiles"] == [{"id": profile_id, "name": payload["name"], "kind": "self"}]
    assert (
        call(client, url, other_token, "list_care_profiles")["structuredContent"]["profiles"] == []
    )
    assert (
        call(client, url, other_token, "list_care_records", profile_id=profile_id)[
            "structuredContent"
        ]["status"]
        == 404
    )

    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    prescription = {
        "profile_id": profile_id,
        "request_id": str(uuid4()),
        "medication": {
            "name": "Synthetic medication",
            "instructions": "As prescribed",
            "last_collection": today.isoformat(),
            "supply_length": 30,
            "repeats_allowed": 3,
            "repeats_collected": 1,
        },
    }
    first = call(client, url, token, "add_care_medication", **prescription)
    assert not first["isError"]
    record = first["structuredContent"]["record"]
    assert record["plan"]["repeats_remaining"] == 2
    assert record["plan"]["supply_end"] == (today + timedelta(days=30)).isoformat()
    assert first["structuredContent"]["care_url"].endswith("/?view=care")
    assert call(client, url, token, "add_care_medication", **prescription) == first
    conflict = call(
        client,
        url,
        token,
        "add_care_medication",
        **{**prescription, "medication": {**prescription["medication"], "repeats_allowed": 4}},
    )
    assert conflict["isError"] and conflict["structuredContent"]["status"] == 409

    future = (today + timedelta(days=7)).isoformat()
    planned = {
        "profile_id": profile_id,
        "request_id": str(uuid4()),
        "test": {"name": "Synthetic blood test", "status": "planned", "day": future},
    }
    assert not call(client, url, token, "add_care_test", **planned)["isError"]
    assert call(client, url, token, "add_care_test", **planned)["isError"] is False
    invalid = call(
        client,
        url,
        token,
        "add_care_test",
        **{
            **planned,
            "request_id": str(uuid4()),
            "test": {"name": "Future completion", "status": "completed", "day": future},
        },
    )
    assert invalid["isError"] and invalid["structuredContent"]["status"] == 422
    assert not call(
        client,
        url,
        token,
        "add_care_test",
        **{
            **planned,
            "request_id": str(uuid4()),
            "test": {"name": "Synthetic completed test", "status": "completed"},
        },
    )["isError"]

    board = client.get("/api/care").json()["profiles"][0]
    assert len(board["tests"]) == 2 and len(board["medications"]) == 1
    assert board["medication_status"] == ""
    assert any(
        hint["due_on"] == future and hint["source"] == "Your test record"
        for hint in board["suggestions"]
    )
    assert all("completed test" not in hint["title"] for hint in board["suggestions"])
    assert (
        client.put(
            endpoint,
            json={**payload, "expected_revision": created["revision"]},
        ).status_code
        == 409
    )
    latest = client.put(
        endpoint,
        json={
            "name": payload["name"],
            "kind": "self",
            "expected_revision": board["revision"],
            "medications": [
                {key: val for key, val in board["medications"][0].items() if key != "plan"}
            ],
        },
    ).json()["profiles"][0]
    assert len(latest["tests"]) == 2
    dental = {
        "profile_id": profile_id,
        "request_id": str(uuid4()),
        "category": "dental",
        "service": "Synthetic checkup",
        "completed_on": today.isoformat(),
        "booking_follow_up": {"interval": 9, "interval_unit": "months"},
    }
    invalid = {**dental, "booking_follow_up": {"due_on": future, "interval": 9}}
    assert call(client, url, token, "log_completed_care_visit", **invalid)["isError"]
    assert not client.get("/api/care").json()["profiles"][0]["routine_care"]
    saved = call(client, url, token, "log_completed_care_visit", **dental)
    assert not saved["isError"]
    assert call(client, url, token, "log_completed_care_visit", **dental) == saved
    updated = client.get("/api/care").json()["profiles"][0]
    assert updated["revision"] == latest["revision"] + 1
    assert len(updated["routine_care"]) == 1
    assert updated["routine_care"][0]["service"] == dental["service"]
    booking = saved["structuredContent"]["booking_follow_up"]
    due = add_months(today, 9)
    assert booking["status"] == "booking_required"
    assert booking["due_on"] == due.isoformat()
    assert booking["reminder_at"].startswith(f"{due - timedelta(weeks=3)}T09:00:00")
    planner = client.get("/api/planner").json()
    (task,) = planner["tasks"]
    assert task["id"] == booking["task_id"]
    assert task["title"] == "Book synthetic checkup"
    assert planner["events"] == []
    with app.state.sessions.begin() as db:
        sealed = db.get(CareAccount, (household_id, owner_id))
        assert "Synthetic medication" not in sealed.encrypted_data
        assert "Synthetic blood test" not in sealed.encrypted_data
        revoke_token(db, household_id, owner_id)
    assert rpc(client, url, token, "tools/list").status_code == 401
    sign_in(client, member_code)
    assert client.get("/api/care").json()["profiles"] == []


def test_care_mcp_private_runtime_must_be_opted_in_and_unshared(secured):
    app, client, households, _ = secured
    household_id, _ = households[0]
    owner_id, owner_code = account(app, household_id)
    member_id, _ = account(app, household_id, "Another member", "member")
    sign_in(client, owner_code)
    chat = client.post("/api/conversations", json={"visibility": "private"}).json()["id"]
    token = str(uuid4())
    scope = "conversation:" + chat
    with app.state.sessions.begin() as db:
        db.add(
            RuntimeBinding(
                scope=scope,
                household_id=household_id,
                conversation_id=chat,
                container_id="synthetic-private-runtime",
                endpoint="http://127.0.0.1:8643",
                tool_hash=digest(token),
                encrypted_api_key="synthetic",
            )
        )
    assert "add_care_medication" not in tools(client, "/mcp", token)
    invite = f"/api/conversations/{chat}/participants"
    assert client.post(invite, json={"user_id": member_id}).status_code == 200
    with pytest.raises(ValueError, match="only participant"), app.state.sessions.begin() as db:
        enable_private_runtime(db, household_id, owner_id, chat)
    assert client.delete(f"{invite}/{member_id}").status_code == 200
    with app.state.sessions.begin() as db:
        enable_private_runtime(db, household_id, owner_id, chat)
    assert "add_care_medication" in tools(client, "/mcp", token)
    assert "list_people" in tools(client, "/mcp", token)
    assert client.post(invite, json={"user_id": member_id}).status_code == 403
    with app.state.sessions.begin() as db:
        db.delete(db.get(RuntimeBinding, scope))
    assert rpc(client, "/mcp", token, "tools/list").status_code == 401
    assert client.post(invite, json={"user_id": member_id}).status_code == 403
