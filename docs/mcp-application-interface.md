# Application MCP interface for Hermes

Accepted 27 November 2026 (Pacific/Honolulu), during a side conversation while the main chat continues UI design. This is the agreed implementation direction after design review, not an implemented MCP service or authorization to resume application development, upgrade Hermes, deploy or push.

## Decision

The custom Mental Loader application will expose an MCP server that our Hermes agent consumes as an MCP client. The direction is **Hermes → our application's MCP tools → shared application operations → application database**. Direct browser actions invoke the same application operations through their existing authenticated APIs.

MCP is a thin tool interface over application capabilities. Household rules, validation, dates, calculations, permissions, transactions, idempotency and integration actions remain in ordinary application code. The MCP adapter must not contain a second implementation of those rules or give the agent direct database access. Hermes continues to own reasoning, provider execution, native sessions, curated memory, skills and delegation.

The current native plugin already wraps authenticated application endpoints. Bulk editing is possible through that mechanism too; the reason for choosing MCP is a standard, discoverable interface for the application's tools. Birthday settings and bulk previews use the same operations as the Events page.

## Meals read access

Connected planning agents can request the Meals grant on the personal MCP endpoint. The server resolves household membership from the active grant. Plan and recipe references are valid only within that household. Existing connections need to reauthorize to add this permission. The grant does not permit direct AnyList writes or expose integration credentials.

| MCP tool | Inputs | Result |
| --- | --- | --- |
| `get_meal_planning_context` | None | Pantry availability, optional quantities and confirmation dates, dietary needs, go-to meals, office days and meal duration, recurring shopping days and places, recent confirmed purchases, household timezone and draft format. |
| `list_most_cooked_recipes` | Optional date range and limit | Recipes ranked by actual number of times cooked, with title, count, last-cooked date, and a plan recipe reference or source link when available. Use last cooked and then title to break ties. |
| `get_meal_plan_recipe` | A plan recipe reference returned by the server | The recipe section from the accepted Markdown, including ingredients, steps and optional photo metadata, or the external source link when the recipe is linked. |
| `submit_meal_plan_draft` | Request UUID, Markdown and optional photos keyed by filename | Draft status and a signed-in review URL. Reusing the same request UUID and content returns the same draft. |

Calculate frequency from current cooking outcomes in the selected date range. Count `made as planned` for the recipe attached to that meal. For a substitution, count the actual recipe if it was linked to one. A substitution recorded as free text can appear as an actual dish with no recipe available. Skipped and unlogged meals contribute no cooks. When the agent uses a recipe again, carry its original reference into the next plan so the cook counts accrue to the same recipe. A known source URL can also identify a reused recipe. Use the actual dish's normalized title only to group unlinked entries and mark those entries as having no verified recipe.

Exercise both reads through the real MCP endpoint in the pilot. A skipped dinner must be excluded, a substitution must count only toward the dish made, and correcting a logged outcome must change the rankings. Check that a grant for another household or a revoked grant cannot list or resolve these recipes. Verify that the same connection can use the ranked list to fetch a recipe from its original plan.

The agent calls the planning-context and most-cooked reads before drafting. A recent purchase provides a hint for meal selection. The response distinguishes it from pantry stock that the user has confirmed is still available.

With draft-submission permission, the planning agent sends the dated Markdown and optional photo attachments to Mental Loader. The app validates the plan and returns a link to its review screen. The draft submission does not accept the plan or send groceries. The signed-in user's approval queues the reviewed additions. Mental Loader's backend calls the AnyList connector using the household's selected list.

## Personal Pantry tools

The `/mcp/personal` endpoint uses `pantry` for read access and `pantry_write` for write access. An existing connection needs a new grant to add either permission. Pantry records what ingredients the household keeps and whether they are running low. Jar size is a rough recipe-planning aid, and actual stock can exceed it because the household keeps backups separately.

| MCP tool | Permission | Result |
| --- | --- | --- |
| `list_pantry_items` | `pantry` | Items sorted by category and name. Optional `category` and `running_low_only` filters can be combined. The text result is a JSON array, and the structured result has an `items` array. |
| `upsert_pantry_item` | `pantry_write` | The full item with `created` set to `true` for a new record or `false` for an update. |
| `bulk_upsert_pantry_items` | `pantry_write` | Created and updated counts and names. The batch is atomic, and replaying it creates no additional items. |
| `set_pantry_running_low` | `pantry_write` | The full item after setting its low-stock flag and recording when it was checked. |
| `delete_pantry_item` | `pantry_write` | The deleted item's name and a deletion receipt. |

Writes match trimmed names case-insensitively. Upserts preserve omitted fields and use `null` to clear optional details. Setting the low-stock flag or deleting a missing item returns a tool error. A low-stock check records a verification time independently of the stock-amount confirmation that Meals uses for grocery suggestions.

## Initial tool surface

These tools use the same conversation-scoped records and planning operations as Events.

| Capability | Tool | Application responsibility |
| --- | --- | --- |
| Inspect people and settings | `list_people`, `get_gift_settings` | Return only accessible records, including household defaults, effective settings and explicit per-person overrides. |
| Capture an explicit gift idea | `save_gift_idea` | Resolve an accessible recipient, validate input and return a durable success receipt under the ownership contract agreed during design. |
| Prepare a bulk edit | `preview_bulk_gift_settings` | Resolve the exact targets, field changes, affected records and current versions without writing the requested settings. |
| Check the edit outcome | `get_gift_edit_receipt` | Return the state or receipt for a reviewed change. The signed-in browser applies the change. |

Prefer bounded operations such as changing selected people's budgets or birthday tasks. Do not expose unrestricted SQL, arbitrary table updates or generic internal API execution.

## Bulk changes and side-panel interaction

For “Set everyone's gift budget to $40,” Hermes resolves the people and sends
their IDs and the new budget to the preview tool. The preview lists the changes
per person. Approved settings update upcoming birthdays and carry into future years.

Both the assistant side panel and Events can display a preview. A signed-in user
applies it. The application binds the approved person IDs and values to the
preview and rechecks permissions and revisions when applying it.

Apply operations use a stable request identity so network retries do not duplicate changes. Reject stale previews with a clear conflict and fresh preview rather than silently overwriting intervening edits. Recheck permissions at apply time. Commit a bounded bulk edit and any required task reconciliation in one transaction; validation failure must not leave a partially changed set. Return saved identifiers, counts and a visible result receipt so the agent reports what actually happened.

Both direct controls and the agent operate on the same authoritative records, so a confirmed agent edit appears in the UI and a manual correction is available to subsequent tool reads. Structured editable planning settings, including budgets, card choices and person defaults, are application-owned. General learned tastes and routines remain native curated memory. Finalize the gift-idea storage and correction contract during design; do not introduce a competing authoritative preference store merely to support MCP.

## Authentication and runtime boundary

The application authenticates each MCP connection/request and derives the actor, household and allowed conversation scope from server-controlled credentials. Tool arguments do not grant a household, role or private-chat identity. A shared household runtime must not gain access to private conversations, and a private runtime must not gain wider access just because its owner can access other records. Browser clients never receive runtime credentials.

Keep MCP access restricted to the capabilities the runtime needs. Preserve account authorization, encrypted external credentials and validated integration adapters in the application. Provider reasoning is not an authorization boundary.

Prefer an HTTP MCP endpoint within the existing backend deployment so the interface does not require an additional hosted service solely for protocol translation. Verify the pinned Hermes runtime's MCP dependencies, supported transport, authentication behavior and server lifecycle during implementation; current upstream documentation alone is not evidence that the deployed runtime is configured or compatible. Do not upgrade Hermes automatically to introduce this interface.

## Implementation order and retained behavior

1. Finish the main chat's UI/onboarding design and define the application-owned person settings and bulk-edit semantics.
2. Implement and test shared application operations for reads, individual changes, previews and bulk apply. Demonstrate the direct UI path with AI unavailable.
3. Add a thin MCP adapter to those operations and configure the existing scoped Hermes runtime to consume it.
4. Verify scope enforcement, shared UI/tool behavior, atomicity, stale-preview conflicts, retry identities and visible receipts. Exercise actual MCP discovery and tool calls without a provider where possible; label mocked provider checks and obtain explicit authorization for paid model checks.
5. Move equivalent agent-facing actions from the native plugin to MCP after parity is established. Preserve working compatibility during the transition and avoid exposing duplicate equivalent tool sets to the model.

The single native no-agent reminder cron job, deterministic dispatch/outbox, application job leases and native conversation/session identities remain in place. This decision does not create another scheduler, memory service or agent framework. The current dispatch endpoint need not be replaced merely because interactive agent tools move to MCP.

For the existing application boundary and memory ownership context, see [architecture](architecture.md), [design decisions](design-decisions.md) and [development handoff](handoff.md). Hermes' upstream [MCP documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp) describes its MCP client support; runtime-specific compatibility remains an implementation check.

## Care MCP

See [Connect Codex](connect-codex.md) for the recommended personal sign-in setup
and past-appointment workflow. The [connection design](codex-connection-design.md)
describes the approved Settings and consent screens.

The Care tools list profile names, read medications and tests for a selected
profile, and add a medication or test to the same encrypted account record
used by Care. Writes require a stable request UUID and return a saved record
receipt. Unknown dates and prescription details can stay blank. A planned
test or a recorded follow-up appears in Care suggestions. The tool records a
test as described by the user, including whether they already had it.

`log_completed_care_visit` records a confirmed past visit. To also create a
booking task for a follow-up the user has yet to book, pass
`booking_follow_up` with a `due_on` date or an `interval` and `interval_unit`.
For example, use `{"interval": 9, "interval_unit": "months"}` for nine months
after the completed visit. The receipt includes the booking task ID, care due
date and scheduled reminder. The default reminder is three weeks before care
is due. Use `"reminder": "none"` when the user asks to skip it.

For an external personal assistant that supports Streamable HTTP and bearer
headers, an operator runs this command against the intended app database:

```sh
uv run python -m mental_loader.cli issue-care-mcp-token \
  --household-id HOUSEHOLD_ID --user-id USER_ID \
  --output .local/care-mcp.json
```

Use the URL from the private file, which is the app origin followed by
`/mcp/care`. Put the token in the client's secret storage and send it as
`Authorization: Bearer TOKEN`. The token is Care-only and expires after
30 days. Issuing a new one replaces the previous token. Use
`revoke-care-mcp-token` with the same IDs to revoke it. Account recovery
also revokes active Care tokens.

Operator-managed Planner credentials use the same 30-day lifecycle. Run
`issue-planner-mcp-token` with the same arguments and a different output
file, use the returned `/mcp/planner` URL, and revoke it with
`revoke-planner-mcp-token`.

For the built-in Assistant, first register a separate isolated runtime for a
private chat where the account holder is the sole participant. Then run:

```sh
uv run python -m mental_loader.cli enable-care-mcp-runtime \
  --household-id HOUSEHOLD_ID --user-id USER_ID --conversation-id CHAT_ID
```

This enables Care tools on the existing `/mcp` connection for that runtime.
Restart the private runtime if it has cached its tool list. The chat remains
owner-only because its history may contain Care details. The shared Assistant
and other private chats keep their existing tool scopes. Revoking that runtime
through the existing `revoke-runtime` command stops its access.

Example requests include “Add the prescription I collected yesterday to my
Care profile” and “Record my blood test for Tuesday.” The assistant should
ask for missing details that matter, such as which profile the user means,
and then report the tool receipt. Proactive appointment check-ins are future work.

## Birthday implementation

The application now serves stateless Streamable HTTP at `/mcp` under the existing runtime bearer scope. The pinned Hermes client discovers it as `mental_loader` via environment references for the origin and credential. Browser calls use sign-in cookies and the same planning operations. The MCP surface exposes people and settings reads, explicit gift idea capture, bulk preview, and edit receipts. The signed-in browser performs apply and undo. No model-provided flag can approve a write. Preview, apply and undo are scoped to the selected app conversation. Existing native task and reminder tools remain available and have no equivalent in this MCP tool set.

Household defaults, per-person overrides and gift ideas are scoped to the selected
conversation. Each person can inherit household values and override individual
settings. Notes and gift progress belong to a dated birthday. Bulk changes show
the changed settings per person. Review expires after 30 minutes. Undo restores
the prior values and inheritance if the planning settings have stayed the same
since apply.

A household owner can opt in from Events after connecting Google Calendar in Settings. The owner reviews candidates privately and can select any combination, select all, or deselect all. Only chosen names and dates are imported into the shared conversation. Removing someone hides their synced birthdays and stops their preparation reminders. Their saved ideas and plans are retained for reselection. The source is Google's typed birthday events on the primary calendar, excluding the owner's own date and other significant dates. The existing no-model reminder tick checks for a weekly refresh. **Manage sync → Sync now** refreshes on demand. New candidates stay unchecked and prompt the calendar owner to review them from Events or the Assistant. Birthday settings create the selected celebration tasks. Advance notifications are a separate private opt-in. With AI enabled, gift preparation can queue a gift suggestion under the existing request limits.

The application stores a known `birth_date` separately from each dated `occasion_date`. The reminder tick creates the next manual celebration with a fresh plan and tasks. Google Calendar continues to supply dates for synced celebrations, and a user can add the full birth date in the app. The scoped MCP reads include `age_at_occasion` and `milestone`. Age is unknown until a full birth date is available. The app marks 18, 21 and decade birthdays from 30 onward as milestones.

For an existing local Hermes environment, install the locked dependency in place with `uv sync --project .local/hermes-runtime --frozen --no-dev --extra mcp --inexact`. Run `uv run python -m mental_loader.cli setup-hermes` and restart the local app and gateway to activate the new endpoint, schema revision and client configuration. The hosted and scoped container build recipes include the locked MCP extra. See [Google's event types reference](https://developers.google.com/workspace/calendar/api/guides/event-types#birthday) for typed birthday coverage.
