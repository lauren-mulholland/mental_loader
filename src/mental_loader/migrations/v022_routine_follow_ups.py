"""Flag encrypted Care accounts for one-time routine follow-up conversion."""

from sqlalchemy import inspect


def upgrade(connection):
    columns = {column["name"] for column in inspect(connection).get_columns("care_accounts")}
    if "routine_follow_ups_migrated" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE care_accounts ADD COLUMN routine_follow_ups_migrated "
            "BOOLEAN NOT NULL DEFAULT FALSE"
        )
