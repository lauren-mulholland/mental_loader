from datetime import UTC, date, datetime
from uuid import uuid4

from conftest import login

from mental_loader.holidays import Holiday, holiday_date


def test_australian_occasion_dates():
    assert holiday_date(Holiday.MOTHERS_DAY, 2027) == date(2027, 5, 9)
    assert holiday_date(Holiday.FATHERS_DAY, 2027) == date(2027, 9, 5)
    assert holiday_date(Holiday.EASTER, 2027) == date(2027, 3, 28)


def test_holiday_steps_are_scoped_and_reconciled(context, monkeypatch):
    _, client, households, _ = context
    stamp = [datetime(2026, 11, 30, 10, tzinfo=UTC)]
    monkeypatch.setattr("mental_loader.holidays.now", lambda: stamp[0])
    login(client, households[0][1])
    chat = client.post("/api/conversations").json()["id"]
    path = f"/api/events/{chat}"
    preferences = {
        "conversation_id": chat,
        "revision": 0,
        "plans": {"christmas": ["gift", "host", "visit"], "easter": []},
    }
    assert client.get(path).json()["holidays"]["occurrences"] == []
    saved = client.put("/api/events/holidays", json=preferences)
    assert saved.status_code == 200
    assert saved.json()["plans"]["easter"] == []
    assert saved.json()["occurrences"][0]["id"] == "christmas:2026-12-25"
    easter = [row for row in saved.json()["occurrences"] if row["holiday"] == "easter"]
    assert easter and easter[0]["actions"] == []
    assert not any(
        task["holiday_occurrence"].startswith("easter:")
        for task in client.get("/api/tasks").json()
        if task["holiday_occurrence"]
    )

    def christmas():
        return {
            t["title"]: t
            for t in client.get("/api/tasks").json()
            if t["holiday_occurrence"] == "christmas:2026-12-25"
        }

    steps = christmas()
    assert len(steps) == 3
    assert steps["Christmas: Arrange gifts"]["due_at"].startswith("2026-12-10T22:00")
    gift_id = steps["Christmas: Arrange gifts"]["id"]
    assert client.post(f"/api/tasks/{gift_id}/complete").status_code == 200
    assert client.put("/api/events/holidays", json=preferences).status_code == 409
    preferences.update(revision=1, plans={"christmas": ["gift", "visit"]})
    assert client.put("/api/events/holidays", json=preferences).status_code == 200
    edited = christmas()
    assert edited["Christmas: Arrange gifts"]["id"] == gift_id
    assert edited["Christmas: Arrange gifts"]["status"] == "done"
    assert edited["Christmas: Organise hosting"]["status"] == "cancelled"
    assert edited["Christmas: Confirm visit plans"]["status"] == "open"

    stamp[0] = datetime(2028, 1, 1, 10, tzinfo=UTC)
    headers = {"Authorization": "Bearer " + households[0][1]}
    for _ in range(2):
        assert client.post("/api/tool/dispatch-reminders", headers=headers).status_code == 200
    new_year = [
        t
        for t in client.get("/api/tasks").json()
        if t["holiday_occurrence"] == "christmas:2028-12-25"
    ]
    assert len(new_year) == 2

    login(client, households[1][1])
    assert client.get(path).status_code == 404
    assert client.put("/api/events/holidays", json=preferences).status_code == 404


def test_holiday_gift_dates_reconcile_without_changing_completed_work(context, monkeypatch):
    _, client, households, _ = context
    stamp = [datetime(2026, 11, 1, 10, tzinfo=UTC)]
    monkeypatch.setattr("mental_loader.holidays.now", lambda: stamp[0])
    login(client, households[0][1])
    chat = client.post("/api/conversations").json()["id"]
    avery, robin = str(uuid4()), str(uuid4())
    for person_id, name in [(avery, "Avery"), (robin, "Robin")]:
        response = client.post(
            "/api/events/people",
            json={"conversation_id": chat, "person_id": person_id, "name": name},
        )
        assert response.status_code == 200

    def christmas(year):
        return {
            task["title"].removeprefix("Christmas: "): task
            for task in client.get("/api/tasks").json()
            if task["holiday_occurrence"] == f"christmas:{year}-12-25"
        }

    plan = {
        "recipients": [avery, robin],
        "guests": [robin],
        "timing": {
            "gift": {"lead_days": 30, "override_for": "2026-12-25", "due_on": "2026-12-05"},
            "book": {"lead_days": 25},
        },
    }
    preferences = {
        "conversation_id": chat,
        "revision": 0,
        "plans": {"christmas": ["gift", "host", "book"]},
        "details": {"christmas": plan},
    }
    assert client.put("/api/events/holidays", json=preferences).status_code == 200
    tasks = christmas(2026)
    assert set(tasks) == {
        "Buy a gift for Avery",
        "Buy a gift for Robin",
        "Organise hosting",
        "Make a reservation",
    }
    assert tasks["Organise hosting"]["holiday_guests"] == ["Robin"]
    assert tasks["Make a reservation"]["due_at"].startswith("2026-11-29T22:00")
    first = tasks["Buy a gift for Avery"]
    second = tasks["Buy a gift for Robin"]
    assert first["due_at"].startswith("2026-12-04T22:00")
    assert client.post(f"/api/tasks/{first['id']}/complete").status_code == 200

    preferences["revision"] = 1
    plan["recipients"] = [robin, str(uuid4())]
    assert client.put("/api/events/holidays", json=preferences).status_code == 404
    plan["recipients"] = [robin]
    plan["timing"]["gift"] = {"lead_days": 20}
    assert client.put("/api/events/holidays", json=preferences).status_code == 200
    tasks = christmas(2026)
    assert tasks["Buy a gift for Avery"]["status"] == "done"
    assert tasks["Buy a gift for Avery"]["due_at"] == first["due_at"]
    assert tasks["Buy a gift for Robin"]["id"] == second["id"]
    assert tasks["Buy a gift for Robin"]["due_at"] == second["due_at"]

    preferences["revision"] = 2
    plan["timing"]["gift"] = {"lead_days": 30}
    assert client.put("/api/events/holidays", json=preferences).status_code == 200
    assert christmas(2026)["Buy a gift for Robin"]["due_at"].startswith("2026-11-24T22:00")
    preferences["revision"] = 3
    plan["timing"]["gift"] |= {"override_for": "2026-12-25", "due_on": "2026-12-05"}
    assert client.put("/api/events/holidays", json=preferences).status_code == 200

    stamp[0] = datetime(2027, 1, 1, 10, tzinfo=UTC)
    headers = {"Authorization": "Bearer " + households[0][1]}
    assert client.post("/api/tool/dispatch-reminders", headers=headers).status_code == 200
    assert christmas(2027)["Buy a gift for Robin"]["due_at"].startswith("2027-11-24T22:00")
