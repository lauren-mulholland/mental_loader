"""Exercise Poppy direct sign-in with a synthetic Muse signing key."""

import base64
import secrets
from datetime import timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_accounts import account
from test_care_mcp import call, rpc, tools
from test_codex_connection import (
    CONNECTION,
    CONSENT,
    VERIFIER,
    authorize,
    begin,
    decide,
    exchange,
    refresh,
    register,
)
from test_conversations import sign_in

from mental_loader.app import create_app
from mental_loader.codex_oauth import MCP_PATH, RESOURCE_METADATA
from mental_loader.config import Settings
from mental_loader.mcp_scopes import MUSE_SCOPES
from mental_loader.poppy_oauth import ASSERTION_TYPE, MUSE_CALLBACK, MUSE_CLIENT_ID, MUSE_JWKS
from mental_loader.storage import Household, McpConnection, digest, now

ORIGIN = "https://mental-loader.example"
RESOURCE = ORIGIN + MCP_PATH


@pytest.fixture
def muse_context(database_url, tmp_path, monkeypatch):
    key_path = tmp_path / "key"
    key_path.write_bytes(base64.urlsafe_b64encode(secrets.token_bytes(32)))
    key_path.chmod(0o600)
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        public_origin=ORIGIN,
        cookie_secure=True,
        secret_key_path=key_path,
    )
    app = create_app(settings, start_worker=False)
    with app.state.sessions.begin() as db:
        household = Household(name="Test household", access_hash=digest("test"))
        db.add(household)
        db.flush()
        household_id = household.id
    _, access_code = account(app, household_id)
    signing_keys = {
        "ES256": ec.generate_private_key(ec.SECP256R1()),
        "PS384": rsa.generate_private_key(public_exponent=65537, key_size=2048),
    }

    def fetch_keys(self):
        assert self.uri == MUSE_JWKS
        return {
            "keys": [
                {
                    **jwt.get_algorithm_by_name(alg).to_jwk(key.public_key(), as_dict=True),
                    "kid": alg,
                    "alg": alg,
                    "use": "sig",
                }
                for alg, key in signing_keys.items()
            ]
        }

    def assertion(alg="ES256", **overrides):
        clock = int(now().timestamp())
        return jwt.encode(
            {
                "iss": MUSE_CLIENT_ID,
                "sub": MUSE_CLIENT_ID,
                "aud": ORIGIN,
                "iat": clock,
                "exp": clock + 120,
                "jti": uuid4().hex,
                **overrides,
            },
            signing_keys[alg],
            algorithm=alg,
            headers={"kid": alg},
        )

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch_keys)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        yield client, access_code, assertion


def test_muse_discovery_consent_refresh_and_revocation(muse_context):
    client, access_code, assertion = muse_context
    discovery = client.get("/.well-known/poppy.json").json()
    assert discovery["protocol_version"] == "1.0"
    assert discovery["organization"]["domain"] == "mental-loader.example"
    assert discovery["apis"][0]["url"] == RESOURCE
    assert discovery["auth"]["scopes"] == MUSE_SCOPES
    assert client.get("/.well-known/oauth-protected-resource").json() == {
        "resource": ORIGIN,
        "authorization_servers": [ORIGIN],
        "scopes_supported": list(MUSE_SCOPES),
    }
    metadata = client.get("/.well-known/oauth-authorization-server").json()
    assert metadata["protected_resources"] == [ORIGIN, RESOURCE]
    assert metadata["token_endpoint_auth_methods_supported"] == ["none", "private_key_jwt"]
    assert client.get(RESOURCE_METADATA).json()["resource"] == RESOURCE
    sign_in(client, access_code)
    original = authorize(client, register(client), origin=ORIGIN)

    assert begin(client, MUSE_CLIENT_ID, redirect_uri=MUSE_CALLBACK + "/").status_code == 400
    assert begin(client, MUSE_CLIENT_ID, redirect_uri=MUSE_CALLBACK).status_code == 400
    muse_request = dict(redirect_uri=MUSE_CALLBACK, scope="planner care", prompt="consent")
    assert begin(client, MUSE_CLIENT_ID, **muse_request).is_redirect
    consent = client.get(CONSENT).json()
    assert consent["agent"] == "Muse" and consent["replaces_connection"]
    assert consent["care_available"] is False
    refused = decide(client, allow=False, redirect_uri=MUSE_CALLBACK, origin=ORIGIN)
    assert refused["error"] == ["access_denied"]
    assert rpc(client, MCP_PATH, original["access_token"], "tools/list").is_success

    assert begin(client, MUSE_CLIENT_ID, **muse_request).is_redirect
    consent = client.get(CONSENT).json()
    assert (
        client.post(
            CONSENT, json={"request_id": consent["request_id"], "allow": True, "care": True}
        ).status_code
        == 422
    )
    code = decide(client, redirect_uri=MUSE_CALLBACK, origin=ORIGIN)["code"][0]
    token_params = dict(
        grant_type="authorization_code",
        client_id=MUSE_CLIENT_ID,
        code=code,
        redirect_uri=MUSE_CALLBACK,
        code_verifier=VERIFIER,
        client_assertion_type=ASSERTION_TYPE,
    )
    assert exchange(client, **token_params).json()["error"] == "invalid_client"
    wrong_aud = assertion(aud=metadata["token_endpoint"])
    assert exchange(client, **token_params, client_assertion=wrong_aud).json()["error"] == (
        "invalid_client"
    )
    wrong_sub = assertion(sub="https://other.example/agent.json")
    assert exchange(client, **token_params, client_assertion=wrong_sub).json()["error"] == (
        "invalid_client"
    )
    signed = assertion()
    default = exchange(client, **token_params, client_assertion=signed).json()
    assert default["scope"] == "planner"
    assert rpc(client, MCP_PATH, default["access_token"], "tools/list").status_code == 401
    assert rpc(client, MCP_PATH, original["access_token"], "tools/list").status_code == 401
    assert client.get(CONNECTION).json()["agent"] == "Muse"

    refresh_params = dict(client_assertion_type=ASSERTION_TYPE, resource=RESOURCE)
    assert (
        refresh(
            client,
            MUSE_CLIENT_ID,
            default["refresh_token"],
            **refresh_params,
            client_assertion=signed,
        ).json()["error"]
        == "invalid_client"
    )
    renewed = refresh(
        client,
        MUSE_CLIENT_ID,
        default["refresh_token"],
        **refresh_params,
        client_assertion=assertion("PS384"),
    )
    assert renewed.is_success and renewed.json()["token_type"] == "Bearer"
    access = renewed.json()["access_token"]
    assert rpc(client, MCP_PATH, access, "initialize", {"protocolVersion": "2025-11-25"}).is_success
    assert "list_care_profiles" not in tools(client, MCP_PATH, access)
    assert rpc(client, "/mcp/planner", access, "tools/list").status_code == 401
    token = renewed.json()["refresh_token"]
    for revoked in (default["refresh_token"], token, token):
        response = client.post(
            metadata["revocation_endpoint"],
            data={
                "token": revoked,
                "client_id": MUSE_CLIENT_ID,
                "client_assertion_type": ASSERTION_TYPE,
                "client_assertion": assertion(),
            },
            headers={"origin": ""},
        )
        assert response.status_code == 200
        if revoked != token:
            assert rpc(client, MCP_PATH, access, "tools/list").is_success
    assert rpc(client, MCP_PATH, access, "tools/list").status_code == 401
    assert client.get(CONNECTION).json()["connected"] is False


def test_muse_section_approvals_and_tools(muse_context):
    client, access_code, assertion = muse_context
    sign_in(client, access_code)
    chat = client.post("/api/conversations", json={"visibility": "household"}).json()["id"]
    profile_id = str(uuid4())
    assert client.put(
        f"/api/care/profiles/{profile_id}",
        json={"name": "Test pet", "kind": "pet", "species": "cat"},
    ).is_success

    def consent(scope, granted):
        assert begin(client, MUSE_CLIENT_ID, redirect_uri=MUSE_CALLBACK, scope=scope).is_redirect
        pending = client.get(CONSENT).json()
        assert set(pending["requested_scopes"]) == set(scope.split())
        choice = {"request_id": pending["request_id"], "allow": True}
        assert client.post(CONSENT, json={**choice, "scopes": []}).status_code == 422
        assert client.post(CONSENT, json={**choice, "scopes": ["unrequested"]}).status_code == 422
        code = decide(client, redirect_uri=MUSE_CALLBACK, origin=ORIGIN, scopes=granted)["code"][0]
        token = exchange(
            client,
            client_id=MUSE_CLIENT_ID,
            grant_type="authorization_code",
            code=code,
            redirect_uri=MUSE_CALLBACK,
            code_verifier=VERIFIER,
            resource=RESOURCE,
            client_assertion_type=ASSERTION_TYPE,
            client_assertion=assertion(),
        )
        assert token.is_success, token.text
        return token.json()

    original = consent("planner", ["planner"])
    with client.app.state.sessions.begin() as db:
        connection = db.scalar(select(McpConnection))
        connection.scopes = connection.access_scopes = None
    assert tools(client, MCP_PATH, original["access_token"]) == {
        "list_planner_event_scopes",
        "list_planner_events",
        "create_planner_event",
        "import_past_appointments",
    }
    expansion = refresh(
        client,
        MUSE_CLIENT_ID,
        original["refresh_token"],
        scope="planner care",
        resource=RESOURCE,
        client_assertion_type=ASSERTION_TYPE,
        client_assertion=assertion(),
    )
    assert expansion.json()["error"] == "invalid_scope"

    approved = consent(" ".join(MUSE_SCOPES), list(MUSE_SCOPES))
    token = approved["access_token"]
    assert client.get(CONNECTION).json()["scopes"] == list(MUSE_SCOPES)
    assert set(approved["scope"].split()) == MUSE_SCOPES.keys()
    assert rpc(client, MCP_PATH, original["access_token"], "tools/list").status_code == 401
    assert {
        "save_planner_task",
        "read_events",
        "log_completed_care_visit",
        "list_pantry_items",
        "upsert_pantry_item",
        "read_assistant_messages",
        "get_app_settings_status",
    } <= tools(client, MCP_PATH, token)

    reminder_time = (now() + timedelta(days=10)).replace(tzinfo=None, microsecond=0).isoformat()
    task = call(
        client,
        MCP_PATH,
        token,
        "save_planner_task",
        id=str(uuid4()),
        conversation_id=chat,
        title="Synthetic private task",
        reminder_mode="custom",
        schedule={"id": str(uuid4()), "first_at": reminder_time},
    )
    assert not task["isError"], task
    assert "Synthetic private task" in client.get("/api/planner").text
    birthday = call(
        client,
        MCP_PATH,
        token,
        "save_event_birthday",
        conversation_id=chat,
        recipient="Synthetic Events person",
        birthday_id=str(uuid4()),
        birth_date="2000-05-01",
    )
    assert not birthday["isError"], birthday
    assert "Synthetic Events person" in client.get(f"/api/events/{chat}").text
    visit = call(
        client,
        MCP_PATH,
        token,
        "log_completed_care_visit",
        profile_id=profile_id,
        request_id=str(uuid4()),
        category="vet",
        service="Synthetic visit",
        completed_on=(now().date() - timedelta(days=1)).isoformat(),
    )
    assert not visit["isError"], visit
    assert "Synthetic visit" in client.get("/api/care").text
    assert not call(client, MCP_PATH, token, "read_assistant_messages", conversation_id=chat)[
        "isError"
    ]
    assert (
        call(
            client,
            MCP_PATH,
            token,
            "read_assistant_messages",
            conversation_id=str(uuid4()),
        )["structuredContent"]["status"]
        == 404
    )
    settings = call(client, MCP_PATH, token, "get_app_settings_status")["structuredContent"]
    assert settings["household"]["role"] == "owner"
    assert settings["members"][0]["name"] == "Owner"

    narrower = refresh(
        client,
        MUSE_CLIENT_ID,
        approved["refresh_token"],
        scope="care",
        resource=RESOURCE,
        client_assertion_type=ASSERTION_TYPE,
        client_assertion=assertion(),
    ).json()
    assert narrower["scope"] == "care"
    assert "get_app_settings_status" not in tools(client, MCP_PATH, narrower["access_token"])
    again = refresh(
        client,
        MUSE_CLIENT_ID,
        narrower["refresh_token"],
        scope="settings",
        resource=RESOURCE,
        client_assertion_type=ASSERTION_TYPE,
        client_assertion=assertion(),
    ).json()
    assert tools(client, MCP_PATH, again["access_token"]) == {"get_app_settings_status"}
    assert client.get(CONNECTION).json()["scopes"] == list(MUSE_SCOPES)

    limited = consent(" ".join(MUSE_SCOPES), ["care"])
    limited_tools = tools(client, MCP_PATH, limited["access_token"])
    assert "log_completed_care_visit" in limited_tools
    assert (
        not {
            "save_planner_task",
            "list_planner_events",
            "read_events",
            "read_assistant_messages",
            "get_app_settings_status",
        }
        & limited_tools
    )
    result = rpc(
        client,
        MCP_PATH,
        limited["access_token"],
        "tools/call",
        {
            "name": "get_app_settings_status",
            "arguments": {},
        },
    )
    assert result.json()["error"]["message"] == "Unknown tool"
