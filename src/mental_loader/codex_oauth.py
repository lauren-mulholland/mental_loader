"""Personal OAuth authorization for the remote MCP endpoint."""

import base64
import re
import secrets
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from urllib.parse import urlencode, urlsplit

from cryptography.exceptions import InvalidTag
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update

from mental_loader.accounts import Principal
from mental_loader.application import ApplicationError, as_utc
from mental_loader.appointments import account_lock
from mental_loader.mcp_scopes import (
    MUSE_SCOPES,
    PUBLIC_SCOPE_REQUEST,
    PUBLIC_SCOPES,
    grant_scopes,
    scope_text,
)
from mental_loader.poppy_oauth import (
    ASSERTION_ALGORITHMS,
    MUSE_CALLBACK,
    MUSE_CLIENT_ID,
    MuseOAuthClient,
)
from mental_loader.security import Vault
from mental_loader.storage import (
    Household,
    McpAuthorizationCode,
    McpConnection,
    Membership,
    User,
    digest,
    identifier,
    now,
)

MCP_PATH = "/mcp/personal"
RESOURCE_METADATA = "/.well-known/oauth-protected-resource" + MCP_PATH
ROOT_RESOURCE_METADATA = "/.well-known/oauth-protected-resource"
POPPY_DISCOVERY = "/.well-known/poppy.json"
OAUTH_PATH = "/oauth/codex"
CONSENT_PATH = "/connect-codex"
CONSENT_COOKIE = "ml_codex_request"
AUTHORIZATION_LIFETIME = 900
ACCESS_LIFETIME = 3600
REFRESH_LIFETIME = timedelta(days=30)
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
LOOPBACK = re.compile(r"http://(127\.0\.0\.1|\[::1\]|localhost)(?::[0-9]{1,5})?/[A-Za-z0-9/_-]+")


class Registration(BaseModel):
    redirect_uris: list[str] = Field(min_length=1, max_length=4)
    token_endpoint_auth_method: str = "none"
    response_types: list[str] = Field(default_factory=lambda: ["code"])
    grant_types: list[str] = Field(default_factory=lambda: ["authorization_code"])
    application_type: str = "native"


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    allow: bool
    care: bool = False
    meals: bool = False
    pantry: bool = False
    pantry_write: bool = False
    scopes: set[str] | None = Field(default=None, max_length=len(MUSE_SCOPES))


class OAuthError(Exception):
    def __init__(self, code, description):
        super().__init__(description)
        self.code = code
        self.description = description


def callback_parts(value):
    if len(value) > 256 or not LOOPBACK.fullmatch(value):
        return None
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        return None
    if port == 0:
        return None
    # RFC 8252 allows the client to choose the port for literal loopback addresses.
    return parsed.hostname, parsed.path, port if parsed.hostname == "localhost" else None


class CodexOAuth:
    def __init__(self, sessions, settings):
        self.sessions = sessions
        self.settings = settings
        self.origin = settings.public_origin.rstrip("/")
        self.resource = self.origin + MCP_PATH
        self.muse = (
            MuseOAuthClient(sessions, self.origin) if self.origin.startswith("https://") else None
        )

    def poppy_discovery(self):
        if self.muse is None:
            raise ApplicationError(404, "Poppy sign-in requires a public HTTPS origin.")
        return self.muse.discovery(self.resource)

    def root_resource_metadata(self):
        if self.muse is None:
            raise ApplicationError(404, "Poppy sign-in requires a public HTTPS origin.")
        return {
            "resource": self.origin,
            "authorization_servers": [self.origin],
            "scopes_supported": list(MUSE_SCOPES),
        }

    def resource_metadata(self):
        return {
            "resource": self.resource,
            "authorization_servers": [self.origin],
            "scopes_supported": self.supported_scopes(),
            "bearer_methods_supported": ["header"],
        }

    def server_metadata(self):
        endpoint = self.origin + OAUTH_PATH
        metadata = {
            "issuer": self.origin,
            "authorization_endpoint": endpoint + "/authorize",
            "token_endpoint": endpoint + "/token",
            "registration_endpoint": endpoint + "/register",
            "scopes_supported": self.supported_scopes(),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
        }
        if self.muse:
            metadata.update(
                protected_resources=[self.origin, self.resource],
                revocation_endpoint=endpoint + "/revoke",
                token_endpoint_auth_methods_supported=["none", "private_key_jwt"],
                token_endpoint_auth_signing_alg_values_supported=list(ASSERTION_ALGORITHMS),
                revocation_endpoint_auth_methods_supported=["private_key_jwt"],
                revocation_endpoint_auth_signing_alg_values_supported=list(ASSERTION_ALGORITHMS),
            )
        return metadata

    def supported_scopes(self):
        return list(MUSE_SCOPES) if self.muse else sorted(PUBLIC_SCOPES)

    def seal(self, value, purpose):
        try:
            return Vault(self.settings.secret_key_path).seal(value, f"{purpose}:{self.resource}")
        except (OSError, ValueError) as error:
            raise ApplicationError(503, "Agent connection storage is unavailable.") from error

    def open(self, token, purpose):
        if not token or len(token) > 3000:
            return None
        try:
            return Vault(self.settings.secret_key_path).open(token, f"{purpose}:{self.resource}")
        except (OSError, ValueError, InvalidTag):
            return None

    def register(self, body):
        if (
            body.token_endpoint_auth_method != "none"
            or set(body.response_types) != {"code"}
            or "authorization_code" not in body.grant_types
            or not set(body.grant_types) <= {"authorization_code", "refresh_token"}
            or body.application_type not in {"native", "web"}
        ):
            raise OAuthError("invalid_client_metadata", "Use a public authorization-code client.")
        if not all(self.callback_key(uri) for uri in body.redirect_uris):
            raise OAuthError(
                "invalid_redirect_uri", "Use a loopback or approved HTTPS callback URL."
            )
        return {
            "client_id": self.seal({"redirects": body.redirect_uris}, "codex-client"),
            "redirect_uris": body.redirect_uris,
            "token_endpoint_auth_method": "none",
            "response_types": ["code"],
            "grant_types": ["authorization_code", "refresh_token"],
            "application_type": body.application_type,
        }

    def callback_key(self, uri):
        if uri in self.settings.mcp_oauth_https_callbacks:
            return uri
        return callback_parts(uri)

    def begin(self, params):
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        muse = self.muse is not None and client_id == MUSE_CLIENT_ID
        if muse:
            redirect_allowed = redirect_uri == MUSE_CALLBACK
        else:
            client = self.open(client_id, "codex-client")
            redirect = self.callback_key(redirect_uri)
            redirect_allowed = (
                client and redirect and redirect in map(self.callback_key, client["redirects"])
            )
        if not redirect_allowed:
            raise OAuthError("invalid_request", "Start authentication again from your MCP client.")
        scope = set(params.get("scope", "" if muse else PUBLIC_SCOPE_REQUEST).split())
        if (
            params.get("response_type") != "code"
            or params.get("code_challenge_method") != "S256"
            or not CHALLENGE.fullmatch(params.get("code_challenge", ""))
            or len(params.get("state", "")) > 512
        ):
            raise OAuthError("invalid_request", "Start authentication again from your MCP client.")
        self.check_resource(params)
        if muse and (not scope or not scope <= MUSE_SCOPES.keys()):
            raise OAuthError("invalid_scope", "Request one or more supported app sections.")
        if not muse and ("planner" not in scope or not scope <= set(self.supported_scopes())):
            raise OAuthError(
                "invalid_scope",
                "Request Planner access with optional Care, Meals, or Pantry access.",
            )
        clock = now().timestamp()
        return self.seal(
            {
                "id": identifier(),
                "expires": clock + AUTHORIZATION_LIFETIME,
                "client_hash": digest(client_id),
                "redirect_uri": redirect_uri,
                "challenge": params["code_challenge"],
                "state": params.get("state"),
                "care": not muse and "care" in scope,
                "meals": not muse and "meals" in scope,
                "pantry": not muse and "pantry" in scope,
                "pantry_write": not muse and "pantry_write" in scope,
                "scopes": scope_text(scope) if muse else None,
            },
            "codex-consent",
        )

    def pending(self, cookie):
        attempt = self.open(cookie, "codex-consent")
        if attempt is None or attempt["expires"] <= now().timestamp():
            raise ApplicationError(410, "This request expired. Start again from your MCP client.")
        return attempt

    def consent_details(self, tenant, cookie):
        attempt = self.pending(cookie)
        agent = self.agent_name(attempt["client_hash"])
        with self.sessions() as db:
            user = db.get(User, tenant.user_id)
            connection = db.get(McpConnection, (tenant.id, tenant.user_id))
            return {
                "request_id": digest(attempt["id"]),
                "user": user.name if user else "",
                "household": tenant.name,
                "care_available": attempt["care"],
                "meals_available": attempt.get("meals", False),
                "pantry_available": attempt.get("pantry", False),
                "pantry_write_available": attempt.get("pantry_write", False),
                "agent": agent,
                "requested_scopes": self.muse_requested_scopes(attempt) if agent == "Muse" else [],
                "replaces_connection": bool(
                    connection
                    and as_utc(connection.refresh_expires_at) > now()
                    and connection.client_hash != attempt["client_hash"]
                ),
            }

    def decide(self, tenant, cookie, body):
        attempt = self.pending(cookie)
        if not compare_digest(body.request_id, digest(attempt["id"])):
            raise ApplicationError(409, "The request changed. Review it again before continuing.")
        response = {"iss": self.origin}
        if attempt["state"] is not None:
            response["state"] = attempt["state"]
        scopes = self.approved_scopes(attempt, body)
        code = secrets.token_urlsafe(32) if body.allow else None
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            clock = now()
            request_hash = body.request_id
            db.execute(delete(McpAuthorizationCode).where(McpAuthorizationCode.expires_at <= clock))
            if db.get(McpAuthorizationCode, request_hash):
                raise ApplicationError(409, "This request has already been answered.")
            db.add(
                McpAuthorizationCode(
                    request_hash=request_hash,
                    code_hash=digest(code) if code else None,
                    household_id=tenant.id,
                    user_id=tenant.user_id,
                    client_hash=attempt["client_hash"],
                    redirect_uri=attempt["redirect_uri"],
                    challenge=attempt["challenge"],
                    care="care" in scopes,
                    scopes=scope_text(scopes),
                    code_expires_at=clock + timedelta(minutes=5),
                    expires_at=clock + timedelta(seconds=AUTHORIZATION_LIFETIME),
                )
            )
        if code:
            response["code"] = code
        else:
            response["error"] = "access_denied"
        return attempt["redirect_uri"] + "?" + urlencode(response)

    @staticmethod
    def muse_requested_scopes(attempt):
        # A consent cookie issued before scopes were added only offered Planner events.
        return (attempt.get("scopes") or "planner").split()

    def approved_scopes(self, attempt, body):
        if not body.allow:
            return set()
        optional = {scope for scope in PUBLIC_SCOPES - {"planner"} if getattr(body, scope)}
        if self.agent_name(attempt["client_hash"]) == "Muse":
            requested = set(self.muse_requested_scopes(attempt))
            selected = body.scopes if body.scopes is not None else requested & {"planner"}
            if optional or not selected or not selected <= requested:
                raise ApplicationError(422, "Choose at least one permission the agent requested.")
            return selected
        if body.scopes is not None or any(not attempt.get(scope) for scope in optional):
            raise ApplicationError(422, "Choose only permissions the client requested.")
        return {"planner", *optional}

    def check_resource(self, params):
        if params.get("resource", self.resource) != self.resource:
            raise OAuthError("invalid_target", "Use the personal Mental Loader MCP resource.")

    @staticmethod
    def lock_account(db, household_id, user_id):
        tenant = Principal(db.get(Household, household_id), user_id, "codex-mcp")
        if tenant.household is None:
            raise ApplicationError(401, "Household access expired.")
        account_lock(db, tenant)

    def exchange(self, params):
        client_id = self.authenticated_client(params)
        resource = params.get("resource")
        if client_id == MUSE_CLIENT_ID and resource in (None, self.origin):
            mcp_access = False
        else:
            self.check_resource(params)
            mcp_access = True
        client_hash = digest(client_id)
        kind = params.get("grant_type")
        try:
            if kind == "authorization_code":
                result = self.redeem(params, client_hash, mcp_access)
            elif kind == "refresh_token":
                result = self.refresh(params, client_hash, mcp_access)
            else:
                raise OAuthError(
                    "unsupported_grant_type", "Use an authorization code or refresh token."
                )
        except ApplicationError as error:
            if error.status_code != 401:
                raise
            result = None
        if result is None:
            raise OAuthError("invalid_grant", "Authenticate again from your MCP client.")
        return result

    def authenticated_client(self, params):
        client_id = params.get("client_id", "")
        if client_id == MUSE_CLIENT_ID or "client_assertion" in params:
            if client_id in ("", MUSE_CLIENT_ID) and self.muse and self.muse.authenticate(params):
                return MUSE_CLIENT_ID
        elif self.open(client_id, "codex-client"):
            return client_id
        raise OAuthError("invalid_client", "Authenticate again from your MCP client.")

    def revoke(self, params):
        client_id = self.authenticated_client(params)
        if client_id != MUSE_CLIENT_ID:
            raise OAuthError("invalid_client", "This endpoint requires a signed client assertion.")
        token = params.get("token")
        if not token:
            raise OAuthError("invalid_request", "Supply the token to revoke.")
        refresh_hash = digest(token)
        client_hash = digest(client_id)
        with self.sessions.begin() as db:
            key = db.execute(
                select(McpConnection.household_id, McpConnection.user_id).where(
                    McpConnection.refresh_hash == refresh_hash,
                    McpConnection.client_hash == client_hash,
                )
            ).first()
            if key is not None:
                self.lock_account(db, *key)
                db.execute(
                    delete(McpConnection).where(
                        McpConnection.household_id == key[0],
                        McpConnection.user_id == key[1],
                        McpConnection.refresh_hash == refresh_hash,
                        McpConnection.client_hash == client_hash,
                    )
                )

    def redeem(self, params, client_hash, mcp_access):
        verifier = params.get("code_verifier", "")
        code = params.get("code", "")
        if not VERIFIER.fullmatch(verifier) or len(code) != 43:
            return None
        code_hash = digest(code)
        challenge = (
            base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
        )
        with self.sessions.begin() as db:
            key = db.execute(
                select(McpAuthorizationCode.household_id, McpAuthorizationCode.user_id).where(
                    McpAuthorizationCode.code_hash == code_hash
                )
            ).first()
            if key is None:
                return None
            self.lock_account(db, *key)
            grant = db.scalar(
                select(McpAuthorizationCode).where(
                    McpAuthorizationCode.code_hash == code_hash,
                    McpAuthorizationCode.client_hash == client_hash,
                    McpAuthorizationCode.redirect_uri == params.get("redirect_uri"),
                    McpAuthorizationCode.code_expires_at > now(),
                )
            )
            if grant is None or not compare_digest(grant.challenge, challenge):
                return None
            # Published browser requests remain single-use even after the code is consumed.
            grant.code_hash = None
            connection = db.get(McpConnection, tuple(key))
            if connection is None:
                connection = McpConnection(household_id=key[0], user_id=key[1])
                db.add(connection)
            connection.connection_id = identifier()
            connection.client_hash = client_hash
            connection.care = grant.care
            connection.scopes = scope_text(grant_scopes(grant))
            return self.issue_tokens(connection, mcp_access)

    def refresh(self, params, client_hash, mcp_access):
        token = params.get("refresh_token", "")
        claims = self.open(token, "codex-refresh")
        if not claims:
            return None
        key = (claims["household_id"], claims["user_id"])
        with self.sessions.begin() as db:
            self.lock_account(db, *key)
            connection = db.get(McpConnection, key)
            if (
                connection is None
                or connection.connection_id != claims["id"]
                or connection.client_hash != client_hash
                or as_utc(connection.refresh_expires_at) <= now()
            ):
                return None
            if not compare_digest(connection.refresh_hash, digest(token)):
                # A previously issued refresh token was replayed. Revoke its whole grant.
                db.delete(connection)
                return None
            allowed = grant_scopes(connection)
            scope = set(params["scope"].split()) if "scope" in params else allowed
            muse = self.agent_name(client_hash) == "Muse"
            if not scope or not scope <= allowed or (not muse and "planner" not in scope):
                raise OAuthError("invalid_scope", "Authenticate again to change access.")
            if not muse:
                connection.care = "care" in scope
                connection.scopes = scope_text(scope)
            return self.issue_tokens(connection, mcp_access, scope)

    def issue_tokens(self, connection, mcp_access, scopes=None):
        prefix = "mlcodex_" if mcp_access else "mlpoppy_"
        access = prefix + secrets.token_urlsafe(32)
        refresh = self.seal(
            {
                "id": connection.connection_id,
                "household_id": connection.household_id,
                "user_id": connection.user_id,
            },
            "codex-refresh",
        )
        clock = now()
        connection.access_hash = digest(access)
        connection.access_scopes = scope_text(
            grant_scopes(connection) if scopes is None else scopes
        )
        connection.refresh_hash = digest(refresh)
        connection.access_expires_at = clock + timedelta(seconds=ACCESS_LIFETIME)
        connection.refresh_expires_at = clock + REFRESH_LIFETIME
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": ACCESS_LIFETIME,
            "refresh_token": refresh,
            "scope": connection.access_scopes,
        }

    def authenticate(self, token):
        if not token.startswith("mlcodex_") or len(token) != 51:
            return None
        with self.sessions() as db:
            connection = db.scalar(
                select(McpConnection).where(
                    McpConnection.access_hash == digest(token),
                    McpConnection.access_expires_at > now(),
                )
            )
            if connection is None:
                return None
            member = db.get(Membership, (connection.household_id, connection.user_id))
            if member is None:
                return None
            household = db.get(Household, connection.household_id)
            scopes = (
                grant_scopes(connection)
                if connection.access_scopes is None
                else set(connection.access_scopes.split())
            )
            return (
                Principal(household, connection.user_id, member.role),
                scopes,
                self.agent_name(connection.client_hash) == "Muse",
            )

    @staticmethod
    def agent_name(client_hash):
        return "Muse" if client_hash == digest(MUSE_CLIENT_ID) else "MCP client"

    def status(self, tenant):
        with self.sessions() as db:
            row = db.get(McpConnection, (tenant.id, tenant.user_id))
            connected = row is not None and as_utc(row.refresh_expires_at) > now()
            return {
                "url": self.resource,
                "connected": connected,
                "care": connected and row.care,
                "agent": self.agent_name(row.client_hash) if connected else None,
                "scopes": scope_text(grant_scopes(row)).split() if connected else [],
            }

    def disconnect(self, tenant):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            db.execute(
                delete(McpConnection).where(
                    McpConnection.household_id == tenant.id, McpConnection.user_id == tenant.user_id
                )
            )
            db.execute(
                update(McpAuthorizationCode)
                .where(
                    McpAuthorizationCode.household_id == tenant.id,
                    McpAuthorizationCode.user_id == tenant.user_id,
                )
                .values(code_hash=None)
            )
