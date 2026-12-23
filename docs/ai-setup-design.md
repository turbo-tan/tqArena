# AI setup assistant

Status: implementation design, 2026-10-17.

## User flow

After one working model is configured, AI setup opens a dedicated conversation.
The user chooses an existing engine and model (prefilled from the active pane),
then asks questions or requests settings changes in ordinary language. Opening
setup sends no provider request. Send explicitly invokes the selected model.

The assistant sees a redacted configuration, a catalogue of supported settings,
and model profiles. It can explain settings and propose adding/updating engines,
profiles, search and MCP plugins. A proposal is a complete typed patch, never a
shell script. Review shows the concrete before/after diff and why it was proposed.
Only the human Apply button can apply it. Cancel and Close do not change settings.

## Architecture

Use the existing /api/chat stream, provider adapter and tool execution loop.
A setup session is explicitly registered in ConversationStore control records.
Its tool allowlist replaces normal search/MCP tools with two in-process function
tools: arena_setup_inspect and arena_setup_propose. This is the small privileged
tool surface; no external MCP listener, generic HTTP, filesystem or shell tool is
introduced. An external MCP adapter can wrap these methods later without adding
an unrestricted settings server now.

Proposals allow engine upsert, profile upsert, MCP upsert and web-search settings.
All existing engine capabilities and validated profile parameters are available.
Secrets cannot be submitted by the model; existing encrypted credentials remain
untouched. A new credential is entered through the existing vault/Engines UI.
Only allowlisted keys are accepted. Unknown operations and fields are rejected.

Reuse existing configuration and profile validators. Extract config validation
from persistence so proposal preview is side-effect free. Configuration revision
is checked on Apply, as is proposal ID, preventing stale/replaced plans. Proposal
creation neither saves config nor starts a plugin. New or changed enabled stdio
plugins require explicit approval of their command/args; MCP connections start
only after successful human apply. No package downloads/installations are hidden.
Apply is unavailable while that setup session is generating. Records are durable
and expire; rendered output uses existing Markdown sanitization and text nodes.

## UI

AI setup is available from Engines and More. A responsive dialog contains model
selection, streamed conversation, input/Send/Stop, and a reviewable changes panel.
Reuse responsive action icons and accessible labels. Mobile uses full dialog
width; keyboard Escape/Close aborts the active request, preserving history.
Review distinguishes proposed settings from installed plugins and working models.
Tool failures are visible and do not masquerade as successful changes.

## Gates

- Inspect/propose are redacted, typed and side-effect free.
- Cross-session/stale/expired approvals and unknown fields are rejected.
- Credentials and existing unrelated settings survive apply.
- Enabled stdio commands need explicit human approval; disabled registration does
  not execute them. Models have no apply tool.
- Real HTTP fixture model calls both tools and returns streamed answers; human
  review applies a proposal and it persists across reload. Errors/Stop work.
- Browser layout 320/390/768/1280, no script injection, existing suites preserved.
- No live paid-provider call claimed without an explicitly executed live gate.

Source and tests stay on the setup feature branch. Existing owner history and
credentials are never test fixtures. No registry images or external PRs.
