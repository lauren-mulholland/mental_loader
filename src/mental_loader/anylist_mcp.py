"""Server-side access to the selected household's AnyList MCP shopping list."""

import json
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from mental_loader.application import ApplicationError


class Destination(BaseModel):
    id: str = Field(min_length=1)
    name: str


class RemoteItem(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    checked: bool
    quantity: str | None = None


class ListSnapshot(BaseModel):
    list: Destination
    items: list[RemoteItem]


class AddedItem(RemoteItem):
    result: str


class DeliveryReceipt(BaseModel):
    list: Destination
    results: list[AddedItem]


class AnyListMCP:
    def __init__(self, settings):
        self.url = settings.anylist_mcp_url
        self.token = settings.anylist_mcp_token
        self.household_id = settings.anylist_household_id
        self.list_id = settings.anylist_list_id

    def available(self, tenant):
        return bool(self.url and self.token and self.list_id and tenant.id == self.household_id)

    def call(self, tenant, tool, arguments, schema):
        if not self.available(tenant):
            raise ApplicationError(409, "AnyList is not connected for this household.")
        url = urlsplit(self.url)
        if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
            raise ApplicationError(503, "The AnyList connection needs attention.")
        try:
            response = httpx.post(
                self.url,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2025-06-18",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": {"list": self.list_id, **arguments}},
                },
                timeout=httpx.Timeout(8, connect=3),
            )
            response.raise_for_status()
            result = response.json()["result"]
            if result.get("isError"):
                raise ValueError("MCP tool error")
            value = result.get("structuredContent")
            if value is None:
                value = json.loads(result["content"][0]["text"])
            value = schema.model_validate(value).model_dump()
            if value["list"]["id"] != self.list_id:
                raise ValueError("Unexpected AnyList destination")
            return value
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as error:
            raise ApplicationError(
                502, "AnyList could not confirm the request. Check again before retrying."
            ) from error

    def read(self, tenant):
        return self.call(tenant, "get_list_items", {"include_checked": True}, ListSnapshot)

    def add(self, tenant, items):
        return self.call(tenant, "add_items", {"items": items}, DeliveryReceipt)
