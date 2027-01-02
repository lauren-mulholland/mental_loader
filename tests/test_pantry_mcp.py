"""Exercise scoped Pantry tools against the records used by Meals."""

import json
from urllib.parse import parse_qs, urlsplit

from test_accounts import account
from test_care_mcp import call, rpc, tools
from test_codex_connection import CALLBACK, CONSENT, MCP_PATH, VERIFIER, begin, exchange, register
from test_conversations import sign_in
from test_phase2_security import secured as secured  # noqa: F401

READ = {"list_pantry_items"}
WRITE = {
    "upsert_pantry_item",
    "bulk_upsert_pantry_items",
    "set_pantry_running_low",
    "delete_pantry_item",
}


def grant(client, registration, requested, **permissions):
    assert begin(client, registration, scope=requested).status_code == 303
    pending = client.get(CONSENT).json()
    result = client.post(
        CONSENT, json={"request_id": pending["request_id"], "allow": True, **permissions}
    )
    assert result.is_success, result.text
    code = parse_qs(urlsplit(result.json()["return_to"]).query)["code"][0]
    result = exchange(
        client,
        grant_type="authorization_code",
        client_id=registration,
        code=code,
        code_verifier=VERIFIER,
        redirect_uri=CALLBACK,
    )
    assert result.is_success, result.text
    return result.json()["access_token"]


def test_pantry_grants_gate_tool_discovery_and_calls(secured):
    app, client, households, _ = secured
    _, key = account(app, households[0][0])
    sign_in(client, key)
    registration = register(client)
    for approved, expected, denied in (
        ({}, set(), "list_pantry_items"),
        ({"pantry": True}, READ, "upsert_pantry_item"),
        ({"pantry_write": True}, WRITE, "list_pantry_items"),
    ):
        token = grant(client, registration, "planner pantry pantry_write", **approved)
        assert tools(client, MCP_PATH, token) & (READ | WRITE) == expected
        result = rpc(client, MCP_PATH, token, "tools/call", {"name": denied})
        assert result.json()["error"]["message"] == "Unknown tool"

    assert begin(client, registration, scope="planner pantry").status_code == 303
    pending = client.get(CONSENT).json()
    assert pending["pantry_available"] and not pending["pantry_write_available"]
    result = client.post(
        CONSENT,
        json={"request_id": pending["request_id"], "allow": True, "pantry_write": True},
    )
    assert result.status_code == 422


def test_pantry_tools_update_shared_records_and_bulk_retries_are_idempotent(secured):
    app, client, households, _ = secured
    _, key = account(app, households[0][0])
    _, other_key = account(app, households[1][0])
    sign_in(client, key)
    assert client.put("/api/meals/pantry", json={"name": "Rice", "amount": "500 g"}).is_success
    registration = register(client)
    token = grant(
        client, registration, "planner pantry pantry_write", pantry=True, pantry_write=True
    )

    def pantry(tool, **arguments):
        return call(client, MCP_PATH, token, tool, **arguments)

    result = pantry(
        "upsert_pantry_item",
        name="  rICE  ",
        category="Grains",
        jar_size_ml=750,
        container="jar",
        running_low=True,
        has_backup=True,
        notes="Spare bag",
    )
    item = result["structuredContent"]
    assert item == {
        "name": "Rice",
        "category": "Grains",
        "jar_size_ml": 750,
        "container": "jar",
        "running_low": True,
        "has_backup": True,
        "notes": "Spare bag",
        "last_verified_at": item["last_verified_at"],
        "created": False,
    }
    assert item["last_verified_at"]
    response = client.get("/api/meals/context").json()
    assert response["pantry"][0]["amount"] == "500 g"
    assert response["pantry"][0]["jar_size_ml"] == 750

    entries = [{"name": "Cumin", "category": "Spices"}, {"name": "rice", "has_backup": False}]
    assert pantry("bulk_upsert_pantry_items", items=entries)["structuredContent"] == {
        "created": 1,
        "updated": 1,
        "created_names": ["Cumin"],
        "updated_names": ["Rice"],
    }
    assert pantry("bulk_upsert_pantry_items", items=entries)["structuredContent"] == {
        "created": 0,
        "updated": 2,
        "created_names": [],
        "updated_names": ["Cumin", "Rice"],
    }
    assert pantry(
        "bulk_upsert_pantry_items", items=[{"name": "Flour"}, {"name": "", "jar_size_ml": 0}]
    )["isError"]
    result = pantry("list_pantry_items")
    items = result["structuredContent"]["items"]
    assert json.loads(result["content"][0]["text"]) == items
    assert [entry["name"] for entry in items] == ["Rice", "Cumin"]
    assert items[0]["notes"] == "Spare bag" and items[0]["has_backup"] is False
    assert items[1]["last_verified_at"] is None
    filtered = pantry("list_pantry_items", category="grains", running_low_only=True)
    assert filtered["structuredContent"]["items"] == items[:1]

    cleared = pantry("set_pantry_running_low", name="rice", running_low=False)["structuredContent"]
    assert cleared["running_low"] is False
    assert cleared["last_verified_at"] >= item["last_verified_at"]
    assert pantry("list_pantry_items", running_low_only=True)["structuredContent"]["items"] == []
    assert pantry("delete_pantry_item", name=" CUMIN ")["structuredContent"] == {
        "name": "Cumin",
        "deleted": True,
    }
    for tool, arguments in (
        ("delete_pantry_item", {}),
        ("set_pantry_running_low", {"running_low": True}),
    ):
        result = pantry(tool, name="Cumin", **arguments)
        assert result["isError"] and result["structuredContent"]["status"] == 404
        assert "Cumin" in result["structuredContent"]["error"]
    for arguments in ({"name": " "}, {"name": "x" * 101}, {"name": "Rice", "jar_size_ml": 1.5}):
        assert pantry("upsert_pantry_item", **arguments)["structuredContent"]["status"] == 422

    meals_token = grant(client, registration, "planner meals", meals=True)
    [legacy_item] = call(client, MCP_PATH, meals_token, "get_meal_planning_context")[
        "structuredContent"
    ]["pantry"]
    assert legacy_item.keys() == {"name", "amount", "in_stock", "confirmed_at"}

    sign_in(client, other_key)
    other_token = grant(client, registration, "planner pantry", pantry=True)
    assert (
        call(client, MCP_PATH, other_token, "list_pantry_items")["structuredContent"]["items"] == []
    )
