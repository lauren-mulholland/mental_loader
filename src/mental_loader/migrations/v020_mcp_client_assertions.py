"""Reject reuse of confidential MCP client assertions across workers."""

from mental_loader.storage import McpClientAssertion


def upgrade(connection):
    McpClientAssertion.__table__.create(connection)
