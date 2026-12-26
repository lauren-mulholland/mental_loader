"""Private, opt-in birthday notifications, independent of tasks and their reminders."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, exists, func, or_, select

from mental_loader.accounts import subscription_authorized
from mental_loader.application import ApplicationError, HouseholdOperations, as_utc
from mental_loader.birthdays import lock_birthday_conversation, preparation_deadline
from mental_loader.permissions import can_access
from mental_loader.storage import (
    Birthday,
    BirthdayHeadsUp,
    BirthdayHeadsUpDelivery,
    Conversation,
    Household,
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
    days_before: int | None = Field(ge=1, le=90)


def notification_person(birthday):
    return birthday.person_id or birthday.profile_id or birthday.id


class BirthdayNotifications(HouseholdOperations):
    def preference(self, tenant, birthday_id, body=None):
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
            if body is not None:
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
            return {"days_before": preference.days_before if preference else None}


def notification_due(birthday, preference, zone, clock):
    if (
        birthday is None
        or preference is None
        or birthday.sync_excluded
        or birthday.gift_status == "cancelled"
        or notification_person(birthday) != preference.person_id
        or birthday.conversation_id != preference.conversation_id
    ):
        return None
    due = preparation_deadline(birthday.occasion_date, preference.days_before, zone.key)
    if (
        due.astimezone(zone).date() == clock.astimezone(zone).date()
        and as_utc(preference.enabled_at) <= due <= clock
    ):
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
        select(BirthdayHeadsUp, Birthday, Household)
        .select_from(BirthdayHeadsUp)
        .join(
            Birthday,
            and_(
                Birthday.conversation_id == BirthdayHeadsUp.conversation_id,
                func.coalesce(Birthday.person_id, Birthday.profile_id, Birthday.id)
                == BirthdayHeadsUp.person_id,
            ),
        )
        .join(Household, Household.id == Birthday.household_id)
        .where(
            Birthday.occasion_date >= clock.date(),
            Birthday.occasion_date <= clock.date() + timedelta(days=91),
            Birthday.sync_excluded.is_(False),
            Birthday.gift_status != "cancelled",
        )
        .with_for_update(of=BirthdayHeadsUp, skip_locked=True)
    )
    if household_id is not None:
        query = query.where(Birthday.household_id == household_id)
    for preference, birthday, household in db.execute(query):
        zone = ZoneInfo(household.timezone)
        due = notification_due(birthday, preference, zone, clock)
        if (
            due is None
            or not can_access(db, household.id, birthday.conversation_id, preference.user_id)
            or action_reminder_due(db, birthday, zone, clock, preference.user_id, planner)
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
    if notification_due(birthday, preference, zone, clock) != as_utc(
        delivery.due_at
    ) or action_reminder_due(db, birthday, zone, clock, delivery.user_id, planner):
        return None
    return birthday.id
