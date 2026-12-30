# Codex connection

The user approved the [interactive connection design](mockups/connect-codex.html).
Mental Loader adds **Connect Codex** under **Settings → Your account**. The section
shows one server URL, a copy action, and the active connection and disconnect
action. The user adds the URL as a Streamable HTTP server in their other Codex
environment and selects **Authenticate**. Mental Loader uses its regular sign-in
and household selection before presenting the requested access. Planner events are
included. Private Care and selected-calendar history require an explicit opt-in.
The consent page identifies the active household and the signed-in account.

This replaces manual token setup as the primary personal Codex setup. The
existing calendar controls, sign-in actions, and CLI credential commands
keep their locations. Existing personal bearer endpoints and the built-in
Assistant keep their callers. The preview-only **Preview Codex sign-in** and
simulated Codex screens illustrate steps performed in Codex. The app implements
its settings controls and consent screen.

The first increment supports a single revocable connection per app account
and household from a local Codex client. A fresh authorization replaces
that connection. Managing multiple named connections, remote-hosted
clients, and separate read/write grants are later increments.

## Muse OAuth and agent connections

The user approved the [Muse OAuth consent design](mockups/muse-oauth-consent.html). Muse starts OAuth through Poppy discovery. Mental Loader uses the existing sign-in and household selection, then identifies Muse on the consent screen and shows Planner access. Regular MCP clients use the same screen with an MCP client label and keep the existing optional Care permission. The consent screen explains when allowing a connection will replace another active connection.

**Copy URL** and **Disconnect** stay under **Settings → Your account**. The section is called **Agent connections**, and the active connection shows Muse or MCP client. **Allow access** and **Cancel** stay on the consent screen, and both return to the requesting client. The mockup simulates that return and provides preview controls for revisiting Settings and consent.

This increment supports one active OAuth connection per account and household. Concurrent grants and Care access through Poppy are deferred.
