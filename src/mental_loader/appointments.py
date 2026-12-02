"""Personal appointment snapshots and evidence-based follow-up proposals."""

import logging
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from mental_loader import integrations
from mental_loader.accounts import Principal
from mental_loader.application import ApplicationError
from mental_loader.domain import complete_task, create_reminder
from mental_loader.permissions import visible_conversations
from mental_loader.storage import (
    AppointmentAccount,
    Conversation,
    ConversationParticipant,
    IntegrationConnection,
    Membership,
    PlannerOccurrence,
    PlannerTask,
    Run,
    Task,
    digest,
    now,
)

REFRESH_INTERVAL = timedelta(minutes=30)
logger = logging.getLogger(__name__)


class CalendarSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    calendar_id: str = Field(min_length=1, max_length=1024)


class FollowUpAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["dismiss", "handled", "remind", "confirm"]
    reminder_day: date | None = None
    recheck_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


def account_lock(db, tenant):
    # Serialize account-level writes on PostgreSQL and SQLite.
    result = db.execute(
        update(Membership)
        .where(Membership.household_id == tenant.id, Membership.user_id == tenant.user_id)
        .values(role=Membership.role)
    )
    if result.rowcount != 1:
        raise ApplicationError(401, "Sign in to your household")


def personal_reminder_conversation(db, tenant):
    key = (tenant.id, tenant.user_id)
    row = db.get(AppointmentAccount, key)
    if not row:
        row = AppointmentAccount(household_id=tenant.id, user_id=tenant.user_id, data={})
        db.add(row)
    if not row.reminder_conversation_id:
        chat = Conversation(household_id=tenant.id, visibility="private", owner_id=tenant.user_id)
        db.add(chat)
        db.flush()
        db.add(
            ConversationParticipant(
                conversation_id=chat.id, household_id=tenant.id, user_id=tenant.user_id
            )
        )
        row.reminder_conversation_id = chat.id
    return row.reminder_conversation_id


def personal_reminder(db, tenant, day, title, request_id, clock=None):
    """Reuse the account-only reminder conversation and delivery path."""
    clock = clock or now()
    due = datetime.combine(day, time(hour=9), ZoneInfo(tenant.timezone))
    if due <= clock:
        raise ApplicationError(422, "Choose a future day for your 9 am reminder.")
    conversation_id = personal_reminder_conversation(db, tenant)
    run = Run(
        household_id=tenant.id,
        conversation_id=conversation_id,
        request_id=str(uuid5(NAMESPACE_URL, f"{tenant.user_id}:{request_id}")),
        requested_by=tenant.user_id,
        input=f"/remind {due.astimezone(UTC).isoformat()} {title}",
        status="completed",
    )
    db.add(run)
    db.flush()
    return create_reminder(db, run, tenant.timezone, clock)


def clear_source(row):
    if row:
        row.data = {"resolutions": row.data.get("resolutions", {})}


def private_conversation(db, conversation_id):
    return (
        db.scalar(
            select(AppointmentAccount.reminder_conversation_id).where(
                AppointmentAccount.reminder_conversation_id == conversation_id
            )
        )
        is not None
    )


def words(title):
    return " ".join(re.findall(r"[^\W_]+", title.casefold().replace("’", "").replace("'", "")))


def calendar_datetime(value, zone):
    if value.get("date"):
        return datetime.combine(date.fromisoformat(value["date"]), time.min, zone)
    stamp = datetime.fromisoformat(value["dateTime"])
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=ZoneInfo(value.get("timeZone") or zone.key))
    return stamp.astimezone(zone)


def appointment_snapshot(rows, timezone):
    zone = ZoneInfo(timezone)
    events = {}
    for row in rows:
        if not row.get("id") or row.get("status") == "cancelled":
            continue
        if row.get("eventType", "default") != "default":
            continue
        try:
            start = calendar_datetime(row.get("start") or {}, zone)
            end = calendar_datetime(row.get("end") or {}, zone)
        except (KeyError, TypeError, ValueError):
            continue
        if end < start:
            continue
        events[row["id"]] = {
            "id": row["id"],
            "title": (row.get("summary") or "Appointment").strip()[:240] or "Appointment",
            "day": start.date().isoformat(),
            "starts_at": start.isoformat(),
            "ends_at": end.isoformat(),
            "all_day": bool(row["start"].get("date")),
            "location": (row.get("location") or "")[:300],
        }
    return sorted(events.values(), key=lambda event: event["starts_at"])


class Appointments:
    planner = None

    def __init__(self, sessions, settings):
        self.sessions = sessions
        self.settings = settings

    def account(self, db, tenant):
        return db.get(AppointmentAccount, (tenant.id, tenant.user_id))

    def connection(self, db, tenant):
        return db.get(IntegrationConnection, (tenant.id, tenant.user_id, "google-calendar"))

    def calendars(self, tenant):
        try:
            return integrations.appointment_calendars(
                self.sessions, self.settings, tenant.id, tenant.user_id
            )
        except integrations.CalendarConsentRequired as error:
            raise ApplicationError(409, str(error)) from error
        except LookupError as error:
            raise ApplicationError(404, "Connect Google Calendar in Settings first.") from error
        except Exception as error:
            raise ApplicationError(
                502, "Couldn’t read your Google calendars. Try again."
            ) from error

    def select_calendar(self, tenant, selection):
        calendar = next(
            (item for item in self.calendars(tenant) if item["id"] == selection.calendar_id), None
        )
        if calendar is None:
            raise ApplicationError(422, "Choose a calendar from your Google account.")
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            if not self.connection(db, tenant):
                raise ApplicationError(409, "Reconnect Google Calendar in Settings.")
            row = self.account(db, tenant)
            if not row:
                row = AppointmentAccount(household_id=tenant.id, user_id=tenant.user_id, data={})
                db.add(row)
            if row.data.get("calendar") != calendar:
                clear_source(row)
                row.data = {**row.data, "calendar": calendar}
        return self.refresh(tenant)

    def stop(self, tenant):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            clear_source(self.account(db, tenant))
        return self.read(tenant)

    def read(self, tenant):
        with self.sessions() as db:
            row = self.account(db, tenant)
            data = row.data if row and self.connection(db, tenant) else {}
            return {
                "calendar": data.get("calendar"),
                "events": data.get("events", []),
                "suggestions": self.suggestions(db, tenant, data),
                "synced_at": data.get("synced_at"),
                "sync_failed": data.get("sync_failed", False),
                "refresh_due": self.refresh_due(data),
                "reminder_details": {
                    value["task_id"]: value["recheck_month"]
                    for value in (row.data if row else {}).get("resolutions", {}).values()
                    if value.get("task_id") and value.get("recheck_month")
                },
            }

    @staticmethod
    def refresh_due(data):
        attempt = data.get("last_attempt")
        return bool(data.get("calendar")) and (
            not attempt or datetime.fromisoformat(attempt) + REFRESH_INTERVAL <= now()
        )

    def refresh(self, tenant, force=False):
        clock = now()
        calendar = None
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row = self.account(db, tenant)
            if row and self.connection(db, tenant) and (force or self.refresh_due(row.data)):
                calendar = row.data.get("calendar")
                if calendar:
                    row.data = {**row.data, "last_attempt": clock.isoformat()}
        if not calendar:
            return self.read(tenant)
        events = None
        try:
            rows = integrations.appointment_events(
                self.sessions, self.settings, tenant.id, tenant.user_id, calendar["id"]
            )
            events = appointment_snapshot(rows, tenant.timezone)
        except Exception as error:
            # Keep the last successful snapshot and expose the sync failure in Events.
            logger.warning("Appointment sync failed: %s", type(error).__name__)
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row = self.account(db, tenant)
            if (
                row
                and self.connection(db, tenant)
                and row.data.get("last_attempt") == clock.isoformat()
            ):
                result = {"sync_failed": events is None}
                if events is not None:
                    result.update(events=events, synced_at=now().isoformat())
                row.data = {**row.data, **result}
        return self.read(tenant)

    def refresh_due_account(self, household):
        with self.sessions() as db:
            rows = db.scalars(
                select(AppointmentAccount).where(AppointmentAccount.household_id == household.id)
            )
            due = sorted(
                (row for row in rows if self.refresh_due(row.data)),
                key=lambda row: row.data.get("last_attempt", ""),
            )
            if not due:
                return
            member = db.get(Membership, (household.id, due[0].user_id))
            if not member:
                return
            tenant = Principal(household, member.user_id, member.role)
        self.refresh(tenant)

    def suggestions(self, db, tenant, data):
        if not data.get("calendar") or data.get("sync_failed"):
            return []
        clock = now()
        results = []
        booking = {}
        for event in data.get("events", []):
            starts = datetime.fromisoformat(event["starts_at"])
            ends = datetime.fromisoformat(event["ends_at"])
            title = words(event["title"])
            if starts > clock and title:
                booking.setdefault(title, event)
            if clock - timedelta(days=21) <= ends < clock and (
                {"vet", "veterinary"} & set(title.split())
            ):
                results.append(
                    self.suggestion(
                        data,
                        "recheck",
                        event,
                        "Check whether the vet recommended a recheck",
                        "This visit was on your calendar. Use the timing your vet gave you.",
                    )
                )
        if booking:
            tasks = db.scalars(
                select(Task)
                .join(Run, Run.id == Task.run_id)
                .join(Conversation, Conversation.id == Task.conversation_id)
                .where(
                    Task.household_id == tenant.id,
                    Task.status == "open",
                    ~Task.id.in_(select(PlannerOccurrence.task_id)),
                    Run.requested_by == tenant.user_id,
                    visible_conversations(tenant.id, tenant.user_id),
                )
                .order_by(Task.due_at)
            )
            candidates = [(task.id, task.title) for task in tasks]
            if self.planner:
                account = self.account(db, tenant)
                if account:
                    candidates.extend(
                        self.planner.booking_tasks(db, tenant, account.reminder_conversation_id)
                    )
            for task_id, title in candidates:
                normalized = words(title)
                if not normalized.startswith("book "):
                    continue
                event = booking.get(normalized.removeprefix("book "))
                if event:
                    results.insert(
                        0,
                        self.suggestion(
                            data,
                            "booking",
                            event,
                            "Already booked? " + event["title"],
                            "This appointment matches your task to book it.",
                            task_id,
                        ),
                    )
        resolutions = data.get("resolutions", {})
        return [result for result in results if result["id"] not in resolutions][:12]

    @staticmethod
    def suggestion(data, kind, event, title, reason, task_id=None):
        return {
            "id": digest(f"{data['calendar']['id']}:{kind}:{event['id']}:{task_id or ''}"),
            "kind": kind,
            "title": title,
            "reason": reason,
            "event": event,
            "source": data["calendar"]["name"],
            "task_id": task_id,
        }

    def resolve(self, tenant, suggestion_id, body):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row = self.account(db, tenant)
            if not row:
                raise ApplicationError(404, "Follow-up suggestion not found.")
            resolutions = row.data.get("resolutions", {})
            prior = resolutions.get(suggestion_id)
            if prior:
                if prior["action"] != body.action:
                    raise ApplicationError(409, "This suggestion has already been reviewed.")
                return prior
            items = self.suggestions(db, tenant, row.data) if self.connection(db, tenant) else []
            item = next(
                (candidate for candidate in items if candidate["id"] == suggestion_id), None
            )
            if not item:
                raise ApplicationError(404, "This suggestion is no longer available.")
            result = {"action": body.action}
            if body.action == "confirm":
                if item["kind"] != "booking":
                    raise ApplicationError(422, "Choose a booking match to confirm.")
                if self.planner and db.get(PlannerTask, item["task_id"]):
                    records = self.planner.get_task(db, tenant, item["task_id"], True)
                    self.planner.finish_task(db, tenant, *records, "done")
                else:
                    complete_task(db, tenant.id, item["task_id"])
            if body.action == "remind":
                if item["kind"] != "recheck":
                    raise ApplicationError(422, "Choose a recheck suggestion to set a reminder.")
                result.update(self.reminder(db, tenant, item, body))
            row.data = {**row.data, "resolutions": {**resolutions, suggestion_id: result}}
            return result

    @staticmethod
    def reminder(db, tenant, item, body):
        if not body.reminder_day or not body.recheck_month:
            raise ApplicationError(422, "Enter the recheck month and when to remind you.")
        if body.reminder_day.isoformat()[:7] > body.recheck_month:
            raise ApplicationError(422, "Choose a reminder date in or before the recheck month.")
        title = ("Book vet recheck: " + item["event"]["title"])[:240]
        task = personal_reminder(db, tenant, body.reminder_day, title, "appointment:" + item["id"])
        return {"task_id": task.id, "recheck_month": body.recheck_month}
