# 5. Save a reusable workflow

Goal: reuse a prompt and preferences without silently changing other conversations.

## A prompt template

In **Library > Prompts**, make a **New prompt** named "Decision memo":

```text
Compare {{option_a}} and {{option_b}} for {{goal}}.
Give a small trade-off table, list missing evidence and recommend the next
reversible step. Do not invent measurements or treat a preference as a fact.
```

Use it with `local keyword search`, `configured embeddings`, and `searching a small
handbook`. **Use** asks for the three fields and fills the message box; inspect the text before sending.
The sandbox already includes this template.

## Explicit memory

Add "I prefer concise answers with a short trade-off table" under
**Library > Memory**. Choose **Change** on the card **This chat uses**, switch on
**Use my memory** and Save. Edit or disable that memory and try a fresh request. Other conversations
do not opt in automatically, and a model is not guaranteed to follow a preference.

## Organisation and schedules

In **All chats**, open the menu of the chat, **Folder and tags**: put it in folder "Learning", add tags `demo` and
`retrieval`, and pin it. Use the filter to find it again.

Switch on **Scheduled prompts** in **Add-ins**, choose **Open**, and create a **paused** schedule named "Review my decision"
with a 60-minute interval and 256-token cap. Leave the box that starts it off.
Creation does not run a model. Switch it on or run it only if you intend provider work
and possible charges; schedules require a configured, unlocked vault and a running
Arena process. Delete the paused schedule when finished.

## Account isolation (optional, owner only)

In **Settings > Privacy and accounts**, make a **New account** with one connection, no tools and a small output cap.
Sign out and sign in as that member in a separate browser profile. Check that the
owner's conversations and knowledge collection are not visible. Add a member-only
note, then sign back in as owner. Do not expect shared Rooms or collections:
cross-account sharing and SSO are not implemented. The same page has two-step
sign-in; save recovery codes privately rather than adding them to a prompt or memory.
