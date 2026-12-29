"""Care's encrypted records, guideline scope and reminder privacy."""

from datetime import date, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from test_accounts import account
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.care import Care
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


def test_family_profiles_use_age_for_childhood_immunisation(secured, monkeypatch):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 28)))
    assert client.put("/api/care/settings", json={"enabled": True}).is_success

    profile_id = str(uuid4())
    path = f"/api/care/profiles/{profile_id}"
    profile = {
        "name": "Test family member",
        "kind": "adult",
        "birth_date": "2025-08-01",
        "country": "AU",
        "region": "AU-NSW",
    }
    assert client.put(path, json=profile).is_success
    (saved,) = client.get("/api/care").json()["profiles"]
    assert saved["kind"] == "adult"
    assert saved["age_group"] == "child"
    (suggestion,) = saved["suggestions"]
    assert suggestion["title"] == "Check the childhood immunisation record"

    profile["kind"] = "family"
    (saved,) = client.put(path, json=profile).json()["profiles"]
    assert saved["kind"] == "family"
    assert saved["suggestions"] == [suggestion]

    profile["birth_date"] = "2021-12-28"
    (saved,) = client.put(path, json=profile).json()["profiles"]
    assert saved["age_group"] == "child"
    assert saved["suggestions"] == []

    profile["birth_date"] = "2008-12-28"
    (saved,) = client.put(path, json=profile).json()["profiles"]
    assert saved["age_group"] == "adult"
    assert all(item["id"] != suggestion["id"] for item in saved["suggestions"])

    profile["birth_date"] = None
    (saved,) = client.put(path, json=profile).json()["profiles"]
    assert saved["age_group"] is None
    assert saved["suggestions"] == []


def test_care_guidance_location_and_prescription_supply(secured):
    import calendar

    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    dates = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    year = dates.year - 1
    feb_end = date(year, 2, calendar.monthrange(year, 2)[1]).isoformat()
    countries = client.get("/api/care/locations").json()
    assert len(countries) > 200 and {"code": "CA", "name": "Canada"} in countries
    provinces = client.get("/api/care/locations?country=CA").json()
    assert {"code": "CA-ON", "name": "Ontario"} in provinces
    assert all(region["code"].startswith("CA-") for region in provinces)
    assert client.get("/api/care/locations?country=ZZ").status_code == 422

    path = "/api/care/profiles/" + str(uuid4())
    payload = {
        "name": "Fixture adult",
        "kind": "self",
        "age": 50,
        "country": "AU",
        "region": "NSW",
        "medications": [
            {
                "id": str(uuid4()),
                "name": "Test medication",
                "refill_day": f"{year}-04-01",
                "review_day": f"{year}-05-01",
            }
        ],
    }
    saved = client.put(path, json=payload).json()["profiles"][0]
    assert saved["region_name"] == "New South Wales"
    assert saved["medications"][0]["plan"]["supply_end"] == f"{year}-04-01"
    del payload["age"]
    saved = client.put(path, json=payload).json()["profiles"][0]
    assert saved["age"] == 50

    payload.update(country="CA", region="AU-NSW")
    assert client.put(path, json=payload).status_code == 422
    payload.update(country="CA", region="CA-ON", birth_date=f"{year - 48}-01-01")
    medication = payload["medications"][0]
    medication.update(
        {
            "last_reviewed": f"{year}-01-31",
            "review_mode": "interval",
            "review_months": 1,
            "last_collection": f"{year}-01-31",
            "supply_length": 1,
            "supply_unit": "months",
            "repeats_allowed": 2,
            "repeats_collected": 2,
        }
    )
    client.put("/api/care/settings", json={"enabled": True})
    saved = client.put(path, json=payload).json()["profiles"][0]
    assert saved["age"] is None
    assert (saved["country_name"], saved["region_name"]) == ("Canada", "Ontario")
    assert saved["medications"][0]["plan"] == {
        "supply_end": feb_end,
        "next_review": feb_end,
        "repeats_remaining": 0,
    }
    assert saved["medications"][0]["refill_day"] is None
    (renewal,) = saved["suggestions"]
    assert renewal["title"] == "Plan a prescription renewal for Test medication"
    assert renewal["due_on"] == feb_end

    without_review_fields = {
        key: value
        for key, value in medication.items()
        if key not in {"review_day", "review_mode", "review_months", "last_reviewed"}
    }
    without_review_fields.update(last_collection=None, supply_length=None, refill_day=None)
    saved = client.put(path, json={**payload, "medications": [without_review_fields]}).json()[
        "profiles"
    ][0]
    assert saved["medications"][0]["plan"]["next_review"] == feb_end
    (undated_renewal,) = saved["suggestions"]
    assert undated_renewal["title"] == renewal["title"]
    assert undated_renewal["due_on"] is None

    medication.update(
        {
            "refill_day": None,
            "review_mode": "date",
            "review_day": f"{year}-05-01",
            "last_collection": f"{year}-02-15",
            "supply_length": 2,
            "supply_unit": "weeks",
            "repeats_allowed": None,
            "repeats_collected": 1,
        }
    )
    saved = client.put(path, json=payload).json()["profiles"][0]
    assert saved["medications"][0]["plan"] == {
        "supply_end": (date(year, 2, 15) + timedelta(weeks=2)).isoformat(),
        "next_review": f"{year}-05-01",
        "repeats_remaining": None,
    }
    (refill,) = saved["suggestions"]
    assert refill["title"] == "Refill Test medication"
    medication["repeats_allowed"] = 0
    assert client.put(path, json=payload).status_code == 422


def test_care_saves_the_supply_end_and_zero_repeats_directly(secured):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    end = (today + timedelta(days=63)).isoformat()
    review_day = (today + timedelta(days=14)).isoformat()
    path = "/api/care/profiles/" + str(uuid4())
    medication_id = str(uuid4())
    profile = {"name": "Fixture adult", "kind": "self"}
    legacy = {"id": medication_id, "name": "Fixture medication", "review_day": review_day}
    assert client.put(path, json={**profile, "medications": [legacy]}).status_code == 200

    medication = {
        "id": medication_id,
        "name": "Fixture medication",
        "days_per_repeat": 30,
        "supply_end_on": end,
        "repeats_remaining": 0,
    }
    client.put("/api/care/settings", json={"enabled": True})
    saved = client.put(path, json={**profile, "medications": [medication]}).json()["profiles"][0]
    assert saved["medications"][0]["plan"] == {
        "supply_end": end,
        "next_review": review_day,
        "repeats_remaining": 0,
    }
    (renewal,) = saved["suggestions"]
    assert renewal["title"] == "Plan a prescription renewal for Fixture medication"
    assert renewal["due_on"] == end

    medication.update(supply_end_on=None, repeats_remaining=None)
    saved = client.put(path, json={**profile, "medications": [medication]}).json()["profiles"][0]
    assert saved["medications"][0]["plan"] == {
        "supply_end": None,
        "next_review": review_day,
        "repeats_remaining": None,
    }
    assert saved["suggestions"] == []


def test_routine_history_links_only_matching_care_and_keeps_private_reminders(secured):
    app, client, households, _ = secured
    household_id = households[0][0]
    owner_id, code = account(app, household_id)
    _, other_code = account(app, household_id, "Another owner", "member")
    sign_in(client, code)
    path = "/api/care/profiles/" + str(uuid4())
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    next_day = (today + timedelta(days=10)).isoformat()
    dental = {
        "id": str(uuid4()),
        "category": "dental",
        "service": "Private dental cleaning",
        "completed_month": today.isoformat()[:7],
    }
    payload = {"name": "Milo", "kind": "pet", "species": "Dog", "country": "NZ"}
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    response = client.put(path, json={**payload, "routine_care": [dental]})
    saved = response.raise_for_status().json()["profiles"][0]
    vaccine = next(item for item in saved["suggestions"] if item.get("category") == "vaccination")
    assert saved["routine_care"][0]["completed_month"] == dental["completed_month"]
    assert saved["routine_care"][0]["completed_on"] is None
    assert client.get("/api/tasks").json() == []

    dose = {
        "id": str(uuid4()),
        "category": "vaccination",
        "service": "Rabies",
        "suggestion_id": vaccine["id"],
        "next_kind": "provider",
        "next_on": next_day,
        "remind": True,
    }
    for _ in range(2):
        response = client.post(path + "/routine", json=dose).raise_for_status()
        saved = response.json()["profiles"][0]
        assert len(saved["routine_care"]) == 2
        assert vaccine["id"] not in {item["id"] for item in saved["suggestions"]}
        assert "Check the next routine vet visit" in {
            item["title"] for item in saved["suggestions"]
        }

    timing = {"next_kind": "check", "next_on": next_day, "remind": False}
    saved = client.put(path + "/routine/" + dental["id"] + "/next", json=timing).raise_for_status()
    follow_ups = saved.json()["profiles"][0]["suggestions"]
    assert any(
        item.get("routine_record_id") == dental["id"] and item["due_on"] == next_day
        for item in follow_ups
    )
    saved = client.put(path, json={**payload, "country": "AU"}).raise_for_status().json()
    assert len(saved["profiles"][0]["routine_care"]) == 2
    (task,) = client.get("/api/tasks").json()
    assert task["title"] == "Check your private care plan"
    assert task["personal"]
    with app.state.sessions() as db:
        stored = db.get(CareAccount, (household_id, owner_id))
        assert "Private dental cleaning" not in stored.encrypted_data

    sign_in(client, other_code)
    assert client.post(path + "/routine", json=dose).status_code == 404
    assert client.get("/api/tasks").json() == []
    sign_in(client, code)
    client.delete(path).raise_for_status()
    assert client.get("/api/tasks").json()[0]["status"] == "cancelled"


def test_routine_history_uses_specific_service_and_validates_date_precision(secured):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    path = "/api/care/profiles/" + str(uuid4())
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    profile = {"name": "Me", "kind": "self", "age": 53, "country": "AU"}
    client.put(path, json=profile).raise_for_status()
    entry = {"id": str(uuid4()), "category": "screening", "service": "Mammogram"}
    invalid = {**entry, "completed_on": "2026-01-05", "completed_month": "2026-01"}
    assert client.post(path + "/routine", json=invalid).status_code == 422
    saved = client.post(path + "/routine", json=entry).raise_for_status().json()["profiles"][0]
    titles = {item["title"] for item in saved["suggestions"]}
    assert "Check whether BreastScreen applies" not in titles
    assert "Check when bowel screening is due" in titles
    assert "Confirm next date for Mammogram" in titles
    assert (
        next(
            item["source"]
            for item in saved["suggestions"]
            if item["title"] == "Confirm next date for Mammogram"
        )
        == "BreastScreen Australia"
    )


def test_provider_intervals_preserve_visit_precision_and_reminder_consent(secured, monkeypatch):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 1)))
    path = "/api/care/profiles/" + str(uuid4())
    interval = {"next_kind": "interval", "follow_up_months": 9}
    dental = {
        "id": str(uuid4()),
        "category": "dental",
        "service": "Dental cleaning",
        "completed_on": "2026-05-31",
        **interval,
    }
    profile = {"name": "Me", "kind": "self", "country": "AU", "routine_care": [dental]}
    saved = client.put(path, json=profile).raise_for_status().json()["profiles"][0]
    (exact,) = saved["suggestions"]
    assert exact["due_on"] == "2027-02-28"
    assert "due_month" not in exact
    assert saved["routine_care"][0]["follow_up_months"] == 9

    eye = {
        "id": str(uuid4()),
        "category": "vision",
        "service": "Eye exam",
        "completed_month": "2026-10",
    }
    client.post(path + "/routine", json=eye).raise_for_status()
    endpoint = path + "/routine/" + eye["id"] + "/next"
    assert client.put(endpoint, json={**interval, "remind": True}).status_code == 422
    for _ in range(2):
        saved = client.put(endpoint, json=interval).raise_for_status().json()["profiles"][0]
    estimate = next(item for item in saved["suggestions"] if item["routine_record_id"] == eye["id"])
    assert estimate["due_month"] == "2027-07"
    assert estimate["due_on"] is None

    unknown = {"id": str(uuid4()), "category": "hearing", **interval}
    assert (
        client.post(path + "/routine", json={**unknown, "next_on": "2027-01-01"}).status_code == 422
    )
    saved = client.post(path + "/routine", json=unknown).raise_for_status().json()["profiles"][0]
    pending = next(
        item for item in saved["suggestions"] if item["routine_record_id"] == unknown["id"]
    )
    assert pending["due_on"] is None and "due_month" not in pending
    assert client.get("/api/tasks").json() == []


def test_exact_provider_interval_can_schedule_one_private_reminder(secured):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    day = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    path = "/api/care/profiles/" + str(uuid4())
    client.put(path, json={"name": "Me", "kind": "self"}).raise_for_status()
    timing = {
        "id": str(uuid4()),
        "category": "dental",
        "completed_on": day.isoformat(),
        "next_kind": "interval",
        "follow_up_months": 9,
        "remind": True,
    }
    for _ in range(2):
        saved = client.post(path + "/routine", json=timing).raise_for_status().json()["profiles"][0]
        assert saved["suggestions"] == []
        assert saved["routine_care"][0]["reminder_status"] == "open"
    (task,) = client.get("/api/tasks").json()
    assert task["personal"]
    assert task["title"] == "Check your private care plan"
