"""Leased chat work and reminder delivery. Hermes cron continues to own reminder timing."""

import json
import logging
import threading
from contextlib import contextmanager
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, exists, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from mental_loader.accounts import subscription_authorized
from mental_loader.agents import HermesResponseError
from mental_loader.appointments import private_conversation
from mental_loader.birthday_notifications import enqueue_heads_ups, heads_up_target
from mental_loader.birthdays import birthday_age, birthday_suggestion_id, is_milestone
from mental_loader.permissions import can_access
from mental_loader.push import send_birthday_heads_up, send_push
from mental_loader.storage import (
    Birthday,
    BirthdayHeadsUpDelivery,
    Conversation,
    Delivery,
    Household,
    Message,
    PushSubscription,
    Run,
    Task,
    identifier,
    now,
)

logger = logging.getLogger(__name__)
LEASE_SECONDS = 120


@contextmanager
def heartbeat(sessions, model, row_id, token):
    stopped = threading.Event()

    def renew():
        while not stopped.wait(30):
            try:
                with sessions.begin() as db:
                    db.execute(
                        update(model)
                        .where(
                            model.id == row_id,
                            model.claim_token == token,
                            model.lease_until > now(),
                        )
                        .values(lease_until=now() + timedelta(seconds=LEASE_SECONDS))
                    )
            except Exception:
                logger.warning("Work lease renewal failed; stale completion will be fenced")

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=5)


def recover_runs(sessions, clock=None):
    # Only expired claims are interrupted. Never replay uncertain provider/tool work,
    # and never interrupt another live worker merely because this process starts.
    clock = clock or now()
    with sessions.begin() as db:
        candidates = db.scalars(
            select(Run.id)
            .where(
                Run.status == "running",
                or_(Run.lease_until.is_(None), Run.lease_until <= clock),
            )
            .with_for_update(skip_locked=True)
        )
        for run_id in list(candidates):
            result = "Work was interrupted. Check tasks before submitting again."
            claimed = db.execute(
                update(Run)
                .where(
                    Run.id == run_id,
                    Run.status == "running",
                    or_(Run.lease_until.is_(None), Run.lease_until <= clock),
                )
                .values(status="interrupted", result=result, claim_token=None, lease_until=None)
            )
            if claimed.rowcount:
                run = db.get(Run, run_id)
                db.add(
                    Message(
                        household_id=run.household_id,
                        conversation_id=run.conversation_id,
                        run_id=run.id,
                        role="assistant",
                        content=result,
                    )
                )


def process_run(sessions, agent):
    recover_runs(sessions)
    token = identifier()
    running = aliased(Run)
    try:
        with sessions.begin() as db:
            run = db.scalar(
                select(Run)
                .where(
                    Run.status == "pending",
                    ~exists(
                        select(running.id).where(
                            running.conversation_id == Run.conversation_id,
                            running.status == "running",
                        )
                    ),
                )
                .order_by(Run.created_at, Run.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if run is None:
                return
            if not can_access(db, run.household_id, run.conversation_id, run.requested_by):
                run.status, run.result = (
                    "cancelled",
                    "Access was revoked before this request started.",
                )
                return
            claimed = db.execute(
                update(Run)
                .where(
                    Run.id == run.id,
                    Run.status == "pending",
                )
                .values(
                    status="running",
                    claim_token=token,
                    lease_until=now() + timedelta(seconds=LEASE_SECONDS),
                )
            )
            if not claimed.rowcount:
                return
            state = {
                "run_id": run.id,
                "household_id": run.household_id,
                "text": run.input,
                "claim_token": token,
            }
    except IntegrityError:
        # The unique running-conversation index fences simultaneous claims on
        # different pending messages of the same conversation, including on SQLite.
        return
    with heartbeat(sessions, Run, state["run_id"], token):
        try:
            result = agent.invoke(state)["reply"]
            status = "completed"
        except Exception as error:
            code = error.code if isinstance(error, HermesResponseError) else type(error).__name__
            logger.warning("Agent run failed run_id=%s category=%s", state["run_id"], code)
            result = (
                "This request failed. Check Upcoming before retrying; a task may already exist. "
                f"Reference: {state['run_id']}."
            )
            status = "failed"
        with sessions.begin() as db:
            completed = db.execute(
                update(Run)
                .where(
                    Run.id == state["run_id"],
                    Run.status == "running",
                    Run.claim_token == token,
                    Run.lease_until > now(),
                )
                .values(status=status, result=result, claim_token=None, lease_until=None)
            )
            if not completed.rowcount:
                return  # A stale worker must not overwrite interrupted/newer state.
            run = db.get(Run, state["run_id"])
            db.add(
                Message(
                    household_id=run.household_id,
                    conversation_id=run.conversation_id,
                    run_id=run.id,
                    role="assistant",
                    content=result,
                )
            )


def queue_birthday_suggestions(db, task, clock):
    birthday = db.scalar(select(Birthday).where(Birthday.task_id == task.id))
    if not birthday:
        return
    chat = db.get(Conversation, task.conversation_id)
    plan = json.loads(birthday.actions or "{}")
    request_id = birthday_suggestion_id(birthday.id)
    if (
        birthday.sync_excluded
        or chat.visibility != "household"
        or "gift" not in plan.get("actions", [])
        or birthday.gift_status != "planning"
        or birthday.occasion_date
        < clock.astimezone(ZoneInfo(db.get(Household, task.household_id).timezone)).date()
        or db.scalar(
            select(Run.id).where(
                Run.household_id == task.household_id,
                Run.request_id == request_id,
            )
        )
    ):
        return
    age = birthday_age(birthday)
    occasion = f" They will turn {age}." if age is not None else ""
    if is_milestone(age):
        occasion += " This is a milestone birthday."
    db.add(
        Run(
            household_id=task.household_id,
            conversation_id=task.conversation_id,
            request_id=request_id,
            status="pending",
            input=(
                f"An upcoming birthday ({birthday.id}) is due for a gift suggestion.{occasion} "
                "Use the application MCP gift settings and saved ideas. Provide a short suggestion "
                "within budget in this chat. Do not change records or handle other occasions."
            ),
        )
    )


def enqueue_due(
    sessions, clock=None, household_id=None, allow_legacy=True, suggest_gifts=False, planner=None
):
    from mental_loader.planner import enqueue_planner_occurrences

    clock = clock or now()
    with sessions.begin() as db:
        if db.bind.dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        enqueue_heads_ups(db, clock, household_id, planner)
    with sessions.begin() as db:
        enqueue_planner_occurrences(db, clock, household_id)
        db.flush()
        query = (
            select(Task)
            .join(Run)
            .where(
                Task.status == "open",
                Task.notified_at.is_(None),
                Task.due_at <= clock,
                ~Run.input.startswith("Birthday nudge:"),
            )
        )
        if household_id is not None:
            query = query.where(Task.household_id == household_id)
        for task in db.scalars(query.with_for_update(of=Task, skip_locked=True)):
            # CAS protects SQLite too; PostgreSQL locks also prevent concurrent completion.
            claimed = db.execute(
                update(Task)
                .where(
                    Task.id == task.id,
                    Task.status == "open",
                    Task.notified_at.is_(None),
                    Task.due_at <= clock,
                )
                .values(notified_at=clock)
                .execution_options(synchronize_session=False)
            )
            if not claimed.rowcount:
                continue
            db.add(
                Message(
                    household_id=task.household_id,
                    conversation_id=task.conversation_id,
                    role="assistant",
                    content=f"Reminder: {task.title}",
                )
            )
            if suggest_gifts:
                queue_birthday_suggestions(db, task, clock)
            previous_deliveries = {
                delivery.subscription_id: delivery
                for delivery in db.scalars(select(Delivery).where(Delivery.task_id == task.id))
            }
            for subscription in db.scalars(
                select(PushSubscription).where(
                    PushSubscription.household_id == task.household_id,
                )
            ):
                if not subscription_authorized(db, subscription, allow_legacy) or not can_access(
                    db,
                    task.household_id,
                    task.conversation_id,
                    subscription.user_id,
                ):
                    continue
                delivery = previous_deliveries.get(subscription.id)
                if delivery is None:
                    delivery = Delivery(
                        household_id=task.household_id,
                        task_id=task.id,
                        subscription_id=subscription.id,
                    )
                    db.add(delivery)
                delivery.status = "pending"
                delivery.next_attempt_at = clock
                delivery.attempts = 0
                delivery.claim_token = delivery.lease_until = None


def task_push_target(db, delivery, subscription):
    task = db.get(Task, delivery.task_id)
    if (
        task is None
        or task.status != "open"
        or task.household_id != delivery.household_id
        or not can_access(db, task.household_id, task.conversation_id, subscription.user_id)
    ):
        return None
    route = None if private_conversation(db, task.conversation_id) else task.conversation_id
    return task.id, route


def deliver_pending(
    sessions,
    settings,
    sender=send_push,
    clock=None,
    household_id=None,
    *,
    birthday_sender=send_birthday_heads_up,
    planner=None,
):
    clock = clock or now()
    deliver_queue(sessions, settings, Delivery, sender, task_push_target, clock, household_id)

    def birthday_target(db, delivery, subscription):
        birthday_id = heads_up_target(db, delivery, subscription, clock, planner)
        if birthday_id:
            return birthday_id, delivery.id
        return None

    deliver_queue(
        sessions,
        settings,
        BirthdayHeadsUpDelivery,
        birthday_sender,
        birthday_target,
        clock,
        household_id,
    )


def deliver_queue(sessions, settings, model, sender, target, clock, household_id):
    # Expired transport claims are at-least-once retries with stable notification tags.
    with sessions.begin() as db:
        query = update(model).where(model.status == "sending", model.lease_until <= clock)
        if household_id is not None:
            query = query.where(model.household_id == household_id)

        db.execute(
            query.values(
                status=case((model.attempts >= 3, "failed"), else_="pending"),
                claim_token=None,
                lease_until=None,
            )
        )
        query = select(model.id).where(
            model.status == "pending",
            model.next_attempt_at <= clock,
        )
        if household_id is not None:
            query = query.where(model.household_id == household_id)
        delivery_ids = list(db.scalars(query.limit(20)))
    for delivery_id in delivery_ids:
        token = identifier()
        with sessions.begin() as db:
            claimed = db.execute(
                update(model)
                .where(
                    model.id == delivery_id,
                    model.status == "pending",
                )
                .values(
                    status="sending",
                    claim_token=token,
                    attempts=model.attempts + 1,
                    lease_until=clock + timedelta(seconds=LEASE_SECONDS),
                )
            )
            if not claimed.rowcount:
                continue
        with heartbeat(sessions, model, delivery_id, token), sessions() as db:
            delivery = db.get(model, delivery_id)
            if delivery is None or delivery.status != "sending" or delivery.claim_token != token:
                continue
            subscription = db.scalar(
                select(PushSubscription).where(
                    PushSubscription.id == delivery.subscription_id,
                    PushSubscription.household_id == delivery.household_id,
                )
            )
            outcome = "cancelled"
            if subscription and subscription_authorized(db, subscription, not settings.hosted_mode):
                try:
                    arguments = target(db, delivery, subscription)
                    if arguments is not None:
                        outcome = sender(subscription.subscription, *arguments, settings)
                except Exception as error:
                    logger.warning("Push transport failed: %s", type(error).__name__)
                    outcome = "pending" if delivery.attempts < 3 else "failed"
            db.execute(
                update(model)
                .where(
                    model.id == delivery_id,
                    model.claim_token == token,
                    model.status == "sending",
                )
                .values(
                    status=outcome,
                    claim_token=None,
                    lease_until=None,
                    next_attempt_at=clock + timedelta(seconds=60 * 2**delivery.attempts),
                )
            )
            if outcome == "expired" and subscription:
                db.delete(subscription)
            db.commit()
