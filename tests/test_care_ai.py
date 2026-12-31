"""Model reviews use encrypted Care data and never send real data in tests."""

import json
from datetime import date, timedelta
from uuid import uuid4

import httpx
import pytest
from test_accounts import account
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader import care_ai
from mental_loader.backups import create_backup, restore_backup
from mental_loader.care import Care
from mental_loader.security import Vault
from mental_loader.storage import CareAccount, database


def dental_suggestion():
    return {
        "key": "dental-review",
        "category": "dental",
        "title": "Confirm dental follow-up timing",
        "reason": "Ask when to return after the recorded dental visit.",
        "record": "visit-1",
        "for_record": True,
    }


@pytest.fixture
def review_profile(secured, monkeypatch):
    app, client, households, settings = secured
    settings.care_ai_model = "fixture-model"
    settings.care_ai_api_key = "fixture-key"
    monkeypatch.setattr(care_ai, "DEBOUNCE", timedelta())
    monkeypatch.setattr(Care, "today", staticmethod(lambda _: date(2026, 12, 31)))
    household_id = households[0][0]
    user_id, code = account(app, household_id)
    sign_in(client, code)
    identifier = str(uuid4())
    path = "/api/care/profiles/" + identifier
    entry = {
        "id": str(uuid4()),
        "category": "dental",
        "service": "SampleName Dental exam",
        "completed_on": "2026-12-07",
    }
    client.put(
        path,
        json={
            "name": "SampleName",
            "kind": "pet",
            "species": "cat",
            "birth_date": "2019-06-03",
            "country": "NZ",
            "region": "NZ-WGN",
            "routine_care": [entry],
        },
    ).raise_for_status()
    return app, client, path, entry, household_id, user_id, code


def test_consented_model_review_refreshes_after_a_recorded_follow_up(review_profile, monkeypatch):
    app, client, path, entry, household_id, user_id, code = review_profile
    inputs = []
    client_class = httpx.Client

    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "fixture-model"
        assert body["store"] is False
        assert "tools" not in body
        payload = json.loads(body["messages"][1]["content"])
        inputs.append(payload)
        assert not any(
            token in request.content.decode()
            for token in ("SampleName", "2019-06-03", entry["id"], user_id)
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"suggestions": [dental_suggestion()]}),
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(
        care_ai.httpx,
        "Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(respond), **kwargs),
    )
    assert client.post(path + "/ai-review").status_code == 409
    app.state.care.reviews.process()
    assert inputs == []
    profile = client.put(path + "/ai-suggestions", json={"enabled": True}).raise_for_status()
    assert profile.json()["profiles"][0]["ai_suggestions"]["status"] == "reviewing"
    app.state.care.reviews.process()
    assert inputs[0]["profile"]["age"] == {"years": 7}
    assert inputs[0]["profile"]["species"] == "cat"
    assert inputs[0]["profile"]["region"] == "Greater Wellington"
    assert inputs[0]["visits"][0]["service"] == "[profile detail] Dental exam"
    profile = client.get("/api/care").raise_for_status().json()["profiles"][0]
    (suggestion,) = profile["suggestions"]
    assert suggestion["ai"] and suggestion["routine_record_id"] == entry["id"]
    with app.state.sessions() as db:
        stored = db.get(CareAccount, (household_id, user_id))
        assert suggestion["title"] not in stored.encrypted_data
        assert stored.ai_review_due_at is None

    _, outsider = account(app, household_id, "Other", "member")
    sign_in(client, outsider)
    assert client.put(path + "/ai-suggestions", json={"enabled": True}).status_code == 404
    sign_in(client, code)

    saved = (
        client.put(
            f"{path}/routine/{entry['id']}/follow-up",
            json={"kind": "book", "due_on": "2027-02-10"},
        )
        .raise_for_status()
        .json()["profiles"][0]
    )
    assert saved["ai_suggestions"]["status"] == "reviewing"
    assert not saved["suggestions"]
    app.state.care.reviews.process()
    assert inputs[1]["visits"][0]["follow_up"] == {"kind": "book", "due": "2027-02-10"}
    saved = client.get("/api/care").raise_for_status().json()["profiles"][0]
    assert saved["ai_suggestions"]["status"] == "ready"
    assert not saved["suggestions"]
    app.state.care.reviews.process()
    assert len(inputs) == 2


def test_in_flight_review_cannot_replace_newer_data_and_manual_refresh_recovers(
    review_profile, monkeypatch
):
    app, client, path, _, *_ = review_profile
    reviews = app.state.care.reviews
    inputs = []

    def respond(_, payload):
        inputs.append(payload)
        if len(inputs) == 1:
            client.post(
                path + "/routine",
                json={
                    "id": str(uuid4()),
                    "category": "vet",
                    "service": "Wellness exam",
                    "completed_on": "2026-12-20",
                },
            ).raise_for_status()
            return care_ai.ModelReview(suggestions=[dental_suggestion()])
        if len(inputs) == 2:
            raise httpx.ReadTimeout("Synthetic provider failure")
        return care_ai.ModelReview(suggestions=[])

    monkeypatch.setattr(care_ai, "request_review", respond)
    client.put(path + "/ai-suggestions", json={"enabled": True}).raise_for_status()
    reviews.process()
    saved = client.get("/api/care").raise_for_status().json()["profiles"][0]
    assert saved["ai_suggestions"]["status"] == "reviewing"
    assert not saved["suggestions"]
    reviews.process()
    assert inputs[1]["visits"][0]["service"] == "Wellness exam"
    failed = client.get("/api/care").raise_for_status().json()["profiles"][0]
    assert failed["ai_suggestions"]["status"] == "failed"
    reviews.process()
    assert len(inputs) == 2

    client.post(path + "/ai-review").raise_for_status()
    reviews.process()
    ready = client.get("/api/care").raise_for_status().json()["profiles"][0]
    assert ready["ai_suggestions"]["status"] == "ready"
    assert len(inputs) == 3
    client.post(path + "/ai-review").raise_for_status()
    client.put(path + "/ai-suggestions", json={"enabled": False}).raise_for_status()
    reviews.process()
    assert len(inputs) == 3


def test_restoring_care_does_not_resume_model_reviews(
    review_profile, tmp_path, restore_database_url
):
    app, client, path, entry, household_id, user_id, _ = review_profile
    client.put(path + "/ai-suggestions", json={"enabled": True}).raise_for_status()
    settings = app.state.care.settings
    archive = tmp_path / "care-backup.enc"
    create_backup(app.state.sessions, settings, archive)
    restore_backup(settings, archive, restore_database_url, tmp_path / "restored-homes")
    engine, sessions = database(restore_database_url)
    try:
        with sessions() as db:
            restored = db.get(CareAccount, (household_id, user_id))
            private = Vault(settings.secret_key_path).open(
                restored.encrypted_data, f"care:{household_id}:{user_id}"
            )
            assert restored.ai_review_due_at is None
            assert "ai_reviews" not in private
            assert private["profiles"][path.split("/")[-1]]["routine_care"][0]["id"] == entry["id"]
    finally:
        engine.dispose()
