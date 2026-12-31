"""Encrypted family profiles and reviewable, sourced Care suggestions."""

import calendar
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from datetime import time as ClockTime
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidTag
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from mental_loader.accounts import Principal
from mental_loader.application import ApplicationError, as_utc
from mental_loader.appointments import account_lock, appointment_entries, personal_reminder, words
from mental_loader.care_locations import country_name, region_name, regions
from mental_loader.domain import complete_task
from mental_loader.storage import (
    AppointmentAccount,
    CareAccount,
    Conversation,
    Household,
    IntegrationConnection,
    Membership,
    PlannerEvent,
    PlannerList,
    PlannerTask,
    Task,
    digest,
    now,
)

HEALTH = "https://www.health.gov.au"
BREAST = HEALTH + "/our-work/breastscreen-australia-program/having-a-breast-screen"
BOWEL = HEALTH + "/our-work/national-bowel-cancer-screening-program"
NIP = HEALTH + "/childhood-immunisation/immunisation-schedule"
IMMUNISATION = HEALTH + "/our-work/national-immunisation-program"
NZ_IMMUNISATION = (
    "https://www.healthnz.govt.nz/health-topics/immunisations/national-immunisation-schedule"
)
SKIN = (
    "https://www.racgp.org.au/clinical-resources/clinical-guidelines/key-racgp-guidelines/"
    "view-all-racgp-guidelines/preventive-activities-in-general-practice/cancer/skin-cancer"
)
CVD = "https://www.cvdcheck.org.au/identifying-people-for-assessment"
VET = "https://wsava.org/Global-Guidelines/Vaccination-Guidelines/"
CHILDHOOD_SCHEDULES = {
    "AU": (
        "National Immunisation Program",
        NIP,
        (
            (0, "Birth"),
            (2, "2 months"),
            (4, "4 months"),
            (6, "6 months"),
            (12, "12 months"),
            (18, "18 months"),
            (48, "4 years"),
        ),
    ),
    "NZ": (
        "Health New Zealand National Immunisation Schedule",
        NZ_IMMUNISATION,
        (
            (0, "6 weeks"),
            (3, "3 months"),
            (5, "5 months"),
            (12, "12 months"),
            (15, "15 months"),
            (48, "4 years"),
        ),
    ),
}
VACCINE_TERMS = ("vaccin", "immunis", "immuniz")
PET_SPECIES = {"dog", "cat", "puppy", "kitten", "canine", "feline"}
VET_WELLNESS_TERMS = (
    "annual vet check",
    "routine vet visit",
    "routine vet check",
    "vet checkup",
    "vet check up",
    "wellness exam",
    "wellness visit",
    "health check",
)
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


class RoutineDetails(CareInput):
    category: RoutineCategory
    service: str = Field(default="", max_length=100)
    completed_on: date | None = None
    completed_month: str | None = Field(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")


class RoutineEdit(RoutineDetails):
    expected_revision: int = Field(ge=0)


class RoutineCare(RoutineDetails):
    id: UUID
    suggestion_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    completes_record_id: UUID | None = None
    completes_appointment_id: UUID | None = None


class CareFollowUp(CareInput):
    kind: Literal["book", "dose"]
    due_on: date | None = None
    interval: int | None = Field(default=None, ge=1, le=120)
    interval_unit: Literal["days", "weeks", "months"] = "months"
    reminder: Literal["none", "lead", "date", "due"] = "none"
    reminder_weeks: int = Field(default=3, ge=1, le=12)
    reminder_on: date | None = None
    reminder_time: ClockTime = ClockTime(9)
    remind_on_due: bool = False


class CareAppointment(CareInput):
    id: UUID
    day: date
    time: ClockTime | None = None
    location: str = Field(default="", max_length=240)
    record_id: UUID | None = None
    suggestion_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class VisitBookingFollowUp(CareFollowUp):
    kind: Literal["book"] = "book"
    reminder: Literal["none", "lead", "date", "due"] = "lead"


class AddRoutineVisit(CareCapture):
    category: RoutineCategory
    service: str = Field(default="", max_length=100, description="Name of the completed care only.")
    completed_on: date
    booking_follow_up: VisitBookingFollowUp | None = Field(
        default=None,
        description="An unbooked follow-up the user asked to arrange. Give the due date or an "
        "interval from the completed visit. Defaults to a reminder three weeks before care is due.",
    )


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


def vaccination_age(label):
    """Read an explicitly named visit milestone without inferring coverage from a date."""
    label = words(label)
    match = re.fullmatch(
        r"(birth|[0-9]{1,2} (?:weeks?|months?|years?))(?: old)? "
        r"(?:vaccines|vaccinations|immuni[sz]ations|(?:vaccination|immuni[sz]ation) visit)",
        label,
    )
    if not match:
        return None
    age = match[1]
    if age == "birth":
        return age
    number, unit = age.split()
    if unit.startswith("year") and int(number) == 1:
        return "12 months"
    if unit.startswith("month") and int(number) == 48:
        return "4 years"
    return f"{number} {unit.rstrip('s')}s"


def has_care_plan(profile, entry):
    if appointment_id := entry.get("appointment_id"):
        appointment = profile.get("care_appointments", {}).get(appointment_id, {})
        return not appointment.get("completed_on")
    return bool(entry.get("follow_up") and not entry.get("follow_up_completed"))


def childhood_immunisation(profile, today, age, records):
    country = profile["country"]
    source, url, schedule = CHILDHOOD_SCHEDULES[country]
    birthday = date.fromisoformat(profile["birth_date"]) if profile["birth_date"] else None
    window = timedelta(days=45)
    vaccinations = [entry for entry in records if entry["category"] == "vaccination"]
    linked_ages = {
        digest(f"{profile['id']}:{prefix}child-immunisation:{country}:{label}"): label
        for _, label in schedule
        for prefix in ("", "ai:")
    }
    completed_appointments = {
        entry.get("completion_record_id"): entry.get("suggestion_id")
        for entry in profile.get("care_appointments", {}).values()
        if entry.get("completion_record_id")
    }
    by_age = {}
    for entry in vaccinations:
        label = (
            vaccination_age(entry["service"])
            or linked_ages.get(entry.get("suggestion_id"))
            or linked_ages.get(completed_appointments.get(entry["id"]))
        )
        if label:
            by_age.setdefault(label, entry)

    milestones = [
        (
            label,
            birthday + timedelta(weeks=6) if label == "6 weeks" else add_months(birthday, months),
        )
        if birthday
        else (label, None)
        for months, label in schedule
    ]
    completed = [
        index
        for index, (label, day) in enumerate(milestones)
        if label in by_age and (day <= today + window if day else schedule[index][0] // 12 <= age)
    ]
    next_index = max(completed, default=-1) + 1
    if next_index == len(milestones):
        return
    recent = by_age[milestones[next_index - 1][0]] if completed else None
    if recent and has_care_plan(profile, recent):
        return

    if completed:
        label, day = milestones[next_index]
        months = schedule[next_index][0]
        if (day and day >= today - window) or (day is None and months >= age * 12):
            service = label.replace(" months", "-month").replace(" years", "-year")
            service += " vaccinations"
            yield proposal(
                f"child-immunisation:{country}:{label}",
                f"Check timing for {service}",
                f"Your care history includes the {milestones[next_index - 1][0]} visit. "
                f"The next routine milestone on this schedule is {label}. "
                "Check the timing with your vaccinator.",
                source,
                url,
                terms=VACCINE_TERMS,
                category="vaccination",
            ) | {
                "service": service,
                "recent_care": recent["id"],
                "milestone": label,
                "milestone_on": day.isoformat() if day else None,
            }
            return

    # Unmatched entries and elapsed milestones call for a record review, not a catch-up plan.
    if birthday:
        closest, day = min(milestones, key=lambda item: abs(today - item[1]))
        if abs(today - day) > window and not completed:
            return
    else:
        closest = f"age-{age}"
    yield proposal(
        f"child-immunisation:{country}:review:{closest}",
        "Check the childhood immunisation record",
        "Compare the recorded vaccinations with the routine schedule and ask the vaccinator "
        "which visit applies next.",
        source,
        url,
        terms=VACCINE_TERMS,
        category="vaccination",
    ) | ({"recent_care": recent["id"]} if recent else {})


def pet_preventive(profile, today, age, records):
    if words(profile["species"]) not in PET_SPECIES:
        return
    vet_visits = [
        entry
        for entry in records
        if entry["category"] == "vet"
        and any(term in words(entry["service"]) for term in VET_WELLNESS_TERMS)
    ]
    vaccines = [
        entry
        for entry in records
        if entry["category"] == "vaccination"
        or (
            entry["category"] == "vet"
            and any(term in words(entry["service"]) for term in VACCINE_TERMS)
        )
    ]
    young = age == 0 or (age is None and words(profile["species"]) in {"puppy", "kitten"})
    last_visit = vet_visits[0] if vet_visits else None
    last_vaccine = vaccines[0] if vaccines else None
    last_day = last_visit and (
        last_visit["completed_on"]
        or (last_visit["completed_month"] and last_visit["completed_month"] + "-01")
    )
    booked_suggestions = {
        item["category"]
        for item in profile.get("care_appointments", {}).values()
        if item.get("suggestion_id") and not item.get("completed_on")
    }
    vet_planned = "vet" in booked_suggestions or any(
        has_care_plan(profile, entry) for entry in vet_visits
    )
    if not vet_planned and (
        not last_day or add_months(date.fromisoformat(last_day), 12) <= today + timedelta(days=30)
    ):
        yield (
            proposal(
                f"vet:{last_visit['id']}" if last_visit else "vet",
                "Check the next routine vet visit",
                "Use the last visit and your pet’s age and lifestyle to review dental care, "
                "parasite prevention, vaccines and when to return with your vet.",
                "WSAVA vaccination guidelines",
                VET,
                terms=("vet",),
                category="vet",
            )
            | {"service": "Routine vet visit"}
            | ({"recent_care": last_visit["id"]} if last_visit else {})
        )
    vaccine_planned = "vaccination" in booked_suggestions or any(
        has_care_plan(profile, entry) for entry in vaccines
    )
    if not (vet_planned or vaccine_planned) and (not last_vaccine or young):
        yield proposal(
            "pet-vaccination:young" if young else "pet-vaccination",
            "Check routine vaccinations with your vet",
            "Ask your vet to review the recorded doses and timing of the puppy or kitten series."
            if young
            else "Ask your vet to review the vaccine record, lifestyle and local risks.",
            "WSAVA vaccination guidelines",
            VET,
            terms=VACCINE_TERMS,
            category="vaccination",
        ) | ({"recent_care": last_vaccine["id"]} if last_vaccine else {})


def preventive(profile, today, records):
    age = age_in_years(profile, today)
    if profile["kind"] == "pet":
        yield from pet_preventive(profile, today, age, records)
        return
    if age is not None and age <= 4 and profile["country"] in CHILDHOOD_SCHEDULES:
        yield from childhood_immunisation(profile, today, age, records)
    if age is None or profile["country"] != "AU":
        return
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


def previous_follow_up_target(record):
    """Read the retired routine timing fields during the data conversion."""
    if record["next_kind"] != "interval":
        return record["next_on"], None
    months = record["follow_up_months"]
    if day := record["completed_on"]:
        return add_months(date.fromisoformat(day), months).isoformat(), None
    if month := record["completed_month"]:
        return None, add_months(date.fromisoformat(month + "-01"), months).isoformat()[:7]
    return None, None


def routine_follow_ups(profile, today, records, guidance):
    by_id = {
        digest(f"{profile['id']}:{item['key']}"): item for item in guidance if item["source_url"]
    }
    by_service = {
        (item["category"], service): item for item in by_id.values() for service in item["services"]
    }
    seen = set()
    uses_vet_guidance = profile["kind"] == "pet" and words(profile["species"]) in PET_SPECIES
    for record in records:
        category = record["category"]
        if category == "vaccination" or (category == "vet" and uses_vet_guidance):
            continue
        service = record["service"]
        key = (category, words(service))
        guide = by_id.get(record.get("suggestion_id")) or by_service.get(key)
        series = guide["key"] if guide and guide["interval"] else key
        if series in seen:
            continue
        seen.add(series)
        if (
            record.get("follow_up")
            or record.get("appointment_id")
            or record.get("follow_up_completed")
        ):
            continue
        if guide and guide["interval"]:
            horizon = today + timedelta(days=30)
            if (
                record["completed_on"]
                and add_months(date.fromisoformat(record["completed_on"]), guide["interval"])
                > horizon
            ):
                continue
            if (
                record["completed_month"]
                and add_months(
                    date.fromisoformat(record["completed_month"] + "-01"), guide["interval"]
                ).isoformat()[:7]
                > horizon.isoformat()[:7]
            ):
                continue
        label = service or ROUTINE_LABELS[category].lower()
        yield proposal(
            f"routine:{record['id']}:None:None",
            f"Confirm next date for {label}",
            guide["reason"]
            if guide
            else "Use your care history to check timing with your provider.",
            guide["source"] if guide else "Your routine care record",
            guide["source_url"] if guide else None,
            category=category,
        ) | {"routine_record_id": record["id"]}


class Care:
    planner = None

    def __init__(self, sessions, settings):
        from mental_loader.care_ai import CareReviews

        self.sessions = sessions
        self.settings = settings
        self.reviews = CareReviews(self)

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

    def save(self, db, tenant, row, data, vault, scope):
        if data.get("ai_reviews") or (row and row.ai_review_due_at):
            self.reviews.sync(db, tenant, row, data)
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
            if not self.reviews.needs_sync(db, tenant, data):
                return self.board(db, tenant, data)
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def refresh_review_input(self, db, tenant):
        if not self.reviews.provider:
            return
        row, data, vault, scope = self.load(db, tenant)
        if self.reviews.needs_sync(db, tenant, data):
            self.save(db, tenant, row, data, vault, scope)

    @staticmethod
    def find_routine(profile, record_id):
        record = next(
            (item for item in profile.get("routine_care", []) if item["id"] == str(record_id)),
            None,
        )
        if record is None:
            raise ApplicationError(404, "Routine care entry not found.")
        return record

    def write_follow_up(self, db, tenant, profile, entry, kind, due, month, schedule=None):
        from mental_loader.planner import TaskInput

        title = entry["service"] or ROUTINE_LABELS[entry["category"]].lower()
        prefix = {"book": "Book ", "dose": "Give ", "check": "Confirm timing for "}[kind]
        scope = self.planner.private_scope(db, tenant)
        task_id = uuid4()
        self.planner.write_task(
            db,
            tenant,
            TaskInput(
                id=task_id,
                conversation_id=scope,
                section="care",
                private=True,
                profile_id=profile["id"],
                title=prefix + title[:1].lower() + title[1:],
                due_on=due,
                reminder_mode="custom" if schedule else "none",
                schedule=schedule,
            ),
        )
        task = db.get(PlannerTask, str(task_id))
        details = self.planner.decode(scope, task.content, True)
        self.link_follow_up(task, scope, details, entry, kind, due, month)

    def link_follow_up(self, task, scope, details, entry, kind, due, month):
        details.update(care_record_id=entry["id"], care_follow_up_kind=kind, due_month=month)
        task.content = self.planner.encode(scope, details, True)
        due = task.due_on or due
        task.due_on = due
        entry["follow_up"] = {
            "task_id": task.id,
            "kind": kind,
            "due_on": due.isoformat() if due else None,
            "due_month": month,
        }

    def migrate_routine_follow_ups(self):
        """Convert saved routine plans before serving Care or starting reminders."""
        with self.sessions() as db:
            accounts = db.execute(
                select(Household, CareAccount.user_id, Membership.role)
                .join(CareAccount, CareAccount.household_id == Household.id)
                .join(
                    Membership,
                    (Membership.household_id == CareAccount.household_id)
                    & (Membership.user_id == CareAccount.user_id),
                )
                .where(CareAccount.routine_follow_ups_migrated.is_(False))
            ).all()
        for household, user_id, role in accounts:
            self.migrate_routine_account(Principal(household, user_id, role))

    def migrate_routine_account(self, tenant):
        with self.sessions.begin() as db:
            member = db.get(Membership, (tenant.id, tenant.user_id))
            if not member:
                return
            account_lock(db, tenant)
            row = db.get(CareAccount, (tenant.id, tenant.user_id))
            if row is None or row.routine_follow_ups_migrated:
                return
            row, data, vault, scope = self.load(db, tenant)
            for profile in data["profiles"].values():
                latest_by_service = {}
                for entry in routine_history(profile):
                    key = (entry["category"], words(entry["service"]))
                    latest = latest_by_service.setdefault(key, entry)
                    self.migrate_routine_entry(db, tenant, data, profile, entry, latest)
                    for field in (
                        "next_kind",
                        "next_on",
                        "follow_up_months",
                        "remind",
                        "reminder_task_id",
                    ):
                        entry.pop(field, None)
            self.save(db, tenant, row, data, vault, scope)
            row.routine_follow_ups_migrated = True

    def migrate_routine_entry(self, db, tenant, data, profile, entry, latest):
        from mental_loader.planner import Schedule, cancel_deliveries

        old_kind = entry.get("next_kind")
        if not old_kind:
            return
        day, month = previous_follow_up_target(entry)
        suggestion_id = digest(f"{profile['id']}:routine:{entry['id']}:{old_kind}:{day or month}")
        decision = data["decisions"].get(suggestion_id, {})
        legacy_id = entry.get("reminder_task_id") or decision.get("task_id")
        legacy = db.get(Task, legacy_id) if legacy_id else None
        legacy_chat = db.get(Conversation, legacy.conversation_id) if legacy else None
        if (
            not legacy_chat
            or legacy_chat.owner_id != tenant.user_id
            or legacy_chat.visibility != "private"
        ):
            legacy = None
        reminder = None
        if legacy and legacy.household_id == tenant.id and legacy.status == "open":
            if not legacy.notified_at and as_utc(legacy.due_at) > now():
                reminder = (
                    as_utc(legacy.due_at).astimezone(ZoneInfo(tenant.timezone)).replace(tzinfo=None)
                )
            legacy.status = "cancelled"
            cancel_deliveries(db, [legacy.id])
        if decision.get("action") == "remind":
            data["decisions"].pop(suggestion_id)

        if (
            entry.get("follow_up")
            or entry.get("appointment_id")
            or entry.get("follow_up_completed")
        ):
            return
        completed = entry["completed_on"] or entry["completed_month"]
        if (
            entry["service"]
            and latest is not entry
            and latest["completed_on"]
            and completed
            and latest["completed_on"] > completed
        ):
            entry["follow_up_completed"] = latest["id"]
            return
        kind = (
            "dose"
            if entry["category"] == "parasite"
            else ("check" if old_kind == "check" else "book")
        )
        due = date.fromisoformat(day) if day else None
        previous_task_id = decision.get("planner_task_id")
        previous_task = db.get(PlannerTask, previous_task_id) if previous_task_id else None
        if previous_task:
            task_list = db.get(PlannerList, previous_task.list_id)
            chat = db.get(Conversation, task_list.conversation_id)
            if (
                chat.household_id == tenant.id
                and chat.owner_id == tenant.user_id
                and chat.visibility == "private"
                and task_list.section == "care"
            ):
                details = self.planner.decode(chat.id, previous_task.content, True)
                if details.get("profile_id") == profile["id"] and details.get("care_record_id") in (
                    None,
                    entry["id"],
                ):
                    self.link_follow_up(previous_task, chat.id, details, entry, kind, due, month)
                    previous_task.revision += 1
        if not entry.get("follow_up"):
            schedule = Schedule(first_at=reminder) if reminder else None
            self.write_follow_up(db, tenant, profile, entry, kind, due, month, schedule)
            disposition = decision.get("action")
            if disposition in {"handled", "dismiss"} or (legacy and legacy.status == "done"):
                task, task_list, chat = self.planner.get_task(
                    db, tenant, entry["follow_up"]["task_id"]
                )
                status = "cancelled" if disposition == "dismiss" else "done"
                self.planner.finish_task(db, tenant, task, task_list, chat, status)
        if old_kind == "interval":
            entry["follow_up"]["interval"] = {"amount": entry["follow_up_months"], "unit": "months"}

    def set_follow_up(self, tenant, profile_id, record_id, body):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = self.find_profile(data, profile_id)
            entry = self.find_routine(profile, record_id)
            if self.record_follow_up(db, tenant, profile, entry, body):
                self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def record_follow_up(self, db, tenant, profile, entry, body):
        signature = body.model_dump(mode="json")
        if entry.get("follow_up"):
            if self.same_follow_up(entry, body):
                return False
            raise ApplicationError(409, "This care entry already has a follow-up.")
        if entry.get("appointment_id") or entry.get("follow_up_completed"):
            raise ApplicationError(409, "This care entry already has a follow-up.")
        if (body.kind == "dose") != (entry["category"] == "parasite"):
            raise ApplicationError(422, "Choose the follow-up for this care entry.")
        due, month = self.follow_up_date(entry, body)
        reminder = self.follow_up_reminder(tenant, body, due)
        self.write_follow_up(db, tenant, profile, entry, body.kind, due, month, reminder)
        entry["follow_up"]["request"] = signature
        entry["revision"] = entry.get("revision", 0) + 1
        return True

    @staticmethod
    def same_follow_up(entry, body):
        saved = entry.get("follow_up", {}).get("request")
        return saved is not None and CareFollowUp.model_validate(
            saved
        ) == CareFollowUp.model_validate(body.model_dump())

    @staticmethod
    def follow_up_date(entry, body):
        if bool(body.due_on) == bool(body.interval):
            raise ApplicationError(422, "Choose a due date or an interval after this visit.")
        completed, month = entry["completed_on"], entry["completed_month"]
        if body.due_on:
            if body.due_on.isoformat() < (completed or month or ""):
                raise ApplicationError(422, "Choose a date on or after the recorded care.")
            return body.due_on, None
        if completed:
            start = date.fromisoformat(completed)
            due = (
                add_months(start, body.interval)
                if body.interval_unit == "months"
                else start
                + timedelta(days=body.interval * (7 if body.interval_unit == "weeks" else 1))
            )
            return due, None
        if month and body.interval_unit == "months":
            return None, add_months(date.fromisoformat(month + "-01"), body.interval).isoformat()[
                :7
            ]
        raise ApplicationError(422, "Choose a specific date or add the date of the last visit.")

    @staticmethod
    def follow_up_reminder(tenant, body, due):
        from mental_loader.planner import Schedule

        if body.reminder == "none":
            return None
        if body.reminder_time.tzinfo:
            raise ApplicationError(422, "Enter a reminder time in the household timezone.")
        on_due = body.remind_on_due or body.reminder == "due"
        if on_due and not due:
            raise ApplicationError(422, "Choose a specific care due date for a due-date reminder.")
        tz = ZoneInfo(tenant.timezone)
        clock = now().astimezone(tz)
        earliest = clock.date() + timedelta(days=clock.time() >= body.reminder_time)
        if body.reminder == "due":
            day = due
        elif body.reminder == "date":
            if not body.reminder_on or body.reminder_on < earliest:
                raise ApplicationError(422, "Choose a future reminder date and time.")
            day = body.reminder_on
        else:
            if not due or body.kind != "book":
                raise ApplicationError(
                    422, "Choose a specific care due date for a booking reminder."
                )
            day = max(earliest, due - timedelta(weeks=body.reminder_weeks))
        return Schedule(
            first_at=datetime.combine(day, body.reminder_time),
            on_due=on_due,
            due_only=body.reminder == "due",
        )

    def finish_follow_up(self, db, tenant, entry):
        if plan := entry.get("follow_up"):
            task, task_list, chat = self.planner.get_task(db, tenant, plan["task_id"], True)
            if task.status == "open":
                self.planner.finish_task(db, tenant, task, task_list, chat, "done")

    def book_appointment(self, tenant, profile_id, body):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = self.find_profile(data, profile_id)
            appointments = profile.setdefault("care_appointments", {})
            event_id = str(body.id)
            existing = appointments.get(event_id)
            entry = self.find_routine(profile, body.record_id) if body.record_id else None
            planner_scope = self.planner.private_scope(db, tenant)
            chat = db.get(Conversation, planner_scope)
            event = db.get(PlannerEvent, event_id)
            if existing and event and event.conversation_id == planner_scope:
                if existing.get("completed_on"):
                    raise ApplicationError(409, "This appointment has already been logged.")
                if (body.record_id and str(body.record_id) != existing["record_id"]) or (
                    body.suggestion_id and body.suggestion_id != existing.get("suggestion_id")
                ):
                    raise ApplicationError(409, "This appointment is linked to another Care entry.")
                details = self.planner.decode(planner_scope, event.content, True)
                details.update(
                    time=body.time.isoformat() if body.time else None, location=body.location
                )
                event.day = body.day
                event.content = self.planner.encode(planner_scope, details, True)
                self.save(db, tenant, row, data, vault, scope)
                return self.board(db, tenant, data)
            if event or bool(entry) == bool(body.suggestion_id):
                raise ApplicationError(
                    422, "Choose a Care record or suggestion for this appointment."
                )
            if entry:
                if entry.get("appointment_id") or entry["category"] == "parasite":
                    raise ApplicationError(409, "This care entry cannot be booked again.")
                if body.day.isoformat() < (entry["completed_on"] or entry["completed_month"] or ""):
                    raise ApplicationError(422, "Choose a date on or after the recorded care.")
                title = entry["service"] or ROUTINE_LABELS[entry["category"]]
                category = entry["category"]
                self.finish_follow_up(db, tenant, entry)
                entry["appointment_id"] = event_id
                entry["revision"] = entry.get("revision", 0) + 1
            else:
                suggestion = next(
                    (
                        item
                        for item in self.profile_suggestions(db, tenant, data, profile_id)
                        if item["id"] == body.suggestion_id and item["can_book"]
                    ),
                    None,
                )
                if not suggestion:
                    raise ApplicationError(409, "This Care suggestion is no longer available.")
                title, category = (
                    suggestion["appointment_title"],
                    suggestion.get("category", "other"),
                )
                data["decisions"][body.suggestion_id] = {
                    "profile_id": str(profile_id),
                    "action": "booked",
                    "appointment_id": event_id,
                }
            self.planner.store_event(
                db,
                tenant,
                chat,
                event_id,
                body.day,
                {
                    "title": title,
                    "kind": "appointment",
                    "for_whom": profile["name"],
                    "time": body.time.isoformat() if body.time else None,
                    "location": body.location,
                },
            )
            appointments[event_id] = {
                "record_id": entry["id"] if entry else None,
                "category": category,
                "suggestion_id": body.suggestion_id,
            }
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def profile_suggestions(self, db, tenant, data, profile_id):
        return next(
            item["suggestions"]
            for item in self.board(db, tenant, data)["profiles"]
            if item["id"] == str(profile_id)
        )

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
                    {key: value for key, value in record.items() if key != "suggestion_id"}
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
        return self.save_routine(
            tenant, body.profile_id, visit, booking=body.booking_follow_up, receipt=True
        )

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
            ai_view = self.reviews.settings_view(data, profile["id"])
            if ai_view["enabled"]:
                if ai_view["status"] in {"ready", "failed"}:
                    options.extend(data["ai_reviews"][profile["id"]]["suggestions"])
            elif data["enabled"]:
                guidance = list(preventive(profile, today, records))
                options.extend(guidance)
                options.extend(routine_follow_ups(profile, today, records, guidance))
            linked = {entry["suggestion_id"] for entry in records}
            services = {
                (entry["category"], words(entry["service"]))
                for entry in records
                if entry["service"]
            }
            names = {words(profile["name"]), words(profile["alias"])}
            last_vaccine = next(
                (entry["id"] for entry in records if entry["category"] == "vaccination"), None
            )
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
                        and (
                            "milestone" not in item
                            or any(
                                name
                                and vaccination_age(
                                    f" {words(event['title'])} ".replace(f" {name} ", " ", 1)
                                )
                                == item["milestone"]
                                for name in names
                            )
                        )
                    ),
                    None,
                )
                if match and item["key"].startswith("ai:child-immunisation:"):
                    continue
                recent = item.get(
                    "recent_care", last_vaccine if item["category"] == "vaccination" else None
                )
                suggestions.append(
                    {
                        "id": key,
                        "title": item["title"],
                        "reason": item["reason"],
                        "source": item["source"],
                        "source_url": item["source_url"],
                        **({"ai": True} if item["key"].startswith("ai:") else {}),
                        "due_on": due,
                        "match": {"title": match["title"], "day": match["day"]} if match else None,
                        "can_book": bool(
                            item["category"]
                            and item["category"] != "parasite"
                            or item["key"].startswith("test:")
                        ),
                        "appointment_title": (
                            item["title"]
                            .removeprefix("Follow up on ")
                            .removeprefix("Confirm timing for ")
                            if item["key"].startswith("test:")
                            else item.get(
                                "service", ROUTINE_LABELS.get(item["category"], item["title"])
                            )
                        ),
                        **(
                            {"medication_id": item["medication_id"]}
                            if "medication_id" in item
                            else {}
                        ),
                        **({"category": item["category"]} if item["category"] else {}),
                        **({"recent_care": recent} if recent else {}),
                        **({"service": item["service"]} if "service" in item else {}),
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
            care_appointments = []
            for event_id, detail in profile.get("care_appointments", {}).items():
                event = db.get(PlannerEvent, event_id)
                chat = db.get(Conversation, event.conversation_id) if event else None
                if chat and chat.owner_id == tenant.user_id and chat.household_id == tenant.id:
                    care_appointments.append({**self.planner.event_summary(event, chat), **detail})
            profiles.append(
                {
                    **profile,
                    "age_group": None if age is None else ("child" if age < 18 else "adult"),
                    "revision": profile.get("revision", 0),
                    "tests": profile.get("tests", []),
                    "routine_care": records,
                    "country_name": country_name(profile["country"]),
                    "region_name": region_name(profile["country"], profile["region"]),
                    "medications": [
                        {**medication, "plan": medication_plan(medication)}
                        for medication in profile["medications"]
                    ],
                    "medication_tasks": medication_tasks,
                    "appointments": sorted(
                        care_appointments, key=lambda event: (event["day"], event["time"] or "")
                    ),
                    "suggestions": suggestions,
                    "ai_suggestions": ai_view,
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
            value["care_appointments"] = previous.get("care_appointments", {})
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
        self.validate_routine_details(tenant, profile, body)
        if body.suggestion_id:
            suggestion = next(
                (item for item in suggestions if item["id"] == body.suggestion_id), None
            )
            if not suggestion or suggestion.get("category") != body.category:
                raise ApplicationError(
                    409, "This care suggestion has changed. Reopen it to log care."
                )
        self.reconcile_routine(db, tenant, profile, entry, body)
        records.append(entry)
        return True

    def validate_routine_details(self, tenant, profile, body):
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

    def change_routine(self, tenant, profile_id, record_id, revision, details=None):
        with self.sessions.begin() as db:
            account_lock(db, tenant)
            row, data, vault, scope = self.load(db, tenant)
            profile = self.find_profile(data, profile_id)
            entry = self.find_routine(profile, record_id)
            if entry.get("revision", 0) != revision:
                raise ApplicationError(409, "This care entry changed. Refresh Care and reopen it.")
            if details is None:
                self.remove_routine_entry(db, tenant, profile, entry)
            else:
                self.validate_routine_details(tenant, profile, details)
                plan = entry.get("follow_up")
                pending_dose = plan and plan["kind"] == "dose" and details.category != "parasite"
                into_dose = (plan or entry.get("appointment_id")) and details.category == "parasite"
                if pending_dose or (into_dose and (not plan or plan["kind"] != "dose")):
                    raise ApplicationError(
                        422, "The linked follow-up requires the current care type."
                    )
                if details.category != entry["category"]:
                    entry["suggestion_id"] = None
                entry.update(details.model_dump(mode="json", exclude={"expected_revision"}))
                entry["revision"] = revision + 1
            profile["revision"] = profile.get("revision", 0) + 1
            self.save(db, tenant, row, data, vault, scope)
            return self.board(db, tenant, data)

    def remove_routine_entry(self, db, tenant, profile, entry):
        if plan := entry.get("follow_up"):
            task, task_list, chat = self.planner.get_task(db, tenant, plan["task_id"], True)
            if task.status == "open":
                self.planner.finish_task(db, tenant, task, task_list, chat, "cancelled")
        for detail in profile.get("care_appointments", {}).values():
            if detail.get("record_id") == entry["id"]:
                detail["record_id"] = None
            if detail.get("completion_record_id") == entry["id"]:
                detail.pop("completion_record_id")
                detail.pop("completed_on", None)
        for record in profile["routine_care"]:
            if record.get("follow_up_completed") == entry["id"]:
                record.pop("follow_up_completed")
                record["revision"] = record.get("revision", 0) + 1
        profile["routine_care"].remove(entry)

    def reconcile_routine(self, db, tenant, profile, entry, body):
        stamp = entry["completed_on"] or entry["completed_month"]
        if body.completes_record_id and body.completes_appointment_id:
            raise ApplicationError(422, "Choose one follow-up to complete.")
        if body.completes_appointment_id:
            detail = profile.get("care_appointments", {}).get(str(body.completes_appointment_id))
            if detail is None:
                raise ApplicationError(404, "Care appointment not found.")
            if detail.get("completed_on") or detail["category"] != entry["category"]:
                raise ApplicationError(409, "This appointment cannot be completed by this entry.")
            detail["completed_on"] = stamp or self.today(tenant).isoformat()
            detail["completion_record_id"] = entry["id"]
            return
        service = words(entry["service"])
        if not body.completes_record_id and service and entry["completed_on"]:
            matching_events = []
            for event_id, detail in profile.get("care_appointments", {}).items():
                if detail.get("completed_on") or detail["category"] != entry["category"]:
                    continue
                event = db.get(PlannerEvent, event_id)
                if not event or event.day.isoformat() != entry["completed_on"]:
                    continue
                summary = self.planner.event_summary(
                    event, db.get(Conversation, event.conversation_id)
                )
                if words(summary["title"]) == service:
                    matching_events.append(detail)
            if len(matching_events) == 1:
                matching_events[0]["completed_on"] = entry["completed_on"]
                matching_events[0]["completion_record_id"] = entry["id"]
                return
        if body.completes_record_id:
            matched = self.find_routine(profile, body.completes_record_id)
            if (
                matched["category"] != entry["category"]
                or matched.get("follow_up_completed")
                or matched.get("appointment_id")
                or not matched.get("follow_up")
            ):
                raise ApplicationError(409, "This record cannot complete the selected follow-up.")
            if stamp and stamp < (matched["completed_on"] or matched["completed_month"] or ""):
                raise ApplicationError(422, "Completed care must follow the previous visit.")
        else:
            matching = [
                item
                for item in routine_history(profile)
                if service
                and entry["completed_on"]
                and item["category"] == entry["category"]
                and service == words(item["service"])
                and not item.get("follow_up_completed")
                and not item.get("appointment_id")
                and item.get("follow_up")
                and (item["completed_on"] or item["completed_month"])
                and entry["completed_on"] > (item["completed_on"] or item["completed_month"])
                and (task := db.get(PlannerTask, item["follow_up"]["task_id"])) is not None
                and task.status == "open"
            ]
            if len(matching) != 1:
                return
            (matched,) = matching
        self.finish_follow_up(db, tenant, matched)
        matched["follow_up_completed"] = entry["id"]
        matched["revision"] = matched.get("revision", 0) + 1

    def add_routine(self, tenant, profile_id, body):
        return self.save_routine(tenant, profile_id, body)

    def save_routine(self, tenant, profile_id, body, *, booking=None, receipt=False):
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
            changed = self.record_routine(db, tenant, profile, body, suggestions)
            if booking:
                entry = self.find_routine(profile, body.id)
                if not changed and not self.same_follow_up(entry, booking):
                    raise ApplicationError(409, "This request ID has already been used.")
                self.record_follow_up(db, tenant, profile, entry, booking)
            if changed:
                profile["revision"] = profile.get("revision", 0) + 1
                self.save(db, tenant, row, data, vault, scope)
            if receipt:
                follow_up = {}
                if booking:
                    plan = entry["follow_up"]
                    schedules = self.planner.reminders(db, plan["task_id"])
                    follow_up["booking_follow_up"] = {
                        "status": "booking_required",
                        "task_id": plan["task_id"],
                        "due_on": plan["due_on"],
                        "reminder_at": as_utc(schedules[0].first_at)
                        .astimezone(ZoneInfo(schedules[0].timezone))
                        .isoformat()
                        if schedules
                        else None,
                    }
                return {
                    "profile": {"id": profile["id"], "name": profile["name"]},
                    "record": body.model_dump(mode="json"),
                    "care_url": self.settings.public_origin.rstrip("/") + "/?view=care",
                    **follow_up,
                }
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
