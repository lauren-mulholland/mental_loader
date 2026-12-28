"""Conversation-scoped holiday plans and their deterministic preparation tasks."""

import json
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import select

from mental_loader.accounts import Principal
from mental_loader.application import ApplicationError, as_utc
from mental_loader.birthdays import cancel_birthday_deliveries, preparation_deadline
from mental_loader.planning import Input, Planning, Scope
from mental_loader.storage import Conversation, OccasionSettings, Run, Task, now


class Holiday(StrEnum):
    CHRISTMAS = "christmas"
    MOTHERS_DAY = "mothers-day"
    FATHERS_DAY = "fathers-day"
    CANADIAN_FATHERS_DAY = "canadian-fathers-day"
    EASTER = "easter"
    NEW_YEAR = "new-year"
    BOXING_DAY = "boxing-day"


class Activity(StrEnum):
    GIFT = "gift"
    HOST = "host"
    BOOK = "book"
    VISIT = "visit"


TITLES = {
    Holiday.CHRISTMAS: "Christmas",
    Holiday.MOTHERS_DAY: "Mother’s Day",
    Holiday.FATHERS_DAY: "Australian Father’s Day",
    Holiday.CANADIAN_FATHERS_DAY: "Canadian Father’s Day",
    Holiday.EASTER: "Easter Sunday",
    Holiday.NEW_YEAR: "New Year’s Day",
    Holiday.BOXING_DAY: "Boxing Day",
}

PREPARATIONS = {
    Activity.GIFT: ("Arrange gifts", 14),
    Activity.HOST: ("Organise hosting", 10),
    Activity.BOOK: ("Make a reservation", 21),
    Activity.VISIT: ("Confirm visit plans", 7),
}
TASK_PREFIX = "Holiday preparation:"


class HolidayTiming(Input):
    lead_days: int = Field(ge=0, le=365)
    override_for: date | None = None
    due_on: date | None = None


class HolidayDetails(Input):
    recipients: set[UUID] = Field(default_factory=set, max_length=100)
    guests: set[UUID] = Field(default_factory=set, max_length=100)
    timing: dict[Activity, HolidayTiming] = Field(default_factory=dict)


class HolidayPreferences(Scope):
    revision: int = Field(ge=0)
    plans: dict[Holiday, set[Activity]] = Field(max_length=len(Holiday))
    details: dict[Holiday, HolidayDetails] = Field(default_factory=dict)


@dataclass(frozen=True)
class Preparation:
    occurrence: str
    activity: str
    title: str
    day: date
    guests: tuple[str, ...] = ()

    def run_input(self):
        text = f"{TASK_PREFIX}{self.occurrence}:{self.activity}"
        return text + "\n" + json.dumps(self.guests) if self.guests else text


def sunday(year, month, occurrence):
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (occurrence - 1))


def easter_sunday(year):
    # Meeus/Jones/Butcher Gregorian computus, used for Western Easter.
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    offset = (32 + 2 * e + 2 * i - h - k) % 7
    correction = (a + 11 * h + 22 * offset) // 451
    month, day = divmod(h + offset - 7 * correction + 114, 31)
    return date(year, month, day + 1)


def holiday_date(holiday, year):
    fixed = {Holiday.NEW_YEAR: (1, 1), Holiday.CHRISTMAS: (12, 25), Holiday.BOXING_DAY: (12, 26)}
    if holiday in fixed:
        return date(year, *fixed[holiday])
    if holiday == Holiday.MOTHERS_DAY:
        return sunday(year, 5, 2)
    if holiday == Holiday.FATHERS_DAY:
        return sunday(year, 9, 1)
    if holiday == Holiday.CANADIAN_FATHERS_DAY:
        return sunday(year, 6, 3)
    return easter_sunday(year)


def holiday_task_metadata(occurrence_id):
    if not occurrence_id:
        return {}
    holiday, _, day = occurrence_id.partition(":")
    try:
        holiday = Holiday(holiday)
        event_day = date.fromisoformat(day)
    except ValueError:
        return {}
    return {"holiday_title": TITLES[holiday], "holiday_date": event_day}


def task_identity(conversation_id, occurrence_id, activity):
    return str(
        uuid5(NAMESPACE_URL, f"mental-loader:holiday:{conversation_id}:{occurrence_id}:{activity}")
    )


def next_occurrence(holiday, today):
    day = holiday_date(holiday, today.year)
    return day if day >= today else holiday_date(holiday, today.year + 1)


def preparation_day(event_day, activity, details):
    timing = details.get("timing", {}).get(activity, {})
    if timing.get("override_for") == event_day.isoformat() and timing.get("due_on"):
        return date.fromisoformat(timing["due_on"])
    return event_day - timedelta(days=timing.get("lead_days", PREPARATIONS[activity][1]))


def preparation_tasks(scope, prefs, roster, today):
    for event in occurrences(prefs.get("plans", {}), today):
        if event["date"] < today:
            continue
        details = prefs.get("details", {}).get(event["holiday"])
        for activity in event["actions"]:
            title, _ = PREPARATIONS[activity]
            day = preparation_day(event["date"], activity, details or {})
            if activity == Activity.GIFT and details is not None:
                for person_id in details["recipients"]:
                    if person_id in roster:
                        key = f"{activity}@{person_id}"
                        yield (
                            task_identity(scope, event["id"], key),
                            Preparation(
                                event["id"],
                                key,
                                f"{event['title']}: Buy a gift for {roster[person_id]['name']}",
                                day,
                            ),
                        )
                continue
            guests = (
                tuple(
                    sorted(
                        roster[key]["name"]
                        for key in (details or {}).get("guests", [])
                        if key in roster
                    )
                )
                if activity == Activity.HOST
                else ()
            )
            yield (
                task_identity(scope, event["id"], activity),
                Preparation(
                    event["id"],
                    activity,
                    f"{event['title']}: {title}",
                    day,
                    guests,
                ),
            )


def occurrences(plans, today):
    end = today + timedelta(days=380)
    result = []
    for key, actions in plans.items():
        holiday = Holiday(key)
        for year in range(today.year - 1, end.year + 1):
            day = holiday_date(holiday, year)
            if today - timedelta(days=31) <= day <= end:
                result.append(
                    {
                        "id": f"{holiday}:{day.isoformat()}",
                        "holiday": holiday,
                        "date": day,
                        "title": TITLES[holiday],
                        "actions": actions,
                    }
                )
    return sorted(result, key=lambda item: (item["date"], item["title"]))


class Holidays(Planning):
    def view(self, doc, tenant):
        prefs = doc.get("holidays", {})
        plans = prefs.get("plans", {})
        today = now().astimezone(ZoneInfo(tenant.timezone)).date()
        return {
            "revision": prefs.get("revision", 0),
            "today": today,
            "catalog": [
                {"id": key, "title": title, "next_date": next_occurrence(key, today)}
                for key, title in TITLES.items()
            ],
            "lead_days": {key: days for key, (_, days) in PREPARATIONS.items()},
            "plans": plans,
            "details": prefs.get("details", {}),
            "occurrences": occurrences(plans, today),
        }

    def get_preferences(self, tenant, body):
        with self.sessions() as db:
            _, doc = self.settings(db, tenant, str(body.conversation_id))
            return self.view(doc, tenant)

    def save_preferences(self, tenant, body):
        with self.sessions.begin() as db:
            scope = str(body.conversation_id)
            row, doc = self.settings(db, tenant, scope, write=True)
            previous = doc.get("holidays", {})
            if body.revision != previous.get("revision", 0):
                raise ApplicationError(409, "Holiday preferences changed. Reopen the planner.")
            plans = {key: sorted(actions) for key, actions in body.plans.items()}
            details = {
                key: value for key, value in previous.get("details", {}).items() if key in plans
            }
            for holiday, plan in body.details.items():
                if holiday not in plans:
                    raise ApplicationError(422, "Choose to celebrate before adding preparation.")
                contacts = {str(key) for key in plan.recipients | plan.guests}
                if not contacts <= doc["people"].keys():
                    raise ApplicationError(404, "A selected contact is unavailable in this chat.")
                for timing in plan.timing.values():
                    if timing.override_for is None and timing.due_on is None:
                        continue
                    if (
                        timing.override_for is None
                        or timing.due_on is None
                        or timing.due_on > timing.override_for
                        or timing.override_for != holiday_date(holiday, timing.override_for.year)
                    ):
                        raise ApplicationError(422, "Choose a due date on or before the holiday.")
                details[holiday] = {
                    **plan.model_dump(mode="json"),
                    "recipients": sorted(str(key) for key in plan.recipients),
                    "guests": sorted(str(key) for key in plan.guests),
                }
            doc["holidays"] = {"revision": body.revision + 1, "plans": plans, "details": details}
            self.reconcile(db, tenant, scope, doc, previous=previous)
            row.document = json.dumps(doc)
            return self.view(doc, tenant)

    def roll_forward(self, tenant):
        stamp = now().astimezone(ZoneInfo(tenant.timezone)).date().isoformat()
        with self.sessions() as db:
            scopes = [
                (row.conversation_id, chat.owner_id if chat.visibility == "private" else None)
                for row, chat in db.execute(
                    select(OccasionSettings, Conversation)
                    .join(Conversation)
                    .where(Conversation.household_id == tenant.id)
                )
                if (prefs := json.loads(row.document).get("holidays", {})).get("plans")
                and prefs.get("reconciled_on") != stamp
            ]
        for scope, owner_id in scopes:
            # Use the private chat's owner only for internal scheduled work; the caller
            # receives no record data. A revoked owner cannot authorize new private tasks.
            actor = Principal(tenant.household, owner_id, "scheduler")
            try:
                with self.sessions.begin() as db:
                    row, doc = self.settings(db, actor, scope, write=True)
                    prefs = doc.get("holidays", {})
                    if prefs.get("plans") and prefs.get("reconciled_on") != stamp:
                        self.reconcile(db, actor, scope, doc)
                        row.document = json.dumps(doc)
            except ApplicationError as error:
                if error.status_code not in {401, 404}:
                    raise

    def reconcile(self, db, tenant: Principal, scope, doc, *, previous=None):
        stamp = now()
        today = stamp.astimezone(ZoneInfo(tenant.timezone)).date()
        prefs = doc["holidays"]
        desired = dict(preparation_tasks(scope, prefs, doc["people"], today))
        old = dict(preparation_tasks(scope, previous or prefs, doc["people"], today))
        existing = {
            run.request_id: (run, task)
            for run, task in db.execute(
                select(Run, Task)
                .join(Task, Task.run_id == Run.id)
                .where(
                    Run.household_id == tenant.id,
                    Run.conversation_id == scope,
                    Run.input.startswith(TASK_PREFIX),
                )
                .with_for_update()
            )
        }
        cancel_deliveries = []
        for key, (run, task) in existing.items():
            step = desired.get(key)
            if task.status == "done":
                continue
            if step is None and task.status == "open":
                task.status = "cancelled"
                cancel_deliveries.append(task)
            if step is None:
                continue
            deadline = preparation_deadline(step.day, 0, tenant.timezone)
            changed = key in old and old[key].day != step.day
            reenabled = task.status == "cancelled" and key not in old
            rescheduled = task.status == "open" and (
                changed or (deadline > stamp and as_utc(task.due_at) != deadline)
            )
            if reenabled or rescheduled:
                task.status = "open"
                task.due_at = max(deadline, stamp)
                cancel_deliveries.append(task)
            task.title = step.title
            run.input = step.run_input()
        if cancel_deliveries:
            cancel_birthday_deliveries(db, cancel_deliveries)
        for key, step in desired.items():
            if key in existing:
                continue
            run = Run(
                household_id=tenant.id,
                conversation_id=scope,
                request_id=key,
                input=step.run_input(),
                status="completed",
                requested_by=tenant.user_id,
            )
            db.add(run)
            db.flush()
            db.add(
                Task(
                    household_id=tenant.id,
                    conversation_id=scope,
                    run_id=run.id,
                    title=step.title,
                    due_at=max(preparation_deadline(step.day, 0, tenant.timezone), stamp),
                    status="open",
                )
            )
        prefs["reconciled_on"] = today.isoformat()
