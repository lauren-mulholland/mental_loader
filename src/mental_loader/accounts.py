"""Operator-provisioned accounts, local passwords and offline recovery."""

import secrets
from dataclasses import dataclass
from datetime import UTC
from threading import BoundedSemaphore

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from sqlalchemy import delete, select, update

from mental_loader.storage import (
    AccountSession,
    CareMcpAccess,
    Household,
    LoginSession,
    McpAuthorizationCode,
    McpConnection,
    Membership,
    OAuthAttempt,
    PlannerMcpAccess,
    PushSubscription,
    User,
    digest,
)

# Keep simultaneous memory-hard operations bounded on the small hosted Web service.
password_slots = BoundedSemaphore(2)


def hash_password(password):
    with password_slots:
        return Argon2id(
            salt=secrets.token_bytes(16), length=32, iterations=2, lanes=1, memory_cost=19 * 1024
        ).derive_phc_encoded(password.encode())


dummy_password_hash = hash_password(secrets.token_urlsafe(32))


def verify_password(password, password_hash):
    with password_slots:
        try:
            Argon2id.verify_phc_encoded(password.encode(), password_hash or dummy_password_hash)
        except InvalidKey:
            return False
    return password_hash is not None


@dataclass(frozen=True)
class Principal:
    household: Household
    user_id: str | None
    role: str
    conversation_id: str | None = None
    runtime_scope: bool = False

    @property
    def id(self):
        return self.household.id

    @property
    def name(self):
        return self.household.name

    @property
    def timezone(self):
        return self.household.timezone


def enrolled(db, household_id):
    return (
        db.scalar(
            select(Membership.user_id).where(Membership.household_id == household_id).limit(1)
        )
        is not None
    )


def subscription_authorized(db, subscription, allow_legacy=True):
    if subscription.user_id:
        from mental_loader.storage import now

        session = (
            db.get(LoginSession, subscription.session_hash) if subscription.session_hash else None
        )
        if session is None:
            return False
        expiry = (
            session.expires_at.replace(tzinfo=UTC)
            if session.expires_at.tzinfo is None
            else session.expires_at
        )
        return (
            session.user_id == subscription.user_id
            and session.household_id == subscription.household_id
            and expiry > now()
            and db.get(Membership, (subscription.household_id, subscription.user_id)) is not None
        )
    return allow_legacy and not enrolled(db, subscription.household_id)


def provision_account(db, household_id, name, role):
    if role not in {"owner", "member"}:
        raise ValueError("Role must be owner or member")
    if not name.strip() or len(name) > 120:
        raise ValueError("Name must contain between 1 and 120 characters")
    # Serialize enrollment with membership changes to preserve an owner.
    household = db.scalar(select(Household).where(Household.id == household_id).with_for_update())
    if household is None:
        raise ValueError("Unknown household")
    if not enrolled(db, household_id) and role != "owner":
        raise ValueError("The first account must be an owner")
    code = secrets.token_urlsafe(32)
    user = User(name=name.strip(), access_hash=digest(code))
    db.add(user)
    db.flush()
    db.add(Membership(household_id=household_id, user_id=user.id, role=role))
    return user, code


def remove_member(db, household_id, user_id):
    db.scalar(select(Household).where(Household.id == household_id).with_for_update())
    member = db.get(Membership, (household_id, user_id))
    if member is None:
        raise ValueError("Member not found")
    owners = list(
        db.scalars(
            select(Membership).where(
                Membership.household_id == household_id, Membership.role == "owner"
            )
        )
    )
    if member.role == "owner" and len(owners) == 1:
        raise ValueError("The last owner cannot be removed")
    db.delete(member)
    for login in db.scalars(
        select(LoginSession).where(
            LoginSession.household_id == household_id, LoginSession.user_id == user_id
        )
    ):
        db.delete(login)


def recovery_code(db, user):
    code = secrets.token_urlsafe(32)
    user.recovery_hash = digest(code)
    return code


def grant_membership(db, household_id, user_id, role):
    if role not in {"owner", "member"}:
        raise ValueError("Role must be owner or member")
    household = db.scalar(select(Household).where(Household.id == household_id).with_for_update())
    if household is None or db.get(User, user_id) is None:
        raise ValueError("Unknown household or account")
    existing = db.get(Membership, (household_id, user_id))
    if existing:
        if existing.role == "owner" and role == "member":
            owners = list(
                db.scalars(
                    select(Membership.user_id).where(
                        Membership.household_id == household_id,
                        Membership.role == "owner",
                    )
                )
            )
            if len(owners) == 1:
                raise ValueError("The last owner cannot be demoted")
        existing.role = role
    else:
        if not enrolled(db, household_id) and role != "owner":
            raise ValueError("The first account must be an owner")
        db.add(Membership(household_id=household_id, user_id=user_id, role=role))


def revoke_account_access(db, user):
    for model, column in (
        (AccountSession, AccountSession.user_id),
        (LoginSession, LoginSession.user_id),
        (McpAuthorizationCode, McpAuthorizationCode.user_id),
        (McpConnection, McpConnection.user_id),
        (PushSubscription, PushSubscription.user_id),
        (OAuthAttempt, OAuthAttempt.user_id),
    ):
        db.execute(delete(model).where(column == user.id))
    for model in (CareMcpAccess, PlannerMcpAccess):
        db.execute(
            update(model).where(model.user_id == user.id).values(token_hash=None, expires_at=None)
        )


def rotate_credentials(db, user):
    """Issue fresh bootstrap codes after legacy recovery or an operator reset."""
    access = secrets.token_urlsafe(32)
    user.access_hash = digest(access)
    user.password_hash = None
    revoke_account_access(db, user)
    return {"access_code": access, "recovery_code": recovery_code(db, user)}
