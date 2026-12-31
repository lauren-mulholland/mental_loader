# Product requirements

Agreed baseline: 26 October 2026; product direction updated 25 November 2026. Implementation status lives in [feasibility.md](feasibility.md).

## Purpose and users

Mental Loader reduces household mental load by remembering responsibilities, identifying
preparation work, and prompting the right person with a useful next action. It should reduce
both forgotten tasks and the effort of deciding what to do next.

The initial user is the project owner, using a laptop and iPhone. Later, friends should be
able to use the same application with their own isolated households. A household can have
multiple members, and a person may belong to multiple households. Individual accounts,
membership and permissions are required before sharing beyond the personal pilot.

## Product direction: a household app that works with existing agents

Mental Loader is the home for household records, direct editing, and reminders. The owner
uses an existing agent for new conversational workflows through scoped MCP tools. Keep the
built-in Hermes Assistant as a fallback and freeze feature work on it. See the
[external-agent plan](external-agent-plan.md) for the transition and hosting choices.

Over time, provide category views for Events, Meals, Shopping, Stock/Supplies and other
household responsibilities. Introduce categories incrementally.

Users must be able to view, add, edit and complete supported records directly in the UI
without sending a chat message. Examples include adding a shopping-list item, updating
reported stock, reviewing events and editing a meal plan. Ordinary record operations use
deterministic application code and do not require a model call. Chat and direct UI actions
operate on the same authoritative household records, so a change made through either
surface is visible through the other.

Use the agent for work involving judgement, synthesis or uncertain inputs: proposing meals,
suggesting gifts, interpreting natural-language requests and identifying useful next steps.
Keep scheduled reminders dependable regardless of which agent the owner uses.

## Adaptive onboarding (fast follow after personal deployment)

Start by asking what the user wants the app to manage. Offer relevant categories and allow
multiple selections, skipping, resuming and adding categories later. Ask only follow-up
questions appropriate to the selected areas. Do not require a complete household inventory
before delivering a useful result.

For meals, collect who is eating, dietary requirements/allergies, favourite meals or foods,
usual staples and realistic cooking time. Ask about budget, equipment and shopping routines
when needed. Distinguish usual staples from timestamped confirmation of current stock.
Offer an initial meal suggestion or small plan after the essential questions.

Keep selected categories and onboarding progress in explicit household-scoped application
records. Keep editable household facts, transactional lists, stock and plans in structured
records. General preferences can live with the agent. Provide a way to inspect and correct
app-owned answers so subsequent suggestions use the current values.
These screens and records are planned, not implemented in the current spike.

## Intended capabilities

| Area | Requirements |
| --- | --- |
| Occasions and gifts | Read relevant Google Calendar events; remember which people receive gifts, preferences and budgets; calculate preparation deadlines; suggest gifts; track purchased/prepared status. |
| Cultural occasions | Support events such as Mother's Day and Christmas according to household country, traditions and preferences. Do not infer that every event applies to every household. |
| Meals and groceries | Store browsable accepted Markdown plans, show their recipes with optional photos, and record cooking outcomes separately. Let users send a liked recipe to AnyList from its viewer. Let users edit dietary needs, go-to meals, office days, cooking time and shopping days with optional destinations. Give authorized agents read access to preferences, recent cooking outcomes and the most-cooked recipes. Send reviewed grocery additions to the shared AnyList list. |
| Pantry knowledge | Separate usual cupboard staples from recently confirmed stock. Store when and how stock was reported, with an optional free-text amount. Deduct confirmed stock only when quantities can be reliably compared. Surface uncertainty during grocery review. |
| Recent groceries | Suggest purchases from newly observed AnyList checkoffs on the selected shared list. Let shoppers confirm or correct the trip and log purchases manually. Give authorized meal-planning agents access to recent confirmed purchases as possible stock. |
| Appointments and supplies | Track household members' appointments, booking follow-ups, medication replacement and vaccination-related reminders using supplied or confirmed dates/instructions. |
| Email-to-calendar proposals | In a future opt-in workflow, detect upcoming events in a connected inbox, such as a daycare notice, and ask for approval before adding them to the user's designated Google appointments calendar. See [Events redesign](events-redesign.md#future-capability-add-calendar-events-from-email). |
| Home responsibilities | Extend later to chores, maintenance, repairs and seasonal tasks. Associate responsibilities with an owner rather than defaulting everything to the organiser. |
| Proactive help | Deliver timely reminders and suggested next actions; eventually support quiet hours, grouped digests, snooze, completion, cancellation and reassignment. |
| Memory and history | Preserve existing Assistant history. Keep authoritative facts such as task status and stock observations in structured app records. Let users inspect, correct and delete stored information. Agents can carry their own conversational context and reusable procedures. |

An occasion and its preparation are different records. For example, a birthday may lead to
choosing, ordering and wrapping a gift, each with its own deadline and completion state.

### Celebrations for a wider release

Before offering the app to other households, expand Events beyond the personal pilot's
holiday list. Let households choose which occasions they observe, including Hanukkah and
Eid, and add their own celebrations. Support regional or tradition-specific dates and
let households confirm or override dates when local observance varies. A household should
be able to plan for more than one regional version of an occasion when family lives abroad.

## Interaction and constraints

- One responsive web application must work on laptops and phones. A PWA provides optional
  Home Screen installation and push; App Store distribution and native app reviews are outside scope.
- Keep Planner, Events and Care directly usable on phone and desktop. Users can switch
  to their chosen agent for conversational workflows and return to relevant app records.
- A notification should explain why it appeared and offer a small next action. Completed
  or cancelled tasks should stop generating new reminders.
- Saved changes and reminder schedules must survive a closed browser. Preserve existing
  Assistant transcripts and request status.
- Scheduled work requires a running backend and a reliable trigger. Phone push testing
  needs trusted HTTPS and device permission.
- Keep running costs low. Use deterministic code for required actions, inexpensive model
  routes for appropriate requests, bounded delegation and visible usage limits.
- Record relevant sources and confirmation dates for remembered facts. Ask when dates,
  preferences or identity are ambiguous.

## Household privacy and control

Each household's records, credentials, conversations, agent context and notifications must
remain isolated. Tenant identity comes from authenticated application context or a bound
tool credential, never from a household ID selected by the model.

The intended account design starts with owner/member roles. Conversations should be private
to their participants unless deliberately shared; household membership must not automatically
expose every conversation. These permissions are not implemented in the access-code spike.

Keep notification previews generic where they might expose personal or health details.
Health features organise supplied information; they do not determine clinical schedules,
diagnose conditions or generate medication instructions. Purchases, bookings and messages
to other people are outside the initial POC; future support needs explicit user acceptance.

## First useful outcome

The first complete household workflow should notice an upcoming birthday for someone on the
gift list, create preparation tasks, send an actionable reminder, suggest gifts when wanted,
and stop the relevant reminders when the gift has been bought.

The next validation is one Planner task and reminder created through an external agent and
visible in the production app. Test iPhone delivery after that workflow is live. See the
[implementation plan](implementation-plan.md).
