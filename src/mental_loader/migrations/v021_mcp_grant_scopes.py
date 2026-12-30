"""Record individual approvals while preserving existing MCP grants."""

from sqlalchemy import inspect


def upgrade(connection):
    for table, columns in (
        ("mcp_authorization_codes", ("scopes",)),
        ("mcp_connections", ("scopes", "access_scopes")),
    ):
        existing = {column["name"] for column in inspect(connection).get_columns(table)}
        for column in columns:
            if column not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} VARCHAR(100)")
