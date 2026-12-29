"""Account-scoped OAuth grants for a personal Codex connection."""

from mental_loader.storage import McpAuthorizationCode, McpConnection

TABLES = (McpAuthorizationCode.__table__, McpConnection.__table__)


def upgrade(connection):
    for table in TABLES:
        table.create(connection)
