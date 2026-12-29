"""Encrypted family profiles and reviewable, sourced Care suggestions."""

import calendar
import json
from collections import Counter
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidTag
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from mental_loader.application import ApplicationError
from mental_loader.appointments import account_lock, appointment_entries, personal_reminder, words
from mental_loader.care_locations import country_name, region_name, regions
from mental_loader.domain import complete_task
from mental_loader.storage import (
    AppointmentAccount,
    CareAccount,
    IntegrationConnection,
    Task,
    digest,
    now,
)

HEALTH = "https://www.health.gov.au"
BREAST = HEALTH + "/our-work/breastscreen-australia-program/having-a-breast-screen"
BOWEL = HEALTH + "/our-work/national-bowel-cancer-screening-program"
NIP = HEALTH + "/childhood-immunisation/immunisation-schedule"
IMMUNISATION = HEALTH + "/our-work/national-immunisation-program"
SKIN = (
    "https://www.racgp.org.au/clinical-resources/clinical-guidelines/key-racgp-guidelines/"
    "view-all-racgp-guidelines/preventive-activities-in-general-practice/cancer/skin-cancer"
)
CVD = "https://www.cvdcheck.org.au/identifying-people-for-assessment"
VET = "https://wsava.org/Global-Guidelines/Vaccination-Guidelines/"
Label = Annotated[str, Field(min_length=1, max_length=80)]


class CareInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RecordDetails(CareInput):
    name: Label
    instructions: str = Field(default="", max_length=240)
    review_day: date | None = None


class Condition(RecordDetails):
    id: UUID


class MedicationDetails(RecordDetails):
    days_per_repeat: int | None = Field(default=None, ge=1, le=36500)
    supply_end_on: date | None = None
    repeats_remaining: int | None = Field(default=None, ge=0, le=99)
    refill_day: date | None = None
    last_reviewed: date | None = None
    review_mode: Literal["interval", "date", "unknown"] | None = None
    review_months: int | None = Field(default=None, ge=1, le=120)
    last_collection: date | None = None
    supply_length: int | None = Field(default=None, ge=1, le=365)
    supply_unit: Literal["days", "weeks", "months"] = "days"
    repeats_allowed: int | None = Field(default=None, ge=0, le=99)
    repeats_collected: int | None = Field(default=None, ge=0, le=99)


class Medication(MedicationDetails):
    id: UUID


class TestDetails(CareInput):
    name: Label
    status: Literal["planned", "completed"] = "planned"
    day: date | None = Field(default=None, description="Booked or completed test date, if known.")
    follow_up_day: date | None = None
    notes: str = Field(default="", max_length=240)


class ProfileRef(CareInput):
    profile_id: UUID


class CareCapture(ProfileRef):
    request_id: UUID = Field(description="Reuse this UUID when retrying the same capture.")


class AddMedication(CareCapture):
    medication: MedicationDetails


class AddTest(CareCapture):
    test: TestDetails


RoutineCategory = Literal[
    "vaccination", "dental", "vet", "parasite", "gp", "vision", "hearing", "screening", "other"
]
ROUTINE_LABELS = {
    "vaccination": "Vaccinations",
    "dental": "Dental",
    "vet": "Vet checks",
    "parasite": "Parasite prevention",
    "gp": "Health checks",
    "vision": "Eye care",
    "hearing": "Hearing",
    "screening": "Screening",
    "other": "Other",
}


class RoutineTiming(CareInput):
    next_on: date | None = None
    next_kind: Literal["provider", "interval", "check"] | None = None
    follow_up_months: int | None = Field(default=None, ge=1, le=120)
    remind: bool = False


class RoutineCare(RoutineTiming):
    id: UUID
    category: RoutineCategory
    service: str = Field(default="", max_length=100)
    completed_on: date | None = None
    completed_month: str | None = Field(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    suggestion_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class AddRoutineVisit(CareCapture):
    category: RoutineCategory
    service: str = Field(default="", max_length=100)
    completed_on: date


class Profile(CareInput):
    name: Label
    kind: Literal["self", "family", "adult", "child", "pet"]
    age: int | None = Field(default=None, ge=0, le=140)
    birth_date: date | None = None
    country: str = Field(default="", pattern=r"^(?:[A-Z]{2}|other)?$")
    region: str = Field(default="", max_length=80)
    alias: str = Field(default="", max_length=80)
    species: str = Field(default="", max_length=40)
    lifestyle: str = Field(default="", max_length=120)
    condition_status: Literal["", "none", "unknown"] = ""
    medication_status: Literal["", "none", "unknown"] = ""
    conditions: list[Condition] = Field(default_factory=list, max_length=10)
    medications: list[Medication] = Field(default_factory=list, max_length=10)
    routine_care: list[RoutineCare] = Field(default_factory=list, max_length=10)
    expected_revision: int | None = Field(default=None, ge=0)


class CareSetting(CareInput):
    enabled: bool


class CareDecision(CareInput):
    action: Literal["remind", "handled", "dismiss"]
    reminder_day: date | None = None
    completed_on: date | None = None


def age_in_years(profile, today):
    if profile["birth_date"]:
        born = date.fromisoformat(profile["birth_date"])
        return today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    if profile["age"] is None:
        return None
    entered = date.fromisoformat(profile["age_as_of"])
    return (
        profile["age"]
        + today.year
        - entered.year
        - ((today.month, today.day) < (entered.month, entered.day))
    )


def add_months(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    count = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, count))


def medication_plan(medication):
    """Calculate date-only estimates from dates and quantities supplied by the user."""
    review = medication.get("review_day")
    mode = medication.get("review_mode")
    if mode == "interval":
        anchor = medication.get("last_reviewed")
        months = medication.get("review_months")
        review = (
            add_months(date.fromisoformat(anchor), months).isoformat()
            if anchor and months
            else None
        )
    elif mode == "unknown":
        review = None

    end = medication.get("supply_end_on")
    if "supply_end_on" not in medication:
        end = medication.get("refill_day")
        collected = medication.get("last_collection")
        supply_length = medication.get("supply_length")
        unit = medication.get("supply_unit", "days")
        if collected and supply_length:
            start = date.fromisoformat(collected)
            end_date = (
                add_months(start, supply_length)
                if unit == "months"
                else (start + timedelta(days=supply_length * (7 if unit == "weeks" else 1)))
            )
            end = end_date.isoformat()

    remaining = medication.get("repeats_remaining")
    if "repeats_remaining" not in medication:
        allowed = medication.get("repeats_allowed")
        used = medication.get("repeats_collected")
        if allowed is not None and used is not None:
            remaining = allowed - used
    return {"supply_end": end, "next_review": review, "repeats_remaining": remaining}


def validate_medication(medication, today):
    if any(
        day and (day > today or day.year < today.year - 140)
        for day in (medication.last_reviewed, medication.last_collection)
    ):
        raise ApplicationError(422, "Enter a past or current review and collection date.")
    if (
        medication.repeats_allowed is not None
        and medication.repeats_collected is not None
        and medication.repeats_collected > medication.repeats_allowed
    ):
        raise ApplicationError(422, "Repeats collected cannot exceed repeats allowed.")


def serialize_medication(medication, previous=None):
    supply_fields = {"days_per_repeat", "supply_end_on", "repeats_remaining"}
    # An explicit blank clears an estimate. Older records derive it from their original inputs.
    value = medication.model_dump(mode="json", exclude=supply_fields - medication.model_fields_set)
    review_fields = ("review_day", "last_reviewed", "review_mode", "review_months")
    # The Care editor no longer sends these fields. Preserve saved provider details.
    if previous and medication.model_fields_set.isdisjoint(review_fields):
        value.update({field: previous.get(field) for field in review_fields})
    if value["last_collection"] and value["supply_length"]:
        value["refill_day"] = None
    return value


def proposal(
    key,
    title,
    reason,
    source,
    url=None,
    *,
    terms=(),
    due_on=None,
    interval=0,
    category=None,
    services=(),
):
    return {
        "key": key,
        "title": title,
        "reason": reason,
        "source": source,
        "source_url": url,
        "terms": terms,
        "due_on": due_on,
        "interval": interval,
        "category": category,
        "services": services,
    }


def preventive(profile, today):
    age = age_in_years(profile, today)
    if profile["kind"] == "pet":
        if words(profile["species"]) in {"dog", "cat", "puppy", "kitten", "canine", "feline"}:
            yield proposal(
                "vet",
                "Check the next routine vet visit",
                "Ask the vet to review vaccines, dental care and prevention based on age, "
                "lifestyle and the last visit. Use the dates the vet recommends.",
                "WSAVA vaccination guidelines",
                VET,
                terms=("vet",),
                category="vet",
                services=("routine vet visit", "vet checkup", "wellness exam"),
            )
            yield proposal(
                "pet-vaccination",
                "Check routine vaccinations with your vet",
                "Review the vaccine record with your vet and confirm the next date.",
                "WSAVA vaccination guidelines",
                VET,
                terms=("vaccine", "vaccination"),
                category="vaccination",
            )
        return
    if age is None or profile["country"] != "AU":
        return
    if age <= 4:
        birth = profile["birth_date"]
        milestone = None
        if birth:
            birthday = date.fromisoformat(birth)
            closest = min(
                (0, 2, 4, 6, 12, 18, 48),
                key=lambda month: abs(today - add_months(birthday, month)),
            )
            if abs(today - add_months(birthday, closest)) <= timedelta(days=45):
                milestone = closest
        if milestone is not None or not birth:
            yield proposal(
                f"child-immunisation:{milestone if birth else 'age-' + str(age)}",
                "Check the childhood immunisation record",
                "Compare the recorded vaccinations with the routine schedule or ask the provider "
                "which visit applies next.",
                "National Immunisation Program",
                NIP,
                terms=("vaccine", "vaccination", "immunisation"),
                category="vaccination",
            )
    if age < 18:
        if 12 <= age <= 13:
            yield proposal(
                "school-immunisation",
                "Check the school vaccination program",
                "Check the school notice or the immunisation record and confirm the local plan.",
                "National Immunisation Program",
                IMMUNISATION,
                terms=("vaccine", "vaccination"),
                category="vaccination",
            )
        return
    if 45 <= age <= 74:
        yield proposal(
            "bowel",
            "Check when bowel screening is due",
            "This age falls in the routine program range. Check eligibility and your last "
            "completed screen, or confirm the plan with your GP.",
            "National Bowel Cancer Screening Program",
            BOWEL,
            interval=24,
            terms=("bowel",),
            category="screening",
            services=("bowel screening", "bowel cancer screening"),
        )
    if 50 <= age <= 74:
        yield proposal(
            "breast",
            "Check whether BreastScreen applies",
            "This age falls in the routine invitation range. Confirm eligibility and the "
            "last completed screen before choosing a date.",
            "BreastScreen Australia",
            BREAST,
            interval=24,
            terms=("breastscreen", "mammogram"),
            category="screening",
            services=("breastscreen", "mammogram", "breast screening"),
        )
    if 45 <= age <= 79:
        yield proposal(
            "heart",
            "Ask about a heart health check",
            "Age is one factor in cardiovascular risk assessment. Ask the GP which checks "
            "or blood tests are relevant and when to review them.",
            "Australian cardiovascular disease risk guideline",
            CVD,
            terms=("heart health",),
            category="gp",
            services=("heart health check",),
        )
    if age >= 65:
        yield proposal(
            "adult-immunisation",
            "Review routine vaccinations with your GP",
            "The national schedule includes vaccinations for older adults. Confirm which "
            "apply to you and when, using your vaccination record.",
            "National Immunisation Program",
            IMMUNISATION,
            terms=("vaccine", "vaccination"),
            category="vaccination",
        )
    yield proposal(
        "skin",
        "Check your skin cancer risk",
        "Ask the GP whether your personal risk or history calls for a skin check and how "
        "often to review it.",
        "RACGP preventive care guidelines",
        SKIN,
        terms=("skin check",),
        category="screening",
    )
    yield proposal(
        "vision",
        "Check when to book your next eye exam",
        "Use your last eye exam or ask your optometrist when to check again.",
        "Confirm with your optometrist",
        terms=("eye exam", "optometrist"),
        category="vision",
        services=("eye exam", "eye examination", "eye test"),
    )


def medication_follow_up(medication):
    plan = medication_plan(medication)
    supply_end = plan["supply_end"]
    name = medication["name"]
    if plan["repeats_remaining"] == 0:
        cycle = supply_end or medication.get("last_collection") or "undated"
        return proposal(
            f"medication:{medication['id']}:renewal:{cycle}",
            "Plan a prescription renewal for " + name,
            "You have no repeats left. Plan a renewal before your current supply runs out.",
            "Your medication record",
            due_on=supply_end,
        ), "Renew prescription: " + name
    if supply_end:
        return proposal(
            f"medication:{medication['id']}:refill_day:{supply_end}",
            "Refill " + name,
            "This date comes from the supply information you entered.",
            "Your medication record",
            due_on=supply_end,
        ), "Arrange refill: " + name
    return None, "Arrange refill: " + name


def tracked(profile, medication_options):
    for condition in profile["conditions"]:
        if day := condition["review_day"]:
            yield proposal(
                f"condition:{condition['id']}:{day}",
                "Follow up on " + condition["name"],
                "This is the provider review date recorded in the profile.",
                "Your care plan",
                due_on=day,
            )
        else:
            yield proposal(
                f"condition:{condition['id']}:confirm",
                "Check the follow-up plan for " + condition["name"],
                "Ask the provider what monitoring applies and record any date they give you.",
                "Your care plan",
            )
    yield from medication_options
    for test in profile.get("tests", []):
        if test["status"] == "completed" and not test["follow_up_day"]:
            continue
        day = test["follow_up_day"] or test["day"]
        yield proposal(
            f"test:{test['id']}:{test['status']}:{day}",
            "Follow up on " + test["name"] if day else "Confirm timing for " + test["name"],
            "A test you recorded in Care. Check the timing with your provider as needed.",
            "Your test record",
            due_on=day,
        )


def routine_history(profile):
    return sorted(
        reversed(profile.get("routine_care", [])),
        key=lambda item: item["completed_on"] or item["completed_month"] or "",
        reverse=True,
    )


def routine_target(record):
    """Return a date or a month while preserving the precision of the visit."""
    if record["next_kind"] != "interval":
        return record["next_on"], None
    months = record["follow_up_months"]
    if day := record["completed_on"]:
        return add_months(date.fromisoformat(day), months).isoformat(), None
    if month := record["completed_month"]:
        return None, add_months(date.fromisoformat(month + "-01"), months).isoformat()[:7]
    return None, None


def routine_follow_ups(profile_id, records, reminders, enabled, guidance):
    by_id = {digest(f"{profile_id}:{item['key']}"): item for item in guidance if item["source_url"]}
    by_service = {
        (item["category"], service): item for item in by_id.values() for service in item["services"]
    }
    seen = set()
    for record in records:
        category = record["category"]
        service = record["service"]
        key = (category, words(service))
        if key in seen:
            continue
        seen.add(key)
        if reminders.get(record.get("reminder_task_id")) in {"open", "done"}:
            continue
        day, month = routine_target(record)
        kind = record["next_kind"]
        if not kind and not enabled:
            continue
        label = service or ROUTINE_LABELS[category].lower()
        provider = kind in {"provider", "interval"}
        guide = (by_id.get(record["suggestion_id"]) or by_service.get(key)) if not kind else None
        reason = {
            "provider": "This is the date you recorded from your provider.",
            "interval": "The follow-up uses the interval your provider gave you."
            if day or month
            else "Check the visit date to work out when your provider's follow-up is due.",
        }.get(kind, "Use your care history to check timing with your provider.")
        yield proposal(
            f"routine:{record['id']}:{kind}:{day or month}",
            f"Follow up on {label}"
            if provider and (day or month)
            else f"Confirm next date for {label}",
            guide["reason"] if guide else reason,
            guide["source"] if guide else "Your routine care record",
            guide["source_url"] if guide else None,
            due_on=day,
            category=category,
        ) | {"routine_record_id": record["id"], "due_month": month}


class Care:
    planner = None

    def __init__(self, sessions, settings):
        self.sessions = sessions
        self.settings = settings

    def load(self, db, tenant):
        from mental_loader.security import Vault

        scope = f"care:{tenant.id}:{tenant.user_id}"
        row = db.get(CareAccount, (tenant.id, tenant.user_id))
        try:
            vault = Vault(self.settings.secret_key_path)
            data = vault.open(row.encrypted_data, scope) if row else None
        except (OSError, ValueError, InvalidTag) as error:
            raise ApplicationError(503, "Private profile storage is unavailable.") from error
        return row, data or {"enabled": False, "profiles": {}, "decisions": {}}, vault, scope

    @staticmethod
    def save(db, tenant, row, data, vault, scope):
        sealed = vault.seal(data, scope)
        if row:
            row.encrypted_data = sealed
        else:
            db.add(
                CareAccount(household_id=tenant.id, user_id=tenant.user_id, encrypted_data=sealed)
            )

    @staticmethod
    def today(tenant):
        return now().astimezone(ZoneInfo(tenant.timezone)).date()

    def read(self, tenant):
        with self.sessions() as db:
            _, data, _, _ = self.load(db, tenant)
            return self.board(db, tenant, data)

    @staticmethod
    def find_profile(data, profile_id):
        profile = data["profiles"].get(str(profile_id))
        if profile is None:
            raise ApplicationError(404, "Care profile not found.")
        return profile

    def list_mcp_profiles(self, tenant, _):
        with self.sessions() as db:
            _, data, _, _ = self.load(db, tenant)
            return {
                "profiles": [
                    {key: profile[key] for key in ("id", "name", "kind")}
                    for profile in data["profiles"].values()
                ]
            }

    def list_mcp_records(self, tenant, body):
        with self.sessions() as db:
            _, data, _, _ = self.load(db, tenant)
            profile = self.find_profile(data, body.profile_id)
            return {
                "profile": {"id": profile["id"], "name": profile["name"]},
                "medications": [
                    {**medication, "plan": medication_plan(medication)}
                    for medication in profile["medications"]
                ],
                "tests": profile.get("tests", []),
                "routine_care": [
                    {
                        key: value
                        for key, value in record.items()
                        if key not in {"reminder_task_id", "suggestion_id"}
                    }
                    for record in routine_history(profile)
                ],
            }

    def add_mcp_medication(self, tenant, body):
        validate_medication(body.medication, self.today(tenant))
        return self.capture_mcp_record(
            tenant, body, "medications", serialize_medication(body.medication), 10
        )

    def add_mcp_test(self, tenant, body):
        test = body.test
        if test.status == "completed" and test.day and test.day > self.today(tenant):
            raise ApplicationError(422, "A completed test date must be today or earlier.")
        if test.day and test.follow_up_day and test.follow_up_day < test.day:
            raise ApplicationError(422, "A follow-up date cannot be before the test date.")
        return self.capture_mcp_record(tenant, body, "tests", test.model_dump(mode="json"), 50)

    def add_mcp_routine_visit(self, tenant, body):
        visit = RoutineCare(
            id=body.request_id,
            category=body.category,
            service=body.service,
            completed_on=body.completed_on,
        )
        return self.save_routine(tenant, body.profile_id, visit, receipt=True)

    def capture_mcp_record(self, tenant, body, collection, value, capacity):
        request = str(body.request_id)
        signature = digest(json.dumps([str(body.profile_id), collection, value], sort_keys=True))
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = self.find_profile(data, body.profile_id)
            entries = profile.setdefault(collection, [])
            requests = data.setdefault("mcp_requests", {})
            entry = next((item for item in entries if item["id"] == request), None)
            if request in requests:
                if requests[request]["signature"] != signature or entry is None:
                    raise ApplicationError(409, "This request ID has already been used.")
            else:
                if entry is not None:
                    raise ApplicationError(409, "This request ID has already been used.")
                if len(entries) >= capacity:
                    raise ApplicationError(422, "This Care profile has reached its record limit.")
                entry = {"id": request, **value}
                entries.append(entry)
                if collection == "medications":
                    profile["medication_status"] = ""
                profile["revision"] = profile.get("revision", 0) + 1
                requests[request] = {
                    "signature": signature,
                    "profile_id": profile["id"],
                    "source": "assistant",
                    "created_at": now().isoformat(),
                }
                self.save(db, tenant, row, data, vault, scope)
            return {
                "profile": {"id": profile["id"], "name": profile["name"]},
                "record": {**entry, "plan": medication_plan(entry)}
                if collection == "medications"
                else entry,
                "source": "assistant",
                "care_url": self.settings.public_origin.rstrip("/") + "/?view=care",
            }

    def board(self, db, tenant, data):
        today = self.today(tenant)
        appointment = db.get(AppointmentAccount, (tenant.id, tenant.user_id))
        connection = db.get(IntegrationConnection, (tenant.id, tenant.user_id, "google-calendar"))
        events = []
        if appointment and connection:
            if "sources" not in appointment.data and not appointment.data.get("calendar"):
                # Keep matching support for snapshots without source metadata.
                if not appointment.data.get("sync_failed"):
                    events = appointment.data.get("events", [])
            else:
                events = appointment_entries(appointment.data, include_stale=False)
        legacy_tasks = {}
        if (
            self.planner
            and appointment
            and any(profile["medications"] for profile in data["profiles"].values())
        ):
            legacy_tasks = self.planner.unlinked_medication_tasks(
                db, appointment.reminder_conversation_id
            )
        profiles = []
        reminder_ids = [
            record["reminder_task_id"]
            for profile in data["profiles"].values()
            for record in profile.get("routine_care", [])
            if record.get("reminder_task_id")
        ]
        routine_reminders = (
            dict(
                db.execute(
                    select(Task.id, Task.status).where(
                        Task.household_id == tenant.id, Task.id.in_(reminder_ids)
                    )
                ).all()
            )
            if reminder_ids
            else {}
        )
        for profile in data["profiles"].values():
            suggestions = []
            medication_options = {}
            medication_tasks = {}
            follow_ups = [
                (medication, *medication_follow_up(medication))
                for medication in profile["medications"]
            ]
            signatures = Counter((title, item and item["due_on"]) for _, item, title in follow_ups)
            for medication, item, title in follow_ups:
                task_data = {"title": title}
                medication_tasks[medication["id"]] = task_data
                if item is None:
                    continue
                key = digest(f"{profile['id']}:{item['key']}")
                decision = data["decisions"].get(key)
                signature = (title, item["due_on"])
                matches = legacy_tasks.get((profile["id"], *signature), [])
                if decision:
                    if decision["action"] == "planner":
                        task_data["task_id"] = decision["planner_task_id"]
                elif signatures[signature] == 1 and len(matches) == 1:
                    task_id, status = matches[0]
                    if status == "open":
                        task_data["task_id"] = task_id
                else:
                    task_data["suggestion_id"] = key
                    medication_options[item["key"]] = {**item, "medication_id": medication["id"]}
            options = list(tracked(profile, medication_options.values()))
            records = routine_history(profile)
            guidance = list(preventive(profile, today)) if data["enabled"] else []
            options.extend(guidance)
            options.extend(
                routine_follow_ups(
                    profile["id"], records, routine_reminders, data["enabled"], guidance
                )
            )
            linked = {entry["suggestion_id"] for entry in records}
            services = {
                (entry["category"], words(entry["service"]))
                for entry in records
                if entry["service"]
            }
            names = {words(profile["name"]), words(profile["alias"])}
            recent_by_category = {}
            for entry in records:
                recent_by_category.setdefault(entry["category"], entry)
            for item in options:
                key = digest(f"{profile['id']}:{item['key']}")
                decision = data["decisions"].get(key)
                interval = item["interval"]
                due = item["due_on"]
                while decision and interval and decision.get("completed_on"):
                    next_day = add_months(date.fromisoformat(decision["completed_on"]), interval)
                    if next_day > today + timedelta(days=30):
                        break
                    due = next_day.isoformat()
                    key = digest(f"{key}:{due}")
                    decision = data["decisions"].get(key)
                if (
                    decision
                    or key in linked
                    or any((item["category"], service) in services for service in item["services"])
                ):
                    continue
                match = next(
                    (
                        event
                        for event in events
                        if event["day"] >= today.isoformat()
                        and any(
                            name and f" {name} " in f" {words(event['title'])} " for name in names
                        )
                        and any(term in words(event["title"]) for term in item["terms"])
                    ),
                    None,
                )
                recent = (
                    recent_by_category.get(item["category"])
                    if "routine_record_id" not in item and item["category"] == "vaccination"
                    else None
                )
                suggestions.append(
                    {
                        "id": key,
                        "title": item["title"],
                        "reason": item["reason"],
                        "source": item["source"],
                        "source_url": item["source_url"],
                        "due_on": due,
                        "match": {"title": match["title"], "day": match["day"]} if match else None,
                        **(
                            {"medication_id": item["medication_id"]}
                            if "medication_id" in item
                            else {}
                        ),
                        **({"category": item["category"]} if item["category"] else {}),
                        **({"recent_care": recent["id"]} if recent else {}),
                        **({"due_month": item["due_month"]} if item.get("due_month") else {}),
                        **(
                            {"routine_record_id": item["routine_record_id"]}
                            if "routine_record_id" in item
                            else {}
                        ),
                    }
                )
            suggestions.sort(
                key=lambda item: (
                    item["due_on"] is None and not item.get("due_month"),
                    item["due_on"] or item.get("due_month", ""),
                )
            )
            reminders = [
                {"id": key, "title": entry["title"], "day": entry["day"]}
                for key, entry in data["decisions"].items()
                if entry["profile_id"] == profile["id"] and entry["action"] == "remind"
            ]
            age = age_in_years(profile, today)
            profiles.append(
                {
                    **profile,
                    "age_group": None if age is None else ("child" if age < 18 else "adult"),
                    "revision": profile.get("revision", 0),
                    "tests": profile.get("tests", []),
                    "routine_care": [
                        {
                            **record,
                            "reminder_status": routine_reminders.get(
                                record.get("reminder_task_id")
                            ),
                        }
                        for record in records
                    ],
                    "country_name": country_name(profile["country"]),
                    "region_name": region_name(profile["country"], profile["region"]),
                    "medications": [
                        {**medication, "plan": medication_plan(medication)}
                        for medication in profile["medications"]
                    ],
                    "medication_tasks": medication_tasks,
                    "suggestions": suggestions,
                    "reminders": reminders,
                }
            )
        return {"enabled": data["enabled"], "profiles": profiles}

    def set_enabled(self, tenant, enabled):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            data["enabled"] = enabled
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def put_profile(self, tenant, profile_id, body):
        today = self.today(tenant)
        if body.birth_date and not date(today.year - 141, 1, 1) < body.birth_date <= today:
            raise ApplicationError(422, "Enter a valid date of birth.")
        if body.kind == "pet" and not body.species:
            raise ApplicationError(422, "Enter the pet’s species.")
        if body.country and not country_name(body.country):
            raise ApplicationError(422, "Choose a valid guidance country.")
        for medication in body.medications:
            validate_medication(medication, today)
        if (body.conditions and body.condition_status) or (
            body.medications and body.medication_status
        ):
            raise ApplicationError(422, "Choose a status or enter known records.")
        for records in (body.conditions, body.medications):
            if len({record.id for record in records}) != len(records):
                raise ApplicationError(422, "Each entry must have a unique ID.")
        profile_id = str(profile_id)
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            previous = data["profiles"].get(profile_id, {})
            revision = previous.get("revision", 0)
            if body.expected_revision is not None and body.expected_revision != revision:
                raise ApplicationError(409, "This profile changed. Reopen it before saving.")
            location_changed = (body.country, body.region) != (
                previous.get("country"),
                previous.get("region"),
            )
            if location_changed and body.region[:2].isupper() and body.region[2:3] == "-":
                if not any(item["code"] == body.region for item in regions(body.country)):
                    raise ApplicationError(422, "Choose a region in the selected guidance country.")
            if body.kind == "self" and any(
                item["kind"] == "self" and item["id"] != profile_id
                for item in data["profiles"].values()
            ):
                raise ApplicationError(409, "A Me profile already exists.")
            if not previous and len(data["profiles"]) >= 24:
                raise ApplicationError(422, "You can save up to 24 profiles.")
            value = body.model_dump(
                mode="json", exclude={"expected_revision", "medications", "routine_care"}
            )
            medications_by_id = {item["id"]: item for item in previous.get("medications", [])}
            value["medications"] = [
                serialize_medication(medication, medications_by_id.get(str(medication.id)))
                for medication in body.medications
            ]
            value["tests"] = previous.get("tests", [])
            value["routine_care"] = previous.get("routine_care", [])
            value["revision"] = revision + 1
            if body.kind != "pet":
                value.update(species="", lifestyle="")
            if "age" not in body.model_fields_set and not body.birth_date:
                value["age"] = previous.get("age")
            if body.birth_date:
                value["age"] = None
            value.update(
                id=profile_id,
                age_as_of=previous.get("age_as_of", today.isoformat())
                if previous.get("age") == value["age"]
                else today.isoformat(),
            )
            data["profiles"][profile_id] = value
            for entry in body.routine_care:
                if entry.suggestion_id:
                    raise ApplicationError(422, "Log care for a suggestion from the saved profile.")
                self.record_routine(db, tenant, value, entry)
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def record_routine(self, db, tenant, profile, body, suggestions=()):
        records = profile.setdefault("routine_care", [])
        entry = body.model_dump(mode="json")
        for existing in records:
            if existing["id"] == entry["id"]:
                if any(existing.get(key) != value for key, value in entry.items()):
                    raise ApplicationError(
                        409, "This care entry was already saved with different details."
                    )
                return False
        today = self.today(tenant)
        pet_only = {"vet", "parasite"}
        human_only = {"gp", "vision", "hearing", "screening"}
        if body.category in (human_only if profile["kind"] == "pet" else pet_only):
            raise ApplicationError(422, "Choose a category for this profile.")
        if body.category == "other" and not body.service:
            raise ApplicationError(422, "Enter what care was completed.")
        if body.completed_on and body.completed_month:
            raise ApplicationError(422, "Enter an exact date or an approximate month.")
        if (body.completed_on and body.completed_on > today) or (
            body.completed_month and not "0001-01" <= body.completed_month <= today.isoformat()[:7]
        ):
            raise ApplicationError(422, "Enter a completion date on or before today.")
        if body.suggestion_id:
            suggestion = next(
                (item for item in suggestions if item["id"] == body.suggestion_id), None
            )
            if not suggestion or suggestion.get("category") != body.category:
                raise ApplicationError(
                    409, "This care suggestion has changed. Reopen it to log care."
                )
        self.apply_routine_timing(db, tenant, profile, entry, body)
        records.append(entry)
        return True

    @staticmethod
    def apply_routine_timing(db, tenant, profile, entry, timing):
        day = timing.next_on.isoformat() if timing.next_on else None
        if timing.next_kind == "interval":
            if day or timing.follow_up_months is None:
                raise ApplicationError(422, "Enter the number of months your provider recommended.")
        elif timing.follow_up_months is not None or bool(day) != bool(timing.next_kind):
            raise ApplicationError(422, "Choose the next date and what it is for.")
        if day and (
            (entry["completed_on"] and day < entry["completed_on"])
            or (entry["completed_month"] and day[:7] < entry["completed_month"])
        ):
            raise ApplicationError(422, "The next date must be on or after the completed care.")
        entry.update(
            next_on=day,
            next_kind=timing.next_kind,
            follow_up_months=timing.follow_up_months,
            remind=timing.remind,
        )
        if timing.remind:
            reminder_day, _ = routine_target(entry)
            if not reminder_day:
                raise ApplicationError(422, "A private reminder needs a specific date.")
            task = personal_reminder(
                db,
                tenant,
                date.fromisoformat(reminder_day),
                "Check your private care plan",
                f"routine:{profile['id']}:{entry['id']}",
            )
            entry["reminder_task_id"] = task.id

    def add_routine(self, tenant, profile_id, body):
        return self.save_routine(tenant, profile_id, body)

    def save_routine(self, tenant, profile_id, body, *, receipt=False):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = self.find_profile(data, profile_id)
            suggestions = ()
            if body.suggestion_id:
                suggestions = next(
                    item["suggestions"]
                    for item in self.board(db, tenant, data)["profiles"]
                    if item["id"] == profile["id"]
                )
            if self.record_routine(db, tenant, profile, body, suggestions):
                profile["revision"] = profile.get("revision", 0) + 1
                self.save(db, tenant, row, data, vault, scope)
            if receipt:
                return {
                    "profile": {"id": profile["id"], "name": profile["name"]},
                    "record": body.model_dump(mode="json"),
                    "care_url": self.settings.public_origin.rstrip("/") + "/?view=care",
                }
            return self.board(db, tenant, data)

    def set_routine_timing(self, tenant, profile_id, record_id, body):
        if not body.next_kind:
            raise ApplicationError(422, "Choose when to follow up.")
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = self.find_profile(data, profile_id)
            entry = next(
                (item for item in profile.get("routine_care", []) if item["id"] == str(record_id)),
                None,
            )
            if entry is None:
                raise ApplicationError(404, "Routine care entry not found.")
            if entry["next_kind"]:
                if any(
                    entry.get(key) != value for key, value in body.model_dump(mode="json").items()
                ):
                    raise ApplicationError(409, "This care entry already has a follow-up plan.")
            else:
                self.apply_routine_timing(db, tenant, profile, entry, body)
                self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def delete_profile(self, tenant, profile_id):
        profile_id = str(profile_id)
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = data["profiles"].pop(profile_id, None)
            if not profile:
                raise ApplicationError(404, "Profile not found.")
            if self.planner:
                self.planner.cancel_profile(db, tenant, profile_id)
            task_ids = [
                value["task_id"]
                for value in data["decisions"].values()
                if value["profile_id"] == profile_id and value.get("task_id")
            ]
            task_ids.extend(
                record["reminder_task_id"]
                for record in profile.get("routine_care", [])
                if record.get("reminder_task_id")
            )
            if task_ids:
                db.execute(
                    update(Task)
                    .where(
                        Task.household_id == tenant.id, Task.id.in_(task_ids), Task.status == "open"
                    )
                    .values(status="cancelled")
                )
            data["decisions"] = {
                key: value
                for key, value in data["decisions"].items()
                if value["profile_id"] != profile_id
            }
            if "mcp_requests" in data:
                data["mcp_requests"] = {
                    key: value
                    for key, value in data["mcp_requests"].items()
                    if value["profile_id"] != profile_id
                }
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def resolve(self, tenant, profile_id, suggestion_id, body):
        profile_id = str(profile_id)
        today = self.today(tenant)
        if body.completed_on and body.completed_on > today:
            raise ApplicationError(422, "Enter a completion date on or before today.")
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            if profile_id not in data["profiles"]:
                raise ApplicationError(404, "Profile not found.")
            if prior := data["decisions"].get(suggestion_id):
                if prior["profile_id"] != profile_id:
                    raise ApplicationError(404, "Suggestion not found.")
                if prior["action"] == body.action:
                    return self.board(db, tenant, data)
                if prior["action"] == "remind" and body.action == "handled":
                    complete_task(db, tenant.id, prior["task_id"])
                    decision = {"profile_id": profile_id, "action": "handled"}
                    if body.completed_on:
                        decision["completed_on"] = body.completed_on.isoformat()
                    data["decisions"][suggestion_id] = decision
                    self.save(db, tenant, row, data, vault, scope)
                    return self.board(db, tenant, data)
                raise ApplicationError(409, "This suggestion has already been reviewed.")
            board = self.board(db, tenant, data)
            profile = next(item for item in board["profiles"] if item["id"] == profile_id)
            item = next(
                (item for item in profile["suggestions"] if item["id"] == suggestion_id), None
            )
            if not item:
                raise ApplicationError(404, "Suggestion not found.")
            result = {"profile_id": profile_id, "action": body.action}
            if body.completed_on and body.action == "handled":
                result["completed_on"] = body.completed_on.isoformat()
            if body.action == "remind":
                if not body.reminder_day:
                    raise ApplicationError(422, "Choose a reminder date.")
                task = personal_reminder(
                    db,
                    tenant,
                    body.reminder_day,
                    "Check your private care plan",
                    "care:" + suggestion_id,
                )
                result.update(
                    task_id=task.id, day=body.reminder_day.isoformat(), title=item["title"]
                )
            data["decisions"][suggestion_id] = result
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)
