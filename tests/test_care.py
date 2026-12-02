"""Care's encrypted records, guideline scope and reminder privacy."""

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from test_accounts import account
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.storage import AppointmentAccount, CareAccount, IntegrationConnection, now


def test_care_profiles_suggestions_and_reminders_are_private(secured):
    app, client, households, _ = secured
    household_id = households[0][0]
    owner_id, owner_code = account(app, household_id)
    _, member_code = account(app, household_id, "Another member", "member")
    sign_in(client, owner_code)
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    day = (today + timedelta(days=5)).isoformat()
    profile_id = str(uuid4())
    profile_path = "/api/care/profiles/" + profile_id
    payload = {
        "name": "Test adult",
        "alias": "Test alias",
        "kind": "self",
        "age": 50,
        "country": "AU",
        "conditions": [{"id": str(uuid4()), "name": "Private condition", "review_day": day}],
        "medications": [
            {
                "id": str(uuid4()),
                "name": "Private prescription",
                "instructions": "Provider instruction",
                "refill_day": day,
            }
        ],
    }
    assert client.get("/api/care").json() == {"enabled": False, "profiles": []}
    response = client.put(profile_path, json=payload)
    assert response.status_code == 200
    profile = response.json()["profiles"][0]
    assert {item["title"] for item in profile["suggestions"]} == {
        "Follow up on Private condition",
        "Refill Private prescription",
    }
    with app.state.sessions.begin() as db:
        stored = db.get(CareAccount, (household_id, owner_id))
        assert "Private condition" not in stored.encrypted_data
        assert "Private prescription" not in stored.encrypted_data
        db.add(
            IntegrationConnection(
                household_id=household_id,
                user_id=owner_id,
                provider="google-calendar",
                encrypted_credentials="synthetic",
            )
        )
        db.add(
            AppointmentAccount(
                household_id=household_id,
                user_id=owner_id,
                data={
                    "events": [
                        {"id": "calendar-event", "title": "Test alias mammogram", "day": day}
                    ],
                },
            )
        )
    child_id = str(uuid4())
    pet_id = str(uuid4())
    for identifier, draft in [
        (child_id, {"name": "Test child", "kind": "child", "country": "AU", "age": 4}),
        (pet_id, {"name": "Test pet", "kind": "pet", "species": "Dog", "age": 7}),
    ]:
        assert client.put("/api/care/profiles/" + identifier, json=draft).status_code == 200
    board = client.put("/api/care/settings", json={"enabled": True}).json()
    people = {item["id"]: item for item in board["profiles"]}
    suggestions = {item["title"]: item for item in people[profile_id]["suggestions"]}
    assert suggestions["Check whether BreastScreen applies"]["match"]["day"] == day
    assert suggestions["Ask about a heart health check"]["source_url"].startswith("https://")
    assert "Check your skin cancer risk" in suggestions
    assert "Check when bowel screening is due" in suggestions
    assert people[child_id]["suggestions"][0]["source"] == "National Immunisation Program"
    assert people[pet_id]["suggestions"][0]["source"] == "WSAVA vaccination guidelines"
    refill = suggestions["Refill Private prescription"]["id"]
    decision_url = profile_path + "/suggestions/" + refill
    decision = {"action": "remind", "reminder_day": day}
    response = client.post(decision_url, json=decision)
    assert response.status_code == 200
    assert client.post(decision_url, json=decision).status_code == 200
    tasks = client.get("/api/tasks").json()
    assert len(tasks) == 1
    task = tasks[0]
    assert task["title"] == "Check your private care plan"
    assert task["personal"]
    assert task["conversation_id"] not in {x["id"] for x in client.get("/api/conversations").json()}

    paused = client.put("/api/care/settings", json={"enabled": False}).json()
    assert paused["profiles"][0]["reminders"][0]["title"] == "Refill Private prescription"
    assert paused["profiles"][0]["suggestions"][0]["title"] == "Follow up on Private condition"
    follow_up = paused["profiles"][0]["suggestions"][0]["id"]
    follow_url = profile_path + "/suggestions/" + follow_up
    assert client.post(follow_url, json=decision).status_code == 200
    handled = client.post(follow_url, json={"action": "handled", "completed_on": today.isoformat()})
    assert handled.status_code == 200
    assert len(handled.json()["profiles"][0]["reminders"]) == 1
    sign_in(client, member_code)
    assert client.get("/api/care").json() == {"enabled": False, "profiles": []}
    assert client.post(decision_url, json=decision).status_code == 404
    assert client.delete(profile_path).status_code == 404
    assert client.get("/api/tasks").json() == []
    sign_in(client, owner_code)
    assert client.delete(profile_path).status_code == 200
    assert {task["status"] for task in client.get("/api/tasks").json()} == {"cancelled", "done"}
