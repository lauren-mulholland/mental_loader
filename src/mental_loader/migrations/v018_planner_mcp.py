"""Personal Planner MCP credentials."""

from mental_loader.storage import PlannerMcpAccess


def upgrade(connection):
    PlannerMcpAccess.__table__.create(connection)
