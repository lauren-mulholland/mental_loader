"""Verify the household records, agent scope and recoverable grocery handoff."""

import copy
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from conftest import login
from test_accounts import account
from test_care_mcp import rpc, tools
from test_codex_connection import (
    CALLBACK,
    CONSENT,
    MCP_PATH,
    VERIFIER,
    authorize,
    begin,
    exchange,
    register,
)
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

from mental_loader.accounts import Principal
from mental_loader.anylist_mcp import AnyListMCP
from mental_loader.application import ApplicationError
from mental_loader.storage import Household

MONDAY = "2026-12-21"
MARKDOWN = """## 2026-12-21 | Lemon pasta
### Ingredients
- Pasta | 300 g
- Lemon | 2
- Spinach | 100 g
- Olive oil | 2 tbsp
### Method
1. Cook the pasta.
2. Toss with the other ingredients.

## 2026-12-22 | Roast cauliflower
### Ingredients
- Cauliflower | 1
### Method
1. Roast until tender.
"""


def draft(client, markdown=MARKDOWN, **fields):
    response = client.post(
        "/api/meals/drafts", json={"request_id": str(uuid4()), "markdown": markdown, **fields}
    )
    assert response.is_success, response.text
    return response.json()["plan_id"]


def accept(client, plan_id, *, send=False, selected=()):
    path = f"/api/meals/plans/{plan_id}"
    review = client.get(path).json()
    result = client.post(
        path + "/accept",
        json={
            "selected": selected,
            "send": send,
            "review_id": review["review_id"],
        },
    )
    assert result.is_success, result.text
    return result.json()


def call(client, access, name, arguments=None):
    response = rpc(
        client, MCP_PATH, access, "tools/call", {"name": name, "arguments": arguments or {}}
    )
    assert response.is_success, response.text
    result = response.json()["result"]
    assert not result["isError"], result
    return result["structuredContent"]


def test_pantry_stock_confirmation_preserves_optional_jar_details(secured):
    app, client, households, _ = secured
    _, key = account(app, households[0][0])
    sign_in(client, key)
    path = "/api/meals/pantry"
    details = {
        "category": "Dry goods",
        "jar_size_ml": 750,
        "running_low": True,
        "has_backup": True,
        "notes": "Spare bag in the backup pantry",
    }
    assert client.put(path, json={"name": "Rice", **details}).is_success
    response = client.put(path, json={"name": "rice", "amount": " 200 g "})
    assert response.is_success, response.text
    [item] = response.json()["pantry"]
    assert item["amount"] == "200 g"
    assert {field: item[field] for field in details} == details

    response = client.put(path, json={"name": "Rice", "has_backup": False, "notes": None})
    assert response.is_success, response.text
    [item] = response.json()["pantry"]
    assert item["has_backup"] is False
    assert item["notes"] is None
    assert item["running_low"] is True
    for invalid_size in (0, -1, 1.5, True, "750"):
        response = client.put(path, json={"name": "Rice", "jar_size_ml": invalid_size})
        assert response.status_code == 422


def test_meals_grant_gives_agent_pantry_preferences_and_cooking_history(secured):
    app, client, households, _ = secured
    _, key = account(app, households[0][0])
    _, other = account(app, households[1][0])
    sign_in(client, key)
    preferences = {
        "dietary_needs": "Vegetarian",
        "go_to_meals": "Lemon pasta",
        "office_days": ["Tuesday"],
        "office_max_minutes": 20,
        "shopping_days": [
            {"day": "Saturday", "place": "Market"},
            {"day": "Thursday", "place": "Delivery"},
        ],
    }
    assert client.put("/api/meals/preferences", json=preferences).is_success
    assert client.put("/api/meals/pantry", json={"name": "Pasta", "amount": "0.2 kg"}).is_success
    assert client.put("/api/meals/pantry", json={"name": "Olive oil"}).is_success
    assert client.post("/api/shopping/purchases", json={"name": "Aubergine"}).is_success

    registration = register(client)
    unapproved = authorize(client, registration)["access_token"]
    assert "get_meal_planning_context" not in tools(client, MCP_PATH, unapproved)
    assert begin(client, registration, scope="planner meals").status_code == 303
    pending = client.get(CONSENT).json()
    assert pending["meals_available"]
    code_reply = client.post(
        CONSENT,
        json={
            "request_id": pending["request_id"],
            "allow": True,
            "meals": True,
        },
    )
    code = parse_qs(urlsplit(code_reply.json()["return_to"]).query)["code"][0]
    token = exchange(
        client,
        grant_type="authorization_code",
        client_id=registration,
        code=code,
        code_verifier=VERIFIER,
        redirect_uri=CALLBACK,
    ).json()["access_token"]
    context = call(client, token, "get_meal_planning_context")
    assert context["preferences"]["shopping_days"] == preferences["shopping_days"]
    assert context["preferences"]["office_max_minutes"] == 20
    assert {item["name"]: item["amount"] for item in context["pantry"]} == {
        "Pasta": "0.2 kg",
        "Olive oil": "",
    }
    assert context["recent_purchases"][0]["name"] == "Aubergine"

    submitted = call(
        client,
        token,
        "submit_meal_plan_draft",
        {
            "request_id": str(uuid4()),
            "markdown": MARKDOWN,
        },
    )
    plan_id = submitted["plan_id"]
    assert submitted["review_url"].endswith(f"view=meals&meal_plan={plan_id}")
    assert client.get(f"/api/meals/plans/{plan_id}").json()["status"] == "draft"
    reviewed = accept(client, plan_id)
    groceries = {item["name"]: item for item in reviewed["groceries"]}
    assert groceries["Pasta"]["amount"] == "100 g"
    assert not groceries["Olive oil"]["selected"]

    path = f"/api/meals/plans/{plan_id}/outcomes"
    assert client.put(f"{path}/{MONDAY}", json={"kind": "planned"}).is_success
    assert client.put(
        f"{path}/2026-12-22", json={"kind": "other", "actual": "Black bean tacos"}
    ).is_success
    records = {
        item["title"]: item for item in call(client, token, "list_most_cooked_recipes")["recipes"]
    }
    assert records["Black bean tacos"]["recipe"] is None
    assert records["Lemon pasta"]["cook_count"] == 1
    recipe = call(client, token, "get_meal_plan_recipe", records["Lemon pasta"]["recipe"])
    assert recipe["steps"][0] == "Cook the pasta."
    assert client.put(f"{path}/{MONDAY}", json={"kind": "skipped"}).is_success
    assert len(call(client, token, "list_most_cooked_recipes")["recipes"]) == 1

    sign_in(client, other)
    assert client.get(f"/api/meals/plans/{plan_id}").status_code == 404
    assert client.get("/api/meals/context").json()["pantry"] == []
    second_token = authorize(client, registration)["access_token"]
    assert "get_meal_planning_context" not in tools(client, MCP_PATH, second_token)


class AnyListFake:
    def __init__(self, household):
        self.household = household
        self.items = [
            {"id": "1", "name": "Pasta", "quantity": "1 kg", "checked": False},
            {"id": "2", "name": "Aubergine", "checked": False},
            {"id": "3", "name": "Courgettes", "checked": True},
        ]
        self.writes = []
        self.interrupt = True

    def available(self, tenant):
        return tenant.id == self.household

    def read(self, tenant):
        assert self.available(tenant)
        return {
            "list": {"id": "shopping", "name": "Family groceries"},
            "items": copy.deepcopy(self.items),
        }

    def add(self, tenant, items):
        self.writes.extend(items)
        results = []
        for item in items:
            saved = {"id": str(len(self.items) + 1), "checked": False, **item}
            self.items.append(saved)
            results.append({**saved, "result": "added"})
            if self.interrupt:
                self.interrupt = False
                raise ApplicationError(502, "Response lost after first addition.")
        return {"results": results}


def test_reviewed_additions_recover_and_checkoffs_become_confirmed_purchases(context):
    app, client, households, _ = context
    household, code = households[0]
    login(client, code)
    remote = AnyListFake(household)
    app.state.meals.anylist = remote
    plan_id = draft(client)
    path = f"/api/meals/plans/{plan_id}"
    send = f"/api/shopping/plans/{plan_id}/send"
    stale = client.get(path).json()
    assert client.put("/api/meals/pantry", json={"name": "Cauliflower", "amount": "1"}).is_success
    assert (
        client.post(
            path + "/accept",
            json={
                "selected": ["lemon"],
                "send": True,
                "review_id": stale["review_id"],
            },
        ).status_code
        == 409
    )

    accepted = accept(client, plan_id, send=True, selected=["pasta", "lemon", "spinach"])
    assert accepted["status"] == "accepted"
    assert {item["name"]: item["state"] for item in accepted["groceries"]} == {
        "Lemon": "uncertain",
        "Olive oil": "omitted",
        "Pasta": "conflict",
        "Spinach": "uncertain",
    }
    recovered = client.post(send, json={"selected": []}).json()
    assert (
        next(item for item in recovered["groceries"] if item["name"] == "Lemon")["state"]
        == "already"
    )
    assert len(remote.items) == 4
    client.post(send, json={"selected": ["spinach"], "retry_missing": True}).raise_for_status()
    assert [item["name"] for item in remote.items].count("Lemon") == 1
    assert [item["name"] for item in remote.items].count("Spinach") == 1
    assert remote.items[0]["quantity"] == "1 kg"

    remote.items[1]["checked"] = True
    remote.items[3]["checked"] = True
    checkoffs = client.post("/api/shopping/check").json()["checkoffs"]
    assert {item["name"] for item in checkoffs} == {"Lemon", "Aubergine"}
    aubergine = next(item for item in checkoffs if item["name"] == "Aubergine")
    receipt = client.post(
        "/api/shopping/trip",
        json={
            "selected": [aubergine["id"]],
            "reviewed": [item["id"] for item in checkoffs],
        },
    ).json()
    assert [item["name"] for item in receipt["purchases"]] == ["Aubergine"]
    assert client.post("/api/shopping/check").json()["checkoffs"] == []
    remote.items[1]["checked"] = False
    client.post("/api/shopping/check").raise_for_status()
    remote.items[1]["checked"] = True
    assert client.post("/api/shopping/check").json()["checkoffs"][0]["id"] != aubergine["id"]


def test_optional_photo_is_private_and_recipe_access_remains_scoped(context):
    _, client, households, _ = context
    login(client, households[0][1])
    png = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVQIHQEEAPv/"
        "AAAAAAAEAAEJQvFoAAAAAElFTkSuQmCC"
    )
    with_photo = MARKDOWN.replace(
        "### Ingredients", "Photo: bowl.png | A bowl of pasta\n### Ingredients", 1
    )
    plan_id = draft(
        client, with_photo, photos={"bowl.png": {"media_type": "image/png", "base64": png}}
    )
    photo_path = f"/api/meals/plans/{plan_id}/photos/bowl.png"
    assert client.get(photo_path).headers["content-type"] == "image/png"
    login(client, households[1][1])
    assert client.get(photo_path).status_code == 404


def test_anylist_mcp_uses_bearer_and_checks_the_destination(context, monkeypatch):
    app, _, households, settings = context
    settings.anylist_mcp_url = "https://anylist.example.test/mcp"
    settings.anylist_mcp_token = "synthetic-connector-credential"
    settings.anylist_household_id = households[0][0]
    settings.anylist_list_id = "shopping"
    bridge = AnyListMCP(settings)
    with app.state.sessions() as db:
        owner = Principal(db.get(Household, households[0][0]), None, "legacy")
        other = Principal(db.get(Household, households[1][0]), None, "legacy")

    def reply(url, *, headers, json, timeout):
        assert headers["Authorization"] == "Bearer synthetic-connector-credential"
        assert json["params"] == {
            "name": "get_list_items",
            "arguments": {"list": "shopping", "include_checked": True},
        }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": '{"list":{"id":"shopping","name":"Groceries"},"items":[]}',
                        }
                    ]
                }
            },
        )

    monkeypatch.setattr(httpx, "post", reply)
    assert bridge.read(owner)["list"]["name"] == "Groceries"
    with pytest.raises(ApplicationError, match="not connected"):
        bridge.read(other)
