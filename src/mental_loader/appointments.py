"""Personal appointment snapshots and evidence-based follow-up proposals."""

import logging
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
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


CalendarId = Annotated[str, Field(min_length=1, max_length=1024)]


class CalendarSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    calendar_id: CalendarId


class AppointmentHistory(CalendarSelection):
    start_on: date
    end_on: date


class CalendarsSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    calendar_ids: list[CalendarId] = Field(min_length=1, max_length=250)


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


def calendar_sources(data):
    # Read snapshots created by the single-calendar version until they are next saved.
    if "sources" in data:
        return dict(data["sources"])
    calendar = data.get("calendar")
    if not calendar:
        return {}
    fields = ("calendar", "events", "last_attempt", "synced_at", "sync_failed")
    return {calendar["id"]: {key: data[key] for key in fields if key in data}}


def appointment_entries(data, *, include_stale=True):
    entries = [
        {
            **event,
            "calendar_id": calendar_id,
            "calendar_name": source["calendar"]["name"],
            "link_id": digest(f"{calendar_id}:{event['id']}"),
        }
        for calendar_id, source in calendar_sources(data).items()
        if include_stale or not source.get("sync_failed")
        for event in source.get("events", [])
    ]
    return sorted(entries, key=lambda event: event["starts_at"])


def store_sources(row, sources):
    row.data = {"resolutions": row.data.get("resolutions", {}), "sources": sources}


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

    def history_sources(self, tenant, _):
        with self.sessions() as db:
            if not self.connection(db, tenant):
                raise ApplicationError(404, "Connect Google Calendar in Settings first.")
            account = self.account(db, tenant)
            sources = calendar_sources(account.data) if account else {}
            return {
                "calendars": [
                    {"id": key, "name": source["calendar"]["name"]}
                    for key, source in sources.items()
                ],
                "timezone": tenant.timezone,
            }

    def history(self, tenant, body):
        zone = ZoneInfo(tenant.timezone)
        clock = now().astimezone(zone)
        if (
            not body.start_on <= body.end_on <= clock.date()
            or (body.end_on - body.start_on).days >= 92
        ):
            raise ApplicationError(422, "Choose up to 92 calendar days ending today or earlier.")
        sources = self.history_sources(tenant, None)["calendars"]
        if not any(source["id"] == body.calendar_id for source in sources):
            raise ApplicationError(404, "Select this appointment calendar in the app first.")
        try:
            rows = integrations.appointment_events(
                self.sessions,
                self.settings,
                tenant.id,
                tenant.user_id,
                body.calendar_id,
                start_at=datetime.combine(body.start_on, time.min, zone),
                end_at=min(
                    clock, datetime.combine(body.end_on + timedelta(days=1), time.min, zone)
                ),
            )
        except integrations.CalendarConsentRequired as error:
            raise ApplicationError(409, str(error)) from error
        except LookupError as error:
            raise ApplicationError(404, "Connect Google Calendar in Settings first.") from error
        except ValueError as error:
            raise ApplicationError(
                422, "Couldn’t read this range. Try fewer calendar days."
            ) from error
        except Exception as error:
            raise ApplicationError(502, "Couldn’t read your Google calendar. Try again.") from error
        events = [
            event
            for event in appointment_snapshot(rows, tenant.timezone)
            if body.start_on <= date.fromisoformat(event["day"]) <= body.end_on
            and datetime.fromisoformat(event["ends_at"]) <= clock
        ]
        if len(events) > 100:
            raise ApplicationError(422, "More than 100 bookings match. Try fewer calendar days.")
        return {"calendar_id": body.calendar_id, "events": events, "timezone": tenant.timezone}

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
        return self.select_calendars(tenant, [selection.calendar_id])

    def select_calendars(self, tenant, calendar_ids):
        available = {item["id"]: item for item in self.calendars(tenant)}
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            if not self.connection(db, tenant):
                raise ApplicationError(409, "Reconnect Google Calendar.")
            row = self.account(db, tenant)
            if not row:
                row = AppointmentAccount(household_id=tenant.id, user_id=tenant.user_id, data={})
                db.add(row)
            sources = calendar_sources(row.data)
            selected = {}
            for calendar_id in calendar_ids:
                source = sources.get(calendar_id, {})
                calendar = available.get(calendar_id) or source.get("calendar")
                if not calendar:
                    raise ApplicationError(422, "Choose calendars from your Google account.")
                selected[calendar_id] = {**source, "calendar": calendar}
            store_sources(row, selected)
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
            sources = list(calendar_sources(data).values())
            first = sources[0] if sources else {}
            return {
                "calendar": first.get("calendar"),
                "calendars": [
                    {
                        **source["calendar"],
                        "synced_at": source.get("synced_at"),
                        "sync_failed": source.get("sync_failed", False),
                    }
                    for source in sources
                ],
                "events": appointment_entries(data),
                "suggestions": self.suggestions(db, tenant, data),
                "synced_at": first.get("synced_at"),
                "sync_failed": any(source.get("sync_failed") for source in sources),
                "refresh_due": any(self.refresh_due(source) for source in sources),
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
        attempt = now().isoformat()
        selected = []
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row = self.account(db, tenant)
            if row and self.connection(db, tenant):
                sources = calendar_sources(row.data)
                selected = [
                    calendar_id
                    for calendar_id, source in sources.items()
                    if force or self.refresh_due(source)
                ]
                if selected:
                    for calendar_id in selected:
                        sources[calendar_id] = {**sources[calendar_id], "last_attempt": attempt}
                    store_sources(row, sources)
        for calendar_id in selected:
            try:
                rows = integrations.appointment_events(
                    self.sessions, self.settings, tenant.id, tenant.user_id, calendar_id
                )
                events = appointment_snapshot(rows, tenant.timezone)
                result = {"events": events, "synced_at": now().isoformat(), "sync_failed": False}
            except Exception as error:
                # A failed source keeps its own last successful snapshot.
                logger.warning("Appointment sync failed: %s", type(error).__name__)
                result = {"sync_failed": True}
            with self.sessions.begin() as db:
                account_lock(db, tenant)
                row = self.account(db, tenant)
                sources = calendar_sources(row.data) if row else {}
                source = sources.get(calendar_id, {})
                if source.get("last_attempt") == attempt and self.connection(db, tenant):
                    sources[calendar_id] = {**source, **result}
                    store_sources(row, sources)
        return self.read(tenant)

    def refresh_due_account(self, household):
        with self.sessions() as db:
            rows = db.scalars(
                select(AppointmentAccount).where(AppointmentAccount.household_id == household.id)
            )
            due = [
                (source.get("last_attempt", ""), str(row.user_id), row.user_id)
                for row in rows
                for source in calendar_sources(row.data).values()
                if self.refresh_due(source)
            ]
            if not due:
                return
            member = db.get(Membership, (household.id, min(due)[2]))
            if not member:
                return
            tenant = Principal(household, member.user_id, member.role)
        self.refresh(tenant)

    def suggestions(self, db, tenant, data):
        clock = now()
        results = []
        booking = {}
        for event in appointment_entries(data, include_stale=False):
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
    def suggestion(kind, event, title, reason, task_id=None):
        return {
            "id": digest(f"{event['calendar_id']}:{kind}:{event['id']}:{task_id or ''}"),
            "kind": kind,
            "title": title,
            "reason": reason,
            "event": event,
            "source": event["calendar_name"],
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
