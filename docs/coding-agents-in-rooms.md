# Coding agents in a Room (OpenCode as a participant) - design, 2026-11-07

Goal: launch an IDE such as OpenCode with the discussion attached, the same way an external agent joins a Room.
Design screens: tqArena Room Redesign canvas, boards 11 (phone) and 15 (desktop).

## What exists today (docs/provider.md)

Two separate pieces, built in October:

1. **Arena as a provider.** OpenCode (or Pi) points its model at Arena's OpenAI-compatible endpoint with an inference key.
   Model `arena-auto` answers with one expert; `arena-team` drafts, has another model review, and an expert writes the
   final answer. OpenCode keeps its own tools and approvals; Arena never runs a tool for it.
2. **Live client sessions.** A small plugin (`plugins/opencode/tq-arena.ts`) inside OpenCode connects *outbound* to Arena
   over a WebSocket with a connector key (the way a Loom agent connects with its agent key). Arena then shows that
   project's sessions under More > Live client sessions: watch, send a follow-up (`promptAsync`, queued while busy), Stop
   (`abort`). It already reports when a session waits for a permission.

What is missing: the two never meet a Room. A discussion cannot hand work to a coding session, and the session's work
does not come back into the discussion.

## Proposal: the coding session is a Room participant

A Room participant today is a model profile. Add a second kind: **a coding agent**, backed by an attached OpenCode session.

| | model participant | coding-agent participant |
|---|---|---|
| added from | People > Add a participant > pick a model | People > Add a participant > Coding agent > pick a live session (or start one) |
| name | `@claude` | `@coder` |
| receives | every routed message | only messages that @mention it, or the chair's hand-off (`/handoff`) |
| replies with | text | work cards: files read and edited (+/- lines), commands, a short summary when idle |
| needs you for | nothing | permission requests, shown as Allow once / Always for this kind / Deny cards in the room |
| speaking rules | Speakers, Follow-ups | never chosen by the moderator; never counts toward Speakers |

### Flow

1. Owner opens OpenCode in a project with the plugin installed (as now). The session shows up in Sessions.
2. In a Room: People > Add a participant > Coding agent > pick the session, name it `@coder`. The Room stores the
   participant as `{kind: "client", session: <arena session id>}`.
3. The discussion runs as usual. When the owner (or the chair through `/handoff`) writes `@coder ...`, Arena sends the
   message with a short context header (room name, the chair's latest summary, the last N messages that mention
   `@coder`) through the existing follow-up command. Busy sessions queue exactly as today.
4. The plugin's snapshots already carry the session's messages and status. Arena turns new tool parts into work cards in
   the Room thread and posts one summary message when the session goes idle. The models in the Room see that summary
   (not the raw tool output) on their next turn, so they can review the change.
5. Permission requests: the plugin reports `permission.updated`; the Room shows the card; the owner's answer goes back as
   a new `permission` command the plugin answers through OpenCode's SDK. **This is the one new plugin command.**
   Until it lands, the card says "Approve in OpenCode" and links there.
6. Open in OpenCode: a button that copies the attach command for that session (or opens the OpenCode web view when
   the project runs one).

### Starting a session from Arena (phase 2)

"Start one" in step 2 would launch `opencode` headless in an allowed project folder on the Arena host, with the plugin
and the Arena provider preset, so the session's own model calls can go to `arena-team` (the Room's models write the
code, reviewed). Guard rails: a project allowlist in Settings > Coding agents, one session per project, the owner's
browser login required, no command execution without OpenCode's own permission flow. Verify OpenCode's headless /
server mode and its SDK permission reply call on the installed version before building this.

### How the connection works

The outside agent connects out to Arena with its own key, Arena never reaches into the
machine, keys never go in URLs, and one key per trusted client. The Room only adds routing (who gets a message) and
presentation (cards, approvals).

## Work items

1. Participant kind `client` in room_store.py and the People sheet (pick a live session).
2. Routing: deliver @coder messages through `ConnectorManager` follow-up; exclude client participants from the moderator.
3. Thread: work cards from session snapshots; idle summary message.
4. Plugin: `permission` command (reply allow / always / deny) and its tests.
5. Phase 2: headless launch from an allowlist.

Each item ships with an e2e test on the disposable OpenCode fixture (`scripts/provider-client-smoke.py` setup).
