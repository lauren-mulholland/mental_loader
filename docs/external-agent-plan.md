# External agents and the Hermes transition

## Product decision

Mental Loader owns household records, the phone and desktop UI, permissions, and reliable reminders. The owner's existing agents are the default for new conversational workflows. MCP exposes selected application operations so agents can read and act on the same records as the UI.

Keep the built-in Assistant, saved conversations and Hermes configuration available as a fallback for now. Freeze feature work on embedded chat, native agent memory, delegation and prompts. Spend on Hermes only where needed to preserve household jobs or safely turn the service down. Proposed changes to navigation or Assistant interactions go through an interactive mockup and design approval before implementation.

## 1. Get Planner working in production

Deploy the current Planner to a reachable production instance and verify sign-in and a direct task edit from the phone. The current hosted data is disposable pre-production data. A backup or migration of that data is optional, and a fresh instance is acceptable.

Confirm that the host will remain available long enough for the pilot. Keep the existing Hermes scheduler for this release. While Hermes runs, the Web, Hermes and Postgres services still use hosting resources. Confirm any paid renewal separately. [Railway pricing](https://docs.railway.com/pricing/plans)

If model spend is a concern, the release can set `AI_ENABLED=false` on Web. This pauses model-backed replies and automatic birthday gift suggestions. The Assistant, saved chats and `/remind` stay available, and the Hermes scheduler continues to run. The checked-in Railway definition currently pins the flag to `true`; use the same setting in the deployment configuration if the pause needs to persist through an infrastructure apply. Restore inference by setting it back to `true` and redeploying Web with the gateway and credentials available.

## 2. Pilot one external agent with Planner

Choose the agent the owner already reaches for on the phone. First verify it can discover and call remote MCP tools using an authentication flow the app can support. Check compatibility before building a connector or changing authentication. Today `/mcp` uses runtime credentials for birthday and gift workflows, `/mcp/care` supports account-scoped external access to Care, and Planner tasks and schedules have no equivalent MCP tools. A Hermes credential or a Care token is unsuitable for a Planner pilot.

For the first slice, let one account create one Planner task with an optional one-time reminder and read back its saved details. Reuse the Planner operations and app rules. Start with the account's authorized non-Care scope, use a revocable credential limited to the pilot operations, and bind scope on the server. Save the task and reminder together, protect against duplicate writes on retry, and return a receipt with the saved task and local reminder time. Include a link to the signed-in task view if the app already supports a suitable route. Any new navigation or interaction design needs its own review.

Keep one portable household instruction file and load it into the chosen agent's configuration. Tell the agent when to check existing tasks, when to clarify an ambiguous date, and how to report a successful save from the receipt. Introduce a reusable skill when a workflow repeats. Consider a subagent only when a specialist needs a distinct context or tool scope.

**Production gate.** From the phone, ask the connected agent to create a Planner task with a one-time reminder. Verify the receipt and that the task and schedule are visible in the signed-in app. Verify direct Planner use on phone and desktop, retry deduplication, and rejection of expired credentials and out-of-scope records. Repeat the workflow during everyday use and notice when switching apps is necessary and whether the task link helps. App-side review remains the approval path for existing bulk gift changes.

## 3. Test notification delivery after the pilot is live

Schedule a test reminder through the live workflow. Close the browser and check that the notification reaches the iPhone, then open the task and complete it in Planner. Use the existing Hermes job for this test so the result establishes a baseline for any later scheduler changes.

## Deferred hosting optimization: move the scheduler off Hermes

The current Hermes job runs every minute and calls the app's reminder dispatch endpoint. The same tick checks birthday rollover and sync, holiday rollover, and appointment refresh. Inventory those jobs and preserve their ownership, retry and permission behavior during cutover.

Reuse the dispatch logic and outbox from a host-appropriate scheduled command. Prefer one scheduler, with a credential limited to dispatch if the trigger calls an endpoint. Choose the trigger after deciding where the app will run and what reminder delay is acceptable. Railway's native cron allows a minimum five-minute interval and can start late, so it changes the current timing. If near-minute delivery matters, choose a trigger that can meet it. [Railway cron jobs](https://docs.railway.com/cron-jobs)

Remove hosted Web's startup and deployment dependencies on a live Hermes service in the paused configuration. Today `deploy/start.py` requires Hermes connection settings even with AI disabled. Check the startup path and Railway service references before stopping Hermes.

**Cutover gate.** Verify the new tick on test data, including retry and restart, existing reminder schedules, the other periodic jobs and iPhone push with the browser closed. Switch the active trigger without running both against live data. Verify a real due reminder and catch-up after interruption, then stop Hermes compute and retain its state. Roll back by disabling the new trigger and restoring the old Hermes job. Compare hosting usage after cutover to confirm the savings.

## Other deferred work

- Removing the Assistant or its history, migrating native memories, or redesigning navigation.
- A custom agent runtime, broad agent access to household data, and specialist orchestration.
- Full Planner MCP parity and exposure of additional categories before the first workflow earns regular use.
