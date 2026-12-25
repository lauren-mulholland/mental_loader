"""Add sign-in before household membership and account-bound invitations."""

from mental_loader.storage import AccountSession, HouseholdCreation, HouseholdInvitation

TABLES = (AccountSession.__table__, HouseholdCreation.__table__, HouseholdInvitation.__table__)


def upgrade(connection):
    for table in TABLES:
        table.create(connection)
