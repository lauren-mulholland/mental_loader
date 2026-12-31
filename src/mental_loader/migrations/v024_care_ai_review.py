"""Store when an encrypted Care account next has a model review to process."""

from sqlalchemy import inspect


def upgrade(connection):
    columns = {column["name"] for column in inspect(connection).get_columns("care_accounts")}
    if "ai_review_due_at" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE care_accounts ADD COLUMN ai_review_due_at TIMESTAMP WITH TIME ZONE"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_care_accounts_ai_review_due_at "
        "ON care_accounts (ai_review_due_at)"
    )
