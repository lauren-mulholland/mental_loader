"""Repair birth dates previously used as past manual birthday occurrences."""

from datetime import UTC
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session


def upgrade(connection):
    from mental_loader.storage import BirthdayProfile

    BirthdayProfile.__table__.create(connection)
    connection.execute(
        text(
            "ALTER TABLE birthdays ADD COLUMN profile_id VARCHAR(36) "
            "REFERENCES birthday_profiles(id)"
        )
    )
    connection.execute(text("CREATE INDEX ix_birthdays_profile_id ON birthdays (profile_id)"))
    repair_birth_dates(connection)


def repair_birth_dates(connection):
    from mental_loader.birthdays import next_birthday_date, rearm_birthday_tasks, reconcile_task
    from mental_loader.storage import Birthday, BirthdayProfile, Household, Run, Task, now

    clock = now()
    with Session(connection) as db:
        rows = db.execute(
            select(Birthday, Household, Run.created_at)
            .join(Household, Household.id == Birthday.household_id)
            .join(Task, Task.id == Birthday.task_id)
            .join(Run, Run.id == Task.run_id)
            .where(
                Birthday.calendar_id.is_(None),
                Birthday.profile_id.is_(None),
                Birthday.sync_excluded.is_(False),
                Birthday.gift_status != "cancelled",
                Birthday.occasion_date <= clock.date(),
            )
        ).all()
        for birthday, household, created_at in rows:
            timezone = ZoneInfo(household.timezone)
            created = created_at.replace(tzinfo=created_at.tzinfo or UTC).astimezone(timezone)
            today = clock.astimezone(timezone).date()
            if birthday.occasion_date >= created.date() or birthday.occasion_date >= today:
                continue
            birthday.profile = BirthdayProfile(birth_date=birthday.occasion_date)
            birthday.occasion_date = next_birthday_date(birthday.occasion_date, today)
            rearm_birthday_tasks(db, reconcile_task(db, household, birthday, today=today))
        db.commit()
