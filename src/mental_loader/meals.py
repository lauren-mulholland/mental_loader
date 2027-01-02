"""Household meal planning, cooking history and shopping operations."""

import copy
import json
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import Field, StrictBool, StringConstraints, field_validator, model_validator
from sqlalchemy import select

from mental_loader.application import ApplicationError, HouseholdOperations
from mental_loader.meal_groceries import item_key, propose, quantity
from mental_loader.meal_markdown import FORMAT, PlanPhoto, parse_markdown
from mental_loader.planner import Input, Title
from mental_loader.storage import Household, MealHousehold, MealPlan, digest, identifier, now

DAYS = Literal["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class ShoppingDay(Input):
    day: DAYS
    place: str = Field(default="", max_length=160)


class Preferences(Input):
    dietary_needs: str = Field(default="", max_length=1500)
    go_to_meals: str = Field(default="", max_length=1500)
    office_days: list[DAYS] = Field(default_factory=list, max_length=7)
    office_max_minutes: int | None = Field(default=None, ge=1, le=1440)
    shopping_days: list[ShoppingDay] = Field(default_factory=list, max_length=21)
    usual_staples: list[str] = Field(default_factory=list, max_length=50)


class PantryDetails(Input):
    category: str | None = None
    jar_size_ml: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        description="Jar capacity in millilitres, for rough recipe estimates only. "
        "Available stock can exceed the jar capacity because of backup supplies.",
    )
    container: str | None = None
    running_low: StrictBool | None = None
    has_backup: StrictBool | None = None
    notes: str | None = None


class PantryItem(PantryDetails):
    name: Title
    amount: str = Field(default="", max_length=100)
    in_stock: bool = True


class PantryName(Input):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class PantryUpsert(PantryDetails, PantryName):
    pass


class PantryBulkUpsert(Input):
    items: list[PantryUpsert]


class PantryQuery(Input):
    category: str | None = None
    running_low_only: StrictBool = False


class PantryRunningLow(PantryName):
    running_low: StrictBool


def pantry_result(item):
    verified = max(item.get("last_verified_at") or "", item["confirmed_at"] or "")
    return {
        "name": item["name"],
        **{field: item.get(field) for field in PantryDetails.model_fields},
        "last_verified_at": verified or None,
    }


def require_pantry_item(pantry, name):
    item = pantry.get(item_key(name))
    if item is None:
        raise ApplicationError(404, f'No pantry item named "{name}" was found.')
    return item


def upsert_pantry_record(pantry, body):
    key = item_key(body.name)
    created = key not in pantry
    if created:
        pantry[key] = {
            "name": body.name,
            "amount": "",
            "in_stock": True,
            "confirmed_at": None,
        }
    item = pantry[key]
    item.update(body.model_dump(exclude_unset=True, exclude={"name"}))
    return item, created


class Draft(Input):
    request_id: UUID
    markdown: str = Field(min_length=1, max_length=24_000)
    photos: dict[str, PlanPhoto] = Field(default_factory=dict, max_length=7)

    @field_validator("photos")
    @classmethod
    def limit_photos(cls, value):
        if sum(len(photo.base64) for photo in value.values()) > 900_000:
            raise ValueError("Use smaller recipe photos.")
        return value


class Accept(Input):
    selected: list[str] = Field(max_length=250)
    review_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    send: bool = False


class RecipeRef(Input):
    plan_id: UUID
    day: date


class CookedQuery(Input):
    from_day: date | None = None
    through_day: date | None = None
    limit: int = Field(default=10, ge=1, le=50)


class Outcome(Input):
    kind: Literal["planned", "other", "skipped", "unlogged"]
    actual: str = Field(default="", max_length=200)
    recipe: RecipeRef | None = None
    cooked_on: date | None = None

    @model_validator(mode="after")
    def actual_required(self):
        if self.kind == "other" and not (self.actual.strip() or self.recipe):
            raise ValueError("Enter the meal you actually made.")
        if self.kind != "other" and self.recipe:
            raise ValueError("Link a different recipe only for a substitution.")
        return self


class Purchased(Input):
    name: Title
    bought_on: date | None = None


class TripReview(Input):
    selected: set[UUID] = Field(max_length=250)
    reviewed: set[UUID] = Field(max_length=250)


class GroceryChoice(Input):
    selected: list[str] = Field(max_length=250)
    retry_missing: bool = False


class Meals(HouseholdOperations):
    def __init__(self, sessions, anylist, public_origin):
        super().__init__(sessions)
        self.anylist = anylist
        self.public_origin = public_origin.rstrip("/")

    @contextmanager
    def write(self, tenant):
        with self.sessions.begin() as db:
            if db.bind.dialect.name == "sqlite":
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            db.scalar(select(Household.id).where(Household.id == tenant.id).with_for_update())
            self.require_actor(db, tenant)
            yield db

    def local_day(self, tenant):
        return now().astimezone(ZoneInfo(tenant.timezone)).date()

    def household_data(self, db, tenant, write=False):
        record = db.get(MealHousehold, tenant.id)
        if write:
            if record is None:
                record = MealHousehold(household_id=tenant.id, data={})
                db.add(record)
            else:
                record.data = copy.deepcopy(record.data)
            return record
        return record.data if record else {}

    def plan(self, db, tenant, plan_id):
        plan = db.get(MealPlan, str(plan_id))
        if plan is None or plan.household_id != tenant.id:
            raise ApplicationError(404, "Meal plan was not found.")
        return plan

    def context(self, tenant, *, pantry_details=True):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            data = self.household_data(db, tenant)
            cutoff = self.local_day(tenant) - timedelta(days=14)
            pantry = sorted(
                data.get("pantry", {}).values(), key=lambda item: item_key(item["name"])
            )
            if not pantry_details:
                fields = ("name", "amount", "in_stock", "confirmed_at")
                pantry = [{field: item[field] for field in fields} for item in pantry]
            return {
                "household_timezone": tenant.timezone,
                "preferences": data.get("preferences", Preferences().model_dump()),
                "pantry": pantry,
                "recent_purchases": [
                    item
                    for item in data.get("purchases", [])
                    if date.fromisoformat(item["bought_on"]) >= cutoff
                ][:100],
                "draft_format": FORMAT,
            }

    def set_preferences(self, tenant, body):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            record.data["preferences"] = body.model_dump()
        return self.context(tenant)

    def set_pantry(self, tenant, body):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            pantry = record.data.setdefault("pantry", {})
            item = pantry.setdefault(item_key(body.name), {})
            item.update(
                {
                    **body.model_dump(exclude_unset=True),
                    "amount": body.amount.strip() if body.in_stock else "",
                    "in_stock": body.in_stock,
                    "confirmed_at": now().isoformat(),
                }
            )
        return self.context(tenant)

    def list_pantry_items(self, tenant, body):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            pantry = self.household_data(db, tenant).get("pantry", {})
            category = body.category.casefold() if body.category is not None else None
            selected = [
                item
                for item in pantry.values()
                if (category is None or (item.get("category") or "").casefold() == category)
                and (not body.running_low_only or item.get("running_low") is True)
            ]
            selected.sort(
                key=lambda item: ((item.get("category") or "").casefold(), item_key(item["name"]))
            )
            return [pantry_result(item) for item in selected]

    def upsert_pantry_item(self, tenant, body):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            item, created = upsert_pantry_record(record.data.setdefault("pantry", {}), body)
            return {**pantry_result(item), "created": created}

    def bulk_upsert_pantry_items(self, tenant, body):
        created_names, updated_names = [], []
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            pantry = record.data.setdefault("pantry", {})
            for entry in body.items:
                item, created = upsert_pantry_record(pantry, entry)
                (created_names if created else updated_names).append(item["name"])
        return {
            "created": len(created_names),
            "updated": len(updated_names),
            "created_names": created_names,
            "updated_names": updated_names,
        }

    def set_pantry_running_low(self, tenant, body):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            item = require_pantry_item(record.data.get("pantry", {}), body.name)
            item["running_low"] = body.running_low
            item["last_verified_at"] = now().isoformat()
            return pantry_result(item)

    def delete_pantry_item(self, tenant, body):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            pantry = record.data.get("pantry", {})
            item = require_pantry_item(pantry, body.name)
            del pantry[item_key(body.name)]
            return {"name": item["name"], "deleted": True}

    def draft(self, tenant, body):
        week, meals = parse_markdown(body.markdown, body.photos)
        if sum(len(meal["ingredients"]) for meal in meals) > 250:
            raise ApplicationError(422, "A weekly plan can include up to 250 ingredients.")
        with self.write(tenant) as db:
            plan = db.get(MealPlan, str(body.request_id))
            photos = {name: photo.model_dump() for name, photo in body.photos.items()}
            if plan is not None:
                if (
                    plan.household_id != tenant.id
                    or plan.data["markdown"] != body.markdown
                    or plan.data.get("photos", {}) != photos
                ):
                    raise ApplicationError(409, "This draft request ID has already been used.")
            else:
                for meal in meals:
                    if meal["reference"]:
                        try:
                            ref_id, ref_day = meal["reference"].split(":")
                            reference = RecipeRef(plan_id=ref_id, day=ref_day)
                        except ValueError as error:
                            raise ApplicationError(
                                422, "Use a recipe reference returned by Meals."
                            ) from error
                        original = self.plan(db, tenant, reference.plan_id)
                        if original.status != "accepted":
                            raise ApplicationError(
                                422, "A reused recipe must be from an accepted plan."
                            )
                        source = self.recipe_in_plan(original, reference.day)
                        if source["reference"]:
                            meal["reference"] = source["reference"]
                plan = MealPlan(
                    id=str(body.request_id),
                    household_id=tenant.id,
                    week=week,
                    status="draft",
                    data={
                        "markdown": body.markdown,
                        "photos": photos,
                        "meals": meals,
                        "outcomes": {},
                        "groceries": [],
                    },
                )
                db.add(plan)
        return {
            "plan_id": plan.id,
            "status": plan.status,
            "review_url": f"{self.public_origin}/?view=meals&meal_plan={plan.id}",
        }

    def board(self, tenant, week):
        day = week or self.local_day(tenant)
        week = day - timedelta(days=day.weekday())
        with self.sessions() as db:
            self.require_actor(db, tenant)
            plans = list(
                db.scalars(
                    select(MealPlan)
                    .where(
                        MealPlan.household_id == tenant.id,
                        (MealPlan.week == week) | (MealPlan.status == "draft"),
                    )
                    .order_by(MealPlan.created_at.desc(), MealPlan.id)
                )
            )
            return {
                "week": week,
                "timezone": tenant.timezone,
                "today": self.local_day(tenant),
                "drafts": [
                    {"id": plan.id, "week": plan.week} for plan in plans if plan.status == "draft"
                ],
                "plans": [self.plan_view(plan) for plan in plans if plan.status == "accepted"],
            }

    def plan_view(self, plan):
        return {
            "id": plan.id,
            "week": plan.week,
            "status": plan.status,
            "meals": plan.data["meals"],
            "outcomes": plan.data["outcomes"],
        }

    def proposals(self, db, tenant, plan):
        data = self.household_data(db, tenant)
        return propose(
            plan.data["meals"],
            data.get("pantry", {}),
            data.get("preferences", {}),
            data.get("purchases", []),
        )

    def review(self, tenant, plan_id):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            plan = self.plan(db, tenant, plan_id)
            groceries = (
                self.proposals(db, tenant, plan)
                if plan.status == "draft"
                else plan.data["groceries"]
            )
            return {
                **self.plan_view(plan),
                "groceries": groceries,
                "review_id": digest(json.dumps(groceries, sort_keys=True)),
                "connected": self.anylist.available(tenant),
            }

    def accept(self, tenant, plan_id, body):
        with self.write(tenant) as db:
            plan = self.plan(db, tenant, plan_id)
            if plan.status == "draft":
                same_week = db.scalar(
                    select(MealPlan.id)
                    .where(
                        MealPlan.household_id == tenant.id,
                        MealPlan.week == plan.week,
                        MealPlan.status == "accepted",
                    )
                    .limit(1)
                )
                if same_week:
                    raise ApplicationError(409, "This week already has an accepted meal plan.")
                groceries = self.proposals(db, tenant, plan)
                if body.review_id != digest(json.dumps(groceries, sort_keys=True)) or not set(
                    body.selected
                ) <= {item["key"] for item in groceries}:
                    raise ApplicationError(
                        409, "Pantry details changed. Review the grocery suggestions again."
                    )
                plan.data = copy.deepcopy(plan.data)
                plan.data["groceries"] = groceries
                self.select_groceries(groceries, body.selected, queue=body.send)
                plan.status = "accepted"
        return (
            self.send(tenant, plan_id)
            if body.send and self.anylist.available(tenant)
            else self.review(tenant, plan_id)
        )

    def select_groceries(self, groceries, selected, *, queue):
        for item in groceries:
            if item["state"] == "proposed":
                item["selected"] = item["key"] in selected
                if queue:
                    item["state"] = "queued" if item["selected"] else "omitted"

    def shopping(self, tenant):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            data = self.household_data(db, tenant)
            plans = db.scalars(
                select(MealPlan)
                .where(
                    MealPlan.household_id == tenant.id,
                    MealPlan.status == "accepted",
                )
                .order_by(MealPlan.week.desc())
                .limit(26)
            )
            return {
                "connected": self.anylist.available(tenant),
                "list_name": data.get("list_name"),
                "checked_at": data.get("checked_at"),
                "checkoffs": data.get("checkoffs", []),
                "purchases": data.get("purchases", [])[:100],
                "handoffs": [
                    {"id": plan.id, "week": plan.week, "groceries": plan.data["groceries"]}
                    for plan in plans
                ],
            }

    def queue(self, tenant, plan_id, body):
        with self.write(tenant) as db:
            plan = self.plan(db, tenant, plan_id)
            if plan.status != "accepted":
                raise ApplicationError(409, "Accept the plan before sending groceries.")
            plan.data = copy.deepcopy(plan.data)
            if body.retry_missing:
                for item in plan.data["groceries"]:
                    if item["key"] in body.selected and item["state"] in {"uncertain", "conflict"}:
                        item.update(state="queued", note="")
            else:
                self.select_groceries(plan.data["groceries"], body.selected, queue=True)
        return self.send(tenant, plan_id)

    def send(self, tenant, plan_id):
        if not self.anylist.available(tenant):
            return self.review(tenant, plan_id)
        # Serialize this household's sends and persist an attempt before a remote write.
        with self.write(tenant) as db:
            plan = self.plan(db, tenant, plan_id)
            if plan.status != "accepted":
                raise ApplicationError(409, "Accept the plan before sending groceries.")
            record = self.household_data(db, tenant, write=True)
            if record.data.get("send_until", "") > now().isoformat():
                raise ApplicationError(
                    409, "Another grocery send is in progress. Check again shortly."
                )
            plan.data = copy.deepcopy(plan.data)
            candidates = [
                item
                for item in plan.data["groceries"]
                if item["state"] in {"queued", "sending", "uncertain", "conflict"}
            ]
            attempt = identifier()
            if candidates:
                record.data["send_id"] = attempt
                record.data["send_until"] = (now() + timedelta(minutes=2)).isoformat()
        if not candidates:
            return self.review(tenant, plan_id)
        try:
            snapshot = self.anylist.read(tenant)
            results, writes = self.reconcile(candidates, snapshot["items"])
            with self.write(tenant) as db:
                record = self.household_data(db, tenant, write=True)
                self.record_checkoffs(record.data, snapshot)
                self.record_send(db, tenant, plan_id, attempt, results, snapshot["list"]["name"])
            for start in range(0, len(writes), 50):
                batch = writes[start : start + 50]
                with self.write(tenant) as db:
                    self.record_send(
                        db,
                        tenant,
                        plan_id,
                        attempt,
                        {
                            key: {"state": "sending", "note": "Waiting for AnyList confirmation."}
                            for key, _ in batch
                        },
                        snapshot["list"]["name"],
                    )
                reply = self.anylist.add(tenant, [item for _, item in batch])
                by_name = {item_key(item["name"]): item for item in reply["results"]}
                results = {
                    key: {
                        "state": "already" if found["result"] == "already on list" else "sent",
                        "note": "",
                        "remote_id": found["id"],
                    }
                    for key, _ in batch
                    if (found := by_name.get(key))
                }
                with self.write(tenant) as db:
                    self.record_send(
                        db, tenant, plan_id, attempt, results, snapshot["list"]["name"]
                    )
                if len(results) != len(batch):
                    raise ApplicationError(502, "AnyList returned an incomplete receipt.")
        except (ApplicationError, KeyError, TypeError):
            # Keep accepted plans and completed batches visible through an outage.
            with self.write(tenant) as db:
                record = self.household_data(db, tenant, write=True)
                if record.data.get("send_id") == attempt:
                    plan = self.plan(db, tenant, plan_id)
                    plan.data = copy.deepcopy(plan.data)
                    for item in plan.data["groceries"]:
                        if item["state"] == "sending":
                            item.update(
                                state="uncertain", note="AnyList did not confirm this item."
                            )
                        elif item["state"] == "queued":
                            item["note"] = "Could not read AnyList. Try again."
        finally:
            with self.write(tenant) as db:
                record = self.household_data(db, tenant, write=True)
                if record.data.get("send_id") == attempt:
                    record.data.pop("send_until", None)
        return self.review(tenant, plan_id)

    def record_send(self, db, tenant, plan_id, attempt, results, name):
        record = self.household_data(db, tenant, write=True)
        if record.data.get("send_id") != attempt:
            raise ApplicationError(409, "Grocery send expired.")
        record.data["list_name"] = name
        plan = self.plan(db, tenant, plan_id)
        plan.data = copy.deepcopy(plan.data)
        for item in plan.data["groceries"]:
            if item["key"] in results:
                result = results[item["key"]]
                item.update(result)
                if result["state"] in {"sent", "already"}:
                    record.data.setdefault("list_snapshot", {})[result["remote_id"]] = False

    def reconcile(self, candidates, existing):
        results, writes = {}, []
        for item in candidates:
            key, requested = item["key"], item["amount"]
            matches = [row for row in existing if item_key(row["name"]) == key]
            open_items = [row for row in matches if not row["checked"]]
            if len(matches) > 1:
                results[key] = {
                    "state": "conflict",
                    "note": "Multiple matching items in AnyList. Check the list.",
                }
            elif open_items:
                row = open_items[0]
                amount = str(row.get("quantity") or "")
                same_quantity = requested == amount or (
                    quantity(requested) is not None and quantity(requested) == quantity(amount)
                )
                results[key] = (
                    {"state": "already", "note": "", "remote_id": row["id"]}
                    if not requested or same_quantity
                    else {
                        "state": "conflict",
                        "note": f"Already on the list with {amount or 'no quantity'}. "
                        "Review in AnyList.",
                    }
                )
            elif item["state"] in {"sending", "uncertain"}:
                results[key] = {
                    "state": "uncertain",
                    "note": "Check AnyList before resending this item.",
                }
            else:
                payload = {"name": item["name"]}
                if requested:
                    payload["quantity"] = requested
                writes.append((key, payload))
        return results, writes

    def resolve_delivery(self, tenant, plan_id, body):
        with self.write(tenant) as db:
            plan = self.plan(db, tenant, plan_id)
            if plan.status != "accepted":
                raise ApplicationError(409, "Accept the plan before resolving grocery additions.")
            plan.data = copy.deepcopy(plan.data)
            for item in plan.data["groceries"]:
                if item["key"] in body.selected and item["state"] in {"uncertain", "conflict"}:
                    item.update(state="resolved", note="Reviewed in AnyList.")
        return self.review(tenant, plan_id)

    def check_anylist(self, tenant):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            if record.data.get("send_until", "") > now().isoformat():
                raise ApplicationError(
                    409, "A grocery send is in progress. Check AnyList again shortly."
                )
            self.record_checkoffs(record.data, self.anylist.read(tenant))
        return self.shopping(tenant)

    def record_checkoffs(self, data, snapshot):
        list_id = snapshot["list"]["id"]
        same_list = data.get("list_id") == list_id
        previous = data.get("list_snapshot", {}) if same_list else None
        checked_at = now().isoformat()
        items = snapshot["items"]
        data.update(list_id=list_id, list_name=snapshot["list"]["name"], checked_at=checked_at)
        data["list_snapshot"] = {item["id"]: item["checked"] for item in items}
        checkoffs = data.get("checkoffs", []) if same_list else []
        if previous is not None:
            checkoffs.extend(
                {
                    "id": identifier(),
                    "remote_id": item["id"],
                    "name": item["name"],
                    "observed_at": checked_at,
                }
                for item in items
                if item["checked"] and not previous.get(item["id"])
            )
        data["checkoffs"] = checkoffs

    def confirm_trip(self, tenant, body):
        selected, reviewed = (
            {str(key) for key in body.selected},
            {str(key) for key in body.reviewed},
        )
        if not selected <= reviewed:
            raise ApplicationError(422, "Review every selected item before confirming purchases.")
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            checkoffs = record.data.get("checkoffs", [])
            if not reviewed <= {item["id"] for item in checkoffs}:
                raise ApplicationError(409, "These checkoffs changed. Review the trip again.")
            for item in checkoffs:
                if item["id"] in selected:
                    self.add_purchase(record.data, tenant, item["name"], "AnyList")
            record.data["checkoffs"] = [item for item in checkoffs if item["id"] not in reviewed]
        return self.shopping(tenant)

    def add_purchase(self, data, tenant, name, source, bought_on=None):
        data.setdefault("purchases", []).insert(
            0,
            {
                "id": identifier(),
                "name": name,
                "source": source,
                "bought_on": (bought_on or self.local_day(tenant)).isoformat(),
                "at": now().isoformat(),
            },
        )

    def log_purchase(self, tenant, body):
        if body.bought_on and body.bought_on > self.local_day(tenant):
            raise ApplicationError(422, "A purchase date cannot be in the future.")
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            self.add_purchase(record.data, tenant, body.name, "Manual", body.bought_on)
        return self.shopping(tenant)

    def remove_purchase(self, tenant, purchase_id):
        with self.write(tenant) as db:
            record = self.household_data(db, tenant, write=True)
            record.data["purchases"] = [
                item for item in record.data.get("purchases", []) if item["id"] != str(purchase_id)
            ]
        return self.shopping(tenant)

    def recipe_in_plan(self, plan, day):
        meal = next((item for item in plan.data["meals"] if item["day"] == day.isoformat()), None)
        if meal is None:
            raise ApplicationError(404, "Recipe was not found in this plan.")
        return meal

    def recipe(self, tenant, body, *, drafts=False):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            plan = self.plan(db, tenant, body.plan_id)
            if not drafts and plan.status != "accepted":
                raise ApplicationError(404, "Recipe was not found in an accepted plan.")
            meal = self.recipe_in_plan(plan, body.day)
            result = {**meal, "plan_id": plan.id, "photo_plan_id": plan.id}
            if meal["reference"]:
                origin_id, origin_day = meal["reference"].split(":")
                original = self.plan(db, tenant, origin_id)
                reference = self.recipe_in_plan(original, date.fromisoformat(origin_day))
                result["steps"] = meal["steps"] or reference["steps"]
                result["source_url"] = meal["source_url"] or reference["source_url"]
                if not meal["photo"]:
                    result.update(photo=reference["photo"], photo_plan_id=original.id)
            return result

    def photo(self, tenant, plan_id, name):
        with self.sessions() as db:
            self.require_actor(db, tenant)
            plan = self.plan(db, tenant, plan_id)
            photo = plan.data.get("photos", {}).get(name)
            if photo is None:
                raise ApplicationError(404, "Recipe photo was not found.")
            return photo

    def save_outcome(self, tenant, plan_id, day, body):
        with self.write(tenant) as db:
            plan = self.plan(db, tenant, plan_id)
            if plan.status != "accepted":
                raise ApplicationError(409, "Accept the plan before logging meals.")
            self.recipe_in_plan(plan, day)
            plan.data = copy.deepcopy(plan.data)
            actual = body.actual.strip()
            reference = None
            if body.recipe:
                source = self.plan(db, tenant, body.recipe.plan_id)
                if source.status != "accepted":
                    raise ApplicationError(404, "Recipe was not found in an accepted plan.")
                actual = self.recipe_in_plan(source, body.recipe.day)["title"]
                reference = f"{source.id}:{body.recipe.day}"
            if body.kind == "unlogged":
                plan.data["outcomes"].pop(day.isoformat(), None)
            else:
                cooked = body.cooked_on or min(day, self.local_day(tenant))
                if cooked > self.local_day(tenant):
                    raise ApplicationError(422, "A cooking date cannot be in the future.")
                plan.data["outcomes"][day.isoformat()] = {
                    "kind": body.kind,
                    "actual": actual,
                    "recipe_reference": reference,
                    "cooked_on": cooked.isoformat(),
                }
        return self.review(tenant, plan_id)

    def most_cooked(self, tenant, body):
        if body.from_day and body.through_day and body.from_day > body.through_day:
            raise ApplicationError(422, "The end date must be on or after the start date.")
        with self.sessions() as db:
            self.require_actor(db, tenant)
            plans = list(
                db.scalars(
                    select(MealPlan).where(
                        MealPlan.household_id == tenant.id,
                        MealPlan.status == "accepted",
                    )
                )
            )
            recipes = {
                f"{plan.id}:{meal['day']}": meal for plan in plans for meal in plan.data["meals"]
            }
            start = body.from_day.isoformat() if body.from_day else ""
            end = (body.through_day or self.local_day(tenant)).isoformat()
            results, counts = {}, Counter()
            for plan in plans:
                for day, outcome in plan.data["outcomes"].items():
                    cooked_on = outcome["cooked_on"]
                    if outcome["kind"] == "skipped" or not start <= cooked_on <= end:
                        continue
                    ref = (
                        f"{plan.id}:{day}"
                        if outcome["kind"] == "planned"
                        else outcome["recipe_reference"]
                    )
                    meal = recipes.get(ref)
                    if meal and meal["reference"] in recipes:
                        ref = meal["reference"]
                        meal = recipes[ref]
                    title = meal["title"] if meal else outcome["actual"]
                    source = meal["source_url"] if meal else None
                    key = source or (ref if meal else f"dish:{item_key(title)}")
                    counts[key] += 1
                    if key not in results or cooked_on > results[key]["last_cooked_on"]:
                        results[key] = {
                            "title": title,
                            "last_cooked_on": cooked_on,
                            "source_url": source,
                            "recipe": dict(zip(("plan_id", "day"), ref.split(":")))
                            if meal
                            else None,
                        }
            ranked = [{**item, "cook_count": counts[key]} for key, item in results.items()]
            ranked.sort(key=lambda item: item_key(item["title"]))
            ranked.sort(key=lambda item: (item["cook_count"], item["last_cooked_on"]), reverse=True)
            return {"recipes": ranked[: body.limit]}
