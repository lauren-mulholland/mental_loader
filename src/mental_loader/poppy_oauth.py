"""Poppy discovery and confidential OAuth client authentication for Muse."""

from datetime import UTC, datetime
from urllib.parse import urlsplit

import jwt
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from mental_loader.mcp_scopes import MUSE_SCOPES
from mental_loader.storage import McpClientAssertion, digest, now

MUSE_CLIENT_ID = "https://muse.ai/poppy/agent.json"
MUSE_CALLBACK = "https://muse.ai/api/hatch/oauth/callback"
MUSE_JWKS = "https://muse.ai/poppy/jwks.json"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_ALGORITHMS = ("ES256", "PS384")


class MuseOAuthClient:
    def __init__(self, sessions, issuer):
        self.sessions = sessions
        self.issuer = issuer
        # The client identity, callback and key source are pinned to Muse's metadata.
        self.keys = jwt.PyJWKClient(MUSE_JWKS, lifespan=300, timeout=4)

    def discovery(self, resource):
        return {
            "protocol_version": "1.0",
            "organization": {"name": "Mental Loader", "domain": urlsplit(self.issuer).netloc},
            "auth": {"scopes": MUSE_SCOPES},
            "apis": [
                {
                    "type": "mcp",
                    "url": resource,
                    "description": "Planner, Events, Care, Assistant history, and Settings status",
                }
            ],
            "web": {"disabled": True},
        }

    def authenticate(self, params):
        if params.get("client_assertion_type") != ASSERTION_TYPE:
            return False
        assertion = params.get("client_assertion", "")
        try:
            header = jwt.get_unverified_header(assertion)
            if header.get("alg") not in ASSERTION_ALGORITHMS or not isinstance(
                header.get("kid"), str
            ):
                return False
            key = self.keys.get_signing_key(header["kid"])
            claims = jwt.decode(
                assertion,
                key.key,
                algorithms=ASSERTION_ALGORITHMS,
                audience=self.issuer,
                issuer=MUSE_CLIENT_ID,
                subject=MUSE_CLIENT_ID,
                options={
                    "require": ["iss", "sub", "aud", "iat", "exp", "jti"],
                    "strict_aud": True,
                },
            )
        except (jwt.PyJWTError, OverflowError, TypeError, ValueError):
            return False

        issued, expires, nonce = claims["iat"], claims["exp"], claims["jti"]
        if (
            type(issued) is not int
            or type(expires) is not int
            or not 0 < expires - issued <= 300
            or not isinstance(nonce, str)
            or not 0 < len(nonce) <= 256
        ):
            return False
        try:
            with self.sessions.begin() as db:
                db.execute(delete(McpClientAssertion).where(McpClientAssertion.expires_at <= now()))
                db.add(
                    McpClientAssertion(
                        assertion_hash=digest(f"{MUSE_CLIENT_ID}:{nonce}"),
                        expires_at=datetime.fromtimestamp(expires, UTC),
                    )
                )
        except IntegrityError:
            return False
        return True
