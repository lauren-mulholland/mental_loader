"""Ordered, forward-only local migrations, serialized across application starts."""

from sqlalchemy import Column, MetaData, String, Table, select

from mental_loader.migrations import (
    v001_baseline,
    v002_accounts,
    v003_conversations,
    v004_security,
    v005_integrity,
    v006_birthdays,
    v007_planning,
    v008_calendar_selection,
    v009_birthday_dates,
    v010_appointments,
    v011_care,
    v012_care_mcp,
    v013_planner,
    v014_password_sign_in,
    v015_household_onboarding,
    v016_birthday_heads_ups,
    v017_google_birthday_names,
    v018_planner_mcp,
    v019_codex_connection,
    v020_mcp_client_assertions,
    v021_mcp_grant_scopes,
    v022_routine_follow_ups,
    v023_due_only_reminders,
    v024_care_ai_review,
    v025_meals,
)

REVISIONS = (
    ("001", v001_baseline.upgrade),
    ("002", v002_accounts.upgrade),
    ("003", v003_conversations.upgrade),
    ("004", v004_security.upgrade),
    ("005", v005_integrity.upgrade),
    ("006", v006_birthdays.upgrade),
    ("007", v007_planning.upgrade),
    ("008", v008_calendar_selection.upgrade),
    ("009", v009_birthday_dates.upgrade),
    ("010", v010_appointments.upgrade),
    ("011", v011_care.upgrade),
    ("012", v012_care_mcp.upgrade),
    ("013", v013_planner.upgrade),
    ("014", v014_password_sign_in.upgrade),
    ("015", v015_household_onboarding.upgrade),
    ("016", v016_birthday_heads_ups.upgrade),
    ("017", v017_google_birthday_names.upgrade),
    ("018", v018_planner_mcp.upgrade),
    ("019", v019_codex_connection.upgrade),
    ("020", v020_mcp_client_assertions.upgrade),
    ("021", v021_mcp_grant_scopes.upgrade),
    ("022", v022_routine_follow_ups.upgrade),
    ("023", v023_due_only_reminders.upgrade),
    ("024", v024_care_ai_review.upgrade),
    ("025", v025_meals.upgrade),
)


def upgrade(engine):
    metadata = MetaData()
    revisions = Table("schema_revisions", metadata, Column("version", String(20), primary_key=True))
    with engine.connect() as connection:
        # Transactional DDL and a database-wide migration lock. PostgreSQL is the
        # deployment database; SQLite supports disposable tests/local experiments.
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        elif engine.dialect.name == "postgresql":
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(482370125)")
        else:
            raise RuntimeError("Migrations support PostgreSQL and SQLite only")
        try:
            metadata.create_all(connection)
            applied = list(
                connection.scalars(select(revisions.c.version).order_by(revisions.c.version))
            )
            expected = [version for version, _ in REVISIONS]
            if applied != expected[: len(applied)]:
                raise RuntimeError(
                    "Unknown or out-of-order schema revision; upgrade the application"
                )
            for version, migrate in REVISIONS[len(applied) :]:
                migrate(connection)
                connection.execute(revisions.insert().values(version=version))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
