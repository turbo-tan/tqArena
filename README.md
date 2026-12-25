<p align="center"><img src="docs/assets/tqarena-mark.svg" alt="" width="72"></p>

<h1 align="center">tqArena</h1>

<h3 align="center">Chat with your own models, compare them, and let them work together.</h3>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.12%20--%203.14-3776AB?logo=python&logoColor=white" alt="Python 3.12 to 3.14"></a>
  <a href="docs/README.md"><img src="https://img.shields.io/badge/docs-read-0A7BBB" alt="Documentation"></a>
</p>

<p align="center">
  <a href="docs/clips/chat-with-a-folder.mp4"><img src="docs/clips/chat-with-a-folder.webp" alt="A chat answers from two files in a folder" width="760"></a><br>
  The model reads two files in a folder and answers from them. <a href="#what-you-can-do">More clips</a>
</p>

## News

- **2026-12-24**: Old sessions of Claude Code, Codex, Antigravity and OpenCode, in the folder of a chat.
- **2026-12-24**: A chat can work in its own copy of the project folder, on its own branch.
- **2026-12-24**: Changes in the folder of a chat: look, undo, commit, open a pull request.
- **2026-12-23**: New: **Smart Compare**, two answers with the names hidden until you vote.
- **2026-12-23**: A project folder and tools now belong to one chat.
- **2026-12-23**: A new, simpler design for the whole app. 3D scenes run without internet.
- **2026-12-16**: Notebooks, and pictures from a local image model.

## Overview

tqArena is a web page that runs on your computer and talks to the models you choose. It works with
[tqLLM](https://github.com/turbo-tan/tqllm), llama.cpp, vLLM and other OpenAI-compatible servers, and with online services if
you add a key. Your chats and settings are saved on your computer. One install can bring tqLLM along: tqArena then offers a
model that fits your graphics card, and downloads it only after you say yes. Or connect a model server that you already have.

## Quick Start

1. Install [uv](https://docs.astral.sh/uv/) once. It also gets Python for you.
2. Get a copy of this repository: download and unpack it, or use `git clone`.
3. Open a terminal in that folder and start tqArena:

<details name="quick-start" open>
<summary><strong>With a model for your graphics card</strong>: Linux or WSL with NVIDIA (16 GB or more), Mac with Apple Silicon (macOS 26, 24 GB or more)</summary>

```sh
uv tool install --python 3.13 ".[engine]"   # tqArena and tqLLM, about 2 GB on the disk
tqarena                                     # stop it with Ctrl+C
```

The page opens in your browser. It shows a model for your card and the size of the download. Press **Download and start**. If
something is missing, for example the graphics driver, the page says what. More: [Install with a model](docs/install.md)

</details>

<details name="quick-start">
<summary><strong>Any other computer, or your own model server</strong>: Linux, macOS or Windows</summary>

```sh
uv sync               # the first time, this downloads what tqArena needs
uv run tqarena        # stop it with Ctrl+C
```

Open [localhost:7860](http://localhost:7860/). Port in use? `uv run tqarena --port 7862`, then open `localhost:7862`.

</details>

<details name="quick-start">
<summary><strong>Without a terminal</strong></summary>

Double-click `Start-Arena.cmd` on Windows or `Start-Arena.command` on macOS. The page opens by itself.

</details>

<details name="quick-start">
<summary><strong>Docker</strong></summary>

```sh
docker compose build
docker compose run --rm -it --entrypoint python arena -m tq_arena.server --init-vault   # choose a name and password
docker compose up -d --wait
```

Open [localhost:7860](http://localhost:7860/) and sign in. More: [Docker](docs/getting-started.md#docker)

</details>

<details name="quick-start">
<summary><strong>Just look around, without a model</strong></summary>

```sh
uv sync
uv run --no-sync python demo/sandbox.py
```

Open the address it prints. The answers there are made up, and everything is deleted when you stop it.

</details>

**Without tqLLM, connect a model.** tqArena looks for servers on this computer. If it does not find yours, choose **Enter an address**,
for example `localhost:8086`. No server yet? Install [tqLLM](https://github.com/turbo-tan/tqllm) and run `tqllm serve`.
Step by step: [Getting started](docs/getting-started.md)

## What you can do

The previews play here. Click one to get the full clip (mp4). The models in the clips are real and run locally. Where a clip is
sped up, it says so.

### Old sessions

Read what Claude Code, Codex, Antigravity and OpenCode did in a folder, and go on with your own model.

<a href="docs/clips/old-sessions.mp4"><img src="docs/clips/old-sessions.webp" alt="An old Claude Code session is found, read and continued in a chat" width="640"></a>

### Compare

One question, two models side by side.

<a href="docs/clips/compare.mp4"><img src="docs/clips/compare.webp" alt="Two models answer the same question next to each other" width="640"></a>

### Smart Compare

Two answers, names hidden until you vote. Smart Compare is off at first. Switch it on in **Add-ins**, then save two
[model profiles](docs/tools-and-profiles.md#model-profiles) (the same model with different instructions is fine).

<a href="docs/clips/smart-compare.mp4"><img src="docs/clips/smart-compare.webp" alt="Two answers without names, then a vote" width="640"></a>

### Rooms

Ask models with different roles in one thread. Write `@name` to ask one of them.

<a href="docs/clips/room.mp4"><img src="docs/clips/room.webp" alt="A planner and a critic answer in one Room" width="640"></a>

### Tasks

Give work to an agent and approve the result. An agent is one of your own models, or a program like Claude Code or Codex.
Switch on **Tasks and agents** in **Add-ins**. [How it works](docs/tasks.md)

<a href="docs/clips/task.mp4"><img src="docs/clips/task.webp" alt="A local model takes a task, and the result is approved" width="640"></a>

### Web search

Your model looks things up and shows what it found. [How it works](docs/web-search.md)

<a href="docs/clips/web-search.mp4"><img src="docs/clips/web-search.webp" alt="A local model searches the web and answers" width="640"></a>

### Your documents

Answers from your own files, with the place where they stand. [How it works](docs/ask-your-documents.md)

<a href="docs/clips/documents.mp4"><img src="docs/clips/documents.webp" alt="A question about a document, answered with a link to the passage" width="640"></a>

### 3D scenes

Ask for a scene and see it move. Web pages and drawings open in the same preview.

<a href="docs/clips/3d-scene.mp4"><img src="docs/clips/3d-scene.webp" alt="A sailboat moves in the preview" width="640"></a>

### Notebooks

Run Python in cells. Ask for a chart in plain words, look at the code, then run it. Save the result as a PDF.

<a href="docs/clips/notebook.mp4"><img src="docs/clips/notebook.webp" alt="A local model writes the code for a pie chart in a notebook" width="640"></a>

### And more

- **Library**: keep documents, notes and prompts to use again.
- **Phone**: [open tqArena on another device](docs/phone.md). The models stay on your computer.
- **Your own tools**: [connect a tool server](docs/tools-and-profiles.md#your-own-tool-servers) (MCP).
- **Add-ins**: switch on what you need, for example scheduled prompts or accounts for other people. Pictures need a separate
  [image server](docs/image-generation.md).

## Documentation

| I want to | Read |
|---|---|
| install, start and connect a model | [Getting started](docs/getting-started.md) |
| install tqArena and a model together | [Install with a model](docs/install.md) |
| chat, compare and vote | [Chat and compare](docs/chat-and-compare.md) |
| ask several models in one thread | [Rooms](docs/rooms.md) |
| give work to an agent | [Tasks](docs/tasks.md) |
| connect Claude Code, Codex or another agent | [Connect an agent](docs/connect-an-agent.md) |
| see what needs a sign-in | [Getting started](docs/getting-started.md#what-needs-a-sign-in) |
| add tools and save model profiles | [Tools and profiles](docs/tools-and-profiles.md) |
| try it with ready-made examples | [Demos](demo/README.md) |
| run it for other people | [Production](docs/production.md) |
| find everything else | [All pages](docs/README.md) |
| change the code | [Contributing](CONTRIBUTING.md) |

## License

tqArena is made by Turbo Tan and licensed under [Apache-2.0](LICENSE). The libraries in `static/vendor/` keep their own licenses.
