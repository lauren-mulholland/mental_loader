"""Care's encrypted records, guideline scope and reminder privacy."""

from datetime import date, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from test_accounts import account
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.accounts import Principal
from mental_loader.app import create_app
from mental_loader.appointments import personal_reminder
from mental_loader.care import Care
from mental_loader.security import Vault
from mental_loader.storage import (
    AppointmentAccount,
    CareAccount,
    Household,
    IntegrationConnection,
    now,
)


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


@pytest.mark.parametrize(("country", "next_month"), [("AU", 18), ("NZ", 15), ("CA", None)])
def test_childhood_suggestions_advance_from_recorded_visits(
    secured, monkeypatch, country, next_month
):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 31)))
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    visits = [
        {"id": str(uuid4()), "category": "vaccination", "service": service, "completed_on": day}
        for service, day in [
            ("4 month vaccines", "2026-01-13"),
            ("6 month vaccinations", "2026-04-17"),
            ("1 Year Vaccinations", "2026-09-03"),
            ("Influenza vaccine", "2026-09-16"),
        ]
    ]
    path = "/api/care/profiles/" + str(uuid4())
    profile = {
        "name": "Sample child",
        "kind": "family",
        "birth_date": "2025-09-03",
        "country": country,
        "routine_care": visits,
    }
    saved = client.put(path, json=profile).raise_for_status().json()["profiles"][0]
    assert len(saved["routine_care"]) == 4
    if next_month is None:
        assert not saved["suggestions"]
        return
    (suggestion,) = saved["suggestions"]
    assert suggestion["title"] == f"Check timing for {next_month}-month vaccinations"
    assert suggestion["recent_care"] == visits[2]["id"]
    assert suggestion["due_on"] is None
    assert suggestion["appointment_title"] == suggestion["service"]

    # A confirmed follow-up on the matched visit replaces the suggestion.
    follow_up = f"{path}/routine/{visits[2]['id']}/follow-up"
    board = client.put(follow_up, json={"kind": "book", "due_on": "2027-03-03"})
    saved = board.raise_for_status().json()["profiles"][0]
    assert not saved["suggestions"]
    assert len(saved["routine_care"]) == 4


def test_finished_vaccination_appointment_informs_the_next_milestone(secured, monkeypatch):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 31)))
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    path = "/api/care/profiles/" + str(uuid4())
    payload = {
        "name": "Sample child",
        "kind": "family",
        "birth_date": "2025-09-03",
        "country": "NZ",
        "routine_care": [
            {
                "id": str(uuid4()),
                "category": "vaccination",
                "service": "12-month immunisations",
            }
        ],
    }
    saved = client.put(path, json=payload).raise_for_status().json()["profiles"][0]
    (suggestion,) = saved["suggestions"]
    appointment = {"id": str(uuid4()), "day": "2026-12-31", "suggestion_id": suggestion["id"]}
    saved = client.put(path + "/appointments", json=appointment).raise_for_status().json()
    assert not saved["profiles"][0]["suggestions"]
    visit = {
        "id": str(uuid4()),
        "category": "vaccination",
        "service": "Vaccinations at the clinic",
        "completed_on": "2026-12-31",
        "completes_appointment_id": appointment["id"],
    }
    saved = client.post(path + "/routine", json=visit).raise_for_status().json()["profiles"][0]
    (updated,) = saved["suggestions"]
    assert updated["title"] == "Check timing for 4-year vaccinations"
    assert updated["recent_care"] == visit["id"]


def test_pet_suggestions_distinguish_a_recent_wellness_visit_from_a_vaccine_series(
    secured, monkeypatch
):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 31)))
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    for age in (0, 5):
        visits = [
            {"id": str(uuid4()), "category": category, "service": service, "completed_on": day}
            for category, service, day in [
                ("vet", "Wellness exam", "2026-11-15"),
                ("vaccination", "First vaccine visit", "2026-11-15"),
                ("vaccination", "Second vaccine visit", "2026-12-15"),
            ]
        ]
        profile_id = str(uuid4())
        path = "/api/care/profiles/" + profile_id
        profiles = (
            client.put(
                path,
                json={
                    "name": "Sample cat",
                    "kind": "pet",
                    "species": "cat",
                    "age": age,
                    "routine_care": visits,
                },
            )
            .raise_for_status()
            .json()["profiles"]
        )
        saved = next(profile for profile in profiles if profile["id"] == profile_id)
        if age == 0:
            (suggestion,) = saved["suggestions"]
            assert "kitten series" in suggestion["reason"]
            assert suggestion["recent_care"] == visits[2]["id"]
        else:
            assert not saved["suggestions"]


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
    }
    for _ in range(2):
        response = client.post(path + "/routine", json=dose).raise_for_status()
        saved = response.json()["profiles"][0]
        assert len(saved["routine_care"]) == 2
        assert vaccine["id"] not in {item["id"] for item in saved["suggestions"]}
        assert "Check the next routine vet visit" in {
            item["title"] for item in saved["suggestions"]
        }

    plan = {"kind": "book", "due_on": next_day, "reminder": "date", "reminder_on": next_day}
    saved = client.put(
        path + "/routine/" + dental["id"] + "/follow-up", json=plan
    ).raise_for_status()
    assert all(
        item.get("routine_record_id") != dental["id"]
        for item in saved.json()["profiles"][0]["suggestions"]
    )
    saved = client.put(path, json={**payload, "country": "AU"}).raise_for_status().json()
    assert len(saved["profiles"][0]["routine_care"]) == 2
    (task,) = client.get("/api/planner").json()["tasks"]
    assert task["reminders"][0]["first_at"] == f"{next_day}T09:00:00"
    assert task["personal"]
    with app.state.sessions() as db:
        stored = db.get(CareAccount, (household_id, owner_id))
        assert "Private dental cleaning" not in stored.encrypted_data

    sign_in(client, other_code)
    assert client.post(path + "/routine", json=dose).status_code == 404
    assert client.get("/api/tasks").json() == []
    sign_in(client, code)
    client.delete(path).raise_for_status()
    assert client.get("/api/planner").json()["tasks"][0]["status"] == "cancelled"


def test_routine_history_uses_specific_service_and_validates_date_precision(secured, monkeypatch):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 31)))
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

    visit = {
        **entry,
        "id": str(uuid4()),
        "service": "Breast screening",
        "completed_month": "2026-11",
    }
    saved = client.post(path + "/routine", json=visit).raise_for_status().json()["profiles"][0]
    titles = {item["title"] for item in saved["suggestions"]}
    assert "Confirm next date for Mammogram" not in titles
    assert "Confirm next date for Breast screening" not in titles
    assert "Check when bowel screening is due" in titles

    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2028, 11, 1)))
    saved = client.get("/api/care").raise_for_status().json()["profiles"][0]
    titles = {item["title"] for item in saved["suggestions"]}
    assert "Confirm next date for Mammogram" not in titles
    assert "Confirm next date for Breast screening" in titles


def test_provider_intervals_preserve_visit_precision_and_reminder_consent(secured, monkeypatch):
    app, client, households, _ = secured
    _, code = account(app, households[0][0])
    sign_in(client, code)
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 1)))
    path = "/api/care/profiles/" + str(uuid4())
    client.put(path, json={"name": "Me", "kind": "self"}).raise_for_status()
    interval = {"kind": "book", "interval": 9, "interval_unit": "months"}
    cases = (
        ({"category": "dental", "completed_on": "2026-05-31"}, "2027-02-28", None),
        ({"category": "vision", "completed_month": "2026-10"}, None, "2027-07"),
        ({"category": "hearing"}, None, None),
    )
    for care, day, month in cases:
        record_id = str(uuid4())
        client.post(path + "/routine", json={"id": record_id, **care}).raise_for_status()
        endpoint = f"{path}/routine/{record_id}/follow-up"
        if day is None:
            assert client.put(endpoint, json={**interval, "reminder": "lead"}).status_code == 422
        if day is None and month is None:
            assert client.put(endpoint, json=interval).status_code == 422
            continue
        board = client.put(endpoint, json=interval).raise_for_status().json()
        plan = next(
            entry["follow_up"]
            for entry in board["profiles"][0]["routine_care"]
            if entry["id"] == record_id
        )
        assert (plan["due_on"], plan["due_month"]) == (day, month)
    assert all(not task["reminders"] for task in client.get("/api/planner").json()["tasks"])


def test_booking_reminder_becomes_a_private_diary_appointment(secured):
    app, client, households, _ = secured
    household = households[0][0]
    _, owner = account(app, household)
    _, other = account(app, household, "Another owner", "member")
    sign_in(client, owner)
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    path = "/api/care/profiles/" + str(uuid4())
    record = str(uuid4())
    client.put(path, json={"name": "Magic", "kind": "pet", "species": "dog"}).raise_for_status()
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    saved = client.post(
        path + "/routine",
        json={
            "id": record,
            "category": "dental",
            "service": "Dental cleaning",
            "completed_on": today.isoformat(),
        },
    ).raise_for_status()
    assert any(
        item.get("routine_record_id") == record
        for item in saved.json()["profiles"][0]["suggestions"]
    )
    due = today + timedelta(days=60)
    reminder = due - timedelta(weeks=3)
    plan = {"kind": "book", "due_on": due.isoformat(), "reminder": "lead"}
    for _ in range(2):
        board = (
            client.put(f"{path}/routine/{record}/follow-up", json=plan).raise_for_status().json()
        )
        assert all(
            item.get("routine_record_id") != record for item in board["profiles"][0]["suggestions"]
        )
    (task,) = client.get("/api/planner").json()["tasks"]
    assert task["title"] == "Book dental cleaning"
    assert task["due_on"] == due.isoformat()
    assert task["reminders"][0]["first_at"] == f"{reminder}T09:00:00"
    assert task["personal"] and task["private"]

    event = {"id": str(uuid4()), "day": due.isoformat(), "time": "10:30", "record_id": record}
    for _ in range(2):
        profile = (
            client.put(path + "/appointments", json=event).raise_for_status().json()["profiles"][0]
        )
        assert [item["id"] for item in profile["appointments"]] == [event["id"]]
    diary = client.get("/api/planner").json()
    assert diary["events"][0]["id"] == event["id"]
    assert diary["events"][0]["for_whom"] == "Magic"
    assert diary["tasks"][0]["status"] == "done"
    assert diary["tasks"][0]["reminders"][0]["next_at"] is None
    (vet,) = [item for item in profile["suggestions"] if item.get("category") == "vet"]
    vet_event = {"id": str(uuid4()), "day": due.isoformat(), "suggestion_id": vet["id"]}
    saved = client.put(path + "/appointments", json=vet_event).raise_for_status().json()
    assert all(item["id"] != vet["id"] for item in saved["profiles"][0]["suggestions"])
    refreshed = client.get("/api/care").raise_for_status().json()
    assert all(item["id"] != vet["id"] for item in refreshed["profiles"][0]["suggestions"])
    sign_in(client, other)
    assert client.get("/api/planner").json()["events"] == []
    assert client.get("/api/planner").json()["tasks"] == []
    assert client.put(path + "/appointments", json=event).status_code == 404


def test_startup_converts_magic_history_once_and_retires_routine_timing(secured):
    app, client, households, settings = secured
    household_id = households[0][0]
    user_id, owner = account(app, household_id)
    sign_in(client, owner)
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    profile_id = str(uuid4())
    path = "/api/care/profiles/" + profile_id
    dose_id, dental_id, vet_id, booster_id = (str(uuid4()) for _ in range(4))
    history = [
        {
            "id": dose_id,
            "category": "parasite",
            "service": "NexGard Spectra",
            "completed_on": (today - timedelta(days=28)).isoformat(),
        },
        {
            "id": dental_id,
            "category": "dental",
            "service": "Dental cleaning",
            "completed_on": "2026-08-05",
        },
        {
            "id": vet_id,
            "category": "vet",
            "service": "Annual vet check; recommended vaccines given",
            "completed_on": "2026-11-02",
        },
        {
            "id": booster_id,
            "category": "vaccination",
            "service": "Vaccine booster",
            "completed_on": "2026-11-20",
        },
    ]
    client.put(
        path, json={"name": "Magic", "kind": "pet", "species": "dog", "routine_care": history}
    ).raise_for_status()
    client.put("/api/care/settings", json={"enabled": True}).raise_for_status()
    scope = f"care:{household_id}:{user_id}"
    vault = Vault(settings.secret_key_path)
    reminder_day = today + timedelta(days=11)
    with app.state.sessions.begin() as db:
        row = db.get(CareAccount, (household_id, user_id))
        data = vault.open(row.encrypted_data, scope)
        principal = Principal(db.get(Household, household_id), user_id, "owner")
        legacy = personal_reminder(
            db, principal, reminder_day, "Check your private care plan", "fixture"
        )
        old = {entry["id"]: entry for entry in data["profiles"][profile_id]["routine_care"]}
        old[dose_id].update(next_kind="interval", follow_up_months=1, remind=False)
        old[dental_id].update(
            next_kind="interval", follow_up_months=12, remind=True, reminder_task_id=legacy.id
        )
        old[vet_id].update(next_kind="provider", next_on="2027-11-02", remind=False)
        row.encrypted_data = vault.seal(data, scope)

    with app.state.sessions.kw["bind"].begin() as connection:
        connection.exec_driver_sql(
            "ALTER TABLE care_accounts DROP COLUMN routine_follow_ups_migrated"
        )
        connection.exec_driver_sql("DELETE FROM schema_revisions WHERE version >= '022'")
    for _ in range(2):
        restarted = create_app(settings, start_worker=False)
        restarted.state.sessions.kw["bind"].dispose()
    with app.state.sessions() as db:
        assert db.get(CareAccount, (household_id, user_id)).routine_follow_ups_migrated
    board = client.get("/api/care").raise_for_status().json()["profiles"][0]
    records = {entry["id"]: entry for entry in board["routine_care"]}
    assert set(records) == {dose_id, dental_id, vet_id, booster_id}
    assert "follow_up" not in records[booster_id]
    assert not board["suggestions"]
    for entry in records.values():
        assert (
            not {"next_kind", "next_on", "follow_up_months", "remind", "reminder_task_id"}
            & entry.keys()
        )
    diary = client.get("/api/planner").json()
    tasks = {task["care_record_id"]: task for task in diary["tasks"]}
    assert set(tasks) == {dose_id, dental_id, vet_id}
    assert tasks[dental_id]["due_on"] == "2027-08-05"
    assert tasks[dental_id]["reminders"][0]["first_at"] == f"{reminder_day}T09:00:00"
    assert records[dental_id]["follow_up"]["interval"] == {"amount": 12, "unit": "months"}
    assert tasks[vet_id]["due_on"] == "2027-11-02"
    assert not tasks[vet_id]["reminders"]
    assert tasks[dose_id]["care_follow_up_kind"] == "dose"
    assert not tasks[dose_id]["reminders"]
    assert diary["events"] == []
    assert client.get("/api/tasks").json()[0]["status"] == "cancelled"
    assert client.put(f"{path}/routine/{dental_id}/next", json={}).status_code in {404, 405}

    entry = {
        "id": str(uuid4()),
        "category": "parasite",
        "service": "NexGard Spectra",
        "completed_on": today.isoformat(),
    }
    client.post(path + "/routine", json=entry).raise_for_status()
    tasks = client.get("/api/planner").json()["tasks"]
    assert next(task for task in tasks if task["care_record_id"] == dose_id)["status"] == "done"


def test_edit_and_delete_care_history_preserves_linked_work(secured):
    app, client, households, _ = secured
    _, owner = account(app, households[0][0])
    _, other = account(app, households[0][0], "Another member", "member")
    sign_in(client, owner)
    today = now().astimezone(ZoneInfo("Australia/Sydney")).date()
    path = "/api/care/profiles/" + str(uuid4())
    client.put(path, json={"name": "Me", "kind": "self"}).raise_for_status()
    entry = {
        "category": "dental",
        "service": "Dentist; book again",
        "completed_on": today.isoformat(),
    }
    record = str(uuid4())
    client.post(path + "/routine", json={**entry, "id": record}).raise_for_status()
    url = f"{path}/routine/{record}"
    due = (today + timedelta(days=60)).isoformat()
    plan = {"kind": "book", "due_on": due, "reminder": "lead"}
    client.put(url + "/follow-up", json=plan).raise_for_status()
    (before,) = client.get("/api/planner").json()["tasks"]
    edit = {**entry, "expected_revision": 1, "service": "Dental cleaning"}
    assert client.put(url, json={**edit, "completed_on": due}).status_code == 422
    saved = client.put(url, json=edit).raise_for_status().json()["profiles"][0]["routine_care"][0]
    assert saved["service"] == "Dental cleaning"
    assert saved["follow_up"]["task_id"] == before["id"]
    assert saved["revision"] == 2
    assert client.get("/api/planner").json()["tasks"] == [before]
    assert client.delete(url, params={"revision": 1}).status_code == 409
    sign_in(client, other)
    assert client.put(url, json=edit).status_code == 404
    assert client.delete(url, params={"revision": 2}).status_code == 404
    sign_in(client, owner)
    deleted = client.delete(url, params={"revision": 2}).raise_for_status().json()
    assert deleted["profiles"][0]["routine_care"] == []
    (cancelled,) = client.get("/api/planner").json()["tasks"]
    assert cancelled["status"] == "cancelled"
    assert cancelled["reminders"][0]["next_at"] is None

    record = str(uuid4())
    client.post(path + "/routine", json={**entry, "id": record}).raise_for_status()
    event = {"id": str(uuid4()), "day": due, "record_id": record}
    client.put(path + "/appointments", json=event).raise_for_status()
    saved = (
        client.delete(f"{path}/routine/{record}", params={"revision": 1}).raise_for_status().json()
    )
    assert saved["profiles"][0]["routine_care"] == []
    assert saved["profiles"][0]["appointments"][0]["record_id"] is None
    assert client.get("/api/planner").json()["events"][0]["id"] == event["id"]
