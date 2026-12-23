# 6. Attach files, then find the conversation again

Goal: send two files, restore the same chat and carry its files through export/import.
The two supplied documents describe a fictional community event.

## Try a ready-made example without a model

From the repository root:

```sh
uv sync --locked
uv run --no-sync python demo/sandbox.py --history
```

Open the printed URL, then **All chats** in the sidebar. Find **History demo: Cedar Community Day**.
It already contains a user message with both files and a clearly scripted reply.
This starts an isolated instance: your normal saved history is never opened.
The fixture reply is not an answer-quality demonstration.

## Upload and ask with a real model

In your normal Arena instance:

1. Start a new chat and select a model. Use the composer's **+ > Files**.
2. Select [event-brief.md](files/event-brief.md) and [budget.csv](files/budget.csv).
   Check both filename chips appear before sending. Remove a chip to exclude a file.
3. Send:

```text
Read both attached files. Give the event hours, volunteer count, total planned
spending and money left under the cap. Show the arithmetic and name the source
file for each fact. Identify one important unknown. Do not invent missing facts.
```

Check: 10:00-15:00, six volunteers, GBP 520 planned (350 + 50 + 120), GBP 80 left
(600 - 520). A confirmed wet-weather venue is missing. These are manual answer
checks, not measured model results. Attaching a CSV supplies text; it does not
execute spreadsheet formulas or automatically run Python.

## Restore and continue

1. Wait for the reply to finish. Open **All chats** and use **Rename** in the menu
   of this chat to name it "Cedar planning".
2. Start a new session, or refresh the page. Open All chats, search `Cedar planning`
   and open that row. The saved messages and file links should return.
3. Open/download each attachment and check it is the original file. Ask a follow-up
   such as "What information is missing before confirming the event?" without
   uploading the same files again. The model receives the restored conversation.

Closing a browser tab does not delete normal history. Stopping and restarting a
normal Arena instance preserves it when the same data directory/volume is used.
**Stopping this demo sandbox deletes its temporary history and files.**

## Export, import and delete

1. In All chats, use **Export** in the menu of this chat. Keep the downloaded JSON private: it
   contains the conversation and bundled attachments, not just the chat title.
2. Use Import to select that JSON. It creates a separate conversation. Open it and
   check both attachment downloads still match the originals.
3. Delete only the imported copy with **Delete** in its menu and confirm. The original
   conversation should remain. Chat deletion is not a secure-erasure guarantee;
   exports, backups and other copies can still contain the content.

Attachments and knowledge collections serve different purposes: attachments
travel with a conversation; a knowledge collection is explicitly selected for
retrieval. Uploading a chat attachment does not add it to a knowledge collection.
Supported uploads: UTF-8 text/code/CSV, extractable PDFs, PNG/JPEG/WebP, 20 MiB
combined. Images need a vision-capable model; scanned PDFs need OCR first.

## Check the example automatically

```sh
uv run --no-sync python demo/sandbox.py --port 0 --history --check
```

This makes one scripted fixture chat request, verifies saved history, checks the
attachment bytes after export/import, then removes its temporary data. It uses no
real model endpoint and no paid provider. Keep real credentials out of the sandbox.

## Screens from the walkthrough

These are real UI captures using fictional documents and a scripted fixture reply.
Displayed fixture timing is not measured model performance.

![Find, rename and export the saved conversation](screenshots/history.png)

![Restored conversation with downloadable attachments](screenshots/restored-attachments.png)
