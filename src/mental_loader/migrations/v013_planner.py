"""Allow tasks, reminder schedules, and local events to have independent lifecycles."""

from mental_loader.storage import (
    PlannerEvent,
    PlannerList,
    PlannerOccurrence,
    PlannerReminder,
    PlannerTask,
)

TABLES = tuple(
    model.__table__
    for model in (PlannerList, PlannerTask, PlannerReminder, PlannerOccurrence, PlannerEvent)
)


def upgrade(connection):
    for table in TABLES:
        table.create(connection)
