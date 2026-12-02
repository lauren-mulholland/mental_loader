"""Add encrypted, personal Care profiles."""

from mental_loader.storage import CareAccount


def upgrade(connection):
    CareAccount.__table__.create(connection)
