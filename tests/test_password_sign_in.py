from conftest import login

from mental_loader.accounts import grant_membership, provision_account, recovery_code
from mental_loader.storage import LoginSession, User, digest


def test_upgrade_and_recover_existing_account(context):
    app, client, households, _ = context
    first, second = [household_id for household_id, _ in households]
    with app.state.sessions.begin() as db:
        owner, code = provision_account(db, first, "Owner", "owner")
        user_id = owner.id
        grant_membership(db, second, user_id, "owner")
        prior_recovery = recovery_code(db, owner)
    email = "Owner@example.com"
    password = "a long fixture password"
    credentials = {"email": email, "password": password}
    setup = {**credentials, "access_code": code}
    assert client.post("/api/account/password", json=setup).status_code == 401

    assert (
        client.post("/api/login", json={"access_code": code, "household_id": first}).status_code
        == 200
    )
    previous_session = client.cookies.get("ml_session")
    invalid = client.post("/api/account/password", json={**setup, "password": "fixture-secret"})
    assert invalid.status_code == 422 and "fixture-secret" not in invalid.text
    activated = client.post("/api/account/password", json=setup)
    assert activated.status_code == 200
    recovery = activated.json()["recovery_code"]
    assert recovery != prior_recovery
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"access_code": code}).status_code == 401
    assert client.post("/api/account/recover", json={"recovery_code": recovery}).status_code == 401
    with app.state.sessions() as db:
        owner = db.get(User, user_id)
        assert owner.email == email.lower()
        assert owner.password_hash.startswith("$argon2id$")
        assert password not in owner.password_hash
        assert db.get(LoginSession, digest(previous_session)) is None

    options = client.post("/api/login/options", json=credentials)
    assert {row["id"] for row in options.json()} == {first, second}
    assert client.post("/api/login", json=credentials).status_code == 409
    assert (
        client.post("/api/login", json={**credentials, "household_id": second}).status_code == 200
    )
    me = client.get("/api/me").json()
    assert (me["user_id"], me["household_id"], me["password_enabled"]) == (user_id, second, True)
    password_session = client.cookies.get("ml_session")

    new_password = "a different fixture password"
    reset = {"email": email, "password": new_password, "recovery_code": recovery}
    assert (
        client.post(
            "/api/account/recover", json={**reset, "email": "wrong@example.com"}
        ).status_code
        == 401
    )
    changed = client.post("/api/account/recover", json=reset)
    assert changed.status_code == 200
    assert changed.json()["recovery_code"] != recovery
    assert client.post("/api/account/recover", json=reset).status_code == 401
    assert client.post("/api/login", json=credentials).status_code == 401
    with app.state.sessions() as db:
        assert db.get(LoginSession, digest(password_session)) is None

    credentials["password"] = new_password
    assert client.post("/api/login", json={**credentials, "household_id": first}).status_code == 200
    assert client.get("/api/me").json()["user_id"] == user_id


def test_email_is_unique_and_login_errors_are_generic(context):
    app, client, households, _ = context
    with app.state.sessions.begin() as db:
        _, first_code = provision_account(db, households[0][0], "First", "owner")
        _, second_code = provision_account(db, households[1][0], "Second", "owner")

    password = "another long fixture password"
    first_setup = {"email": "owner@example.com", "password": password, "access_code": first_code}
    login(client, first_code)
    assert client.post("/api/account/password", json=first_setup).status_code == 200

    login(client, second_code)
    second_setup = {**first_setup, "email": "OWNER@example.com", "access_code": second_code}
    assert client.post("/api/account/password", json=second_setup).status_code == 409
    assert not client.get("/api/me").json()["password_enabled"]
    wrong = client.post("/api/login", json={"email": "owner@example.com", "password": "wrong"})
    missing = client.post("/api/login", json={"email": "missing@example.com", "password": "wrong"})
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json() == missing.json()
