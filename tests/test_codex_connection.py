"""Verify OAuth discovery, account consent, token scope and revocation."""

import base64
from datetime import timedelta
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit

from test_accounts import account
from test_care_mcp import rpc, tools
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.accounts import revoke_account_access
from mental_loader.codex_oauth import MCP_PATH, OAUTH_PATH, RESOURCE_METADATA
from mental_loader.storage import McpConnection, User, now

CALLBACK = "http://127.0.0.1:49151/callback"
VERIFIER = "synthetic-oauth-code-verifier-with-at-least-43-characters"
CHALLENGE = base64.urlsafe_b64encode(sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
CONSENT = "/api/codex/authorization"
CONNECTION = "/api/codex/connection"


def register(client, callback="http://127.0.0.1/callback"):
    response = client.post(
        OAUTH_PATH + "/register",
        json={
            "redirect_uris": [callback],
            "grant_types": ["authorization_code", "refresh_token"],
        },
        headers={"origin": ""},
    )
    assert response.status_code == 201, response.text
    return response.json()["client_id"]


def begin(client, client_id, **overrides):
    return client.get(
        OAUTH_PATH + "/authorize",
        params={
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": CALLBACK,
            "state": "test-state",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            **overrides,
        },
        follow_redirects=False,
    )


def decide(client, *, allow=True, care=False):
    pending = client.get(CONSENT)
    assert pending.is_success, pending.text
    choice = client.post(
        CONSENT,
        json={
            "request_id": pending.json()["request_id"],
            "allow": allow,
            "care": care,
        },
    )
    assert choice.is_success, choice.text
    callback = urlsplit(choice.json()["return_to"])
    assert callback.scheme == "http" and callback.netloc == "127.0.0.1:49151"
    assert callback.path == "/callback"
    fields = parse_qs(callback.query)
    assert fields["state"] == ["test-state"]
    assert fields["iss"] == ["http://localhost:8000"]
    return fields


def exchange(client, **params):
    return client.post(OAUTH_PATH + "/token", data=params, headers={"origin": ""})


def authorize(client, client_id, care=False):
    assert begin(client, client_id).status_code == 303
    code = decide(client, care=care)["code"][0]
    reply = exchange(
        client,
        grant_type="authorization_code",
        client_id=client_id,
        code=code,
        code_verifier=VERIFIER,
        redirect_uri=CALLBACK,
    )
    assert reply.is_success, reply.text
    return reply.json()


def refresh(client, client_id, token, **overrides):
    return exchange(
        client, grant_type="refresh_token", client_id=client_id, refresh_token=token, **overrides
    )


def test_codex_connect_with_optional_care_and_disconnect(secured):
    app, client, households, _ = secured
    owner, access = account(app, households[0][0])
    _, other = account(app, households[0][0], "Other member", "member")
    origin = "http://localhost:8000"
    unauthorized = rpc(client, MCP_PATH, "", "tools/list")
    assert unauthorized.status_code == 401
    assert RESOURCE_METADATA in unauthorized.headers["www-authenticate"]
    assert client.get(RESOURCE_METADATA).json()["resource"] == origin + MCP_PATH
    metadata = client.get("/.well-known/oauth-authorization-server").json()
    assert metadata["issuer"] == origin
    assert metadata["code_challenge_methods_supported"] == ["S256"]

    registration = register(client)
    started = begin(client, registration)
    assert started.headers["location"] == "/connect-codex"
    assert "HttpOnly" in started.headers["set-cookie"]
    assert client.get(CONSENT).status_code == 401
    assert "Allow Codex access?" in client.get("/connect-codex").text
    sign_in(client, access)
    info = client.get(CONSENT).json()
    assert info["user"] == "Owner" and info["care_available"] is True
    callback = decide(client)
    request = dict(
        grant_type="authorization_code",
        client_id=registration,
        code=callback["code"][0],
        code_verifier=VERIFIER,
        redirect_uri=CALLBACK,
    )
    assert (
        exchange(client, **{**request, "code_verifier": "x" * 43}).json()["error"]
        == "invalid_grant"
    )
    assert (
        exchange(client, **{**request, "resource": origin + "/mcp/care"}).json()["error"]
        == "invalid_target"
    )
    first = exchange(client, **request)
    assert first.is_success and first.headers["cache-control"] == "no-store"
    planner = first.json()
    assert planner["scope"] == "planner"
    assert "list_care_profiles" not in tools(client, MCP_PATH, planner["access_token"])
    assert exchange(client, **request).json()["error"] == "invalid_grant"
    assert (
        refresh(client, registration, planner["refresh_token"], scope="planner care").json()[
            "error"
        ]
        == "invalid_scope"
    )

    both = authorize(client, registration, care=True)
    assert rpc(client, MCP_PATH, planner["access_token"], "tools/list").status_code == 401
    assert {"list_care_profiles", "import_past_appointments"} <= tools(
        client, MCP_PATH, both["access_token"]
    )
    assert client.get(CONNECTION).json() == {
        "connected": True,
        "care": True,
        "url": origin + MCP_PATH,
    }
    sign_in(client, other)
    assert client.get(CONNECTION).json()["connected"] is False
    assert client.delete(CONNECTION).is_success
    assert "list_care_profiles" in tools(client, MCP_PATH, both["access_token"])

    sign_in(client, access)
    with app.state.sessions.begin() as db:
        row = db.get(McpConnection, (households[0][0], owner))
        assert row.access_hash != both["access_token"]
        assert row.refresh_hash != both["refresh_token"]
        row.access_expires_at = now() - timedelta(seconds=1)
    assert rpc(client, MCP_PATH, both["access_token"], "tools/list").status_code == 401
    renewed = refresh(client, registration, both["refresh_token"]).json()
    assert renewed["scope"] == "planner care"
    assert "list_care_profiles" in tools(client, MCP_PATH, renewed["access_token"])
    assert (
        client.delete(CONNECTION, headers={"origin": "https://example.invalid"}).status_code == 403
    )
    assert client.delete(CONNECTION).is_success
    assert rpc(client, MCP_PATH, renewed["access_token"], "tools/list").status_code == 401
    assert (
        refresh(client, registration, renewed["refresh_token"]).json()["error"] == "invalid_grant"
    )


def test_codex_rejects_bad_requests_and_revokes_on_replay_and_recovery(secured):
    app, client, households, _ = secured
    owner, access = account(app, households[0][0])
    sign_in(client, access)
    invalid = client.post(
        OAUTH_PATH + "/register",
        json={
            "redirect_uris": ["http://127.0.0.1.example.com/callback"],
        },
    )
    assert invalid.json()["error"] == "invalid_redirect_uri"
    registration = register(client)
    assert (
        begin(client, registration, redirect_uri="http://127.0.0.1:49151/other").status_code == 400
    )
    assert begin(client, registration, code_challenge_method="plain").status_code == 400
    assert begin(client, registration).is_redirect
    prior = client.get(CONSENT).json()["request_id"]
    assert begin(client, registration).is_redirect
    assert client.post(CONSENT, json={"request_id": prior, "allow": True}).status_code == 409
    assert decide(client, allow=False)["error"] == ["access_denied"]
    assert client.get(CONNECTION).json()["connected"] is False

    first = authorize(client, registration)
    replacement = refresh(client, registration, first["refresh_token"]).json()
    assert refresh(client, registration, first["refresh_token"]).json()["error"] == "invalid_grant"
    assert rpc(client, MCP_PATH, replacement["access_token"], "tools/list").status_code == 401
    assert client.get(CONNECTION).json()["connected"] is False

    current = authorize(client, registration, care=True)
    with app.state.sessions.begin() as db:
        revoke_account_access(db, db.get(User, owner))
    assert rpc(client, MCP_PATH, current["access_token"], "tools/list").status_code == 401
    assert (
        refresh(client, registration, current["refresh_token"]).json()["error"] == "invalid_grant"
    )
