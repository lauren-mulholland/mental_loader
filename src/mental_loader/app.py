import asyncio
import base64
import secrets
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from mental_loader.accounts import (
    Principal,
    enrolled,
    hash_password,
    recovery_code,
    remove_member,
    revoke_account_access,
    rotate_credentials,
    verify_password,
)
from mental_loader.agents import build_agent
from mental_loader.anylist_mcp import AnyListMCP
from mental_loader.application import ApplicationError, HouseholdOperations, ReminderInput
from mental_loader.appointments import (
    Appointments,
    CalendarSelection,
    CalendarsSelection,
    FollowUpAction,
    account_lock,
    clear_source,
    private_conversation,
)
from mental_loader.birthday_notifications import BirthdayNotifications, HeadsUpInput
from mental_loader.birthday_sync import BirthdaySync, SyncInput
from mental_loader.birthdays import BirthdayInput
from mental_loader.care import (
    Care,
    CareAppointment,
    CareDecision,
    CareFollowUp,
    CareSetting,
    Profile,
    RoutineCare,
    RoutineEdit,
)
from mental_loader.care_ai import ReviewSetting
from mental_loader.care_locations import countries, country_name, regions
from mental_loader.care_mcp_access import authenticate as authenticate_personal_mcp
from mental_loader.care_mcp_access import is_care_conversation, lock_conversation, runtime_allowed
from mental_loader.codex_oauth import (
    AUTHORIZATION_LIFETIME,
    CONSENT_COOKIE,
    CONSENT_PATH,
    MCP_PATH,
    OAUTH_PATH,
    POPPY_DISCOVERY,
    RESOURCE_METADATA,
    ROOT_RESOURCE_METADATA,
    CodexOAuth,
    Consent,
    OAuthError,
    Registration,
)
from mental_loader.config import Settings
from mental_loader.holidays import HolidayPreferences, Holidays
from mental_loader.mcp_interface import care_tools, planner_tools, tools_for
from mental_loader.mcp_interface import dispatch as dispatch_mcp
from mental_loader.mcp_scopes import PUBLIC_SCOPE_REQUEST
from mental_loader.meals import (
    Accept,
    Draft,
    GroceryChoice,
    Meals,
    Outcome,
    PantryItem,
    Preferences,
    Purchased,
    RecipeRef,
    TripReview,
)
from mental_loader.permissions import visible_assistant_conversations, visible_conversations
from mental_loader.personal_agent_tools import PersonalAgentTools
from mental_loader.planner import (
    EventInput,
    ListInput,
    Planner,
    ReminderAction,
    Schedule,
    StepInput,
    TaskAction,
    TaskInput,
)
from mental_loader.planning import (
    ApplyInput,
    BirthdayDate,
    BirthdayProgress,
    BulkInput,
    IdeaInput,
    ManualBirthdayInput,
    PeopleInput,
    PersonInput,
    PreviewInput,
    RemoveIdeaInput,
    Scope,
)
from mental_loader.push import validate_endpoint
from mental_loader.security import BodyLimit, rate_limit, request_body_limit, validate_hosted
from mental_loader.storage import (
    AccountSession,
    AIUsage,
    Conversation,
    ConversationParticipant,
    Household,
    HouseholdCreation,
    HouseholdInvitation,
    IntegrationConnection,
    LoginSession,
    Membership,
    Message,
    PushSubscription,
    Run,
    RuntimeBinding,
    User,
    database,
    digest,
    now,
)
from mental_loader.worker import (
    deliver_pending,
    enqueue_due,
    process_run,
    recover_runs,
)

STATIC = Path(__file__).parent / "static"
MCP_PATHS = {"/mcp", "/mcp/care", "/mcp/planner", MCP_PATH}
MEAL_UPLOAD_PATHS = {"/api/meals/drafts", MCP_PATH}
OAUTH_CLIENT_POSTS = {OAUTH_PATH + path for path in ("/register", "/token", "/revoke")}
CONSENT_COOKIE_PATH = "/api/codex"


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_code: str = Field(min_length=32, max_length=128)
    household_id: UUID | None = None


class RecoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recovery_code: str = Field(min_length=32, max_length=128)


EmailAddress = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"),
]


class PasswordLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailAddress
    password: str = Field(min_length=1, max_length=256)
    household_id: UUID | None = None


class PasswordSetup(LoginInput):
    email: EmailAddress
    password: str = Field(min_length=15, max_length=256)


class PasswordReset(RecoveryInput):
    email: EmailAddress
    password: str = Field(min_length=15, max_length=256)


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Signup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    email: EmailAddress
    password: str = Field(min_length=15, max_length=256)


class HouseholdSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    household_id: UUID


class HouseholdCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    timezone: str = Field(max_length=60)
    request_id: UUID

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("Choose a valid time zone") from error
        return value


class InviteEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailAddress


class InviteToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=2000)
    request_id: UUID


class ConversationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visibility: Literal["household", "private"] = "household"


class ParticipantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID


class SubscriptionInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    endpoint: str = Field(max_length=2048)
    keys: dict[str, str]

    @field_validator("endpoint")
    @classmethod
    def valid_endpoint(cls, value):
        return validate_endpoint(value)

    @field_validator("keys")
    @classmethod
    def valid_keys(cls, value):
        for name, size in (("p256dh", 65), ("auth", 16)):
            raw = value.get(name, "")
            if len(raw) > 200:
                raise ValueError("Invalid subscription key")
            try:
                decoded = base64.b64decode(
                    raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True
                )
            except ValueError as error:
                raise ValueError("Invalid subscription key") from error
            if len(decoded) != size or (name == "p256dh" and decoded[0] != 4):
                raise ValueError("Invalid subscription key")
        return {key: value[key] for key in ("p256dh", "auth")}


def as_utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def create_app(settings=None, start_worker=True):
    settings = settings or Settings()
    validate_hosted(settings)
    engine, sessions = database(settings.database_url)
    agent = build_agent(sessions, settings)
    operations = HouseholdOperations(sessions)
    planning = BirthdaySync(sessions, settings)
    birthday_notifications = BirthdayNotifications(sessions)
    holidays = Holidays(sessions)

    async def worker():
        while True:
            try:
                await asyncio.to_thread(process_run, sessions, agent)
            except Exception:
                # No request text, subscriptions, credentials or model errors in logs.
                import logging

                logging.getLogger(__name__).warning("Worker tick failed; retrying in 2 seconds")
            await asyncio.sleep(2)

    async def review_worker():
        while True:
            try:
                await asyncio.to_thread(care.reviews.process)
            except Exception:
                import logging

                logging.getLogger(__name__).warning("Care review worker tick failed")
            await asyncio.sleep(2)

    @asynccontextmanager
    async def lifespan(app):
        tasks = []
        if start_worker:
            recover_runs(sessions)
            tasks.append(asyncio.create_task(worker()))
            if care.reviews.provider:
                tasks.append(asyncio.create_task(review_worker()))
        yield
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        engine.dispose()

    app = FastAPI(title="Mental Loader feasibility", lifespan=lifespan)
    app.add_middleware(BodyLimit, larger_paths=MEAL_UPLOAD_PATHS)
    app.state.sessions = sessions
    app.state.agent = agent
    appointments = Appointments(sessions, settings)
    care = Care(sessions, settings)
    app.state.care = care
    planner = Planner(sessions, settings, care, appointments)
    meals = Meals(sessions, AnyListMCP(settings), settings.public_origin)
    app.state.meals = meals
    codex = CodexOAuth(sessions, settings)

    def agent_settings_status(tenant, _):
        status = {
            "household": {"name": tenant.name, "timezone": tenant.timezone, "role": tenant.role},
            "connected_integrations": integration_list(tenant)["connected"],
        }
        if tenant.role == "owner":
            status["members"] = members(tenant)
        return status

    agent_tools = PersonalAgentTools(
        sessions, planner, care, appointments, planning, holidays, agent_settings_status, meals
    )
    care.planner = planner
    appointments.planner = planner
    care.migrate_routine_follow_ups()

    @app.get("/healthz")
    def readiness():
        from sqlalchemy import text

        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"ok": True}

    @app.middleware("http")
    async def headers(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            # Required on every browser mutation, including login/logout.
            tool_request = (
                request.url.path.startswith("/api/tool/")
                or request.url.path in MCP_PATHS | OAUTH_CLIENT_POSTS
            )
            if not tool_request and request.headers.get("origin") != settings.public_origin.rstrip(
                "/"
            ):
                return Response(status_code=403, content="Origin not allowed")
            try:
                length = int(request.headers.get("content-length", "0"))
            except ValueError:
                return Response(status_code=400)
            if length < 0:
                return Response(status_code=400)
            if length > request_body_limit(request.url.path, MEAL_UPLOAD_PATHS):
                return Response(status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'"
        )
        if request.url.path.startswith(
            ("/api/", OAUTH_PATH + "/")
        ) or request.url.path in MCP_PATHS | {CONSENT_PATH}:
            response.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith(("/api/codex/", OAUTH_PATH + "/")):
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(ApplicationError)
    async def application_error(request, error):
        return JSONResponse(status_code=error.status_code, content={"detail": error.detail})

    @app.exception_handler(OAuthError)
    async def oauth_error(request, error):
        if request.url.path == OAUTH_PATH + "/authorize":
            return HTMLResponse(
                "<h1>Couldn’t connect your agent</h1>"
                "<p>Return to your MCP client and start authentication again.</p>",
                status_code=400,
            )
        return JSONResponse(
            status_code=400,
            content={"error": error.code, "error_description": error.description},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        if request.url.path in {
            "/api/login",
            "/api/login/options",
            "/api/account/password",
            "/api/account/recover",
            "/api/account/rotate",
            "/api/signup",
            "/api/invitations/preview",
            "/api/invitations/accept",
        }:
            return JSONResponse(status_code=422, content={"detail": "Check the sign-in details."})
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(IntegrityError)
    async def integrity_conflict(request, error):
        return JSONResponse(
            status_code=409,
            content={
                "detail": "Data changed while saving. Refresh and try again.",
            },
        )

    def browser_session(db, request):
        token = request.cookies.get("ml_session", "")
        if not token:
            raise HTTPException(401, "Sign in to your account")
        hashed = digest(token)
        login = db.get(LoginSession, hashed) or db.get(AccountSession, hashed)
        if login is None or as_utc(login.expires_at) <= now():
            raise HTTPException(401, "Sign in to your account")
        return login

    def account_session(db, request):
        login = browser_session(db, request)
        if login.user_id is None:
            raise HTTPException(403, "Personal sign-in required")
        return login

    def clear_browser_session(db, request, *, replace=None):
        if replace is not None:
            model = type(replace)
            removed = db.execute(
                delete(model)
                .where(model.token_hash == replace.token_hash, model.expires_at > now())
                .execution_options(synchronize_session="fetch")
            )
            if not removed.rowcount:
                raise HTTPException(401, "Sign in to your account")
        else:
            previous = request.cookies.get("ml_session", "")
            if previous:
                for model in (LoginSession, AccountSession):
                    db.execute(delete(model).where(model.token_hash == digest(previous)))
        device = request.cookies.get("ml_device", "")
        if device:
            db.execute(
                delete(PushSubscription).where(PushSubscription.device_hash == digest(device))
            )

    def start_session(db, request, response, user_id, household_id=None, *, replace=None):
        clear_browser_session(db, request, replace=replace)
        device = request.cookies.get("ml_device", "")
        if not (32 <= len(device) <= 128):
            device = secrets.token_urlsafe(32)
        token = secrets.token_urlsafe(32)
        fields = dict(
            token_hash=digest(token), user_id=user_id, expires_at=now() + timedelta(days=7)
        )
        if household_id is None:
            db.add(AccountSession(**fields))
        else:
            db.add(LoginSession(**fields, household_id=household_id))
        for name, value, age in (("ml_session", token, 604800), ("ml_device", device, 31536000)):
            response.set_cookie(
                name,
                value,
                httponly=True,
                secure=settings.cookie_secure,
                samesite="lax",
                max_age=age,
            )

    def household(request: Request):
        with sessions() as db:
            login = browser_session(db, request)
            if isinstance(login, AccountSession):
                raise HTTPException(403, "Choose a household first")
            displayed_household = request.headers.get("X-Mental-Loader-Household")
            if displayed_household and displayed_household != login.household_id:
                raise HTTPException(
                    409,
                    "The active household changed in another tab.",
                    headers={"X-Mental-Loader-Reload": "1"},
                )
            tenant = db.get(Household, login.household_id)
            if login.user_id:
                membership = db.get(Membership, (login.household_id, login.user_id))
                if membership is None:
                    raise HTTPException(401, "Household membership is no longer active")
                return Principal(tenant, login.user_id, membership.role)
            if not settings.allow_legacy_login or enrolled(db, tenant.id):
                raise HTTPException(401, "Sign in with your personal access code")
            return Principal(tenant, None, "legacy")

    def personal(tenant=Depends(household)):
        if tenant.user_id is None:
            raise HTTPException(403, "Personal sign-in required")
        return tenant

    def quota(key, capacity, seconds=60):
        if not rate_limit(sessions, key, capacity, seconds):
            raise HTTPException(
                429,
                "Too many requests. Please try again later.",
                headers={"Retry-After": str(seconds)},
            )

    def conversation_for(db, household_id, conversation_id, user_id=None):
        conversation = db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, visible_conversations(household_id, user_id)
            )
        )
        if not conversation:
            raise HTTPException(404, "Conversation not found")
        return conversation

    def tool_household(request: Request):
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            raise HTTPException(401, "Household tool credential required")
        quota(f"tool-auth:{request.client.host}", 240)
        with sessions() as db:
            binding = db.scalar(
                select(RuntimeBinding).where(
                    RuntimeBinding.tool_hash == digest(authorization.removeprefix("Bearer "))
                )
            )
            if binding:
                from mental_loader.permissions import can_access

                tenant = db.get(Household, binding.household_id)
                user_id = None
                if binding.conversation_id:
                    conversation = db.get(Conversation, binding.conversation_id)
                    user_id = conversation.owner_id
                    if not can_access(db, tenant.id, conversation.id, user_id):
                        raise HTTPException(401, "Runtime creator no longer has access")
                return Principal(tenant, user_id, "runtime", binding.conversation_id, True)
            if settings.hosted_mode:
                if settings.paas_personal_runtime and secrets.compare_digest(
                    authorization.removeprefix("Bearer "), settings.hermes_tool_token
                ):
                    tenant = db.get(Household, settings.hermes_household_id)
                    if tenant and enrolled(db, tenant.id):
                        return Principal(tenant, None, "runtime", None, True)
                raise HTTPException(401, "Scoped runtime credential required")
            tenant = db.scalar(
                select(Household).where(
                    Household.access_hash == digest(authorization.removeprefix("Bearer "))
                )
            )
            if tenant is None:
                raise HTTPException(401, "Invalid household tool credential")
            return Principal(tenant, None, "legacy-tool")

    @app.get("/api/tool/clock")
    def tool_clock(tenant=Depends(tool_household)):
        return {"utc": now().isoformat(), "timezone": tenant.timezone}

    @app.post("/api/tool/dispatch-reminders")
    def dispatch_reminders(tenant=Depends(tool_household)):
        # Hermes cron owns timing. This endpoint performs one deterministic action;
        # it is not a second scheduler and cannot dispatch another household's records.
        if tenant.conversation_id:
            raise HTTPException(403, "Private runtimes cannot dispatch household jobs")
        planning.roll_birthdays(tenant)
        enqueue_due(
            sessions,
            household_id=tenant.id,
            allow_legacy=not settings.hosted_mode,
            suggest_gifts=settings.ai_enabled,
            planner=planner,
        )
        if settings.vapid_public_key:
            deliver_pending(sessions, settings, household_id=tenant.id, planner=planner)
        holidays.roll_forward(tenant)
        due_scope = planning.due(tenant.id)
        if due_scope:
            planning.run(tenant, Scope(conversation_id=due_scope))
        appointments.refresh_due_account(tenant.household)
        return {"ok": True}

    @app.get("/api/tool/tasks")
    def tool_tasks(tenant=Depends(tool_household)):
        return operations.tasks(tenant)

    @app.post("/api/tool/reminders")
    def tool_remind(body: ReminderInput, tenant=Depends(tool_household)):
        return operations.remind(tenant, body)

    def action_principal(request):
        if request.url.path.startswith("/api/tool/"):
            return tool_household(request)
        return household(request)

    @app.get("/api/birthdays")
    @app.get("/api/tool/birthdays")
    def birthday_list(request: Request):
        tenant = action_principal(request)
        return operations.birthdays(tenant)

    @app.put("/api/birthdays/{birthday_id}")
    @app.put("/api/tool/birthdays/{birthday_id}")
    def birthday_save(birthday_id: UUID, body: BirthdayInput, request: Request):
        return operations.save_birthday(action_principal(request), str(birthday_id), body)

    def mcp_request(request):
        origin = request.headers.get("origin")
        if origin and origin != settings.public_origin.rstrip("/"):
            raise HTTPException(403, "Origin not allowed")
        return request.method == "POST"

    @app.api_route("/mcp", methods=["POST", "GET", "DELETE"])
    def application_mcp(
        request: Request, payload: object = Body(default=None), tenant=Depends(tool_household)
    ):
        if not mcp_request(request):
            return Response(status_code=405, headers={"Allow": "POST"})
        tools = tools_for(planning)
        with sessions() as db:
            if runtime_allowed(db, tenant):
                tools.update(care_tools(care))
        return dispatch_mcp(payload, tenant, tools)

    def personal_mcp(request, payload, scope, tools):
        if not mcp_request(request):
            return Response(status_code=405, headers={"Allow": "POST"})
        authorization = request.headers.get("authorization", "")
        quota(f"{scope}-mcp-auth:{request.client.host}", 120)
        with sessions() as db:
            tenant = (
                authenticate_personal_mcp(db, authorization.removeprefix("Bearer "), scope=scope)
                if (authorization.startswith("Bearer "))
                else None
            )
        if tenant is None:
            raise HTTPException(
                401,
                f"A personal {scope.capitalize()} credential is required.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return dispatch_mcp(payload, tenant, tools)

    @app.api_route("/mcp/care", methods=["POST", "GET", "DELETE"])
    def personal_care_mcp(request: Request, payload: object = Body(default=None)):
        return personal_mcp(request, payload, "care", care_tools(care, appointments))

    @app.api_route("/mcp/planner", methods=["POST", "GET", "DELETE"])
    def personal_planner_mcp(request: Request, payload: object = Body(default=None)):
        return personal_mcp(request, payload, "planner", planner_tools(planner))

    @app.get(RESOURCE_METADATA)
    def codex_resource_metadata():
        return codex.resource_metadata()

    @app.get(POPPY_DISCOVERY)
    def poppy_discovery():
        return codex.poppy_discovery()

    @app.get(ROOT_RESOURCE_METADATA)
    def poppy_resource_metadata():
        return codex.root_resource_metadata()

    @app.get("/.well-known/oauth-authorization-server")
    def codex_authorization_metadata():
        return codex.server_metadata()

    @app.post(OAUTH_PATH + "/register", status_code=201)
    def codex_register(body: Registration, request: Request):
        quota(f"codex-register:{request.client.host}", 30)
        return codex.register(body)

    def single_oauth_params(pairs):
        params = dict(pairs)
        if len(params) != len(pairs):
            raise OAuthError("invalid_request", "Supply each parameter once.")
        return params

    @app.get(OAUTH_PATH + "/authorize")
    def codex_authorize(request: Request):
        quota(f"codex-authorize:{request.client.host}", 60)
        cookie = codex.begin(single_oauth_params(request.query_params.multi_items()))
        response = RedirectResponse(CONSENT_PATH, status_code=303)
        response.set_cookie(
            CONSENT_COOKIE,
            cookie,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path=CONSENT_COOKIE_PATH,
            max_age=AUTHORIZATION_LIFETIME,
        )
        return response

    async def oauth_form(request):
        if request.headers.get("content-type", "").split(";", 1)[0] != (
            "application/x-www-form-urlencoded"
        ):
            raise OAuthError("invalid_request", "Send form-encoded OAuth parameters.")
        try:
            pairs = parse_qsl(
                (await request.body()).decode("utf-8"),
                keep_blank_values=True,
                strict_parsing=True,
                errors="strict",
                max_num_fields=20,
            )
        except ValueError as error:
            raise OAuthError("invalid_request", "Check the OAuth parameters.") from error
        return single_oauth_params(pairs)

    @app.post(OAUTH_PATH + "/token")
    async def codex_exchange(request: Request):
        return await asyncio.to_thread(codex_token_response, request, await oauth_form(request))

    def codex_token_response(request, params):
        quota(f"codex-token:{request.client.host}", 120)
        return JSONResponse(codex.exchange(params), headers={"Pragma": "no-cache"})

    @app.post(OAUTH_PATH + "/revoke")
    async def codex_revoke(request: Request):
        return await asyncio.to_thread(codex_revoke_response, request, await oauth_form(request))

    def codex_revoke_response(request, params):
        if codex.muse is None:
            raise HTTPException(404)
        quota(f"codex-revoke:{request.client.host}", 120)
        codex.revoke(params)
        return Response(status_code=200)

    @app.get("/api/codex/authorization")
    def codex_consent_details(request: Request, tenant=Depends(personal)):
        return codex.consent_details(tenant, request.cookies.get(CONSENT_COOKIE))

    @app.post("/api/codex/authorization")
    def codex_consent(
        body: Consent, request: Request, response: Response, tenant=Depends(personal)
    ):
        location = codex.decide(tenant, request.cookies.get(CONSENT_COOKIE), body)
        response.delete_cookie(
            CONSENT_COOKIE,
            path=CONSENT_COOKIE_PATH,
            secure=settings.cookie_secure,
            httponly=True,
            samesite="lax",
        )
        return {"return_to": location}

    @app.get("/api/codex/connection")
    def codex_status(tenant=Depends(personal)):
        return codex.status(tenant)

    @app.delete("/api/codex/connection")
    def codex_disconnect(tenant=Depends(personal)):
        codex.disconnect(tenant)
        return {"ok": True}

    @app.api_route(MCP_PATH, methods=["POST", "GET", "DELETE"])
    def codex_mcp(request: Request, payload: object = Body(default=None)):
        request_is_post = mcp_request(request)
        authorization = request.headers.get("authorization", "")
        quota(f"codex-mcp:{request.client.host}", 120)
        identity = (
            codex.authenticate(authorization.removeprefix("Bearer "))
            if authorization.startswith("Bearer ")
            else None
        )
        if identity is None:
            scope = (
                "" if request.headers.get("poppy-version") else f', scope="{PUBLIC_SCOPE_REQUEST}"'
            )
            error = ', error="invalid_token"' if authorization else ""
            raise HTTPException(
                401,
                "Authenticate with Mental Loader.",
                headers={
                    "WWW-Authenticate": (
                        f'Bearer resource_metadata="{codex.origin + RESOURCE_METADATA}"'
                        f"{scope}{error}"
                    ),
                },
            )
        if not request_is_post:
            return Response(status_code=405, headers={"Allow": "POST"})
        tenant, scopes, muse = identity
        return dispatch_mcp(payload, tenant, agent_tools.for_scopes(scopes, muse=muse))

    @app.get("/api/events/{conversation_id}")
    def event_board(conversation_id: UUID, tenant=Depends(household)):
        return agent_tools.events(tenant, Scope(conversation_id=conversation_id))

    @app.put("/api/events/holidays")
    def save_holidays(body: HolidayPreferences, tenant=Depends(household)):
        return holidays.save_preferences(tenant, body)

    @app.put("/api/events/birthdays/{birthday_id}")
    def add_event_birthday(birthday_id: UUID, body: ManualBirthdayInput, tenant=Depends(household)):
        return planning.add_birthday(tenant, str(birthday_id), body)

    @app.put("/api/events/birthdays/{birthday_id}/progress")
    def birthday_progress(birthday_id: UUID, body: BirthdayProgress, tenant=Depends(household)):
        return planning.save_progress(tenant, str(birthday_id), body)

    @app.put("/api/events/birthdays/{birthday_id}/date")
    def birthday_date(birthday_id: UUID, body: BirthdayDate, tenant=Depends(household)):
        return planning.save_date(tenant, str(birthday_id), body)

    @app.get("/api/events/birthdays/{birthday_id}/heads-up")
    def birthday_heads_up(
        birthday_id: UUID,
        preview_days: Annotated[int | None, Query(ge=0, le=90)] = None,
        preview_timezone: Annotated[str | None, Query(max_length=100)] = None,
        tenant=Depends(personal),
    ):
        return birthday_notifications.preference(
            tenant, str(birthday_id), preview_days=preview_days, preview_zone=preview_timezone
        )

    @app.put("/api/events/birthdays/{birthday_id}/heads-up")
    def save_birthday_heads_up(birthday_id: UUID, body: HeadsUpInput, tenant=Depends(personal)):
        return birthday_notifications.preference(tenant, str(birthday_id), body)

    @app.post("/api/events/people")
    def add_event_person(body: PersonInput, tenant=Depends(household)):
        return planning.add_person(tenant, body)

    @app.delete("/api/events/gift-ideas")
    def remove_gift_idea(body: RemoveIdeaInput, tenant=Depends(household)):
        return planning.remove_idea(tenant, body)

    @app.put("/api/events/people")
    def change_people(body: PeopleInput, tenant=Depends(household)):
        return planning.update_people(tenant, body)

    @app.post("/api/events/gift-ideas")
    def add_gift_idea(body: IdeaInput, tenant=Depends(household)):
        return planning.save_idea(tenant, body)

    @app.get("/api/events/{conversation_id}/previews")
    def list_gift_previews(conversation_id: UUID, tenant=Depends(household)):
        return planning.previews(tenant, Scope(conversation_id=conversation_id))

    @app.post("/api/events/preview")
    def preview_gift_edit(body: BulkInput, tenant=Depends(household)):
        return planning.preview(tenant, body, assistant=False)

    @app.post("/api/events/apply")
    def apply_gift_edit(body: ApplyInput, tenant=Depends(household)):
        return planning.apply(tenant, body)

    @app.post("/api/events/undo")
    def undo_gift_edit(body: PreviewInput, tenant=Depends(household)):
        return planning.undo(tenant, body)

    @app.get("/api/events/{conversation_id}/sync")
    def calendar_sync_status(conversation_id: UUID, tenant=Depends(household)):
        return planning.status(tenant, Scope(conversation_id=conversation_id))

    @app.post("/api/events/sync/people")
    def discover_calendar_birthdays(body: Scope, tenant=Depends(personal)):
        quota(f"birthday-review:{tenant.user_id}", 6, 300)
        return planning.discover(tenant, body)

    @app.put("/api/events/sync")
    def configure_calendar_sync(body: SyncInput, tenant=Depends(personal)):
        return planning.configure(tenant, body)

    @app.post("/api/events/sync")
    def refresh_birthdays(body: Scope, tenant=Depends(personal)):
        quota(f"birthday-sync:{tenant.user_id}", 4, 300)
        return planning.run(tenant, body, force=True)

    @app.get("/health")
    def health():
        return {"status": "ok", "phase": "technical-feasibility"}

    def check_login(db, body, request, *, lock=False):
        quota(f"login-ip:{request.client.host}", 60, 600)
        if isinstance(body, PasswordLogin):
            email = body.email.lower()
            quota(f"login-email:{digest(email)}", 20, 600)
            query = select(User).where(User.email == email)
            user = db.scalar(query.with_for_update() if lock else query)
            if not verify_password(body.password, user.password_hash if user else None):
                raise HTTPException(401, "Email or password is incorrect.")
            return user, None
        code_hash = digest(body.access_code)
        if lock:
            quota(f"login-code:{code_hash}", 20, 600)
        query = select(User).where(User.access_hash == code_hash, User.password_hash.is_(None))
        user = db.scalar(query.with_for_update() if lock else query)
        if user is not None:
            return user, None
        if settings.allow_legacy_login:
            tenant = db.scalar(select(Household).where(Household.access_hash == code_hash))
            if tenant is not None and not enrolled(db, tenant.id):
                return None, tenant
        raise HTTPException(401, "Invalid access code")

    def login_households(db, user, legacy_household, household_id=None):
        if user is None:
            return [legacy_household] if household_id in (None, legacy_household.id) else []
        query = (
            select(Household)
            .join(Membership, Membership.household_id == Household.id)
            .where(Membership.user_id == user.id)
            .order_by(Household.name, Household.id)
        )
        if household_id is not None:
            query = query.where(Household.id == household_id)
        return list(db.scalars(query))

    @app.post("/api/login")
    def login(body: PasswordLogin | LoginInput, request: Request, response: Response):
        with sessions.begin() as db:
            user, legacy_household = check_login(db, body, request, lock=True)
            choices = login_households(
                db, user, legacy_household, str(body.household_id) if body.household_id else None
            )
            if not choices and (not isinstance(body, PasswordLogin) or body.household_id):
                raise HTTPException(401, "Sign-in details or household are incorrect.")
            if len(choices) > 1:
                raise HTTPException(409, "Choose a household to sign in.")
            start_session(
                db, request, response, user.id if user else None, choices[0].id if choices else None
            )
        return {"ok": True}

    @app.post("/api/login/options")
    def login_options(body: PasswordLogin | LoginInput, request: Request):
        with sessions() as db:
            user, legacy_household = check_login(db, body, request)
            choices = login_households(db, user, legacy_household)
            if not choices and not isinstance(body, PasswordLogin):
                raise HTTPException(401, "No household is available for this account.")
            return [{"id": row.id, "name": row.name} for row in choices]

    @app.post("/api/signup", status_code=201)
    def signup(body: Signup, request: Request, response: Response):
        quota(f"signup:{request.client.host}", 12, 3600)
        email = body.email.lower()
        with sessions.begin() as db:
            if db.scalar(select(User.id).where(User.email == email)):
                raise HTTPException(409, "Use a different email address or sign in.")
            user = User(
                name=body.name,
                email=email,
                password_hash=hash_password(body.password),
                access_hash=digest(secrets.token_urlsafe(32)),
            )
            db.add(user)
            db.flush()
            recovery = recovery_code(db, user)
            start_session(db, request, response, user.id)
        return {"recovery_code": recovery}

    @app.get("/api/account/session")
    def session_state(request: Request):
        with sessions() as db:
            login = browser_session(db, request)
            active = login.household_id if isinstance(login, LoginSession) else None
            if login.user_id is None:
                return {"personal": False, "active_household_id": active, "households": []}
            user = db.get(User, login.user_id)
            choices = login_households(db, user, None)
            return {
                "personal": True,
                "email": user.email,
                "active_household_id": active,
                "households": [{"id": row.id, "name": row.name} for row in choices],
            }

    @app.post("/api/account/household")
    def switch_household(body: HouseholdSwitch, request: Request, response: Response):
        with sessions.begin() as db:
            login = account_session(db, request)
            household_id = str(body.household_id)
            if db.get(Membership, (household_id, login.user_id)) is None:
                raise HTTPException(404, "Household not found")
            if isinstance(login, AccountSession) or login.household_id != household_id:
                start_session(db, request, response, login.user_id, household_id, replace=login)
        return {"id": household_id}

    @app.post("/api/households", status_code=201)
    def create_household(body: HouseholdCreate, request: Request, response: Response):
        quota(f"household-create:{request.client.host}", 15, 3600)
        request_id = str(body.request_id)
        with sessions.begin() as db:
            login = account_session(db, request)
            creation = db.get(HouseholdCreation, request_id)
            if creation is None:
                new_household = Household(
                    name=body.name,
                    timezone=body.timezone,
                    access_hash=digest(secrets.token_urlsafe(32)),
                )
                db.add(new_household)
                db.flush()
                db.add(HouseholdCreation(request_id=request_id, household_id=new_household.id))
                db.add(
                    Membership(household_id=new_household.id, user_id=login.user_id, role="owner")
                )
                db.add(Conversation(household_id=new_household.id, visibility="household"))
                db.flush()
            else:
                new_household = db.get(Household, creation.household_id)
                membership = db.get(Membership, (new_household.id, login.user_id))
                if (
                    membership is None
                    or membership.role != "owner"
                    or (new_household.name, new_household.timezone) != (body.name, body.timezone)
                ):
                    raise HTTPException(409, "This household could not be created.")
            household_id = new_household.id
            if isinstance(login, AccountSession) or login.household_id != household_id:
                start_session(db, request, response, login.user_id, household_id, replace=login)
        return {"id": household_id}

    @app.post("/api/account/password")
    def set_up_password(body: PasswordSetup, response: Response, tenant=Depends(personal)):
        quota(f"password-setup:{tenant.user_id}", 5, 3600)
        code_hash = digest(body.access_code)
        with sessions.begin() as db:
            user = db.scalar(select(User).where(User.id == tenant.user_id).with_for_update())
            if user.password_hash is not None or user.access_hash != code_hash:
                raise HTTPException(403, "Confirm your current personal access code.")
            claimed = db.execute(
                update(User)
                .where(
                    User.id == user.id, User.access_hash == code_hash, User.password_hash.is_(None)
                )
                .values(email=body.email.lower(), password_hash=hash_password(body.password))
            )
            if not claimed.rowcount:
                raise HTTPException(409, "Sign-in details changed. Sign in and try again.")
            recovery = recovery_code(db, user)
            revoke_account_access(db, user)
        response.delete_cookie("ml_session")
        return {"recovery_code": recovery}

    @app.post("/api/account/recover")
    def recover_account(body: PasswordReset | RecoveryInput, request: Request, response: Response):
        quota(f"recovery-ip:{request.client.host}", 20, 3600)
        code_hash = digest(body.recovery_code)
        quota(f"recovery-code:{code_hash}", 5, 3600)
        with sessions.begin() as db:
            query = select(User).where(User.recovery_hash == code_hash)
            if isinstance(body, PasswordReset):
                query = query.where(
                    User.email == body.email.lower(), User.password_hash.is_not(None)
                )
            else:
                query = query.where(User.password_hash.is_(None))
            user = db.scalar(query.with_for_update())
            if user is None:
                raise HTTPException(401, "The recovery details could not be verified.")
            claimed = db.execute(
                update(User)
                .where(User.id == user.id, User.recovery_hash == code_hash)
                .values(recovery_hash=None)
            )
            if not claimed.rowcount:
                raise HTTPException(401, "The recovery details could not be verified.")
            if isinstance(body, PasswordReset):
                user.password_hash = hash_password(body.password)
                result = {"recovery_code": recovery_code(db, user)}
                revoke_account_access(db, user)
            else:
                result = rotate_credentials(db, user)
        response.delete_cookie("ml_session")
        return result

    @app.post("/api/account/rotate")
    def rotate_account(body: LoginInput, response: Response, tenant=Depends(personal)):
        quota(f"rotate:{tenant.user_id}", 5, 3600)
        with sessions.begin() as db:
            user = db.scalar(select(User).where(User.id == tenant.user_id).with_for_update())
            if user.password_hash is not None or user.access_hash != digest(body.access_code):
                raise HTTPException(403, "Confirm your current personal access code")
            result = rotate_credentials(db, user)
        response.delete_cookie("ml_session")
        return result

    @app.get("/api/integrations")
    def integration_list(tenant=Depends(personal)):
        with sessions() as db:
            providers = list(
                db.scalars(
                    select(IntegrationConnection.provider).where(
                        IntegrationConnection.household_id == tenant.id,
                        IntegrationConnection.user_id == tenant.user_id,
                    )
                )
            )
            return {"connected": providers}

    @app.get("/api/appointments")
    def read_appointments(tenant=Depends(personal)):
        return appointments.read(tenant)

    @app.get("/api/care")
    def read_care(tenant=Depends(personal)):
        return care.read(tenant)

    @app.get("/api/care/locations")
    def care_locations(country: str | None = None, tenant=Depends(personal)):
        if country is None:
            return countries()
        if len(country) != 2 or not country_name(country):
            raise HTTPException(422, "Choose a guidance country.")
        return regions(country)

    @app.put("/api/care/settings")
    def set_care_settings(body: CareSetting, tenant=Depends(personal)):
        return care.set_enabled(tenant, body.enabled)

    @app.put("/api/care/profiles/{profile_id}")
    def put_care_profile(profile_id: UUID, body: Profile, tenant=Depends(personal)):
        return care.put_profile(tenant, profile_id, body)

    @app.put("/api/care/profiles/{profile_id}/ai-suggestions")
    def set_care_ai_suggestions(profile_id: UUID, body: ReviewSetting, tenant=Depends(personal)):
        return care.reviews.update(tenant, profile_id, enabled=body.enabled)

    @app.post("/api/care/profiles/{profile_id}/ai-review")
    def refresh_profile_care_ai(profile_id: UUID, tenant=Depends(personal)):
        quota(f"care-ai-review:{tenant.user_id}", 10)
        return care.reviews.update(tenant, profile_id)

    @app.post("/api/care/ai-review")
    def refresh_care_ai(tenant=Depends(personal)):
        quota(f"care-ai-review:{tenant.user_id}", 10)
        return care.reviews.update(tenant, None)

    @app.delete("/api/care/profiles/{profile_id}")
    def delete_care_profile(profile_id: UUID, tenant=Depends(personal)):
        return care.delete_profile(tenant, profile_id)

    @app.post("/api/care/profiles/{profile_id}/routine")
    def record_routine_care(profile_id: UUID, body: RoutineCare, tenant=Depends(personal)):
        return care.add_routine(tenant, profile_id, body)

    @app.put("/api/care/profiles/{profile_id}/routine/{record_id}")
    def edit_routine_care(
        profile_id: UUID, record_id: UUID, body: RoutineEdit, tenant=Depends(personal)
    ):
        return care.change_routine(tenant, profile_id, record_id, body.expected_revision, body)

    @app.delete("/api/care/profiles/{profile_id}/routine/{record_id}")
    def delete_routine_care(
        profile_id: UUID, record_id: UUID, revision: int = Query(ge=0), tenant=Depends(personal)
    ):
        return care.change_routine(tenant, profile_id, record_id, revision)

    @app.put("/api/care/profiles/{profile_id}/routine/{record_id}/follow-up")
    def set_care_follow_up(
        profile_id: UUID, record_id: UUID, body: CareFollowUp, tenant=Depends(personal)
    ):
        return care.set_follow_up(tenant, profile_id, record_id, body)

    @app.put("/api/care/profiles/{profile_id}/appointments")
    def book_care_appointment(profile_id: UUID, body: CareAppointment, tenant=Depends(personal)):
        return care.book_appointment(tenant, profile_id, body)

    @app.post("/api/care/profiles/{profile_id}/suggestions/{suggestion_id}")
    def resolve_care_suggestion(
        profile_id: UUID, suggestion_id: str, body: CareDecision, tenant=Depends(personal)
    ):
        return care.resolve(tenant, profile_id, suggestion_id, body)

    @app.get("/api/appointments/calendars")
    def read_appointment_calendars(tenant=Depends(personal)):
        quota(f"appointment-calendars:{tenant.user_id}", 10)
        return appointments.calendars(tenant)

    @app.put("/api/appointments/calendar")
    def select_appointment_calendar(body: CalendarSelection, tenant=Depends(personal)):
        quota(f"appointment-select:{tenant.user_id}", 6, 300)
        return appointments.select_calendar(tenant, body)

    @app.put("/api/appointments/calendars")
    def select_appointment_calendars(body: CalendarsSelection, tenant=Depends(personal)):
        quota(f"appointment-select:{tenant.user_id}", 6, 300)
        return appointments.select_calendars(tenant, body.calendar_ids)

    @app.delete("/api/appointments/calendar")
    def stop_appointment_sync(tenant=Depends(personal)):
        return appointments.stop(tenant)

    @app.post("/api/appointments/refresh")
    def refresh_appointments(force: bool = False, tenant=Depends(personal)):
        quota(f"appointment-refresh:{tenant.user_id}", 6, 300)
        return appointments.refresh(tenant, force=force)

    @app.post("/api/appointments/suggestions/{suggestion_id}")
    def resolve_appointment_follow_up(
        suggestion_id: str, body: FollowUpAction, tenant=Depends(personal)
    ):
        return appointments.resolve(tenant, suggestion_id, body)

    @app.delete("/api/integrations/google")
    def disconnect_google(tenant=Depends(personal)):
        from sqlalchemy import delete

        from mental_loader.storage import OAuthAttempt

        with sessions.begin() as db:
            account_lock(db, tenant)
            clear_source(appointments.account(db, tenant))
            db.execute(
                delete(IntegrationConnection).where(
                    IntegrationConnection.household_id == tenant.id,
                    IntegrationConnection.user_id == tenant.user_id,
                    IntegrationConnection.provider == "google-calendar",
                )
            )
            db.execute(
                delete(OAuthAttempt).where(
                    OAuthAttempt.household_id == tenant.id,
                    OAuthAttempt.user_id == tenant.user_id,
                )
            )
        return {"ok": True}

    @app.post("/api/integrations/google/connect")
    def connect_google(request: Request, tenant=Depends(personal)):
        from mental_loader.integrations import begin_google

        quota(f"google-connect:{tenant.user_id}", 5, 600)
        try:
            url = begin_google(
                sessions, settings, tenant, digest(request.cookies.get("ml_session", ""))
            )
        except (OSError, ValueError) as error:
            raise HTTPException(
                503, "Configure the private app key and Google web OAuth client"
            ) from error
        return {"authorization_url": url}

    @app.get("/api/integrations/google/callback")
    def google_callback(
        request: Request,
        state: str,
        code: str | None = None,
        error: str | None = None,
        tenant=Depends(personal),
    ):
        from mental_loader.integrations import finish_google

        quota(f"google-callback:{tenant.user_id}", 10, 600)
        if error == "access_denied" and not code:
            return RedirectResponse("/?google_calendar=cancelled", status_code=303)
        if not code:
            raise HTTPException(422, "Google Calendar did not return an authorization code")
        try:
            finish_google(
                sessions,
                settings,
                tenant,
                digest(request.cookies.get("ml_session", "")),
                state,
                code,
            )
        except ValueError as error:
            raise HTTPException(
                400, "Calendar authorization expired or was not granted; reconnect"
            ) from error
        except Exception as error:
            raise HTTPException(
                502, "Calendar authorization failed; reconnect to try again"
            ) from error
        return RedirectResponse("/?google_calendar=connected", status_code=303)

    @app.get("/api/integrations/google/events")
    def google_events(tenant=Depends(personal)):
        from mental_loader.integrations import calendar_events

        quota(f"calendar-read:{tenant.user_id}", 10)
        try:
            return {"events": calendar_events(sessions, settings, tenant.id, tenant.user_id)}
        except LookupError as error:
            raise HTTPException(404, "Connect your Google Calendar first") from error
        except Exception as error:
            raise HTTPException(
                502, "Calendar is unavailable; reconnect if access was revoked"
            ) from error

    @app.get("/api/usage")
    def usage(tenant=Depends(personal)):
        with sessions() as db:
            rows = list(
                db.scalars(
                    select(AIUsage).where(
                        AIUsage.household_id == tenant.id,
                        AIUsage.user_id == tenant.user_id,
                    )
                )
            )
            return {
                "requests": len(rows),
                "input_tokens": sum(r.input_tokens for r in rows),
                "output_tokens": sum(r.output_tokens for r in rows),
            }

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        with sessions.begin() as db:
            clear_browser_session(db, request)
        response.delete_cookie("ml_session")
        return {"ok": True}

    @app.get("/api/me")
    def me(tenant=Depends(household)):
        with sessions() as db:
            user = db.get(User, tenant.user_id) if tenant.user_id else None
            password_enabled = bool(user and user.password_hash)
        return {
            "household": tenant.name,
            "household_id": tenant.id,
            "user_id": tenant.user_id,
            "password_enabled": password_enabled,
            "role": tenant.role,
            "conversation_visibility": "household",
            "timezone": tenant.timezone,
            "ai_enabled": settings.ai_enabled,
            "push_configured": bool(settings.vapid_public_key),
            "vapid_public_key": settings.vapid_public_key,
            "calendar": "Google Calendar · read-only",
            "google_available": (
                settings.google_web_client_path.is_file() and settings.secret_key_path.is_file()
            ),
        }

    def owner(tenant=Depends(household)):
        if tenant.role != "owner":
            raise HTTPException(403, "Household owner access required")
        return tenant

    @app.get("/api/members")
    def members(tenant=Depends(owner)):
        with sessions() as db:
            rows = db.execute(
                select(User.id, User.name, Membership.role)
                .join(Membership, Membership.user_id == User.id)
                .where(Membership.household_id == tenant.id)
            )
            return [dict(row._mapping) for row in rows]

    def lock_invitation_household(db, tenant):
        db.scalar(select(Household).where(Household.id == tenant.id).with_for_update())
        membership = db.get(Membership, (tenant.id, tenant.user_id))
        if membership is None or membership.role != "owner":
            raise HTTPException(403, "Household owner access required")

    def invitation_status(invitation):
        if invitation.accepted_at:
            return "accepted"
        if invitation.revoked_at:
            return "revoked"
        return "expired" if as_utc(invitation.expires_at) <= now() else "pending"

    @app.get("/api/household/invitations")
    def invitations(tenant=Depends(owner)):
        with sessions() as db:
            rows = db.execute(
                select(HouseholdInvitation, User.email)
                .join(User, User.id == HouseholdInvitation.invitee_id)
                .where(HouseholdInvitation.household_id == tenant.id)
                .order_by(HouseholdInvitation.expires_at.desc())
            )
            return [
                {
                    "id": invite.id,
                    "email": email,
                    "status": invitation_status(invite),
                    "expires_at": as_utc(invite.expires_at),
                }
                for invite, email in rows
            ]

    @app.post("/api/household/invitations", status_code=201)
    def issue_invitation(body: InviteEmail, tenant=Depends(owner)):
        quota(f"household-invite:{tenant.user_id}", 25, 3600)
        email = body.email.lower()
        token = secrets.token_urlsafe(32)
        with sessions.begin() as db:
            lock_invitation_household(db, tenant)
            invitee = db.scalar(
                select(User).where(User.email == email, User.password_hash.is_not(None))
            )
            if invitee is None:
                raise HTTPException(
                    404, "Ask the person to sign up first, then check their email address."
                )
            if db.get(Membership, (tenant.id, invitee.id)) is not None:
                raise HTTPException(409, "This person is already a household member.")
            invitation = db.scalar(
                select(HouseholdInvitation).where(
                    HouseholdInvitation.household_id == tenant.id,
                    HouseholdInvitation.invitee_id == invitee.id,
                )
            )
            if invitation is None:
                invitation = HouseholdInvitation(household_id=tenant.id, invitee_id=invitee.id)
                db.add(invitation)
            invitation.token_hash = digest(token)
            invitation.expires_at = now() + timedelta(days=7)
            invitation.accepted_at = None
            invitation.revoked_at = None
            db.flush()
            return {
                "id": invitation.id,
                "url": f"{settings.public_origin.rstrip('/')}/#invite={token}",
            }

    @app.delete("/api/household/invitations/{invitation_id}")
    def revoke_invitation(invitation_id: UUID, tenant=Depends(owner)):
        with sessions.begin() as db:
            lock_invitation_household(db, tenant)
            revoked = db.execute(
                update(HouseholdInvitation)
                .where(
                    HouseholdInvitation.id == str(invitation_id),
                    HouseholdInvitation.household_id == tenant.id,
                    HouseholdInvitation.accepted_at.is_(None),
                )
                .values(revoked_at=now())
            )
            if not revoked.rowcount:
                raise HTTPException(404, "Pending invitation not found")
        return {"ok": True}

    def pending_invitation(db, token, user_id):
        invitation = db.scalar(
            select(HouseholdInvitation).where(
                HouseholdInvitation.token_hash == digest(token),
                HouseholdInvitation.invitee_id == user_id,
                HouseholdInvitation.accepted_at.is_(None),
                HouseholdInvitation.revoked_at.is_(None),
                HouseholdInvitation.expires_at > now(),
            )
        )
        if invitation is None:
            raise HTTPException(404, "This invitation is unavailable for your account.")
        return invitation

    @app.post("/api/invitations/preview")
    def preview_invitation(body: InviteToken, request: Request):
        quota(f"invite-preview:{request.client.host}", 60, 600)
        with sessions() as db:
            login = account_session(db, request)
            invitation = pending_invitation(db, body.token, login.user_id)
            return {"household": db.get(Household, invitation.household_id).name}

    @app.post("/api/invitations/accept")
    def accept_invitation(body: InviteToken, request: Request, response: Response):
        quota(f"invite-accept:{request.client.host}", 30, 600)
        with sessions.begin() as db:
            login = account_session(db, request)
            invitation = pending_invitation(db, body.token, login.user_id)
            household_id = invitation.household_id
            db.scalar(select(Household).where(Household.id == household_id).with_for_update())
            accepted = db.execute(
                update(HouseholdInvitation)
                .where(
                    HouseholdInvitation.id == invitation.id,
                    HouseholdInvitation.token_hash == digest(body.token),
                    HouseholdInvitation.accepted_at.is_(None),
                    HouseholdInvitation.revoked_at.is_(None),
                    HouseholdInvitation.expires_at > now(),
                )
                .values(accepted_at=now())
                .execution_options(synchronize_session="fetch")
            )
            if not accepted.rowcount:
                raise HTTPException(404, "This invitation is unavailable for your account.")
            if db.get(Membership, (household_id, login.user_id)) is None:
                db.add(Membership(household_id=household_id, user_id=login.user_id, role="member"))
                db.flush()
            if isinstance(login, AccountSession) or login.household_id != household_id:
                start_session(db, request, response, login.user_id, household_id, replace=login)
        return {"id": household_id}

    @app.delete("/api/members/{user_id}")
    def revoke_membership(user_id: str, tenant=Depends(owner)):
        with sessions.begin() as db:
            try:
                remove_member(db, tenant.id, user_id)
            except ValueError as error:
                status = 409 if "last owner" in str(error) else 404
                raise HTTPException(status, str(error)) from error
        return {"ok": True}

    @app.get("/api/conversations")
    def conversations(tenant=Depends(household)):
        with sessions() as db:
            rows = db.scalars(
                select(Conversation)
                .where(visible_assistant_conversations(tenant.id, tenant.user_id))
                .order_by(Conversation.created_at.desc())
            )
            return [
                {"id": row.id, "created_at": row.created_at, "visibility": row.visibility}
                for row in rows
            ]

    @app.post("/api/conversations")
    def new_conversation(body: ConversationInput | None = None, tenant=Depends(household)):
        visibility = body.visibility if body else "household"
        if visibility == "private" and not tenant.user_id:
            raise HTTPException(403, "Personal sign-in is required for private chats")
        with sessions.begin() as db:
            row = Conversation(
                household_id=tenant.id, visibility=visibility, owner_id=tenant.user_id
            )
            db.add(row)
            db.flush()
            if visibility == "private":
                db.add(
                    ConversationParticipant(
                        household_id=tenant.id, conversation_id=row.id, user_id=tenant.user_id
                    )
                )
            return {"id": row.id}

    def managed_conversation(db, tenant, conversation_id):
        row = conversation_for(db, tenant.id, conversation_id, tenant.user_id)
        if (
            row.visibility != "private"
            or row.owner_id != tenant.user_id
            or private_conversation(db, row.id)
            or is_care_conversation(db, row.id)
        ):
            raise HTTPException(403, "Only the private chat creator can manage participants")
        return row

    @app.get("/api/conversations/{conversation_id}/participants")
    def participants(conversation_id: str, tenant=Depends(household)):
        with sessions() as db:
            conversation = conversation_for(db, tenant.id, conversation_id, tenant.user_id)
            rows = db.execute(
                select(User.id, User.name)
                .join(ConversationParticipant, ConversationParticipant.user_id == User.id)
                .where(
                    ConversationParticipant.household_id == tenant.id,
                    ConversationParticipant.conversation_id == conversation_id,
                )
            )
            return [
                {"user_id": row.id, "name": row.name, "owner": row.id == conversation.owner_id}
                for row in rows
            ]

    @app.get("/api/conversations/{conversation_id}/eligible-participants")
    def eligible_participants(conversation_id: str, tenant=Depends(household)):
        with sessions() as db:
            managed_conversation(db, tenant, conversation_id)
            rows = db.execute(
                select(User.id, User.name)
                .join(Membership, Membership.user_id == User.id)
                .where(Membership.household_id == tenant.id)
            )
            return [{"user_id": row.id, "name": row.name} for row in rows]

    @app.post("/api/conversations/{conversation_id}/participants")
    def add_participant(conversation_id: str, body: ParticipantInput, tenant=Depends(household)):
        with sessions.begin() as db:
            managed_conversation(db, tenant, conversation_id)
            lock_conversation(db, conversation_id)
            if is_care_conversation(db, conversation_id):
                raise HTTPException(403, "Care conversations cannot be shared")
            user_id = str(body.user_id)
            if db.get(Membership, (tenant.id, user_id)) is None:
                raise HTTPException(404, "Household member not found")
            if db.get(ConversationParticipant, (conversation_id, user_id)) is None:
                db.add(
                    ConversationParticipant(
                        household_id=tenant.id, conversation_id=conversation_id, user_id=user_id
                    )
                )
        return {"ok": True}

    @app.delete("/api/conversations/{conversation_id}/participants/{user_id}")
    def remove_participant(conversation_id: str, user_id: str, tenant=Depends(household)):
        with sessions.begin() as db:
            row = managed_conversation(db, tenant, conversation_id)
            if user_id == row.owner_id:
                raise HTTPException(409, "The chat creator must remain a participant")
            participant = db.get(ConversationParticipant, (conversation_id, user_id))
            if participant is None:
                raise HTTPException(404, "Participant not found")
            db.delete(participant)
        return {"ok": True}

    @app.get("/api/conversations/{conversation_id}/messages")
    def messages(conversation_id: str, tenant=Depends(household)):
        with sessions() as db:
            conversation = conversation_for(db, tenant.id, conversation_id, tenant.user_id)
            rows = db.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conversation_id, Message.household_id == tenant.id
                )
                .order_by(Message.created_at, Message.id)
            )
            runs = db.scalars(
                select(Run).where(
                    Run.conversation_id == conversation_id,
                    Run.household_id == tenant.id,
                    Run.status.in_(["pending", "running"]),
                )
            )
            return {
                "visibility": conversation.visibility,
                "ai_available": bool(
                    settings.ai_enabled
                    and (
                        db.get(
                            RuntimeBinding,
                            (
                                f"conversation:{conversation.id}"
                                if conversation.visibility == "private"
                                else f"household:{tenant.id}"
                            ),
                        )
                        or (
                            conversation.visibility == "household"
                            and (not settings.hosted_mode or settings.paas_personal_runtime)
                            and settings.hermes_household_id == tenant.id
                        )
                    )
                ),
                "can_manage_participants": (
                    conversation.visibility == "private"
                    and conversation.owner_id == tenant.user_id
                    and not private_conversation(db, conversation.id)
                    and not is_care_conversation(db, conversation.id)
                ),
                "messages": [
                    {"id": r.id, "role": r.role, "content": r.content, "created_at": r.created_at}
                    for r in rows
                ],
                "active_runs": [{"id": r.id, "status": r.status} for r in runs],
            }

    @app.post("/api/conversations/{conversation_id}/messages", status_code=202)
    def send_message(conversation_id: str, body: MessageInput, tenant=Depends(household)):
        if not body.content.strip():
            raise HTTPException(422, "A message cannot be blank")
        quota(f"message:{tenant.id}:{tenant.user_id}", 30)
        try:
            with sessions.begin() as db:
                conversation_for(db, tenant.id, conversation_id, tenant.user_id)
                if private_conversation(db, conversation_id):
                    raise HTTPException(403, "Use Events to manage your personal reminders")
                from sqlalchemy import update

                db.execute(
                    update(Household).where(Household.id == tenant.id).values(name=Household.name)
                )
                existing = db.scalar(
                    select(Run).where(
                        Run.household_id == tenant.id, Run.request_id == str(body.request_id)
                    )
                )
                if existing:
                    if (
                        existing.conversation_id != conversation_id
                        or existing.input != body.content
                    ):
                        raise HTTPException(409, "Request ID was already used for another message")
                    return {"run_id": existing.id, "status": existing.status}
                count = len(
                    list(
                        db.scalars(
                            select(Run.id)
                            .where(
                                Run.household_id == tenant.id,
                                Run.status.in_(["pending", "running"]),
                            )
                            .limit(5)
                        )
                    )
                )
                if count >= 5:
                    raise HTTPException(429, "Please wait for your pending requests")
                row = Run(
                    household_id=tenant.id,
                    conversation_id=conversation_id,
                    request_id=str(body.request_id),
                    input=body.content,
                    requested_by=tenant.user_id,
                )
                db.add(row)
                db.flush()
                db.add(
                    Message(
                        household_id=tenant.id,
                        conversation_id=conversation_id,
                        run_id=row.id,
                        role="user",
                        content=body.content,
                    )
                )
                return {"run_id": row.id, "status": row.status}
        except IntegrityError as error:
            raise HTTPException(
                409, "Request is already being submitted; retry the same ID"
            ) from error

    @app.get("/api/planner")
    def planner_board(tenant=Depends(household)):
        return planner.read(tenant)

    @app.get("/api/meals")
    def meals_board(week: date | None = None, tenant=Depends(household)):
        return meals.board(tenant, week)

    @app.get("/api/meals/context")
    def meal_context(tenant=Depends(household)):
        return meals.context(tenant)

    @app.put("/api/meals/preferences")
    def meal_preferences(body: Preferences, tenant=Depends(household)):
        return meals.set_preferences(tenant, body)

    @app.put("/api/meals/pantry")
    def meal_pantry(body: PantryItem, tenant=Depends(household)):
        return meals.set_pantry(tenant, body)

    @app.post("/api/meals/drafts")
    def meal_draft(body: Draft, tenant=Depends(household)):
        return meals.draft(tenant, body)

    @app.get("/api/meals/plans/{plan_id}")
    def meal_review(plan_id: UUID, tenant=Depends(household)):
        return meals.review(tenant, plan_id)

    @app.post("/api/meals/plans/{plan_id}/accept")
    def meal_accept(plan_id: UUID, body: Accept, tenant=Depends(household)):
        return meals.accept(tenant, plan_id, body)

    @app.put("/api/meals/plans/{plan_id}/outcomes/{day}")
    def meal_outcome(plan_id: UUID, day: date, body: Outcome, tenant=Depends(household)):
        return meals.save_outcome(tenant, plan_id, day, body)

    @app.get("/api/meals/plans/{plan_id}/recipes/{day}")
    def meal_recipe(plan_id: UUID, day: date, tenant=Depends(household)):
        return meals.recipe(tenant, RecipeRef(plan_id=plan_id, day=day), drafts=True)

    @app.get("/api/meals/plans/{plan_id}/photos/{name}")
    def meal_photo(plan_id: UUID, name: str, tenant=Depends(household)):
        photo = meals.photo(tenant, plan_id, name)
        return Response(base64.b64decode(photo["base64"]), media_type=photo["media_type"])

    @app.get("/api/shopping")
    def shopping_board(tenant=Depends(household)):
        return meals.shopping(tenant)

    @app.post("/api/shopping/plans/{plan_id}/send")
    def shopping_send(plan_id: UUID, body: GroceryChoice, tenant=Depends(household)):
        return meals.queue(tenant, plan_id, body)

    @app.post("/api/shopping/plans/{plan_id}/resolve")
    def shopping_resolve(plan_id: UUID, body: GroceryChoice, tenant=Depends(household)):
        return meals.resolve_delivery(tenant, plan_id, body)

    @app.post("/api/shopping/check")
    def shopping_check(tenant=Depends(household)):
        return meals.check_anylist(tenant)

    @app.post("/api/shopping/trip")
    def shopping_trip(body: TripReview, tenant=Depends(household)):
        return meals.confirm_trip(tenant, body)

    @app.post("/api/shopping/purchases")
    def shopping_purchase(body: Purchased, tenant=Depends(household)):
        return meals.log_purchase(tenant, body)

    @app.delete("/api/shopping/purchases/{purchase_id}")
    def shopping_remove(purchase_id: UUID, tenant=Depends(household)):
        return meals.remove_purchase(tenant, purchase_id)

    @app.get("/api/planner/notifications/{dispatch_id}")
    def planner_notification(dispatch_id: UUID, tenant=Depends(household)):
        return planner.notification_task(tenant, dispatch_id)

    @app.put("/api/planner/lists")
    def planner_list(body: ListInput, tenant=Depends(household)):
        return planner.save_list(tenant, body)

    @app.put("/api/planner/tasks")
    def planner_task(body: TaskInput, tenant=Depends(household)):
        return planner.create_or_edit(tenant, body)

    @app.post("/api/planner/tasks/{task_id}/status")
    def planner_status(task_id: UUID, body: TaskAction, tenant=Depends(household)):
        return planner.status(tenant, task_id, body)

    @app.put("/api/planner/tasks/{task_id}/checklist")
    def planner_step(task_id: UUID, body: StepInput, tenant=Depends(household)):
        return planner.step(tenant, task_id, body)

    @app.post("/api/planner/tasks/{task_id}/reminders")
    def planner_reminder(task_id: UUID, body: Schedule, tenant=Depends(household)):
        return planner.save_reminder(tenant, task_id, body)

    @app.put("/api/planner/tasks/{task_id}/reminders/{reminder_id}")
    def edit_planner_reminder(
        task_id: UUID, reminder_id: UUID, body: Schedule, tenant=Depends(household)
    ):
        return planner.save_reminder(tenant, task_id, body, reminder_id)

    @app.post("/api/planner/tasks/{task_id}/reminders/{reminder_id}/action")
    def planner_reminder_action(
        task_id: UUID, reminder_id: UUID, body: ReminderAction, tenant=Depends(household)
    ):
        return planner.reminder_action(tenant, task_id, reminder_id, body)

    @app.post("/api/planner/legacy/{task_id}/status")
    def planner_legacy_status(task_id: UUID, body: TaskAction, tenant=Depends(household)):
        return planner.legacy_action(tenant, task_id, body)

    @app.post("/api/planner/legacy/{task_id}/reminder")
    def planner_legacy_reminder(task_id: UUID, body: ReminderAction, tenant=Depends(household)):
        return planner.legacy_action(tenant, task_id, body)

    @app.put("/api/planner/events")
    def planner_event(body: EventInput, tenant=Depends(household)):
        return planner.event(tenant, body)

    @app.get("/api/tasks")
    def tasks(tenant=Depends(household)):
        return operations.tasks(tenant)

    @app.post("/api/tasks/{task_id}/complete")
    @app.post("/api/tool/tasks/{task_id}/complete")
    def complete(task_id: UUID, request: Request):
        return operations.complete_task(action_principal(request), str(task_id))

    @app.post("/api/reminders")
    def remind(body: ReminderInput, tenant=Depends(household)):
        return operations.remind(tenant, body)

    @app.post("/api/push-subscriptions")
    def subscribe(body: SubscriptionInput, request: Request, tenant=Depends(household)):
        if not settings.vapid_public_key:
            raise HTTPException(503, "Generate and configure VAPID keys first")
        with sessions.begin() as db:
            row = db.scalar(
                select(PushSubscription).where(
                    PushSubscription.endpoint_hash == digest(body.endpoint)
                )
            )
            if row and row.household_id != tenant.id:
                raise HTTPException(409, "Unsubscribe this browser before switching households")
            if row and row.user_id != tenant.user_id:
                # An enrolled member can reclaim their existing legacy browser
                # subscription only by presenting the identical endpoint and keys.
                if row.user_id is not None or row.subscription != body.model_dump():
                    raise HTTPException(409, "Unsubscribe this browser before switching accounts")
            if row is None:
                row = PushSubscription(household_id=tenant.id, endpoint_hash=digest(body.endpoint))
                db.add(row)
            row.user_id = tenant.user_id
            row.session_hash = digest(request.cookies.get("ml_session", ""))
            device = request.cookies.get("ml_device", "")
            row.device_hash = digest(device) if device else None
            row.subscription = body.model_dump()
        return {"ok": True}

    @app.delete("/api/push-subscriptions")
    def unsubscribe(body: SubscriptionInput, tenant=Depends(household)):
        with sessions.begin() as db:
            row = db.scalar(
                select(PushSubscription).where(
                    PushSubscription.endpoint_hash == digest(body.endpoint),
                    PushSubscription.household_id == tenant.id,
                    PushSubscription.user_id == tenant.user_id,
                )
            )
            if row:
                db.delete(row)
        return {"ok": True}

    index_html = (STATIC / "index.html").read_text(encoding="utf-8")
    # Browsers can retain assets from an earlier release even after refreshing the page.
    for asset in (
        "style.css",
        "holidays.js",
        "events.js",
        "appointments.js",
        "care.js",
        "planner.js",
        "meals.js",
        "households.js",
        "app.js",
    ):
        version = sha256((STATIC / asset).read_bytes()).hexdigest()[:16]
        index_html = index_html.replace(f'"/static/{asset}"', f'"/static/{asset}?v={version}"')

    @app.get(CONSENT_PATH, response_class=HTMLResponse)
    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse(index_html, headers={"Cache-Control": "no-store"})

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(
            STATIC / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
