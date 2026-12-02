"""Add per-account appointment preferences and sync snapshots."""

from mental_loader.storage import AppointmentAccount


def upgrade(connection):
    AppointmentAccount.__table__.create(connection)
