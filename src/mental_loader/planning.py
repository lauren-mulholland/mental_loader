"""Application operations for people, birthday plans and reviewed edits."""

import json
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, select

from mental_loader.accounts import Principal
from mental_loader.application import ApplicationError, HouseholdOperations
from mental_loader.birthdays import (
    BIRTHDAY_TASKS,
    BirthdayInput,
    OtherBirthdayAction,
    birthday_dict,
    cancel_birthday_deliveries,
    cancel_birthday_suggestion,
    expired_birthday_series,
    lock_birthday_conversation,
    next_birthday_date,
    reconcile_task,
    save_birthday,
)
from mental_loader.storage import Birthday, Conversation, GiftEditPreview, OccasionSettings, now

Action = Literal["gift", OtherBirthdayAction]
ReminderDays = Annotated[int, Field(ge=0, le=90)]
DEFAULT_REMINDER_DAYS = {key: days for key, (_, days) in BIRTHDAY_TASKS.items()}
DEFAULT = {"actions": ["gift", "call"], "budget": 50, "lead_days": 7}


def validate_birthday_timezone(value):
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("Choose a valid birthday time zone") from error
    return value


BirthdayTimezone = Annotated[str, Field(max_length=100), AfterValidator(validate_birthday_timezone)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Scope(Input):
    conversation_id: UUID


class Defaults(Input):
    actions: set[Action] = Field(max_length=8)
    budget: int = Field(ge=0, le=100_000)
    lead_days: ReminderDays
    reminder_days: dict[OtherBirthdayAction, ReminderDays] = Field(default_factory=dict)


class PersonOverride(Input):
    actions: dict[Action, bool] = Field(default_factory=dict, max_length=8)
    budget: int | None = Field(default=None, ge=0, le=100_000)
    lead_days: ReminderDays | None = None
    reminder_days: dict[OtherBirthdayAction, ReminderDays] = Field(default_factory=dict)


class PeopleInput(Scope):
    defaults: Defaults
    overrides: dict[UUID, PersonOverride | None] = Field(max_length=100)
    revision: int = Field(ge=0)
    reminder_times: dict[UUID, time] = Field(default_factory=dict, max_length=100)
    birthday_timezones: dict[UUID, BirthdayTimezone | None] = Field(
        default_factory=dict, max_length=100
    )


class PersonInput(Scope):
    name: str = Field(min_length=1, max_length=100)
    person_id: UUID


class ManualBirthdayInput(BirthdayInput):
    person_id: UUID | None = None


class IdeaInput(Scope):
    person_id: UUID
    idea: str = Field(min_length=1, max_length=500)
    request_id: UUID


class RemoveIdeaInput(Scope):
    person_id: UUID
    idea_id: UUID


class BulkInput(Scope):
    person_ids: list[UUID] = Field(min_length=1, max_length=100)
    budget: int | None = Field(default=None, ge=0, le=100_000)
    actions: dict[Action, bool] = Field(default_factory=dict, max_length=8)
    birthday_timezone: BirthdayTimezone | None = None

    @model_validator(mode="after")
    def changes_present(self):
        if (
            self.budget is None
            and not self.actions
            and "birthday_timezone" not in self.model_fields_set
        ):
            raise ValueError("Choose a budget, birthday task or time zone change")
        return self


class PreviewInput(Scope):
    preview_id: UUID


class ApplyInput(PreviewInput):
    request_id: UUID


class BirthdayProgress(Scope):
    preferences: str = Field(max_length=1000)
    gift_status: Literal["planning", "purchased", "ready", "cancelled"]


class BirthdayDate(Scope):
    birth_date: date


class Planning(HouseholdOperations):
    def settings(self, db, tenant, conversation_id, *, write=False):
        self.require_conversation(db, tenant, conversation_id)
        if write:
            # Serialize planning writes and preview approval on both supported databases.
            lock_birthday_conversation(db, conversation_id)
        row = db.get(OccasionSettings, conversation_id)
        if row is None and write:
            row = OccasionSettings(conversation_id=conversation_id, revision=0, document="{}")
            db.add(row)
        doc = json.loads(row.document) if row else {}
        defaults = doc.setdefault("defaults", DEFAULT.copy())
        defaults["reminder_days"] = {**DEFAULT_REMINDER_DAYS, **defaults.get("reminder_days", {})}
        doc.setdefault("people", {})
        return row, doc

    def save_settings(self, row, doc):
        row.document = json.dumps(doc)
        row.revision += 1

    def birthday_rows(self, db, scope):
        return list(
            db.scalars(
                select(Birthday)
                .where(Birthday.conversation_id == scope, Birthday.sync_excluded.is_(False))
                .order_by(Birthday.occasion_date, Birthday.id)
            )
        )

    @staticmethod
    def effective(doc, person):
        override = person["override"] or {}
        base = doc["defaults"]
        actions = set(base["actions"])
        for action, enabled in override.get("actions", {}).items():
            if enabled:
                actions.add(action)
            else:
                actions.discard(action)
        return {
            **base,
            **override,
            "actions": sorted(actions),
            "reminder_days": {**base["reminder_days"], **override.get("reminder_days", {})},
        }

    def people_data(self, row, doc):
        return {
            "revision": row.revision if row else 0,
            "defaults": doc["defaults"],
            "people": [
                {
                    "id": key,
                    "name": p["name"],
                    "override": p["override"],
                    "effective": self.effective(doc, p),
                    "reminder_time": p.get("reminder_time", "09:00"),
                    "birthday_timezone": p.get("birthday_timezone"),
                    "ideas": [{"id": id_, "text": text} for id_, text in p["ideas"].items()],
                }
                for key, p in doc["people"].items()
            ],
        }

    def read(self, tenant, body):
        scope = str(body.conversation_id)
        with self.sessions() as db:
            row, doc = self.settings(db, tenant, scope)
            return {
                **self.people_data(row, doc),
                "birthdays": [birthday_dict(b) for b in self.birthday_rows(db, scope)],
            }

    def associate(self, doc, birthday):
        from mental_loader.storage import identifier

        roster = doc["people"]
        if birthday.person_id in roster:
            return roster[birthday.person_id]
        # Do not merge different people solely on name.
        key = identifier()
        birthday.person_id = key
        roster[key] = {"name": birthday.recipient, "override": None, "ideas": {}}
        return roster[key]

    def add_birthday(self, tenant, birthday_id, body: BirthdayInput):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, body.conversation_id, write=True)
            birthday = db.get(Birthday, birthday_id)
            if birthday is not None:
                if birthday.conversation_id != body.conversation_id:
                    raise ApplicationError(404, "Birthday not found")
                return birthday_dict(birthday)
            data = BirthdayInput.model_validate(body.model_dump(exclude={"person_id"}))
            if body.person_id and str(body.person_id) not in doc["people"]:
                raise ApplicationError(404, "Person not found")
            if body.person_id:
                data.recipient = doc["people"][str(body.person_id)]["name"]
            try:
                birthday = save_birthday(db, tenant, birthday_id, data)
            except ValueError as error:
                raise ApplicationError(422, str(error)) from error
            birthday.person_id = str(body.person_id) if body.person_id else None
            person = self.associate(doc, birthday)
            self.apply_plan(db, tenant, birthday, self.effective(doc, person))
            self.save_settings(row, doc)
            return birthday_dict(birthday)

    def roll_birthdays(self, tenant, clock=None):
        today = (clock or now()).astimezone(ZoneInfo(tenant.timezone)).date()
        expired = expired_birthday_series(tenant.id, today)
        with self.sessions() as db:
            scopes = db.execute(
                expired.join(Conversation)
                .with_only_columns(Conversation.id, Conversation.visibility, Conversation.owner_id)
                .distinct()
            ).all()
        for scope, visibility, owner in scopes:
            actor = Principal(
                tenant.household, owner if visibility == "private" else None, "scheduler"
            )
            try:
                with self.sessions.begin() as db:
                    _, doc = self.settings(db, actor, scope, write=True)
                    for previous in db.scalars(
                        expired.where(Birthday.conversation_id == scope)
                    ).all():
                        for_next_year = Birthday(
                            household_id=tenant.id,
                            conversation_id=scope,
                            person_id=previous.person_id,
                            profile=previous.profile,
                            recipient=previous.recipient,
                            occasion_date=next_birthday_date(previous.profile.birth_date, today),
                            budget=previous.budget,
                            currency=previous.currency,
                            lead_days=previous.lead_days,
                            gift_status="planning",
                        )
                        tasks = reconcile_task(db, actor, previous, today=today)
                        cancel_birthday_deliveries(db, tasks)
                        cancel_birthday_suggestion(db, previous)
                        db.add(for_next_year)
                        db.flush()
                        person = doc["people"].get(previous.person_id)
                        if person:
                            self.apply_plan(db, actor, for_next_year, self.effective(doc, person))
                        else:
                            reconcile_task(db, actor, for_next_year)
            except ApplicationError as error:
                if error.status_code not in {401, 404}:
                    raise

    def add_person(self, tenant, body):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, str(body.conversation_id), write=True)
            key, name = str(body.person_id), body.name.strip()
            if not name:
                raise ApplicationError(422, "Enter a name")
            person = doc["people"].get(key)
            if person and name != person["name"]:
                raise ApplicationError(409, "Person ID already used")
            if not person:
                if len(doc["people"]) >= 100:
                    raise ApplicationError(422, "This plan already has 100 people")
                doc["people"][key] = {"name": name, "override": None, "ideas": {}}
                self.save_settings(row, doc)
            return {"person_id": key, "name": name}

    def update_people(self, tenant, body):
        scope = str(body.conversation_id)
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, scope, write=True)
            if row.revision != body.revision:
                raise ApplicationError(409, "Settings changed. Reload and review your choices.")
            if any(
                str(key) not in doc["people"]
                for key in body.overrides.keys()
                | body.reminder_times.keys()
                | body.birthday_timezones.keys()
            ):
                raise ApplicationError(404, "Person not found")
            doc["defaults"] = {
                **body.defaults.model_dump(),
                "actions": sorted(body.defaults.actions),
                "reminder_days": {**DEFAULT_REMINDER_DAYS, **body.defaults.reminder_days},
            }
            for key, value in body.overrides.items():
                override = (
                    value.model_dump(exclude_none=True, exclude_defaults=True) if value else {}
                )
                doc["people"][str(key)]["override"] = override or None
            for key, reminder_time in body.reminder_times.items():
                if reminder_time.tzinfo:
                    raise ApplicationError(422, "Use a reminder time in the household timezone")
                doc["people"][str(key)]["reminder_time"] = reminder_time.isoformat(
                    timespec="minutes"
                )
            for key, zone in body.birthday_timezones.items():
                doc["people"][str(key)]["birthday_timezone"] = zone
            self.refresh_upcoming_plans(db, tenant, row, doc)
            self.save_settings(row, doc)
            return self.people_data(row, doc)

    def refresh_upcoming_plans(self, db, tenant, row, doc, person_ids=None):
        for birthday in self.birthday_rows(db, row.conversation_id):
            if birthday.gift_status == "cancelled" or not self.upcoming(tenant, birthday):
                continue
            if person_ids is not None and birthday.person_id not in person_ids:
                continue
            person = self.associate(doc, birthday)
            plan = self.effective(doc, person)
            previous = json.loads(birthday.actions or "{}")
            if plan == previous:
                continue
            previous_days = {
                **DEFAULT_REMINDER_DAYS,
                **previous.get("reminder_days", {}),
                "gift": birthday.lead_days,
            }
            next_days = {**plan["reminder_days"], "gift": plan["lead_days"]}
            keep_deadlines = {
                key
                for key in set(previous.get("actions", ())) & set(plan["actions"])
                if previous_days[key] == next_days[key]
            }
            if birthday.gift_status == "ready":
                keep_deadlines.add("gift")
            self.apply_plan(db, tenant, birthday, plan, keep_deadlines=keep_deadlines)

    def upcoming(self, tenant, birthday):
        return birthday.occasion_date >= now().astimezone(ZoneInfo(tenant.timezone)).date()

    def apply_plan(self, db, tenant, birthday, plan, *, keep_deadlines=()):
        birthday.actions = json.dumps(plan)
        birthday.budget = str(Decimal(plan["budget"]))
        birthday.lead_days = plan["lead_days"]
        reconcile_task(db, tenant, birthday, keep_deadlines=keep_deadlines)

    def editable_birthday(self, db, row, birthday_id):
        birthday = db.get(Birthday, birthday_id, with_for_update=True)
        if (
            birthday is None
            or birthday.conversation_id != row.conversation_id
            or birthday.sync_excluded
        ):
            raise ApplicationError(404, "Birthday not found")
        return birthday

    def save_progress(self, tenant, birthday_id, body):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, str(body.conversation_id), write=True)
            birthday = self.editable_birthday(db, row, birthday_id)
            birthday.preferences = body.preferences
            birthday.gift_status = body.gift_status
            if self.upcoming(tenant, birthday) and birthday.gift_status != "cancelled":
                self.apply_plan(
                    db, tenant, birthday, self.effective(doc, self.associate(doc, birthday))
                )
            else:
                reconcile_task(db, tenant, birthday)
            self.save_settings(row, doc)
            return birthday_dict(birthday)

    def save_date(self, tenant, birthday_id, body):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, str(body.conversation_id), write=True)
            birthday = self.editable_birthday(db, row, birthday_id)
            try:
                birthday = save_birthday(
                    db,
                    tenant,
                    birthday_id,
                    BirthdayInput(
                        conversation_id=row.conversation_id,
                        recipient=birthday.recipient,
                        birth_date=body.birth_date,
                        preferences=birthday.preferences,
                        budget=birthday.budget,
                        currency=birthday.currency,
                        lead_days=birthday.lead_days,
                        gift_status=birthday.gift_status,
                    ),
                )
            except ValueError as error:
                raise ApplicationError(422, str(error)) from error
            self.save_settings(row, doc)
            return birthday_dict(birthday)

    def save_idea(self, tenant, body):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, str(body.conversation_id), write=True)
            person = doc["people"].get(str(body.person_id))
            if person is None:
                raise ApplicationError(404, "Person not found")
            idea = body.idea.strip()
            if not idea:
                raise ApplicationError(422, "Enter a gift idea")
            key = str(body.request_id)
            if key in person["ideas"] and person["ideas"][key] != idea:
                raise ApplicationError(409, "Request ID already used")
            if key not in person["ideas"]:
                if len(person["ideas"]) >= 100:
                    raise ApplicationError(422, "This person already has 100 saved ideas")
                person["ideas"][key] = idea
                self.save_settings(row, doc)
            return {"idea_id": key, "person_id": str(body.person_id), "idea": idea}

    def remove_idea(self, tenant, body):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, str(body.conversation_id), write=True)
            person = doc["people"].get(str(body.person_id))
            if person is None:
                raise ApplicationError(404, "Person not found")
            if person["ideas"].pop(str(body.idea_id), None) is not None:
                self.save_settings(row, doc)
            return {"ok": True}

    def change_set(self, row, doc, body):
        people = doc["people"]
        ids = list(dict.fromkeys(map(str, body.person_ids)))
        if any(key not in people for key in ids):
            raise ApplicationError(422, "Choose accessible people")
        changes = []
        for key in ids:
            person = people[key]
            before = self.effective(doc, person)
            override = person["override"] or {}
            changes_to_actions = {
                action: enabled
                for action, enabled in body.actions.items()
                if (action in before["actions"]) != enabled
            }
            after_override = dict(override)
            if changes_to_actions:
                after_override["actions"] = {**override.get("actions", {}), **changes_to_actions}
            if body.budget is not None and body.budget != before["budget"]:
                after_override["budget"] = body.budget
            old_zone = person.get("birthday_timezone")
            zone_changed = (
                "birthday_timezone" in body.model_fields_set and body.birthday_timezone != old_zone
            )
            if after_override == override and not zone_changed:
                continue
            new_override = after_override if after_override != override else person["override"]
            changes.append(
                {
                    "id": key,
                    "name": person["name"],
                    "before": before,
                    "before_override": person["override"],
                    "after": self.effective(doc, {"override": new_override}),
                    "after_override": new_override,
                    **(
                        {"before_timezone": old_zone, "after_timezone": body.birthday_timezone}
                        if zone_changed
                        else {}
                    ),
                }
            )
        if not changes:
            raise ApplicationError(422, "These settings already match the selected people")
        return {"revision": row.revision, "changes": changes}

    def preview(self, tenant, body, *, assistant=True):
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, str(body.conversation_id), write=True)
            stamp = now()
            db.execute(
                delete(GiftEditPreview).where(
                    GiftEditPreview.conversation_id == row.conversation_id,
                    GiftEditPreview.created < (stamp - timedelta(days=1)).isoformat(),
                )
            )
            proposal = self.change_set(row, doc, body)
            proposal["assistant"] = assistant
            preview = GiftEditPreview(
                conversation_id=row.conversation_id,
                created=stamp.isoformat(),
                document=json.dumps(proposal),
            )
            db.add(preview)
            db.flush()
            return {"preview_id": preview.id, **proposal}

    def previews(self, tenant, body):
        scope = str(body.conversation_id)
        with self.sessions() as db:
            self.require_conversation(db, tenant, scope)
            recent = db.scalars(
                select(GiftEditPreview)
                .where(
                    GiftEditPreview.conversation_id == scope,
                    GiftEditPreview.request_id.is_(None),
                    GiftEditPreview.created >= (now() - timedelta(minutes=30)).isoformat(),
                )
                .order_by(GiftEditPreview.created.desc())
            )
            previews = []
            for preview in recent:
                proposal = json.loads(preview.document)
                if proposal.get("assistant"):
                    previews.append({"preview_id": preview.id, **proposal})
                    if len(previews) == 5:
                        break
            return previews

    def apply(self, tenant, body):
        scope = str(body.conversation_id)
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, scope, write=True)
            preview = db.get(GiftEditPreview, str(body.preview_id))
            if preview is None or preview.conversation_id != scope:
                raise ApplicationError(404, "Preview not found")
            proposal = json.loads(preview.document)
            if preview.request_id == str(body.request_id):
                return proposal["receipt"]
            if preview.request_id:
                raise ApplicationError(409, "Preview already applied")
            if tenant.role in {"runtime", "legacy-tool"}:
                raise ApplicationError(403, "Use Apply changes in the signed-in app")
            if (
                row.revision != proposal["revision"]
                or preview.created < (now() - timedelta(minutes=30)).isoformat()
            ):
                raise ApplicationError(409, "This preview is stale. Request a new preview.")
            self.apply_person_changes(db, tenant, row, doc, proposal["changes"], "after")
            self.save_settings(row, doc)
            proposal["receipt"] = {
                "preview_id": preview.id,
                "updated": len(proposal["changes"]),
                "records": [c["id"] for c in proposal["changes"]],
            }
            proposal["applied_revision"] = row.revision
            preview.request_id = str(body.request_id)
            preview.document = json.dumps(proposal)
            return proposal["receipt"]

    def undo(self, tenant, body):
        scope = str(body.conversation_id)
        with self.sessions.begin() as db:
            row, doc = self.settings(db, tenant, scope, write=True)
            preview = db.get(GiftEditPreview, str(body.preview_id))
            if preview is None or preview.conversation_id != scope or not preview.request_id:
                raise ApplicationError(404, "Applied edit not found")
            proposal = json.loads(preview.document)
            if proposal.get("undone"):
                return proposal["receipt"]
            if row.revision != proposal["applied_revision"]:
                raise ApplicationError(409, "Planning settings changed after this edit")
            self.apply_person_changes(db, tenant, row, doc, proposal["changes"], "before")
            self.save_settings(row, doc)
            proposal["undone"] = True
            proposal["receipt"] = {**proposal["receipt"], "state": "undone"}
            preview.document = json.dumps(proposal)
            return proposal["receipt"]

    def apply_person_changes(self, db, tenant, row, doc, changes, direction):
        plan_changes = set()
        for change in changes:
            person = doc["people"][change["id"]]
            if change["before_override"] != change["after_override"]:
                person["override"] = change[f"{direction}_override"]
                plan_changes.add(change["id"])
            if "after_timezone" in change:
                person["birthday_timezone"] = change[f"{direction}_timezone"]
        if plan_changes:
            self.refresh_upcoming_plans(db, tenant, row, doc, plan_changes)

    def receipt(self, tenant, body):
        scope = str(body.conversation_id)
        with self.sessions() as db:
            self.require_conversation(db, tenant, scope)
            preview = db.get(GiftEditPreview, str(body.preview_id))
            if preview is None or preview.conversation_id != scope:
                raise ApplicationError(404, "Preview not found")
            return json.loads(preview.document).get("receipt", {"state": "awaiting_review"})
