"""Private, opt-in birthday notifications, independent of tasks and their reminders."""

import json
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, exists, func, or_, select

from mental_loader.accounts import subscription_authorized
from mental_loader.application import ApplicationError, HouseholdOperations, as_utc
from mental_loader.birthdays import lock_birthday_conversation, next_birthday_date
from mental_loader.permissions import can_access
from mental_loader.planning import BirthdayTimezone, validate_birthday_timezone
from mental_loader.storage import (
    Birthday,
    BirthdayHeadsUp,
    BirthdayHeadsUpDelivery,
    Conversation,
    Household,
    OccasionSettings,
    PlannerList,
    PlannerOccurrence,
    PlannerReminder,
    PlannerTask,
    PushSubscription,
    Run,
    Task,
    now,
)


class HeadsUpInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days_before: int | None = Field(ge=0, le=90)
    birthday_timezone: BirthdayTimezone | None = None


def notification_person(birthday):
    return birthday.person_id or birthday.profile_id or birthday.id


def notification_person_key():
    return func.coalesce(Birthday.person_id, Birthday.profile_id, Birthday.id)


def birthday_timezone(people, birthday):
    return people.get(birthday.person_id, {}).get("birthday_timezone")


def delivery_window(occasion_date, days_before, household_zone, recipient_timezone):
    target = occasion_date - timedelta(days=days_before)
    recipient_zone = ZoneInfo(recipient_timezone) if recipient_timezone else household_zone
    if not recipient_timezone:
        due = datetime.combine(target, time(8), household_zone)
        end = datetime.combine(target + timedelta(days=1), time.min, household_zone)
        return due.astimezone(UTC), end.astimezone(UTC)

    start = datetime.combine(target, time(9), recipient_zone).astimezone(UTC)
    end = datetime.combine(target, time(18), recipient_zone).astimezone(UTC)
    local_date = start.astimezone(household_zone).date()
    shared_start = None
    while local_date <= end.astimezone(household_zone).date():
        preferred = datetime.combine(local_date, time(8), household_zone).astimezone(UTC)
        if start <= preferred < end:
            return preferred, end
        local_start = datetime.combine(local_date, time(9), household_zone).astimezone(UTC)
        local_end = datetime.combine(local_date, time(18), household_zone).astimezone(UTC)
        overlap = max(local_start, start)
        if shared_start is None and overlap < min(local_end, end):
            shared_start = overlap
        local_date += timedelta(days=1)
    return shared_start or start, end


class BirthdayNotifications(HouseholdOperations):
    def preference(self, tenant, birthday_id, body=None, *, preview_days=None, preview_zone=None):
        with self.sessions.begin() as db:
            self.require_actor(db, tenant)
            birthday = db.get(Birthday, birthday_id)
            if (
                not birthday
                or birthday.household_id != tenant.id
                or birthday.sync_excluded
                or birthday.gift_status == "cancelled"
            ):
                raise ApplicationError(404, "Birthday plan not found")
            self.require_conversation(db, tenant, birthday.conversation_id)
            if body is not None:
                lock_birthday_conversation(db, birthday.conversation_id)
                db.refresh(birthday)
                if birthday.sync_excluded or birthday.gift_status == "cancelled":
                    raise ApplicationError(404, "Birthday plan not found")
            key = (birthday.conversation_id, notification_person(birthday), tenant.user_id)
            preference = db.get(BirthdayHeadsUp, key)
            settings = db.get(OccasionSettings, birthday.conversation_id)
            document = json.loads(settings.document) if settings else {}
            people = document.get("people", {})
            if body is not None:
                if "birthday_timezone" in body.model_fields_set:
                    person = people.get(birthday.person_id)
                    if person is None:
                        raise ApplicationError(404, "Birthday person not found")
                    if person.get("birthday_timezone") != body.birthday_timezone:
                        person["birthday_timezone"] = body.birthday_timezone
                        settings.document = json.dumps(document)
                        settings.revision += 1
                if body.days_before is None:
                    if preference:
                        db.delete(preference)
                    preference = None
                elif not preference:
                    preference = BirthdayHeadsUp(
                        conversation_id=key[0],
                        person_id=key[1],
                        user_id=key[2],
                        days_before=body.days_before,
                        enabled_at=now(),
                    )
                    db.add(preference)
                elif body.days_before != preference.days_before:
                    preference.days_before = body.days_before
                    preference.enabled_at = now()
            result = {"days_before": preference.days_before if preference else None}
            if preview_days is not None:
                recipient_timezone = birthday_timezone(people, birthday)
                if preview_zone is not None:
                    try:
                        recipient_timezone = (
                            validate_birthday_timezone(preview_zone) if preview_zone else None
                        )
                    except ValueError as error:
                        raise ApplicationError(422, str(error)) from error
                result.update(self.preview(db, tenant, birthday, preview_days, recipient_timezone))
            return result

    def preview(self, db, tenant, birthday, days_before, recipient_timezone):
        clock = now()
        zone = ZoneInfo(tenant.timezone)
        dates = set(
            db.scalars(
                select(Birthday.occasion_date).where(
                    Birthday.conversation_id == birthday.conversation_id,
                    notification_person_key() == notification_person(birthday),
                    Birthday.occasion_date >= clock.date() - timedelta(days=1),
                    Birthday.sync_excluded.is_(False),
                    Birthday.gift_status != "cancelled",
                )
            )
        )
        if birthday.calendar_id or birthday.profile:
            annual_date = (
                birthday.profile.birth_date if birthday.profile else birthday.occasion_date
            )
            next_date = next_birthday_date(annual_date, clock.astimezone(zone).date())
            dates.update(
                (next_date, next_birthday_date(annual_date, next_date + timedelta(days=1)))
            )
        for date in sorted(dates):
            due, _ = delivery_window(date, days_before, zone, recipient_timezone)
            if due >= clock:
                return {"due_at": due, "birthday_timezone": recipient_timezone}
        return {"due_at": None, "birthday_timezone": recipient_timezone}


def notification_due(birthday, preference, zone, clock, recipient_timezone=None):
    if (
        birthday is None
        or preference is None
        or birthday.sync_excluded
        or birthday.gift_status == "cancelled"
        or notification_person(birthday) != preference.person_id
        or birthday.conversation_id != preference.conversation_id
    ):
        return None
    due, end = delivery_window(
        birthday.occasion_date, preference.days_before, zone, recipient_timezone
    )
    if as_utc(preference.enabled_at) <= due <= clock < end:
        return due
    return None


def action_reminder_due(db, birthday, zone, clock, user_id, planner):
    day = clock.astimezone(zone).date()
    start = datetime.combine(day, time.min, zone).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(UTC)
    legacy = db.scalar(
        select(Task.id)
        .join(Run)
        .where(
            Task.conversation_id == birthday.conversation_id,
            or_(Task.status == "open", Task.notified_at >= start),
            Task.due_at >= start,
            Task.due_at < end,
            or_(
                Task.id == birthday.task_id,
                and_(
                    Run.input.startswith("Birthday "),
                    Run.input.endswith(":" + birthday.id),
                    ~Run.input.startswith("Birthday nudge:"),
                ),
            ),
        )
        .limit(1)
    )
    if legacy or planner is None:
        return bool(legacy)
    due_occurrence = exists(
        select(PlannerOccurrence.task_id)
        .join(Task, Task.id == PlannerOccurrence.task_id)
        .where(
            PlannerOccurrence.reminder_id == PlannerReminder.id,
            or_(Task.status == "open", Task.notified_at >= start),
            Task.due_at >= start,
            Task.due_at < end,
        )
    )
    linked = db.execute(
        select(PlannerTask.content, Conversation)
        .select_from(PlannerReminder)
        .join(PlannerTask)
        .join(PlannerList)
        .join(Conversation)
        .where(
            Conversation.id == birthday.conversation_id,
            PlannerTask.status == "open",
            or_(
                and_(
                    PlannerReminder.stopped.is_(False),
                    PlannerReminder.next_at >= start,
                    PlannerReminder.next_at < end,
                ),
                due_occurrence,
            ),
        )
    )
    for content, chat in linked:
        if chat.visibility == "private" and not can_access(db, chat.household_id, chat.id, user_id):
            continue
        detail = planner.decode(chat.id, content, chat.visibility == "private")
        if detail.get("event_kind") == "birthday" and detail.get("event_id") == birthday.id:
            return True
    return False


def enqueue_heads_ups(db, clock, household_id, planner):
    query = (
        select(BirthdayHeadsUp, Birthday, Household, OccasionSettings.document)
        .select_from(BirthdayHeadsUp)
        .join(
            Birthday,
            and_(
                Birthday.conversation_id == BirthdayHeadsUp.conversation_id,
                notification_person_key() == BirthdayHeadsUp.person_id,
            ),
        )
        .join(Household, Household.id == Birthday.household_id)
        .outerjoin(OccasionSettings, OccasionSettings.conversation_id == Birthday.conversation_id)
        .where(
            Birthday.occasion_date >= clock.date() - timedelta(days=1),
            Birthday.occasion_date <= clock.date() + timedelta(days=92),
            Birthday.sync_excluded.is_(False),
            Birthday.gift_status != "cancelled",
        )
        .with_for_update(of=BirthdayHeadsUp, skip_locked=True)
    )
    if household_id is not None:
        query = query.where(Birthday.household_id == household_id)
    rosters = {}
    for preference, birthday, household, document in db.execute(query):
        if birthday.conversation_id not in rosters:
            rosters[birthday.conversation_id] = json.loads(document or "{}").get("people", {})
        zone = ZoneInfo(household.timezone)
        recipient_timezone = birthday_timezone(rosters[birthday.conversation_id], birthday)
        due = notification_due(birthday, preference, zone, clock, recipient_timezone)
        if (
            due is None
            or not can_access(db, household.id, birthday.conversation_id, preference.user_id)
            or (
                not recipient_timezone
                and preference.days_before > 0
                and action_reminder_due(db, birthday, zone, due, preference.user_id, planner)
            )
        ):
            continue
        year = birthday.occasion_date.year
        previous = {
            delivery.subscription_id: delivery
            for delivery in db.scalars(
                select(BirthdayHeadsUpDelivery).where(
                    BirthdayHeadsUpDelivery.conversation_id == preference.conversation_id,
                    BirthdayHeadsUpDelivery.person_id == preference.person_id,
                    BirthdayHeadsUpDelivery.user_id == preference.user_id,
                    BirthdayHeadsUpDelivery.occasion_year == year,
                )
            )
        }
        for subscription in db.scalars(
            select(PushSubscription).where(
                PushSubscription.household_id == household.id,
                PushSubscription.user_id == preference.user_id,
            )
        ):
            if not subscription_authorized(db, subscription, False):
                continue
            receipt = previous.get(subscription.id)
            if receipt and receipt.status in {"sent", "sending"}:
                continue
            if receipt and receipt.birthday_id == birthday.id and as_utc(receipt.due_at) == due:
                continue
            if receipt is None:
                receipt = BirthdayHeadsUpDelivery(
                    household_id=household.id,
                    conversation_id=preference.conversation_id,
                    person_id=preference.person_id,
                    user_id=preference.user_id,
                    occasion_year=year,
                    subscription_id=subscription.id,
                )
                db.add(receipt)
            receipt.birthday_id, receipt.due_at = birthday.id, due
            receipt.next_attempt_at, receipt.status, receipt.attempts = clock, "pending", 0
            receipt.claim_token = receipt.lease_until = None


def heads_up_target(db, delivery, subscription, clock, planner):
    if subscription.user_id != delivery.user_id or not can_access(
        db, delivery.household_id, delivery.conversation_id, delivery.user_id
    ):
        return None
    birthday = db.get(Birthday, delivery.birthday_id)
    household = db.get(Household, delivery.household_id)
    preference = db.get(
        BirthdayHeadsUp, (delivery.conversation_id, delivery.person_id, delivery.user_id)
    )
    zone = ZoneInfo(household.timezone)
    settings = db.get(OccasionSettings, delivery.conversation_id)
    people = json.loads(settings.document).get("people", {}) if settings else {}
    recipient_timezone = birthday_timezone(people, birthday) if birthday else None
    due = notification_due(birthday, preference, zone, clock, recipient_timezone)
    if due is None or due != as_utc(delivery.due_at):
        return None
    if (
        not recipient_timezone
        and preference.days_before > 0
        and action_reminder_due(db, birthday, zone, due, delivery.user_id, planner)
    ):
        return None
    return birthday.id
