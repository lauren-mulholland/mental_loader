"""Permissions offered by Mental Loader's personal MCP server."""

PUBLIC_SCOPE_REQUEST = "planner care meals pantry pantry_write"
PUBLIC_SCOPES = set(PUBLIC_SCOPE_REQUEST.split())
MUSE_SCOPES = {
    "planner": "Read and add Planner calendar events and private appointments.",
    "planner_manage": "Manage Planner calendar events, lists, tasks, and reminders.",
    "care": "Read Care profiles and selected calendars, and save medications, tests and visits.",
    "meals": (
        "Read pantry stock, grocery routines, preferences and cooked meals, and submit plan drafts."
    ),
    "pantry": "Read household pantry items, jar sizes, low-stock and backup flags, and notes.",
    "pantry_write": "Add, update, and remove household pantry items.",
    "events": "Read and update birthdays, gift ideas, and holiday plans.",
    "assistant": "Read conversations you can open in Mental Loader.",
    "settings": "Read household members and integration status.",
}


def scope_text(scopes):
    return " ".join(scope for scope in MUSE_SCOPES if scope in scopes)


def grant_scopes(grant):
    if grant.scopes is not None:
        return set(grant.scopes.split())
    return {"planner", "care"} if grant.care else {"planner"}
