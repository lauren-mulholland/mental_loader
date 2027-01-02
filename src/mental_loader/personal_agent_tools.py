"""App operations exposed by the expanded personal OAuth grant."""

from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from mental_loader.application import ApplicationError
from mental_loader.care import ProfileRef
from mental_loader.holidays import HolidayPreferences
from mental_loader.mcp_interface import care_tools, planner_tools, tools_for
from mental_loader.meals import (
    CookedQuery,
    Draft,
    PantryBulkUpsert,
    PantryName,
    PantryQuery,
    PantryRunningLow,
    PantryUpsert,
    RecipeRef,
)
from mental_loader.permissions import visible_assistant_conversations
from mental_loader.planner import (
    Input,
    ListInput,
    ReminderAction,
    Schedule,
    StepInput,
    TaskAction,
    TaskInput,
)
from mental_loader.planning import (
    BirthdayDate,
    BirthdayProgress,
    ManualBirthdayInput,
    PersonInput,
    RemoveIdeaInput,
    Scope,
)
from mental_loader.storage import Conversation, Message

PANTRY_CONTEXT = (
    "The pantry records ingredients the household keeps, jar sizes, and low-stock flags. "
    "It tracks no exact quantities. Use jar size only for rough recipe estimates. "
    "The separate backup pantry can hold extra stock, so jar size never caps availability."
)


class TaskStatusInput(TaskAction):
    task_id: UUID
    legacy: bool = False


class TaskChecklistInput(StepInput):
    task_id: UUID


class TaskReminderInput(Schedule):
    task_id: UUID
    reminder_id: UUID | None = None


class TaskReminderAction(ReminderAction):
    task_id: UUID
    reminder_id: UUID


class LegacyReminderAction(ReminderAction):
    task_id: UUID


class PersonalTaskInput(TaskInput):
    private: bool = True


class AddBirthdayInput(ManualBirthdayInput):
    birthday_id: UUID


class BirthdayDateInput(BirthdayDate):
    birthday_id: UUID


class BirthdayProgressInput(BirthdayProgress):
    birthday_id: UUID


class Page(Input):
    offset: int = Field(default=0, ge=0, le=2_147_483_547)


class ConversationPage(Page):
    conversation_id: UUID


class PersonalAgentTools:
    def __init__(
        self, sessions, planner, care, appointments, planning, holidays, settings_status, meals
    ):
        self.sessions = sessions
        self.planner = planner
        self.care = care
        self.appointments = appointments
        self.planning = planning
        self.holidays = holidays
        self.settings_status = settings_status
        self.meals = meals

    def for_scopes(self, scopes, *, muse):
        tools = {}
        if scopes & {"planner", "planner_manage"}:
            tools.update(planner_tools(self.planner))
        if "planner_manage" in scopes:
            tools.update(self.planner_management(scopes))
        if "care" in scopes:
            tools.update(care_tools(self.care, self.appointments))
            if muse:
                tools["get_care_profile"] = (
                    ProfileRef,
                    self.care_profile,
                    "Read a private Care profile and its history.",
                )
        if "events" in scopes:
            tools.update(self.event_management())
        if "pantry" in scopes:
            tools["list_pantry_items"] = (
                PantryQuery,
                self.meals.list_pantry_items,
                f"List pantry items by category and name, with optional filters. {PANTRY_CONTEXT}",
            )
        if "pantry_write" in scopes:
            tools.update(self.pantry_writes())
        if "meals" in scopes:
            tools.update(
                {
                    "get_meal_planning_context": (
                        Input,
                        lambda tenant, _: self.meals.context(tenant, pantry_details=False),
                        "Read the household pantry, shopping days and places, diet, office days, "
                        "quick-meal preferences, recent purchases, and the plan Markdown format.",
                    ),
                    "list_most_cooked_recipes": (
                        CookedQuery,
                        self.meals.most_cooked,
                        "Find recipes actually cooked, with counts and last-cooked dates.",
                    ),
                    "get_meal_plan_recipe": (
                        RecipeRef,
                        self.meals.recipe,
                        "Read ingredients, method and source for a recipe in an accepted plan.",
                    ),
                    "submit_meal_plan_draft": (
                        Draft,
                        self.meals.draft,
                        "Submit dated Markdown and optional photos, and return a review link. "
                        "This does not accept the plan or send groceries.",
                    ),
                }
            )
        if "assistant" in scopes:
            tools.update(
                {
                    "list_assistant_conversations": (
                        Page,
                        self.conversations,
                        "List accessible chats.",
                    ),
                    "read_assistant_messages": (
                        ConversationPage,
                        self.messages,
                        "Read messages in a visible chat, in pages.",
                    ),
                }
            )
        if "settings" in scopes:
            tools["get_app_settings_status"] = (
                Input,
                self.settings_status,
                "Read household and connected integration status.",
            )
        return tools

    def pantry_writes(self):
        return {
            "upsert_pantry_item": (
                PantryUpsert,
                self.meals.upsert_pantry_item,
                "Create a pantry item or update supplied fields on a case-insensitive name match. "
                + PANTRY_CONTEXT,
            ),
            "bulk_upsert_pantry_items": (
                PantryBulkUpsert,
                self.meals.bulk_upsert_pantry_items,
                "Import or re-audit pantry items in one transaction. Items match by name "
                "case-insensitively, and retries do not create duplicates. " + PANTRY_CONTEXT,
            ),
            "set_pantry_running_low": (
                PantryRunningLow,
                self.meals.set_pantry_running_low,
                "Set the low-stock flag on an existing pantry item and timestamp the check. "
                + PANTRY_CONTEXT,
            ),
            "delete_pantry_item": (
                PantryName,
                self.meals.delete_pantry_item,
                "Delete an existing pantry item by case-insensitive name. " + PANTRY_CONTEXT,
            ),
        }

    def planner_management(self, scopes):
        planner = self.planner
        allow_care = "care" in scopes

        def save_task(tenant, body):
            if (body.profile_id or body.care_suggestion_id) and not allow_care:
                raise ApplicationError(403, "Care permission is required to link a Care profile.")
            return planner.create_or_edit(tenant, body)

        def task_status(tenant, body):
            if body.legacy:
                return planner.legacy_action(
                    tenant, body.task_id, body, allow_events="events" in scopes
                )
            return planner.status(tenant, body.task_id, body, allow_care=allow_care)

        return {
            "read_planner_board": (
                Input,
                lambda tenant, _: {**planner.read(tenant), "legacy_tasks": planner.tasks(tenant)},
                "Read visible Planner lists, tasks, reminders and saved events.",
            ),
            "save_planner_list": (ListInput, planner.save_list, "Create or update a Planner list."),
            "save_planner_task": (
                PersonalTaskInput,
                save_task,
                "Create or edit a task. Reuse the task UUID on retry. "
                "Use private=false only when sharing is requested.",
            ),
            "set_planner_task_status": (
                TaskStatusInput,
                task_status,
                "Complete or cancel a Planner task. Set legacy for tasks from legacy_tasks.",
            ),
            "save_planner_checklist_item": (
                TaskChecklistInput,
                lambda tenant, body: planner.step(tenant, body.task_id, body),
                "Add or update a checklist item on a Planner task.",
            ),
            "save_planner_reminder": (
                TaskReminderInput,
                lambda tenant, body: planner.save_reminder(
                    tenant, body.task_id, body, body.reminder_id
                ),
                "Schedule or update a task reminder. Use a stable ID for a new schedule.",
            ),
            "change_planner_reminder": (
                TaskReminderAction,
                lambda tenant, body: planner.reminder_action(
                    tenant, body.task_id, body.reminder_id, body
                ),
                "Snooze, dismiss, or stop a task reminder.",
            ),
            "change_legacy_planner_reminder": (
                LegacyReminderAction,
                lambda tenant, body: planner.legacy_action(tenant, body.task_id, body),
                "Snooze or dismiss a reminder for a task from legacy_tasks.",
            ),
        }

    def event_management(self):
        planning = self.planning

        def add_birthday(tenant, body):
            birthday = ManualBirthdayInput.model_validate(body.model_dump(exclude={"birthday_id"}))
            return planning.add_birthday(tenant, str(body.birthday_id), birthday)

        return {
            **tools_for(planning),
            "list_event_conversations": (
                Page,
                self.conversations,
                "Find accessible conversation IDs for Events plans.",
            ),
            "read_events": (
                Scope,
                self.events,
                "Read people, birthdays, gifts, and holiday plans.",
            ),
            "add_event_person": (PersonInput, planning.add_person, "Add a person to Events."),
            "save_event_birthday": (
                AddBirthdayInput,
                add_birthday,
                "Add a birthday. Reuse the birthday UUID on retry.",
            ),
            "set_event_birthday_date": (
                BirthdayDateInput,
                lambda tenant, body: planning.save_date(tenant, str(body.birthday_id), body),
                "Update an existing birthday date.",
            ),
            "set_event_gift_progress": (
                BirthdayProgressInput,
                lambda tenant, body: planning.save_progress(tenant, str(body.birthday_id), body),
                "Update the progress and preferences for a birthday gift.",
            ),
            "remove_gift_idea": (RemoveIdeaInput, planning.remove_idea, "Remove a gift idea."),
            "save_holiday_plans": (
                HolidayPreferences,
                self.holidays.save_preferences,
                "Update plans for holidays.",
            ),
        }

    def events(self, tenant, body):
        return {
            **self.planning.read(tenant, body),
            "holidays": self.holidays.get_preferences(tenant, body),
        }

    def care_profile(self, tenant, body):
        for profile in self.care.read(tenant)["profiles"]:
            if profile["id"] == str(body.profile_id):
                return {"profile": profile}
        raise ApplicationError(404, "Care profile not found.")

    def conversations(self, tenant, body):
        with self.sessions() as db:
            rows = (
                db.execute(
                    select(Conversation.id, Conversation.created_at, Conversation.visibility)
                    .where(visible_assistant_conversations(tenant.id, tenant.user_id))
                    .order_by(Conversation.created_at.desc(), Conversation.id)
                    .offset(body.offset)
                    .limit(101)
                )
                .mappings()
                .all()
            )
            return page_result("conversations", rows, body.offset)

    def messages(self, tenant, body):
        conversation_id = str(body.conversation_id)
        with self.sessions() as db:
            visible = db.scalar(
                select(Conversation.id).where(
                    Conversation.id == conversation_id,
                    visible_assistant_conversations(tenant.id, tenant.user_id),
                )
            )
            if not visible:
                raise ApplicationError(404, "Conversation not found.")
            rows = (
                db.execute(
                    select(Message.id, Message.role, Message.content, Message.created_at)
                    .where(
                        Message.household_id == tenant.id,
                        Message.conversation_id == conversation_id,
                    )
                    .order_by(Message.created_at, Message.id)
                    .offset(body.offset)
                    .limit(101)
                )
                .mappings()
                .all()
            )
            return page_result("messages", rows, body.offset)


def page_result(name, rows, offset):
    return {
        name: [dict(row) for row in rows[:100]],
        "next_offset": offset + 100 if len(rows) > 100 else None,
    }
