import base64
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from mental_loader.storage import HouseholdInvitation, now

ORIGIN = "http://localhost:8000"
PASSWORD = "a fixture passphrase"


def sign_up(client, name):
    credentials = {"email": f"{name.lower()}@example.com", "password": PASSWORD}
    response = client.post("/api/signup", json={"name": name, **credentials})
    assert response.status_code == 201, response.text
    assert response.json()["recovery_code"]
    return credentials


def create_household(client, name):
    body = {"name": name, "timezone": "Australia/Sydney", "request_id": str(uuid4())}
    response = client.post("/api/households", json=body)
    assert response.status_code == 201, response.text
    assert client.post("/api/households", json=body).json() == response.json()
    return response.json()["id"]


def invite(client, email):
    response = client.post("/api/household/invitations", json={"email": email})
    assert response.status_code == 201, response.text
    data = response.json()
    assert urlsplit(data["url"]).query == ""
    token = parse_qs(urlsplit(data["url"]).fragment)["invite"][0]
    return data["id"], {"token": token}


def test_signup_can_sign_back_in_without_a_household(context):
    _, client, _, _ = context
    credentials = sign_up(client, "New")
    assert client.get("/api/account/session").json()["households"] == []
    assert client.get("/api/planner").status_code == 403
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/account/session").status_code == 401
    assert client.post("/api/login/options", json=credentials).json() == []
    assert client.post("/api/login", json=credentials).status_code == 200
    assert client.get("/api/account/session").json()["active_household_id"] is None
    previous = client.cookies.get("ml_session")
    household = create_household(client, "New home")
    assert client.cookies.get("ml_session") != previous
    assert client.get("/api/me").json()["role"] == "owner"
    assert client.get("/api/account/session").json()["active_household_id"] == household


def test_invited_member_can_switch_households_without_crossing_private_scopes(context, tmp_path):
    app, owner, _, settings = context
    key = tmp_path / "fixture.key"
    key.write_bytes(base64.urlsafe_b64encode(secrets.token_bytes(32)))
    key.chmod(0o600)
    settings.secret_key_path = key
    sign_up(owner, "Owner")
    shared_household = create_household(owner, "Shared home")
    shared_chat = owner.get("/api/conversations").json()[0]["id"]
    private = owner.post("/api/conversations", json={"visibility": "private"}).json()
    assert (
        owner.put(
            "/api/planner/tasks",
            json={
                "id": str(uuid4()),
                "title": "Shared task",
                "conversation_id": shared_chat,
            },
        ).status_code
        == 200
    )
    assert (
        owner.put(
            "/api/planner/tasks",
            json={
                "id": str(uuid4()),
                "title": "Private task",
                "conversation_id": private["id"],
            },
        ).status_code
        == 200
    )

    with (
        TestClient(app, headers={"Origin": ORIGIN}) as guest,
        TestClient(
            app,
            headers={"Origin": ORIGIN},
        ) as other,
    ):
        credentials = sign_up(guest, "Guest")
        sign_up(other, "Other")
        personal_household = create_household(guest, "Personal home")
        invited_id, original = invite(owner, credentials["email"])
        assert other.post("/api/invitations/preview", json=original).status_code == 404
        assert other.post("/api/invitations/accept", json=original).status_code == 404
        assert (
            guest.post(
                "/api/account/household",
                json={
                    "household_id": shared_household,
                },
            ).status_code
            == 404
        )
        assert owner.delete(f"/api/household/invitations/{invited_id}").status_code == 200
        assert guest.post("/api/invitations/accept", json=original).status_code == 404

        _, expired = invite(owner, credentials["email"])
        with app.state.sessions.begin() as db:
            row = db.scalar(select(HouseholdInvitation))
            row.expires_at = now() - timedelta(seconds=1)
        assert guest.post("/api/invitations/accept", json=expired).status_code == 404

        _, token = invite(owner, credentials["email"])
        assert guest.post("/api/invitations/preview", json=token).json() == {
            "household": "Shared home"
        }
        assert guest.post("/api/invitations/accept", json=token).json() == {"id": shared_household}
        assert guest.post("/api/invitations/accept", json=token).status_code == 404
        assert (
            guest.post(
                "/api/household/invitations", json={"email": "other@example.com"}
            ).status_code
            == 403
        )
        assert guest.get("/api/me").json()["role"] == "member"
        assert [task["title"] for task in guest.get("/api/planner").json()["tasks"]] == [
            "Shared task"
        ]
        assert private["id"] not in [row["id"] for row in guest.get("/api/conversations").json()]

        session = guest.get("/api/account/session").json()
        assert {row["id"] for row in session["households"]} == {
            shared_household,
            personal_household,
        }
        assert (
            guest.post(
                "/api/account/household", json={"household_id": personal_household}
            ).status_code
            == 200
        )
        assert guest.get("/api/me").json()["role"] == "owner"
        assert guest.get("/api/planner").json()["tasks"] == []
        stale = guest.get("/api/planner", headers={"X-Mental-Loader-Household": shared_household})
        assert stale.status_code == 409
        assert stale.headers["X-Mental-Loader-Reload"] == "1"
        assert guest.post("/api/logout").status_code == 200
        assert len(guest.post("/api/login/options", json=credentials).json()) == 2
        assert (
            guest.post(
                "/api/login",
                json={
                    **credentials,
                    "household_id": shared_household,
                },
            ).status_code
            == 200
        )
        assert guest.get("/api/me").json()["household_id"] == shared_household
