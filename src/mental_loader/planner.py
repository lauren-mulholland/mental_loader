"""Planner records and deterministic delivery schedules."""

import calendar
import json
from datetime import UTC, date, datetime, timedelta
from datetime import time as Time
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidTag
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import or_, select, update

from mental_loader.application import ApplicationError, HouseholdOperations, as_utc
from mental_loader.appointments import (
    account_lock,
    appointment_entries,
    personal_reminder_conversation,
)
from mental_loader.holidays import holiday_task_metadata
from mental_loader.permissions import visible_conversations
from mental_loader.security import Vault
from mental_loader.storage import (
    AppointmentAccount,
    Birthday,
    Conversation,
    Delivery,
    OccasionSettings,
    PlannerEvent,
    PlannerList,
    PlannerOccurrence,
    PlannerReminder,
    PlannerTask,
    Run,
    Task,
    digest,
    identifier,
    now,
)

Section = Literal["events", "care", "home", "meals", "shopping", "stock"]
Repeat = Literal["once", "daily", "weekly", "monthly"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
SECTIONS = {
    "events": "Events",
    "care": "Health",
    "home": "Home admin",
    "meals": "Meals",
    "shopping": "Shopping",
    "stock": "Stock & supplies",
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Defaults(Input):
    anchor: Literal["none", "due", "added"] = "none"
    offset: int = Field(default=0, ge=0, le=365)
    unit: Literal["days", "weeks", "months"] = "days"
    time: Time = Time(9)
    repeat: Repeat = "once"


def default_list_id(scope, section):
    return str(uuid5(NAMESPACE_URL, f"mental-loader:planner:{scope}:{section}"))


def default_for(section):
    if section == "events":
        return Defaults(anchor="due", offset=2)
    if section == "home":
        return Defaults(anchor="due", offset=2, repeat="weekly")
    if section == "care":
        return Defaults(anchor="added", offset=1, unit="months", repeat="monthly")
    return Defaults()


class Scope(Input):
    conversation_id: UUID


class ListInput(Scope):
    id: UUID | None = None
    section: Section
    name: Title
    defaults: Defaults


class Schedule(Input):
    id: UUID | None = None
    first_at: datetime
    repeat: Repeat = "once"
    end_on: date | None = None
    on_due: bool = False
    due_only: bool = False

    @model_validator(mode="after")
    def validate_dates(self):
        if self.first_at.tzinfo:
            raise ValueError("Enter a date and time in the household timezone")
        if self.end_on and self.end_on < self.first_at.date():
            raise ValueError("The last reminder day must be on or after the first")
        if self.due_only and (not self.on_due or self.repeat != "once" or self.end_on):
            raise ValueError("A due-date-only reminder must run once on the task due date")
        return self


class TaskInput(Scope):
    id: UUID
    list_id: UUID | None = None
    section: Section = "home"
    title: Title
    due_on: date | None = None
    person_id: UUID | None = None
    profile_id: UUID | None = None
    event_kind: Literal["birthday", "holiday", "event", "appointment"] | None = None
    event_id: str | None = Field(default=None, max_length=250)
    event_day: date | None = None
    parent_id: UUID | None = None
    step_id: UUID | None = None
    private: bool = False
    revision: int = Field(default=0, ge=0)
    reminder_mode: Literal["none", "default", "custom"] = "none"
    schedule: Schedule | None = None
    reminder_date: date | None = None
    care_suggestion_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    appointment_suggestion_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    recheck_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class StepInput(Input):
    id: UUID
    title: Title | None = None
    person_id: UUID | None = None
    done: bool | None = None


class ReminderAction(Input):
    action: Literal["snooze", "stop", "dismiss"]
    until: datetime | None = None


class TaskAction(Input):
    status: Literal["done", "cancelled"]


class EventDetails(Input):
    title: Title
    kind: Literal["appointment", "family", "other"]
    day: date
    time: Time | None = None
    location: str = Field(default="", max_length=240)
    for_whom: str = Field(default="", max_length=100)


class EventInput(Scope, EventDetails):
    id: UUID
    person_id: UUID | None = None
    private: bool = True


class EventWindow(Input):
    start_on: date
    end_on: date
    offset: int = Field(default=0, ge=0, le=2_000_000_000)

    @model_validator(mode="after")
    def validate_window(self):
        if not 0 <= (self.end_on - self.start_on).days < 366:
            raise ValueError("Choose a date range of up to 366 days")
        return self


class CreateEvent(EventDetails):
    request_id: UUID
    shared_conversation_id: UUID | None = None


class ImportedAppointment(EventDetails):
    kind: Literal["appointment"] = "appointment"
    source_event_id: str = Field(min_length=1, max_length=1024)


class AppointmentImport(Input):
    source: Literal["google", "icloud", "outlook", "other"]
    calendar_id: str = Field(min_length=1, max_length=1024)
    appointments: list[ImportedAppointment] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validate_times(self):
        if any(
            item.time is not None and item.time.tzinfo is not None for item in self.appointments
        ):
            raise ValueError("Enter appointment times in household local time without an offset")
        return self


def shift_day(day, amount, unit):
    if unit == "months":
        year, month = divmod(day.year * 12 + day.month - 1 + amount, 12)
        return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))
    return day + timedelta(days=amount * (7 if unit == "weeks" else 1))


def next_occurrence(first, timezone, repeat, end_on, due_on, after):
    """Next future occurrence, anchored in household wall time through DST and short months."""
    zone = ZoneInfo(timezone)
    local = as_utc(first).astimezone(zone)
    first_day = local.date()
    target = after.astimezone(zone).date()
    every = {"daily": "days", "weekly": "weeks", "monthly": "months"}.get(repeat)
    advance = 0
    if every == "months":
        advance = max(0, (target.year - first_day.year) * 12 + target.month - first_day.month)
    elif every:
        advance = max(0, (target - first_day).days // (7 if every == "weeks" else 1))

    def on(day):
        return datetime.combine(day, local.time(), zone).astimezone(UTC)

    candidate_day = shift_day(first_day, advance, every) if every else first_day
    if every and on(candidate_day) <= after:
        candidate_day = shift_day(first_day, advance + 1, every)
    candidate = on(candidate_day)
    options = []
    if candidate > after and (end_on is None or candidate_day <= end_on):
        options.append(candidate)
    if due_on and due_on >= first_day and on(due_on) > after:
        options.append(on(due_on))
    return min(options, default=None)


def advance(reminder, task, after):
    if reminder.due_only and not task.due_on:
        return None
    if reminder.on_due and reminder.repeat == "once" and task.due_on:
        zone = ZoneInfo(reminder.timezone)
        first = as_utc(reminder.first_at).astimezone(zone)
        if reminder.due_only or first.date() >= task.due_on:
            candidate = datetime.combine(task.due_on, first.time(), zone).astimezone(UTC)
            return candidate if candidate > after else None
    return next_occurrence(
        reminder.first_at,
        reminder.timezone,
        reminder.repeat,
        reminder.end_on,
        task.due_on if reminder.on_due else None,
        after,
    )


def schedule_payload(row):
    local = as_utc(row.first_at).astimezone(ZoneInfo(row.timezone))
    return {
        "id": row.id,
        "first_at": local.replace(tzinfo=None),
        "repeat": row.repeat,
        "next_at": as_utc(row.next_at) if row.next_at else None,
        "end_on": row.end_on,
        "on_due": row.on_due,
        "due_only": row.due_only,
        "snoozed": row.snoozed,
        "stopped": row.stopped,
    }


def pending_for(reminder_ids):
    return select(PlannerOccurrence.task_id).where(PlannerOccurrence.reminder_id.in_(reminder_ids))


def cancel_deliveries(db, ids):
    db.execute(
        update(Delivery)
        .where(
            Delivery.task_id.in_(ids),
            Delivery.status.in_(("pending", "sending")),
        )
        .values(status="cancelled", claim_token=None, lease_until=None)
    )


def cancel_occurrences(db, reminder_ids):
    ids = pending_for(reminder_ids)
    db.execute(
        update(Task).where(Task.id.in_(ids), Task.status == "open").values(status="cancelled")
    )
    cancel_deliveries(db, ids)


class Planner(HouseholdOperations):
    def __init__(self, sessions, settings, care, appointments):
        super().__init__(sessions)
        self.settings = settings
        self.care = care
        self.appointments = appointments

    def private_scope(self, db, tenant):
        if not tenant.user_id:
            raise ApplicationError(403, "Personal sign-in required")
        account_lock(db, tenant)
        return personal_reminder_conversation(db, tenant)

    def encode(self, scope, content, private):
        if not private:
            return json.dumps(content)
        try:
            return Vault(self.settings.secret_key_path).seal(content, "planner:" + scope)
        except (ValueError, OSError) as error:
            raise ApplicationError(503, "Private Planner storage is unavailable") from error

    def decode(self, scope, content, private):
        try:
            return (
                Vault(self.settings.secret_key_path).open(content, "planner:" + scope)
                if private
                else json.loads(content)
            )
        except (ValueError, OSError, InvalidTag) as error:
            raise ApplicationError(503, "Private Planner storage is unavailable") from error

    def list_name(self, row, chat):
        if row.private_name:
            return self.decode(chat.id, row.private_name, True)["name"]
        return row.name

    def list_data(self, row, chat):
        return {
            "id": row.id,
            "conversation_id": chat.id,
            "name": self.list_name(row, chat),
            "section": row.section,
            "defaults": row.defaults,
            "is_default": row.id == default_list_id(chat.id, row.section),
            "private": chat.visibility == "private",
        }

    def task_data(self, row, task_list, chat, reminders):
        detail = self.decode(chat.id, row.content, chat.visibility == "private")
        holiday = (
            holiday_task_metadata(detail.get("event_id"))
            if detail.get("event_kind") == "holiday"
            else {}
        )
        return {
            "id": row.id,
            "list_id": task_list.id,
            "section": task_list.section,
            "list_name": self.list_name(task_list, chat),
            "conversation_id": chat.id,
            "private": chat.visibility == "private",
            "due_on": row.due_on,
            "status": row.status,
            "parent_id": row.parent_id,
            "revision": row.revision,
            "reminders": [schedule_payload(reminder) for reminder in reminders],
            **{key: value for key, value in detail.items() if key != "creation"},
            **holiday,
        }

    def read(self, tenant):
        from mental_loader.holidays import occurrences

        with self.sessions() as db:
            self.require_actor(db, tenant)
            access = visible_conversations(tenant.id, tenant.user_id)
            account = (
                db.get(AppointmentAccount, (tenant.id, tenant.user_id)) if tenant.user_id else None
            )
            personal_scope = account.reminder_conversation_id if account else None
            lists = list(
                db.execute(
                    select(PlannerList, Conversation)
                    .join(Conversation)
                    .where(access)
                    .order_by(PlannerList.name)
                )
            )
            lookup = {row.id: (row, chat) for row, chat in lists}
            tasks = list(
                db.scalars(
                    select(PlannerTask)
                    .where(PlannerTask.list_id.in_(lookup))
                    .order_by(PlannerTask.created_at, PlannerTask.id)
                )
            )
            schedules = {}
            for row in db.scalars(
                select(PlannerReminder)
                .where(PlannerReminder.task_id.in_([task.id for task in tasks]))
                .order_by(PlannerReminder.first_at, PlannerReminder.id)
            ):
                schedules.setdefault(row.task_id, []).append(row)
            events = db.execute(select(PlannerEvent, Conversation).join(Conversation).where(access))
            synced = (
                {event["link_id"] for event in appointment_entries(account.data)}
                if account and self.appointments.connection(db, tenant)
                else set()
            )
            saved_events = []
            for event, chat in events:
                summary = self.event_summary(event, chat)
                if chat.id != personal_scope or summary.pop("calendar_link_id", None) not in synced:
                    saved_events.append({**summary, "personal": chat.id == personal_scope})
            today = now().astimezone(ZoneInfo(tenant.timezone)).date()
            settings = db.execute(
                select(OccasionSettings, Conversation).join(Conversation).where(access)
            )
            holidays = [
                {**event, "conversation_id": chat.id}
                for row, chat in settings
                for event in occurrences(
                    json.loads(row.document).get("holidays", {}).get("plans", {}), today
                )
            ]
            return {
                "lists": [self.list_data(row, chat) for row, chat in lists],
                "tasks": [
                    {
                        **self.task_data(task, *lookup[task.list_id], schedules.get(task.id, [])),
                        "personal": lookup[task.list_id][1].id == personal_scope,
                    }
                    for task in tasks
                ],
                "events": saved_events,
                "holidays": holidays,
                "defaults": {key: default_for(key).model_dump(mode="json") for key in SECTIONS},
            }

    def notification_task(self, tenant, dispatch_id):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            dispatch = db.get(Task, str(dispatch_id))
            if not dispatch or dispatch.household_id != tenant.id:
                raise ApplicationError(404, "Task not found")
            self.require_conversation(db, tenant, dispatch.conversation_id)
            occurrence = db.get(PlannerOccurrence, dispatch.id)
            if occurrence:
                reminder = db.get(PlannerReminder, occurrence.reminder_id)
                task, _, _ = self.get_task(db, tenant, reminder.task_id)
                return {"id": task.id}
            return {"id": dispatch.id}

    def booking_tasks(self, db, tenant, scope):
        if not scope:
            return []
        tasks = db.scalars(
            select(PlannerTask)
            .join(PlannerList)
            .where(
                PlannerList.conversation_id == scope,
                PlannerList.section == "care",
                PlannerTask.status == "open",
            )
        )
        return [(task.id, self.decode(scope, task.content, True)["title"]) for task in tasks]

    def unlinked_medication_tasks(self, db, scope):
        if not scope:
            return {}
        tasks = db.scalars(
            select(PlannerTask)
            .join(PlannerList)
            .where(
                PlannerList.conversation_id == scope,
                PlannerList.section == "care",
                PlannerTask.status.in_(("open", "done")),
                PlannerTask.parent_id.is_(None),
            )
        )
        matches = {}
        for task in tasks:
            detail = self.decode(scope, task.content, True)
            title = detail["title"]
            if (
                detail.get("profile_id")
                and not detail.get("care_suggestion_id")
                and not detail.get("event_kind")
                and title.startswith(("Arrange refill: ", "Renew prescription: "))
            ):
                due = task.due_on.isoformat() if task.due_on else None
                key = (detail["profile_id"], title, due)
                matches.setdefault(key, []).append((task.id, task.status))
        return matches

    def get_list(self, db, tenant, list_id):
        row = db.get(PlannerList, str(list_id))
        if not row:
            raise ApplicationError(404, "List not found")
        self.require_conversation(db, tenant, row.conversation_id)
        return row

    def get_task(self, db, tenant, task_id, lock=False):
        query = (
            select(PlannerTask, PlannerList, Conversation)
            .select_from(PlannerTask)
            .join(PlannerList, PlannerTask.list_id == PlannerList.id)
            .join(Conversation, PlannerList.conversation_id == Conversation.id)
        )
        query = query.where(
            PlannerTask.id == str(task_id), visible_conversations(tenant.id, tenant.user_id)
        )
        result = db.execute(query).first()
        if not result:
            raise ApplicationError(404, "Task not found")
        task, task_list, chat = result
        if lock:
            # The write lock serializes task edits and checklist promotion on SQLite and Postgres.
            db.execute(
                update(PlannerTask)
                .where(PlannerTask.id == task.id)
                .values(revision=PlannerTask.revision)
            )
            db.refresh(task)
        return task, task_list, chat

    def default_list(self, db, scope, section):
        key = default_list_id(scope, section)
        # Serialize first use against a concurrent list settings edit or task creation.
        db.execute(update(Conversation).where(Conversation.id == scope).values(id=Conversation.id))
        row = db.get(PlannerList, key)
        if row is None:
            row = PlannerList(
                id=key,
                conversation_id=scope,
                section=section,
                name=SECTIONS[section],
                defaults=default_for(section).model_dump(mode="json"),
            )
            db.add(row)
            db.flush()
        return row

    def save_list(self, tenant, body):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            scope = str(body.conversation_id)
            self.require_conversation(db, tenant, scope)
            if body.id and (existing := db.get(PlannerList, str(body.id))):
                row = self.get_list(db, tenant, existing.id)
                if row.section != body.section:
                    raise ApplicationError(422, "Keep this list in its original section")
            else:
                if body.section == "care":
                    scope = self.private_scope(db, tenant)
                if body.id:
                    row = PlannerList(id=str(body.id), section=body.section, conversation_id=scope)
                else:
                    row = self.default_list(db, scope, body.section)
            if len(body.name) > 100:
                raise ApplicationError(422, "Use up to 100 characters for a list name")
            chat = db.get(Conversation, row.conversation_id)
            row.defaults = body.defaults.model_dump(mode="json")
            if chat.visibility == "private":
                row.name = digest(body.name)
                row.private_name = self.encode(chat.id, {"name": body.name}, True)
            else:
                row.name = body.name
            db.add(row)
            db.flush()
            return self.list_data(row, chat)

    def person(self, db, scope, person_id):
        if not person_id:
            return None
        row = db.get(OccasionSettings, scope)
        if not row or str(person_id) not in json.loads(row.document).get("people", {}):
            raise ApplicationError(404, "Person not found")
        return str(person_id)

    def create_or_edit(self, tenant, body):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            return self.write_task(db, tenant, body)

    def write_task(self, db, tenant, body):
        scope = str(body.conversation_id)
        self.require_conversation(db, tenant, scope)
        request_digest = digest(body.model_dump_json())
        if body.section == "care" or body.profile_id or body.appointment_suggestion_id:
            if not tenant.user_id:
                raise ApplicationError(403, "Personal sign-in required")
            account_lock(db, tenant)
        creating = db.get(PlannerTask, str(body.id)) is None
        parent = parent_list = None
        parent_detail = parent_step = None
        if creating and body.parent_id and body.step_id:
            parent, parent_list, parent_chat = self.get_task(db, tenant, body.parent_id, True)
            if parent.status != "open":
                raise ApplicationError(409, "This task is already closed")
            parent_detail = self.decode(
                parent_chat.id, parent.content, parent_chat.visibility == "private"
            )
            parent_step = next(
                (step for step in parent_detail["checklist"] if step["id"] == str(body.step_id)),
                None,
            )
            if not parent_step or parent_step["done"] or parent_step.get("task_id"):
                raise ApplicationError(409, "Choose an open checklist item")
        elif creating and (body.parent_id or body.step_id):
            raise ApplicationError(422, "Choose a parent task and checklist item")

        if creating:
            if body.list_id:
                task_list = self.get_list(db, tenant, body.list_id)
            else:
                personal = body.section == "care" or body.private
                task_list = self.default_list(
                    db,
                    self.private_scope(db, tenant) if personal else scope,
                    body.section,
                )
            chat = db.get(Conversation, task_list.conversation_id)
            if body.private and chat.visibility != "private":
                raise ApplicationError(422, "Choose a private list")
            if parent_list and parent_list.conversation_id != chat.id:
                raise ApplicationError(422, "Use a list with the parent task’s visibility")
            row = PlannerTask(
                id=str(body.id),
                status="open",
                list_id=task_list.id,
                parent_id=parent.id if parent else None,
                revision=0,
            )
            detail = {"checklist": [], "creation": request_digest}
        else:
            row, task_list, chat = self.get_task(db, tenant, body.id, True)
            detail = self.decode(chat.id, row.content, chat.visibility == "private")
            if body.revision == 0 and detail.get("creation") == request_digest:
                return self.task_data(row, task_list, chat, self.reminders(db, row.id))
            if row.status != "open" or row.revision != body.revision:
                raise ApplicationError(409, "This task changed. Open it again before editing")
            if body.list_id:
                target = self.get_list(db, tenant, body.list_id)
                if target.conversation_id != chat.id or target.section != task_list.section:
                    raise ApplicationError(
                        422, "Choose a list in the same section and conversation"
                    )
                task_list = target
                row.list_id = target.id

        private = chat.visibility == "private"
        if body.care_suggestion_id and not body.profile_id:
            raise ApplicationError(422, "Choose a Care profile")
        care_context = None
        care_suggestion = None
        if body.profile_id:
            if task_list.section != "care" or not private or chat.owner_id != tenant.user_id:
                raise ApplicationError(422, "Care profiles require your private Care list")
            care_context = self.care.load(db, tenant)
            self.care.find_profile(care_context[1], body.profile_id)
            if creating and body.care_suggestion_id:
                profile = next(
                    item
                    for item in self.care.board(db, tenant, care_context[1])["profiles"]
                    if item["id"] == str(body.profile_id)
                )
                care_suggestion = next(
                    (
                        item
                        for item in profile["suggestions"]
                        if item["id"] == body.care_suggestion_id
                    ),
                    None,
                )
                if care_suggestion is None:
                    raise ApplicationError(409, "This Care suggestion is no longer available")
                detail["care_suggestion_id"] = body.care_suggestion_id
        appointment = None
        if creating and body.appointment_suggestion_id:
            if task_list.section != "care" or not private or not body.recheck_month:
                raise ApplicationError(422, "Choose a recheck month and a private Care list")
            account = db.get(AppointmentAccount, (tenant.id, tenant.user_id))
            suggestions = (
                self.appointments.suggestions(db, tenant, account.data)
                if account and self.appointments.connection(db, tenant)
                else []
            )
            if not any(
                item["id"] == body.appointment_suggestion_id and item["kind"] == "recheck"
                for item in suggestions
            ):
                raise ApplicationError(409, "This appointment suggestion is no longer available")
            appointment = account
            detail["recheck_month"] = body.recheck_month
        person_id = self.person(db, chat.id, body.person_id)
        if body.event_kind == "birthday":
            birthday = db.get(Birthday, body.event_id)
            if not birthday or birthday.conversation_id != chat.id:
                raise ApplicationError(404, "Birthday not found")
        if body.event_kind == "event":
            event = db.get(PlannerEvent, body.event_id)
            if not event or event.conversation_id != chat.id:
                raise ApplicationError(404, "Event not found")
        detail.update(
            title=body.title,
            person_id=person_id,
            profile_id=str(body.profile_id) if body.profile_id else None,
            event_kind=body.event_kind,
            event_id=body.event_id,
            event_day=body.event_day.isoformat() if body.event_day else None,
        )
        if not creating and body.due_on != row.due_on:
            row.due_on = body.due_on
            for reminder in self.reminders(db, row.id, lock=True):
                if reminder.on_due and not reminder.stopped and not reminder.snoozed:
                    if reminder.repeat == "once":
                        cancel_occurrences(db, [reminder.id])
                    reminder.next_at = advance(reminder, row, now())
        row.due_on = body.due_on
        row.content = self.encode(chat.id, detail, private)
        row.revision += 1
        if creating:
            db.add(row)
        db.flush()
        if parent_step is not None:
            parent_step["task_id"] = row.id
            parent.content = self.encode(chat.id, parent_detail, private)
            parent.revision += 1

        schedule = body.schedule
        if creating and body.reminder_mode == "default":
            schedule = self.inherit(task_list, body, tenant)
        if creating and body.reminder_mode == "custom" and schedule is None:
            raise ApplicationError(422, "Choose a reminder schedule")
        if (
            appointment
            and schedule
            and schedule.first_at.date().isoformat()[:7] > body.recheck_month
        ):
            raise ApplicationError(422, "Choose a reminder date in or before the recheck month")
        if creating and body.reminder_mode != "none" and schedule:
            self.write_reminder(db, tenant, row, schedule)
        if care_suggestion:
            record, data, vault, vault_scope = care_context
            data["decisions"][body.care_suggestion_id] = {
                "profile_id": str(body.profile_id),
                "action": "planner",
                "planner_task_id": row.id,
            }
            if "medication_id" in care_suggestion:
                data["decisions"][body.care_suggestion_id]["medication_id"] = care_suggestion[
                    "medication_id"
                ]
            self.care.save(db, tenant, record, data, vault, vault_scope)
        elif task_list.section == "care" and private and chat.owner_id == tenant.user_id:
            self.care.refresh_review_input(db, tenant)
        if appointment:
            resolutions = dict(appointment.data.get("resolutions", {}))
            resolutions[body.appointment_suggestion_id] = {
                "action": "remind",
                "task_id": row.id,
                "recheck_month": body.recheck_month,
            }
            appointment.data = {**appointment.data, "resolutions": resolutions}
        db.flush()
        return self.task_data(row, task_list, chat, self.reminders(db, row.id))

    @staticmethod
    def inherit(task_list, body, tenant):
        defaults = Defaults.model_validate(task_list.defaults)
        if defaults.anchor == "none":
            return None
        start = now().astimezone(ZoneInfo(tenant.timezone)).date()
        if defaults.anchor == "due":
            if not body.due_on and not body.reminder_date:
                raise ApplicationError(422, "Choose a task deadline or first reminder date")
            day = body.reminder_date or shift_day(body.due_on, -defaults.offset, defaults.unit)
        else:
            day = shift_day(start, defaults.offset, defaults.unit)
        return Schedule(first_at=datetime.combine(day, defaults.time), repeat=defaults.repeat)

    @staticmethod
    def reminders(db, task_id, lock=False):
        query = select(PlannerReminder).where(PlannerReminder.task_id == task_id)
        if lock:
            query = query.with_for_update()
        return list(db.scalars(query.order_by(PlannerReminder.id)))

    @staticmethod
    def write_reminder(db, tenant, task, body, reminder=None):
        clock = now()
        first = body.first_at.replace(tzinfo=ZoneInfo(tenant.timezone)).astimezone(UTC)
        if body.on_due and not task.due_on:
            raise ApplicationError(422, "Add a task due date first")
        if reminder:
            cancel_occurrences(db, [reminder.id])
        else:
            reminder = PlannerReminder(
                id=str(body.id) if body.id else identifier(), task_id=task.id
            )
            db.add(reminder)
        reminder.first_at, reminder.timezone = first, tenant.timezone
        reminder.repeat, reminder.end_on, reminder.on_due = body.repeat, body.end_on, body.on_due
        reminder.due_only = body.due_only
        reminder.stopped = reminder.snoozed = False
        reminder.next_at = advance(reminder, task, clock)
        if reminder.next_at is None:
            raise ApplicationError(422, "Choose a future reminder time")
        db.flush()
        return reminder

    def save_reminder(self, tenant, task_id, body, reminder_id=None):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            task, _, _ = self.get_task(db, tenant, task_id, True)
            if task.status != "open":
                raise ApplicationError(409, "This task is already closed")
            reminder = None
            if reminder_id:
                reminder = self.get_reminder(db, task.id, reminder_id)
            elif body.id and (already_saved := db.get(PlannerReminder, str(body.id))):
                fields = schedule_payload(already_saved)
                if already_saved.task_id != task.id or any(
                    fields[key] != getattr(body, key)
                    for key in ("first_at", "repeat", "end_on", "on_due", "due_only")
                ):
                    raise ApplicationError(409, "This reminder request already exists")
                return fields
            elif len(self.reminders(db, task.id)) >= 12:
                raise ApplicationError(422, "This task already has 12 reminder schedules")
            return schedule_payload(self.write_reminder(db, tenant, task, body, reminder))

    @staticmethod
    def get_reminder(db, task_id, reminder_id):
        row = db.scalar(
            select(PlannerReminder)
            .where(
                PlannerReminder.id == str(reminder_id),
                PlannerReminder.task_id == task_id,
            )
            .with_for_update()
        )
        if not row:
            raise ApplicationError(404, "Reminder not found")
        return row

    @staticmethod
    def snooze_time(body, tenant):
        until = body.until
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=ZoneInfo(tenant.timezone))
        if until is None or until <= now():
            raise ApplicationError(422, "Choose a future date and time")
        return until.astimezone(UTC)

    def reminder_action(self, tenant, task_id, reminder_id, body):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            task, _, _ = self.get_task(db, tenant, task_id, True)
            if task.status != "open":
                raise ApplicationError(409, "This task is already closed")
            reminder = self.get_reminder(db, task.id, reminder_id)
            cancel_occurrences(db, [reminder.id])
            if body.action == "stop":
                reminder.next_at, reminder.stopped, reminder.snoozed = None, True, False
            elif body.action == "snooze":
                until = self.snooze_time(body, tenant)
                if reminder.stopped:
                    raise ApplicationError(409, "Edit this stopped reminder to restart it")
                reminder.next_at, reminder.snoozed = until, True
            else:
                cutoff = max(now(), as_utc(reminder.next_at)) if reminder.next_at else now()
                reminder.next_at, reminder.snoozed = advance(reminder, task, cutoff), False
            return schedule_payload(reminder)

    def legacy_action(self, tenant, task_id, body, *, allow_events=True):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            row = db.scalar(
                select(Task)
                .where(
                    Task.id == str(task_id),
                    Task.household_id == tenant.id,
                    ~Task.id.in_(select(PlannerOccurrence.task_id)),
                )
                .with_for_update()
            )
            if not row:
                raise ApplicationError(404, "Task not found")
            self.require_conversation(db, tenant, row.conversation_id)
            clock = now()
            if isinstance(body, TaskAction):
                if body.status == "done":
                    from mental_loader.domain import complete_task

                    if not allow_events and db.scalar(
                        select(Birthday.id).where(Birthday.task_id == row.id).limit(1)
                    ):
                        raise ApplicationError(403, "Events permission is required for this gift.")
                    complete_task(db, tenant.id, row.id)
                else:
                    row.status = body.status
            elif row.status != "open":
                raise ApplicationError(409, "This task is already closed")
            elif body.action == "snooze":
                row.due_at, row.notified_at = self.snooze_time(body, tenant), None
            else:
                row.notified_at = clock
            cancel_deliveries(db, [row.id])
            return {"ok": True}

    def finish_task(self, db, tenant, task, task_list, chat, status):
        if task.status == status:
            return
        if task.status != "open":
            raise ApplicationError(409, "This task is already closed")
        task.status = status
        task.revision += 1
        schedules = self.reminders(db, task.id, True)
        for reminder in schedules:
            reminder.stopped, reminder.next_at, reminder.snoozed = True, None, False
        cancel_occurrences(db, [item.id for item in schedules])
        if task.parent_id:
            parent, _, parent_chat = self.get_task(db, tenant, task.parent_id, True)
            private = parent_chat.visibility == "private"
            detail = self.decode(parent_chat.id, parent.content, private)
            for step in detail["checklist"]:
                if step.get("task_id") == task.id:
                    if status == "done":
                        step["done"] = True
                    else:
                        step.pop("task_id")
                    break
            parent.content = self.encode(parent_chat.id, detail, private)
            parent.revision += 1
        if task_list.section == "care":
            detail = self.decode(chat.id, task.content, True)
            suggestion = detail.get("care_suggestion_id")
            if suggestion:
                row, data, vault, scope = self.care.load(db, tenant)
                decision = data["decisions"].get(suggestion)
                if decision and decision.get("planner_task_id") == task.id:
                    if status == "done":
                        decision["action"] = "handled"
                        decision["completed_on"] = self.care.today(tenant).isoformat()
                    elif "medication_id" in decision:
                        del data["decisions"][suggestion]
                    else:
                        decision["action"] = "dismiss"
                    self.care.save(db, tenant, row, data, vault, scope)

    def status(self, tenant, task_id, body, *, allow_care=True):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            if tenant.user_id:
                account_lock(db, tenant)
            task, task_list, chat = self.get_task(db, tenant, task_id, True)
            if not allow_care and task_list.section == "care" and task.status != body.status:
                detail = self.decode(chat.id, task.content, chat.visibility == "private")
                if detail.get("care_suggestion_id"):
                    raise ApplicationError(403, "Care permission is required for this record.")
            self.finish_task(db, tenant, task, task_list, chat, body.status)
            if task_list.section == "care" and chat.owner_id == tenant.user_id:
                self.care.refresh_review_input(db, tenant)
            return {"ok": True}

    def cancel_profile(self, db, tenant, profile_id):
        account = db.get(AppointmentAccount, (tenant.id, tenant.user_id))
        if not account or not account.reminder_conversation_id:
            return
        tasks = db.scalars(
            select(PlannerTask)
            .join(PlannerList)
            .where(
                PlannerList.conversation_id == account.reminder_conversation_id,
                PlannerList.section == "care",
                PlannerTask.status == "open",
            )
        )
        for task in tasks:
            detail = self.decode(account.reminder_conversation_id, task.content, True)
            if detail.get("profile_id") == profile_id:
                self.finish_task(db, tenant, *self.get_task(db, tenant, task.id, True), "cancelled")

    def step(self, tenant, task_id, body):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            task, _, chat = self.get_task(db, tenant, task_id, True)
            if task.status != "open":
                raise ApplicationError(409, "This task is already closed")
            private = chat.visibility == "private"
            data = self.decode(chat.id, task.content, private)
            item = next((item for item in data["checklist"] if item["id"] == str(body.id)), None)
            if item:
                if (
                    body.title == item["title"]
                    and (str(body.person_id) if body.person_id else None) == item["person_id"]
                ):
                    return {"ok": True}
                if item.get("task_id") or body.title is not None or body.done is None:
                    raise ApplicationError(422, "Open the linked task to change its status")
                item["done"] = body.done
            else:
                if body.title is None or len(data["checklist"]) >= 100:
                    raise ApplicationError(422, "Enter a checklist item, up to 100 per task")
                data["checklist"].append(
                    {
                        "id": str(body.id),
                        "title": body.title,
                        "done": False,
                        "person_id": self.person(db, chat.id, body.person_id),
                    }
                )
            task.content = self.encode(chat.id, data, private)
            task.revision += 1
            return {"ok": True}

    def event(self, tenant, body):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            scope = str(body.conversation_id)
            self.require_conversation(db, tenant, scope)
            if body.private:
                scope = self.private_scope(db, tenant)
            chat = db.get(Conversation, scope)
            detail = body.model_dump(
                mode="json", exclude={"id", "conversation_id", "day", "private"}
            )
            row, _ = self.store_event(db, tenant, chat, str(body.id), body.day, detail)
            return {"id": row.id}

    def store_event(self, db, tenant, chat, event_id, day, detail):
        existing = db.get(PlannerEvent, event_id)
        if existing:
            if chat.id != existing.conversation_id:
                self.require_conversation(db, tenant, existing.conversation_id)
                raise ApplicationError(409, "This event belongs to a different conversation")
            return existing, False
        detail["person_id"] = self.person(db, chat.id, detail.get("person_id"))
        row = PlannerEvent(
            id=event_id,
            conversation_id=chat.id,
            day=day,
            content=self.encode(chat.id, detail, chat.visibility == "private"),
        )
        db.add(row)
        return row, True

    def event_summary(self, row, chat):
        private = chat.visibility == "private"
        return {
            "id": row.id,
            "day": row.day,
            "conversation_id": chat.id,
            "private": private,
            **self.decode(chat.id, row.content, private),
        }

    def mcp_event_scopes(self, tenant, _):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            ids = db.scalars(
                select(Conversation.id)
                .where(
                    Conversation.household_id == tenant.id, Conversation.visibility == "household"
                )
                .order_by(Conversation.created_at.desc(), Conversation.id)
            )
            return {"timezone": tenant.timezone, "shared_conversation_ids": list(ids)}

    def mcp_events(self, tenant, body):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            account = db.get(AppointmentAccount, (tenant.id, tenant.user_id))
            private_scope = account.reminder_conversation_id if account else None
            rows = db.execute(
                select(PlannerEvent, Conversation)
                .join(Conversation)
                .where(
                    Conversation.household_id == tenant.id,
                    or_(Conversation.visibility == "household", Conversation.id == private_scope),
                    PlannerEvent.day.between(body.start_on, body.end_on),
                )
                .order_by(PlannerEvent.day, PlannerEvent.id)
                .offset(body.offset)
                .limit(101)
            ).all()
            return {
                "events": [self.event_summary(row, chat) for row, chat in rows[:100]],
                "next_offset": body.offset + 100 if len(rows) > 100 else None,
                "timezone": tenant.timezone,
            }

    def mcp_create_event(self, tenant, body):
        if body.kind == "appointment" and body.shared_conversation_id:
            raise ApplicationError(422, "Save appointments privately.")
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            scope = str(body.shared_conversation_id) if body.shared_conversation_id else None
            if scope is None:
                scope = personal_reminder_conversation(db, tenant)
            self.require_conversation(db, tenant, scope)
            chat = db.get(Conversation, scope)
            if body.shared_conversation_id and chat.visibility != "household":
                raise ApplicationError(404, "Shared Planner conversation not found.")
            detail = body.model_dump(
                mode="json", exclude={"request_id", "day", "shared_conversation_id"}
            )
            detail["person_id"] = None
            row, created = self.store_event(
                db, tenant, chat, str(body.request_id), body.day, detail
            )
            event = self.event_summary(row, chat)
            if not created and (
                row.day != body.day or any(event[key] != value for key, value in detail.items())
            ):
                raise ApplicationError(409, "This event request ID has already been used.")
            return {
                "event": event,
                "planner_url": self.settings.public_origin.rstrip("/") + "/?view=planner",
            }

    def import_appointments(self, tenant, body):
        clock = now().astimezone(ZoneInfo(tenant.timezone))
        if any(
            item.day > clock.date()
            or (item.day == clock.date() and (item.time is None or item.time >= clock.time()))
            for item in body.appointments
        ):
            raise ApplicationError(422, "Import appointments that have already elapsed.")
        if len({item.source_event_id for item in body.appointments}) != len(body.appointments):
            raise ApplicationError(422, "Supply each calendar event only once per batch.")
        with self.sessions.begin() as db:
            scope = self.private_scope(db, tenant)
            chat = db.get(Conversation, scope)
            receipts = []
            for item in body.appointments:
                identity = json.dumps([scope, body.source, body.calendar_id, item.source_event_id])
                event_id = str(uuid5(NAMESPACE_URL, "mental-loader:appointment:" + identity))
                detail = item.model_dump(mode="json", exclude={"source_event_id", "day"})
                if body.source == "google":
                    detail["calendar_link_id"] = digest(
                        f"{body.calendar_id}:{item.source_event_id}"
                    )
                row, created = self.store_event(db, tenant, chat, event_id, item.day, detail)
                receipts.append(
                    {
                        "source_event_id": item.source_event_id,
                        "status": "created" if created else "already_saved",
                        "event": self.event_summary(row, chat),
                    }
                )
            return {
                "appointments": receipts,
                "planner_url": self.settings.public_origin.rstrip("/") + "/?view=planner",
            }


def enqueue_planner_occurrences(db, clock, household_id=None):
    query = (
        select(PlannerReminder, PlannerTask, Conversation)
        .select_from(PlannerReminder)
        .join(PlannerTask, PlannerReminder.task_id == PlannerTask.id)
        .join(PlannerList, PlannerTask.list_id == PlannerList.id)
        .join(Conversation, PlannerList.conversation_id == Conversation.id)
        .where(
            PlannerReminder.next_at <= clock,
            PlannerReminder.stopped.is_(False),
            PlannerTask.status == "open",
        )
        .with_for_update(of=PlannerReminder, skip_locked=True)
    )
    if household_id is not None:
        query = query.where(Conversation.household_id == household_id)
    for reminder, task, chat in db.execute(query):
        due = reminder.next_at
        following = advance(reminder, task, clock)
        # Compare and set also protects SQLite, where reads don't take row locks.
        claim = db.execute(
            update(PlannerReminder)
            .where(
                PlannerReminder.id == reminder.id,
                PlannerReminder.next_at == due,
                PlannerReminder.stopped.is_(False),
            )
            .values(next_at=following, snoozed=False)
            .execution_options(synchronize_session=False)
        )
        if claim.rowcount != 1:
            continue
        title = (
            "Check your private Planner"
            if chat.visibility == "private"
            else json.loads(task.content)["title"]
        )
        run = Run(
            id=identifier(),
            household_id=chat.household_id,
            conversation_id=chat.id,
            request_id=identifier(),
            input="Planner reminder",
            status="completed",
            requested_by=chat.owner_id,
        )
        dispatch = Task(
            id=identifier(),
            household_id=chat.household_id,
            conversation_id=chat.id,
            run_id=run.id,
            title=title,
            due_at=due,
        )
        db.add(run)
        db.flush()
        db.add(dispatch)
        db.flush()
        db.add(PlannerOccurrence(task_id=dispatch.id, reminder_id=reminder.id))
