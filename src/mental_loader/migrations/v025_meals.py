"""Household meal plans, pantry and grocery history."""

from mental_loader.storage import MealHousehold, MealPlan

TABLES = (MealHousehold.__table__, MealPlan.__table__)


def upgrade(connection):
    for table in TABLES:
        table.create(connection, checkfirst=True)
