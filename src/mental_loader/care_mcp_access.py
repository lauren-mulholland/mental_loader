"""Care-only bearer credentials and sealed personal Assistant chats."""

import secrets
from datetime import timedelta

from sqlalchemy import select, update

from mental_loader.accounts import Principal
from mental_loader.application import as_utc
from mental_loader.appointments import private_conversation
from mental_loader.storage import (
    CareMcpAccess,
    Conversation,
    ConversationParticipant,
    Household,
    Membership,
    RuntimeBinding,
    digest,
    now,
)


def account_access(db, household_id, user_id):
    result = db.execute(
        update(Membership)
        .where(Membership.household_id == household_id, Membership.user_id == user_id)
        .values(role=Membership.role)
    )
    if result.rowcount != 1:
        raise ValueError("An active personal household membership is required.")
    access = db.get(CareMcpAccess, (household_id, user_id))
    if not access:
        access = CareMcpAccess(household_id=household_id, user_id=user_id)
        db.add(access)
    return access


def issue_token(db, household_id, user_id):
    access = account_access(db, household_id, user_id)
    token = "mlcare_" + secrets.token_urlsafe(32)
    access.token_hash = digest(token)
    access.expires_at = now() + timedelta(days=30)
    return token, access.expires_at


def revoke_token(db, household_id, user_id):
    access = db.get(CareMcpAccess, (household_id, user_id))
    if access:
        access.token_hash = access.expires_at = None


def authenticate(db, token):
    if not token.startswith("mlcare_") or len(token) > 96:
        return None
    access = db.scalar(select(CareMcpAccess).where(CareMcpAccess.token_hash == digest(token)))
    if not access or not access.expires_at or as_utc(access.expires_at) <= now():
        return None
    if not db.get(Membership, (access.household_id, access.user_id)):
        return None
    household = db.get(Household, access.household_id)
    return Principal(household, access.user_id, "care-mcp")


def lock_conversation(db, conversation_id):
    # Serialize with invitation writes, including on SQLite.
    db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(created_at=Conversation.created_at)
    )


def is_care_conversation(db, conversation_id):
    return (
        db.scalar(
            select(CareMcpAccess.user_id).where(
                CareMcpAccess.private_conversation_id == conversation_id
            )
        )
        is not None
    )


def owner_only(db, conversation_id, user_id):
    participants = list(
        db.scalars(
            select(ConversationParticipant.user_id).where(
                ConversationParticipant.conversation_id == conversation_id
            )
        )
    )
    return participants == [user_id]


def enable_private_runtime(db, household_id, user_id, conversation_id):
    chat = db.get(Conversation, conversation_id)
    if not chat or chat.household_id != household_id or chat.owner_id != user_id:
        raise ValueError("Choose your own private conversation.")
    lock_conversation(db, conversation_id)
    if (
        chat.visibility != "private"
        or not owner_only(db, conversation_id, user_id)
        or private_conversation(db, conversation_id)
    ):
        raise ValueError("Care requires a private conversation with you as its only participant.")
    binding = db.scalar(
        select(RuntimeBinding).where(
            RuntimeBinding.conversation_id == conversation_id,
            RuntimeBinding.household_id == household_id,
        )
    )
    if not binding:
        raise ValueError("Register the isolated private Assistant runtime first.")
    access = account_access(db, household_id, user_id)
    if access.private_conversation_id and access.private_conversation_id != conversation_id:
        raise ValueError("This account already has a dedicated Care conversation.")
    access.private_conversation_id = conversation_id


def runtime_allowed(db, tenant):
    if not tenant.runtime_scope or not tenant.user_id or not tenant.conversation_id:
        return False
    access = db.get(CareMcpAccess, (tenant.id, tenant.user_id))
    return bool(
        access
        and access.private_conversation_id == tenant.conversation_id
        and owner_only(db, tenant.conversation_id, tenant.user_id)
    )
