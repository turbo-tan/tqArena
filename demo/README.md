# Learn TQ Arena by doing

Start with a small task, inspect what happened, then change one setting.
All sample business names, policies and numbers in this folder are fictional.

| Demo | What you will learn | Needs a real model? |
| --- | --- | --- |
| [Compare answers](01-compare/README.md) | Two windows, model controls and honest metrics | Yes |
| [Design together](02-room/README.md) | Two agents, mentions, critique, synthesis and SVG preview | Yes |
| [Ask your documents](03-knowledge/README.md) | Upload, retrieve, cite and check missing evidence | Yes for answers; no for retrieval |
| [Add a tiny MCP tool](04-mcp/README.md) | Register a tool, allow it and inspect its result | A tool-capable model |
| [Make a reusable workspace](05-workspace/README.md) | Templates, memory, folders and paused schedules | No for setup |
| [History and attachments](06-history-attachments/README.md) | Upload, restore, export/import and check file contents | Optional; scripted example included |

## Sandbox preview

![Two scripted participants in the learning Room](screenshots/room.png)

This is an actual sandbox capture. Replies and displayed metrics are synthetic;
the real-model walkthrough teaches the design-and-review task.

## Try the interface without an account or model server

From the repository root:

```sh
uv sync --locked
uv run --no-sync python demo/sandbox.py
```

Open the printed localhost URL. The sandbox provides two **scripted fixture**
participants, a ready-made Room, a fictional knowledge collection and a prompt
template. It uses a fresh temporary data directory and deletes it on exit.
Stop with Ctrl+C. It does not read your existing Arena configuration, load a
model, enable MCP tools or call a paid provider. It does not download a model.
Initial `uv sync` downloads Python dependencies; everything the page needs is in the app.

**Fixture replies and timing figures are synthetic.** Use this sandbox to learn
the controls, not to judge reasoning, grounded answers or engine performance.
For the real-model demos, use your normal Arena instance and configure your own
engines. Do not add real credentials to the disposable sandbox.

```sh
# Check the sandbox's actual HTTP setup and retrieval, then stop it.
uv run --no-sync python demo/sandbox.py --port 0 --check

# Use another loopback port, or 0 for an automatically selected port.
uv run --no-sync python demo/sandbox.py --port 7863
```

## Use the demos with real models

Start Arena normally, connect a model in **Settings > Connections** and save a model
profile. A second window or Room participant may use the same engine with a
different profile; two model servers are not required. Provider requests can cost
money. The tutorials never automatically change an existing instance or submit
model requests for you.

Docker users can follow the UI walkthroughs after starting their normal protected
instance. `sandbox.py` runs from a source checkout; it is not a container entrypoint.
Do not enable test mode on your normal service.

For a prefilled chat with two attachments, run `uv run --no-sync python demo/sandbox.py --history`.
See the [history and attachment walkthrough](06-history-attachments/README.md).
