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
OAUTH_PATH = "/oauth/codex"
CONSENT_PATH = "/connect-codex"
CONSENT_COOKIE = "ml_codex_request"
SCOPES = {"planner", "care"}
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

    def resource_metadata(self):
        return {
            "resource": self.resource,
            "authorization_servers": [self.origin],
            "scopes_supported": sorted(SCOPES),
            "bearer_methods_supported": ["header"],
        }

    def server_metadata(self):
        endpoint = self.origin + OAUTH_PATH
        return {
            "issuer": self.origin,
            "authorization_endpoint": endpoint + "/authorize",
            "token_endpoint": endpoint + "/token",
            "registration_endpoint": endpoint + "/register",
            "scopes_supported": sorted(SCOPES),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
        }

    def seal(self, value, purpose):
        try:
            return Vault(self.settings.secret_key_path).seal(value, f"{purpose}:{self.resource}")
        except (OSError, ValueError) as error:
            raise ApplicationError(503, "Codex connection storage is unavailable.") from error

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
        client = self.open(client_id, "codex-client")
        redirect_uri = params.get("redirect_uri", "")
        redirect = self.callback_key(redirect_uri)
        if (
            not client
            or not redirect
            or redirect not in map(self.callback_key, client["redirects"])
        ):
            raise OAuthError("invalid_request", "Start authentication again from your MCP client.")
        scope = set(params.get("scope", "planner care").split())
        if (
            params.get("response_type") != "code"
            or params.get("code_challenge_method") != "S256"
            or not CHALLENGE.fullmatch(params.get("code_challenge", ""))
            or len(params.get("state", "")) > 512
        ):
            raise OAuthError("invalid_request", "Start authentication again from your MCP client.")
        self.check_resource(params)
        if "planner" not in scope or not scope <= SCOPES:
            raise OAuthError("invalid_scope", "Request Planner access with optional Care access.")
        clock = now().timestamp()
        return self.seal(
            {
                "id": identifier(),
                "expires": clock + AUTHORIZATION_LIFETIME,
                "client_hash": digest(client_id),
                "redirect_uri": redirect_uri,
                "challenge": params["code_challenge"],
                "state": params.get("state"),
                "care": "care" in scope,
            },
            "codex-consent",
        )

    def pending(self, cookie):
        attempt = self.open(cookie, "codex-consent")
        if attempt is None or attempt["expires"] <= now().timestamp():
            raise ApplicationError(410, "This request expired. Select Authenticate in Codex again.")
        return attempt

    def consent_details(self, tenant, cookie):
        attempt = self.pending(cookie)
        with self.sessions() as db:
            user = db.get(User, tenant.user_id)
            return {
                "request_id": digest(attempt["id"]),
                "user": user.name if user else "",
                "household": tenant.name,
                "care_available": attempt["care"],
            }

    def decide(self, tenant, cookie, body):
        attempt = self.pending(cookie)
        if not compare_digest(body.request_id, digest(attempt["id"])):
            raise ApplicationError(409, "The request changed. Review it again before continuing.")
        response = {"iss": self.origin}
        if attempt["state"] is not None:
            response["state"] = attempt["state"]
        if body.care and not attempt["care"]:
            raise ApplicationError(422, "This client did not request Care access.")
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
                    care=body.allow and body.care,
                    code_expires_at=clock + timedelta(minutes=5),
                    expires_at=clock + timedelta(seconds=AUTHORIZATION_LIFETIME),
                )
            )
        if code:
            response["code"] = code
        else:
            response["error"] = "access_denied"
        return attempt["redirect_uri"] + "?" + urlencode(response)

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
        client_id = params.get("client_id", "")
        if not self.open(client_id, "codex-client"):
            raise OAuthError("invalid_client", "Authenticate again from your MCP client.")
        self.check_resource(params)
        client_hash = digest(client_id)
        kind = params.get("grant_type")
        try:
            if kind == "authorization_code":
                result = self.redeem(params, client_hash)
            elif kind == "refresh_token":
                result = self.refresh(params, client_hash)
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

    def redeem(self, params, client_hash):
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
            return self.issue_tokens(connection)

    def refresh(self, params, client_hash):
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
            allowed = "planner care" if connection.care else "planner"
            scope = set(params.get("scope", allowed).split())
            if "planner" not in scope or not scope <= set(allowed.split()):
                raise OAuthError("invalid_scope", "Authenticate again to change access.")
            connection.care = "care" in scope
            return self.issue_tokens(connection)

    def issue_tokens(self, connection):
        access = "mlcodex_" + secrets.token_urlsafe(32)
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
        connection.refresh_hash = digest(refresh)
        connection.access_expires_at = clock + timedelta(seconds=ACCESS_LIFETIME)
        connection.refresh_expires_at = clock + REFRESH_LIFETIME
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": ACCESS_LIFETIME,
            "refresh_token": refresh,
            "scope": "planner care" if connection.care else "planner",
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
            if connection is None or not db.get(
                Membership, (connection.household_id, connection.user_id)
            ):
                return None
            household = db.get(Household, connection.household_id)
            return Principal(household, connection.user_id, "codex-mcp"), connection.care

    def status(self, tenant):
        with self.sessions() as db:
            row = db.get(McpConnection, (tenant.id, tenant.user_id))
            connected = row is not None and as_utc(row.refresh_expires_at) > now()
            return {"url": self.resource, "connected": connected, "care": connected and row.care}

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
