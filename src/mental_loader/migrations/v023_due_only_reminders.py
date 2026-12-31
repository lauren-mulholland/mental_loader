"""Store reminders whose only occurrence follows the task's due date."""

from sqlalchemy import inspect


def upgrade(connection):
    columns = {column["name"] for column in inspect(connection).get_columns("planner_reminders")}
    if "due_only" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE planner_reminders ADD COLUMN due_only BOOLEAN NOT NULL DEFAULT FALSE"
        )
