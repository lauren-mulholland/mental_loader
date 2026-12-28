"""Dated birthday preparation, independent of the agent runtime."""

import json
import re
from calendar import isleap
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.orm import aliased

from mental_loader.storage import Birthday, BirthdayProfile, Conversation, Delivery, Run, Task, now

OtherBirthdayAction = Literal["call", "card", "meal", "flowers", "experience", "delivery", "cake"]
BIRTHDAY_TASKS = {
    "call": ("Call or message", 0),
    "card": ("Send a birthday card to", 3),
    "meal": ("Plan a birthday meal for", 7),
    "flowers": ("Arrange flowers for", 3),
    "experience": ("Plan a birthday experience for", 14),
    "delivery": ("Post or deliver the birthday gift for", 7),
    "cake": ("Arrange a birthday cake for", 3),
}
GOOGLE_BIRTHDAY_SUFFIX = re.compile(r"(?:['’]s|(?<=s)['’])\s+birthday$", re.IGNORECASE)


def google_birthday_name(summary):
    summary = (summary or "").strip()
    return GOOGLE_BIRTHDAY_SUFFIX.sub("", summary).rstrip()[:100].rstrip() or "Birthday"


class BirthdayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str
    recipient: str = Field(min_length=1, max_length=100)
    occasion_date: date | None = None
    birth_date: date | None = None
    preferences: str = Field(default="", max_length=1000)
    budget: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    currency: str = Field(default="AUD", pattern=r"^[A-Z]{3}$")
    lead_days: int = Field(default=14, ge=0, le=365)
    gift_status: str = Field(default="planning", pattern=r"^(planning|purchased|ready|cancelled)$")

    @field_validator("recipient")
    @classmethod
    def recipient_not_blank(cls, value):
        if not value.strip():
            raise ValueError("Recipient must not be blank")
        return value.strip()

    @model_validator(mode="after")
    def has_date(self):
        if self.birth_date is None and self.occasion_date is None:
            raise ValueError("Enter a birth date or a celebration date")
        return self


def preparation_deadline(day, lead_days, timezone):
    # Subtract calendar days before converting: preserve 09:00 across DST changes.
    local_day = day - timedelta(days=lead_days)
    return datetime.combine(local_day, time(9), ZoneInfo(timezone)).astimezone(UTC)


def birthday_in_year(day: date, year: int) -> date:
    if day.month == 2 and day.day == 29 and not isleap(year):
        return date(year, 2, 28)
    return day.replace(year=year)


def next_birthday_date(day: date, today: date) -> date:
    if day >= today:
        return day
    occurrence = birthday_in_year(day, today.year)
    return occurrence if occurrence >= today else birthday_in_year(day, today.year + 1)


def birthday_age(row):
    if row.profile and row.occasion_date >= row.profile.birth_date:
        return row.occasion_date.year - row.profile.birth_date.year
    return None


def is_milestone(age):
    return age is not None and (age in {18, 21} or (age >= 30 and age % 10 == 0))


def occasion_label(row):
    day = row.occasion_date
    if row.calendar_id and not row.profile:
        return f"{day.day} {day:%b}"
    return day.isoformat()


def birthday_dict(row):
    age = birthday_age(row)
    return {
        "plan": json.loads(row.actions) if row.actions else None,
        "person_id": row.person_id,
        "birth_date": row.profile.birth_date if row.profile else None,
        "age_at_occasion": age,
        "milestone": is_milestone(age),
    } | {
        key: getattr(row, key)
        for key in (
            "id",
            "conversation_id",
            "recipient",
            "occasion_date",
            "preferences",
            "budget",
            "currency",
            "lead_days",
            "gift_status",
            "task_id",
            "calendar_id",
            "event_id",
        )
    }


def lock_birthday_conversation(db, conversation_id):
    # Match the lock used by planning writes, including on SQLite.
    db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(visibility=Conversation.visibility)
    )


def save_birthday(db, tenant, birthday_id, body, *, calendar_event=False):
    from mental_loader.permissions import can_access

    if not can_access(db, tenant.id, body.conversation_id, getattr(tenant, "user_id", None)):
        raise LookupError("Conversation not found")
    lock_birthday_conversation(db, body.conversation_id)
    row = db.scalar(
        select(Birthday)
        .where(Birthday.id == birthday_id, Birthday.household_id == tenant.id)
        .with_for_update()
    )
    if row is None and db.get(Birthday, birthday_id):
        raise LookupError("Birthday not found")
    if row is not None and row.sync_excluded:
        raise LookupError("Birthday is excluded from calendar sync")
    if row is not None and row.conversation_id != body.conversation_id:
        raise ValueError("A birthday cannot be moved to another conversation")
    if row is None:
        row = Birthday(id=birthday_id, household_id=tenant.id)
        db.add(row)
    elif row.calendar_id and body.occasion_date not in (None, row.occasion_date):
        raise ValueError("Update the source calendar date, then refresh the calendar import")
    if row.person_id and row.recipient != body.recipient:
        raise ValueError("This birthday is linked to a person")
    if row.actions:
        current_budget = Decimal(row.budget) if row.budget is not None else None
        if current_budget != body.budget:
            raise ValueError("Edit the gift budget in the birthday plan")
        if row.lead_days != body.lead_days or body.currency != row.currency:
            raise ValueError("Edit reminder timing in the birthday plan")
    today = now().astimezone(ZoneInfo(tenant.timezone)).date()
    previous_day = row.occasion_date
    birth_date = body.birth_date
    if not calendar_event and not row.calendar_id and not row.profile and birth_date is None:
        if body.occasion_date < today and body.occasion_date != previous_day:
            birth_date = body.occasion_date  # Compatibility with older clients.
    if birth_date and birth_date > today:
        raise ValueError("Birth date must be today or earlier")
    corrected = birth_date and (not row.profile or row.profile.birth_date != birth_date)
    if row.profile and not row.calendar_id and not corrected:
        if body.occasion_date not in (None, previous_day):
            raise ValueError("Change the birth date to move an annual birthday")
    if corrected:
        if row.profile:
            row.profile.birth_date = birth_date
        else:
            row.profile = BirthdayProfile(birth_date=birth_date)
        if row.calendar_id:
            for occurrence in calendar_birthday_series(db, row):
                occurrence.profile = row.profile
                reconcile_task(db, tenant, occurrence)
        elif previous_day is None or previous_day >= today or not row.profile_id:
            row.occasion_date = next_birthday_date(birth_date, today)
        else:
            occurrence = db.scalar(
                select(Birthday)
                .where(Birthday.profile_id == row.profile_id, Birthday.occasion_date >= today)
                .order_by(Birthday.occasion_date)
                .limit(1)
            )
            if occurrence:
                occurrence.occasion_date = next_birthday_date(birth_date, today)
                rearm_birthday_tasks(db, reconcile_task(db, tenant, occurrence))
    elif not row.profile and not row.calendar_id:
        row.occasion_date = body.occasion_date
    values = body.model_dump(exclude={"birth_date", "occasion_date"})
    for key, value in values.items():
        setattr(row, key, str(value) if key == "budget" and value is not None else value)
    tasks = reconcile_task(db, tenant, row)
    if corrected and previous_day and row.occasion_date != previous_day:
        rearm_birthday_tasks(db, tasks)
    db.flush()
    return row


def calendar_birthday_series(db, row):
    if not row.calendar_key:
        return []
    return list(
        db.scalars(
            select(Birthday).where(
                Birthday.id != row.id,
                Birthday.conversation_id == row.conversation_id,
                Birthday.calendar_id == row.calendar_id,
                Birthday.calendar_key == row.calendar_key,
            )
        )
    )


def cancel_birthday_deliveries(db, tasks):
    db.flush()
    db.execute(
        update(Delivery)
        .where(
            Delivery.task_id.in_([task.id for task in tasks]),
            Delivery.status.in_(("pending", "sending")),
        )
        .values(status="cancelled", claim_token=None, lease_until=None)
    )


def rearm_birthday_tasks(db, tasks):
    for task in tasks:
        task.notified_at = None
    cancel_birthday_deliveries(db, tasks)


def birthday_suggestion_id(birthday_id):
    return str(uuid5(NAMESPACE_URL, f"mental-loader:birthday-suggestions:{birthday_id}"))


def cancel_birthday_suggestion(db, birthday):
    db.execute(
        update(Run)
        .where(
            Run.household_id == birthday.household_id,
            Run.request_id == birthday_suggestion_id(birthday.id),
            Run.status == "pending",
        )
        .values(status="cancelled")
    )


def expired_birthday_series(household_id, today):
    later = aliased(Birthday)
    return select(Birthday).where(
        Birthday.household_id == household_id,
        Birthday.calendar_id.is_(None),
        Birthday.profile_id.is_not(None),
        Birthday.gift_status != "cancelled",
        Birthday.occasion_date < today,
        ~select(later.id)
        .where(
            later.profile_id == Birthday.profile_id,
            later.occasion_date > Birthday.occasion_date,
        )
        .exists(),
    )


def reconcile_task(db, tenant, row, *, today=None, keep_deadlines=()):
    expired = (
        row.profile
        and not row.calendar_id
        and row.occasion_date < (today or now().astimezone(ZoneInfo(tenant.timezone)).date())
    )
    task = db.get(Task, row.task_id) if row.task_id else None
    due = preparation_deadline(row.occasion_date, row.lead_days, tenant.timezone)
    title = f"Prepare birthday gift for {row.recipient} ({occasion_label(row)})"
    if task is None:
        run = Run(
            household_id=tenant.id,
            conversation_id=row.conversation_id,
            request_id=str(uuid5(NAMESPACE_URL, f"mental-loader:birthday:{row.id}")),
            input="Birthday preparation",
            status="completed",
            requested_by=getattr(tenant, "user_id", None),
        )
        db.add(run)
        db.flush()
        task = Task(
            household_id=tenant.id,
            conversation_id=row.conversation_id,
            run_id=run.id,
            title=title,
            due_at=due,
        )
        db.add(task)
        db.flush()
        row.task_id = task.id
    previous_due = task.due_at
    if previous_due.tzinfo is None:
        previous_due = previous_due.replace(tzinfo=UTC)
    if "gift" in keep_deadlines:
        due = previous_due
    changed = previous_due != due
    plan = json.loads(row.actions) if row.actions else None
    terminal = row.gift_status in {"ready", "cancelled"} or (
        plan is not None and "gift" not in plan["actions"]
    )
    if changed or terminal or row.sync_excluded or expired:
        for delivery in db.scalars(
            select(Delivery).where(Delivery.task_id == task.id, Delivery.status == "pending")
        ):
            delivery.status = "cancelled"
    # Sent reminders remain receipts. A date correction does not resend automatically.
    task.title, task.due_at = title, due
    task.conversation_id = row.conversation_id
    if terminal:
        task.status = "done"
    elif row.sync_excluded or expired:
        if task.status != "done":
            task.status = "cancelled"
    else:
        task.status = "open"
    if not plan:
        return [task]
    return [task, *reconcile_other_actions(db, tenant, row, plan, expired, keep_deadlines)]


def reconcile_other_actions(db, tenant, row, plan, expired, keep_deadlines):
    reminder_days = plan.get("reminder_days", {})
    tasks = []
    for action, (label, days) in BIRTHDAY_TASKS.items():
        enabled = (
            not expired
            and not row.sync_excluded
            and row.gift_status != "cancelled"
            and action in plan["actions"]
        )
        request_id = str(uuid5(NAMESPACE_URL, f"mental-loader:birthday:{row.id}:{action}"))
        run = db.scalar(
            select(Run).where(Run.household_id == tenant.id, Run.request_id == request_id)
        )
        if run is None and not enabled:
            continue
        if run is None:
            run = Run(
                household_id=tenant.id,
                conversation_id=row.conversation_id,
                request_id=request_id,
                input=f"Birthday {action}:{row.id}",
                status="completed",
            )
            db.add(run)
            db.flush()
        task = db.scalar(select(Task).where(Task.run_id == run.id))
        if task is not None and task.status == "done":
            tasks.append(task)
            continue
        due = preparation_deadline(
            row.occasion_date, reminder_days.get(action, days), tenant.timezone
        )
        title = f"{label}: {row.recipient} ({occasion_label(row)})"
        if task is None:
            task = Task(
                household_id=tenant.id,
                conversation_id=row.conversation_id,
                run_id=run.id,
                title=title,
                due_at=due,
                status="open",
            )
            db.add(task)
        else:
            previous_due = task.due_at.replace(tzinfo=UTC)
            if action in keep_deadlines:
                due = previous_due
            changed = previous_due != due
            task.due_at, task.title = due, title
            task.status = "open" if enabled else "cancelled"
            if changed or not enabled:
                for delivery in db.scalars(
                    select(Delivery).where(
                        Delivery.task_id == task.id, Delivery.status == "pending"
                    )
                ):
                    delivery.status = "cancelled"
        tasks.append(task)
    return tasks


def import_calendar_event(db, tenant, conversation_id, calendar_id, event):
    """Import only explicitly selected dated events; absence never implies cancellation."""
    from mental_loader.permissions import can_access

    if not can_access(db, tenant.id, conversation_id, getattr(tenant, "user_id", None)):
        raise LookupError("Conversation not found")
    row = db.scalar(
        select(Birthday)
        .where(
            Birthday.household_id == tenant.id,
            Birthday.calendar_id == calendar_id,
            Birthday.event_id == event["id"],
        )
        .with_for_update()
    )
    if row and (
        row.conversation_id != conversation_id
        or not can_access(db, tenant.id, row.conversation_id, getattr(tenant, "user_id", None))
    ):
        raise LookupError("Birthday not found in this conversation")
    if event.get("status") == "cancelled":
        if row:
            row.gift_status = "cancelled"
            reconcile_task(db, tenant, row)
        return row
    if event.get("recurrence"):
        raise ValueError("Select a dated recurring-event instance, not its series master")
    start = event.get("start", {})
    if start.get("date"):
        day = date.fromisoformat(start["date"])
    else:
        stamp = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("Calendar event requires a timezone")
        day = stamp.astimezone(ZoneInfo(tenant.timezone)).date()
    if row is None:
        from mental_loader.storage import identifier

        body = BirthdayInput(
            conversation_id=conversation_id,
            recipient=event.get("summary", "Birthday"),
            occasion_date=day,
        )
        row = save_birthday(db, tenant, identifier(), body, calendar_event=True)
        row.calendar_id, row.event_id = calendar_id, event["id"]
    else:
        row.occasion_date = day
        # Preserve user preferences, budget and completed/cancelled preparation.
        reconcile_task(db, tenant, row)
    db.flush()
    return row
