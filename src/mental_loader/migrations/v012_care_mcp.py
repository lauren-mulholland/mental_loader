"""Add explicit account-scoped Care MCP access."""

from mental_loader.storage import CareMcpAccess


def upgrade(connection):
    CareMcpAccess.__table__.create(connection)
