"""Retire automatic birthday heads-up tasks and add private notification storage."""

from sqlalchemy import select, update

from mental_loader.storage import BirthdayHeadsUp, BirthdayHeadsUpDelivery, Delivery, Run, Task

TABLES = (BirthdayHeadsUp.__table__, BirthdayHeadsUpDelivery.__table__)


def retire_automatic_heads_ups(connection):
    runs = select(Run.id).where(Run.input.startswith("Birthday nudge:"))
    tasks = select(Task.id).where(Task.run_id.in_(runs))
    connection.execute(
        update(Delivery)
        .where(Delivery.task_id.in_(tasks), Delivery.status.in_(("pending", "sending")))
        .values(status="cancelled", claim_token=None, lease_until=None)
    )
    connection.execute(update(Task).where(Task.id.in_(tasks)).values(status="cancelled"))
    connection.execute(
        update(Run)
        .where(
            Run.status == "pending",
            Run.input.startswith("An upcoming birthday ("),
            Run.input.contains(") is due for a gift suggestion."),
        )
        .values(status="cancelled")
    )


def upgrade(connection):
    for table in TABLES:
        table.create(connection)
    retire_automatic_heads_ups(connection)
