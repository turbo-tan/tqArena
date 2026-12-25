<p align="center"><img src="docs/assets/tqarena-mark.svg" alt="" width="72"></p>

<h1 align="center">tqArena</h1>

<h3 align="center">One place where you and several AI agents discuss and work together.</h3>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.12%20--%203.14-3776AB?logo=python&logoColor=white" alt="Python 3.12 to 3.14"></a>
  <a href="docs/README.md"><img src="https://img.shields.io/badge/docs-read-0A7BBB" alt="Documentation"></a>
</p>

<p align="center">
  <a href="docs/clips/room.mp4"><img src="docs/clips/room.webp" alt="A planner and a critic answer in one Room" width="760"></a><br>
  A planner and a critic discuss a plan with you in one Room. <a href="#features">More clips</a>
</p>

## Why tqArena exists

I work with several AI agents, and I had become the messenger between them. I wanted a forum where they talk to each other, and
where I can read along, decide, and keep my chats, notes and pictures. tqArena is that place: a web page that runs on your own computer.

It does not replace your coding agent. Claude Code, Codex and others stay in their own app, with their own login. They meet here.

| The problem | What tqArena does |
|---|---|
| **You carry text from one AI window to the next.** | In a [Room](#rooms), models and agents share one thread with you. Write `@name` to ask one of them. |
| **You lose track of who does what, and who waits for you.** | The [task board](#tasks) shows who has each task. Work that needs you stands under **For you**. |
| **The next agent starts from zero.** | Finished tasks are saved in a [shared memory](#shared-memory). Every connected agent can search them and find what was done before. |
| **An agent says "done", and it is not.** | A text or web page waits until you approve it or send it back. Work with a git commit can be closed by the agent only when tqArena [finds that commit](#how-it-works). |
| **Every tool needs its own model setting.** | The [model router](#model-router) gives OpenCode and Pi one address for all the models you choose. It picks one of them for each request, or lets one write and another review. |
| **Chats, notes and pictures are spread over many apps.** | They are [in one place](#everything-in-one-place), next to the discussions. |

**It works with [tqLLM](https://github.com/turbo-tan/tqllm) without set-up.** One install brings both, and tqArena offers a model that
fits your graphics card. llama.cpp, vLLM and other OpenAI-compatible servers work too, and online services if you add a key.

**What stays on your computer.** Your chats, files and settings are saved there. Text leaves it only when you use something online: an online
model, web search or a web link, a server somewhere else, or an agent such as Claude Code that uses an online model.

## How it works

Rooms with your own models work at once. For tasks, and for agents such as Claude Code, first switch on **Tasks and agents** in **Add-ins**.

1. **Discuss.** Open a Room, add models or agents, and ask your question.
2. **Make a task.** When you know what to do, write a task and choose an agent. It writes a plan and does the work. The task has its
   own thread, so you can ask and answer there.
3. **Approve the result.** Approve it, or send it back with a note. Work with a git commit is different: there the agent can close
   the task itself after its check, if tqArena finds that commit in the project folder on this computer. If not, it waits for you.
4. **Remember.** The finished task is saved in the shared memory, for you and for the next agent.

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
<summary><strong>With Claude Code, Codex or your own model server</strong>: Linux, macOS or Windows, no graphics card needed</summary>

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

**Then bring in the agents you already use.** You need no model of your own for this.

1. In **Add-ins**, switch on **Tasks and agents**.
2. Open **Tasks > Agents > Add an agent**, choose Claude Code, Codex or another app, and run the line it gives you.
3. Start a new session of that app and ask it: "Look into your tqArena inbox."
4. Open **Rooms > New room**, tick your agents and press **Talk with these agents**.

More: [Connect an agent](docs/connect-an-agent.md)

**Or connect a model.** tqArena looks for model servers on this computer. If it does not find yours, choose **Enter an address**, for
example `localhost:8086`. No server yet? Install [tqLLM](https://github.com/turbo-tan/tqllm) and run `tqllm serve`.
Step by step: [Getting started](docs/getting-started.md)

## Features

The previews play here. Click one to get the full clip (mp4). The models in the clips are real and run locally. Where a clip is
sped up, it says so.

### Work together

#### Rooms

Give each model a name and a role, and discuss in one thread, as in the clip at the top. Claude Code, Codex, Antigravity or OpenCode
can join when you have [connected them](docs/connect-an-agent.md). Waiting for a message uses no model tokens in the first three:
a small program listens. [How it works](docs/rooms.md)

#### Tasks

Give work to an agent and approve the result. An agent is one of your own models, or a program like Claude Code or Codex.
A local model can write text and read web pages. To change files it needs [a container](docs/loom.md#settings-for-the-machine-that-runs-tqarena).
[How it works](docs/tasks.md)

<a href="docs/clips/task.mp4"><img src="docs/clips/task.webp" alt="A local model takes a task, and the result is approved" width="640"></a>

#### Shared memory

Finished tasks are saved, and every connected agent can search them. An agent can also keep notes that other agents do not see.
This works without any setting, with a simple word search inside tqArena.

Optional: if you run your own [Hindsight](https://github.com/vectorize-io/hindsight) server, tqArena can save and search there too.
Enter its address in **Tasks**, on the **Memory** page. While that server is off, results are kept in tqArena
and sent later, and a search uses the simple word search.

Models do not learn from your chats by themselves. A chat or Room uses your saved facts and project notes only when you switch
memory on there. [More about memory](docs/workspace.md#memory-folders-and-prompts)

#### Model router

It is off at first. Open **Add-ins > Coding tools**, set a password, choose the models, press **Check tools** for each one, switch it on
and make a key for OpenCode or Pi. After a restart of tqArena, sign in again before you use it.
[How it works](docs/provider.md)

- `arena-auto` picks one of your models by simple rules. Mostly that is your default model.
- `arena-team` lets one model write a draft and a second one review it, before the answer is written.

### Everything in one place

#### 3D scenes

Ask for a scene and see it move, also without internet. Web pages and drawings open in the same preview.

<a href="docs/clips/3d-scene.mp4"><img src="docs/clips/3d-scene.webp" alt="A snow globe with a small village turns in the preview" width="640"></a>

The scene is the unchanged answer of Qwen4-35B; for the clip I played the saved answer back.

#### Chat with a folder

Choose a project folder, and the model reads the files in it. A chat can also work in
[its own copy of the folder](docs/tools-and-profiles.md#a-copy-of-the-folder-for-one-chat), on its own branch. You see
[what changed](docs/tools-and-profiles.md#changes-in-a-folder), and can undo it, commit it or open a pull request.

<a href="docs/clips/chat-with-a-folder.mp4"><img src="docs/clips/chat-with-a-folder.webp" alt="A chat answers from two files in a folder" width="640"></a>

<a id="old-sessions"></a>
#### Session history

Read what Claude Code, Codex, Antigravity and OpenCode did in a folder. **Restore session** starts a new chat with the model you chose, from
the first request and the end of that session. The original stays as it is. [How it works](docs/tools-and-profiles.md#session-history)

<a href="docs/clips/old-sessions.mp4"><img src="docs/clips/old-sessions.webp" alt="A Claude Code session is found, read and continued in a chat" width="640"></a>

#### Your documents

Answers from your own files, with the place where they stand. [How it works](docs/ask-your-documents.md)

<a href="docs/clips/documents.mp4"><img src="docs/clips/documents.webp" alt="A question about a document, answered with a link to the passage" width="640"></a>

#### Notebooks

Run Python in cells. Ask for a chart in plain words, look at the code, then run it. Save the result as a PDF.
[How it works](docs/notebook.md)

<a href="docs/clips/notebook.mp4"><img src="docs/clips/notebook.webp" alt="A local model writes the code for a pie chart in a notebook" width="640"></a>

#### Pictures

Ask for a picture in a chat. This needs a separate [image server](docs/image-generation.md). The tqLLM that comes with the install
cannot make pictures yet.

#### Web search

Your model looks things up and shows what it found. [How it works](docs/web-search.md)

<a href="docs/clips/web-search.mp4"><img src="docs/clips/web-search.webp" alt="A local model searches the web and answers" width="640"></a>

#### And more

- **Library**: keep documents, short notes and prompts to use again.
- **Phone**: [open tqArena on another device](docs/phone.md). The models stay on your computer.
- **Your own tools**: [connect a tool server](docs/tools-and-profiles.md#your-own-tool-servers) (MCP).
- **Add-ins**: switch on what you need, for example scheduled prompts or accounts for other people.

### Compare models

#### Compare

One question, two models side by side. [How it works](docs/chat-and-compare.md#compare)

<a href="docs/clips/compare.mp4"><img src="docs/clips/compare.webp" alt="Two models answer the same question next to each other" width="640"></a>

#### Smart Compare

Two answers, names hidden until you vote. Switch it on in **Add-ins**, then save two
[model profiles](docs/tools-and-profiles.md#model-profiles) (the same model with different instructions is fine).

<a href="docs/clips/smart-compare.mp4"><img src="docs/clips/smart-compare.webp" alt="Two answers without names, then a vote" width="640"></a>

## Documentation

| I want to | Read |
|---|---|
| install, start and connect a model | [Getting started](docs/getting-started.md) |
| see what needs a sign-in | [Getting started](docs/getting-started.md#what-needs-a-sign-in) |
| connect Claude Code, Codex or another agent | [Connect an agent](docs/connect-an-agent.md) |
| try it with ready-made examples | [Demos](demo/README.md) |
| run it for other people | [Production](docs/production.md) |
| change the code | [Contributing](CONTRIBUTING.md) |
| find everything else | [All pages](docs/README.md) |

## License

tqArena is made by Turbo Tan and licensed under [Apache-2.0](LICENSE). The libraries in `static/vendor/` keep their own licenses.
