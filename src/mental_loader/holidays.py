"""Conversation-scoped holiday plans and their deterministic preparation tasks."""

import json
from datetime import date, timedelta
from enum import StrEnum
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import select

from mental_loader.accounts import Principal
from mental_loader.application import ApplicationError
from mental_loader.birthdays import preparation_deadline
from mental_loader.planning import Planning, Scope
from mental_loader.storage import Conversation, Delivery, OccasionSettings, Run, Task, now


class Holiday(StrEnum):
    CHRISTMAS = "christmas"
    MOTHERS_DAY = "mothers-day"
    FATHERS_DAY = "fathers-day"
    EASTER = "easter"
    NEW_YEAR = "new-year"
    BOXING_DAY = "boxing-day"


class Activity(StrEnum):
    GIFT = "gift"
    HOST = "host"
    VISIT = "visit"


TITLES = {
    Holiday.CHRISTMAS: "Christmas",
    Holiday.MOTHERS_DAY: "Mother’s Day",
    Holiday.FATHERS_DAY: "Father’s Day",
    Holiday.EASTER: "Easter Sunday",
    Holiday.NEW_YEAR: "New Year’s Day",
    Holiday.BOXING_DAY: "Boxing Day",
}

PREPARATIONS = {
    Activity.GIFT: ("Arrange gifts", 14),
    Activity.HOST: ("Organise hosting", 10),
    Activity.VISIT: ("Confirm visit plans", 7),
}
TASK_PREFIX = "Holiday preparation:"


class HolidayPreferences(Scope):
    revision: int = Field(ge=0)
    plans: dict[Holiday, set[Activity]] = Field(max_length=len(Holiday))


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
    return easter_sunday(year)


def task_identity(conversation_id, occurrence_id, activity):
    return str(
        uuid5(NAMESPACE_URL, f"mental-loader:holiday:{conversation_id}:{occurrence_id}:{activity}")
    )


def occurrences(plans, today):
    end = today + timedelta(days=380)
    result = []
    for key, actions in plans.items():
        if not actions:
            continue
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
            "catalog": [{"id": key, "title": title} for key, title in TITLES.items()],
            "plans": plans,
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
            if body.revision != doc.get("holidays", {}).get("revision", 0):
                raise ApplicationError(409, "Holiday preferences changed. Reopen the planner.")
            plans = {key: sorted(actions) for key, actions in body.plans.items()}
            doc["holidays"] = {"revision": body.revision + 1, "plans": plans}
            self.reconcile(db, tenant, scope, doc)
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

    def reconcile(self, db, tenant: Principal, scope, doc):
        stamp = now()
        today = stamp.astimezone(ZoneInfo(tenant.timezone)).date()
        prefs = doc["holidays"]
        desired = {}
        for event in occurrences(prefs["plans"], today):
            if event["date"] < today:
                continue
            for activity in event["actions"]:
                title, lead = PREPARATIONS[activity]
                key = task_identity(scope, event["id"], activity)
                desired[key] = (
                    f"{TASK_PREFIX}{event['id']}:{activity}",
                    f"{event['title']}: {title}",
                    preparation_deadline(event["date"], lead, tenant.timezone),
                )
        existing = dict(
            db.execute(
                select(Run.request_id, Task)
                .join(Task, Task.run_id == Run.id)
                .where(
                    Run.household_id == tenant.id,
                    Run.conversation_id == scope,
                    Run.input.startswith(TASK_PREFIX),
                )
                .with_for_update()
            ).all()
        )
        for key, task in existing.items():
            if key in desired:
                if task.status == "cancelled":
                    task.status = "open"
                    task.due_at = max(desired[key][2], stamp)
            elif task.status == "open":
                task.status = "cancelled"
                for delivery in db.scalars(
                    select(Delivery).where(
                        Delivery.task_id == task.id, Delivery.status == "pending"
                    )
                ):
                    delivery.status = "cancelled"
        for key, (text, title, due_at) in desired.items():
            if key in existing:
                continue
            run = Run(
                household_id=tenant.id,
                conversation_id=scope,
                request_id=key,
                input=text,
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
                    title=title,
                    due_at=max(due_at, stamp),
                    status="open",
                )
            )
        prefs["reconciled_on"] = today.isoformat()
