# Getting started

You need [uv](https://docs.astral.sh/uv/) and a model server. uv installs Python and the other parts that tqArena needs.
No model server yet? [Install with a model](install.md) brings one along for many NVIDIA cards and Macs.

## Start tqArena

In the folder of this repository:

```sh
uv sync
uv run tqarena
```

Open <http://localhost:7860>. Stop tqArena with Ctrl+C.

- **Without a terminal:** double-click `Start-Arena.cmd` (Windows) or `Start-Arena.command` (macOS). On Linux run
  `./Start-Arena.command`. If tqArena already runs on port 7860, this opens that one.
- **Another port:** `uv run tqarena --port 7862`.
- **Another place for your data:** set `TQ_ARENA_DATA_DIR`. Without it, chats and settings are in the folder `data`.
  Two running copies need two data folders and two ports.
- **Older processors:** if the start stops with a message about numpy, see [Production](production.md#older-processors).

This way of starting has no login and answers only on your own computer. To use it from other devices, read
[Production](production.md) first.

## Connect a model

1. The first page looks for model servers on this computer: tqLLM (ports 8086 and 8090), llama.cpp (8080), vLLM (8000) and
   Ollama (11434).
2. Not found? Choose **Enter an address** (for example `localhost:8086`) or **Use an API key** for an online service. Then
   press **Connect**. If the server has several models, choose one.
3. Press **Start chatting**.

No server yet? **How do I start one?** shows the command. When the server is ready, press **Look again**.

- **More models:** **Settings > Connections > Connect a model**.
- **Another model for this chat:** press the model name under the message box.
- **A server on another computer:** a tunnel is the safe way: `ssh -N -L 8086:127.0.0.1:8086 that-computer`, then connect to
  `localhost:8086`.
- **It does not connect:** check that the server runs and that the computer with tqArena can reach it.

### What needs a sign-in

tqArena starts without a login and then answers only on this computer. You need a login of tqArena, a name and a password that you
choose yourself, for:

| You want to | Why |
|---|---|
| Use an online service with an API key | The key is stored encrypted with your password |
| Open tqArena on another device, or run it in Docker | Others in the network must not read your chats |
| Let coding tools use your models | They get keys that you can take back |
| Run scheduled prompts, or book machines for tasks | They work while you are away |
| Make accounts for other people | Each person has private chats |

Chats, Compare, Rooms, notebooks, documents, web search and tasks with local models need no login. Some parts use a login that you
already have in another program: ChatGPT / Codex, Claude (app on this computer), and pull requests with `gh`. tqArena never sees it.

### Online services

OpenAI, Claude, Gemini, OpenRouter, DeepSeek and Groq need an API key, and they can cost money. The address is filled in for you.
Before the first key, tqArena asks you to make a login, because keys are stored encrypted. The length of an answer starts at
4096 tokens; a saved model profile can change it.

**ChatGPT / Codex** uses the Codex program that is signed in on the computer with tqArena (`codex login`). It needs no key.
It starts a fresh chat, cannot use the tools of tqArena, and reports token counts but no writing speed.

**Claude (app on this computer)** uses the Claude Code program that you installed and signed in to yourself (`claude auth login`,
it opens your browser). It is off until you connect it. The usual way is **Claude API (Anthropic)** with a key.

> **This can put your Claude account at risk.** Anthropic tells programs like tqArena to use an API key, unless Anthropic approved
> them. It has not approved tqArena. You have to accept this risk before the first use; tqArena saves the date in your settings.

- It uses your own Claude plan and its limits. tqArena never sees, stores or passes on the login, and never uses an API key here.
- Only the owner of this tqArena can use it. Other accounts and programs that use tqArena as a provider are refused.
- Text only, without the tools of tqArena.
- Read [Anthropic's rules](https://code.claude.com/docs/en/legal-and-compliance) first. Accepting the warning does not change them.
- An agent that joins the task board is something else: Claude Code then runs as its own app, see [Loom](loom.md).

For Google models use **Gemini API** with a key from Google AI Studio. An Antigravity login does not work in tqArena.

## Next steps

- **Save a model profile** in **Settings > Model profiles**: a model with a name, instructions and options. Smart Compare needs
  two profiles, and a local model that works on tasks needs one. See [Tools and profiles](tools-and-profiles.md).
- **Open a Room** and press **Add person**. See [Rooms](rooms.md).
- **Try a notebook without a model:** **Notebooks > Open the sales example**, **Run all**, then **Export PDF** in the menu.
  Notebook code runs on your computer with your rights. See [Notebooks](notebook.md).
- **Tasks for agents:** switch on **Tasks and agents** in **Add-ins**, then choose **Add an agent**. *Local model* needs a
  saved profile first. Claude Code, Codex and other programs get a line to copy. See [Tasks and agents](loom.md).
- **Learn by doing:** the [demos](../demo/README.md).

![An empty Room says what to do next](screenshots/first-run-06-room-empty-desktop.png)

![Tasks before the first agent](screenshots/first-run-08-tasks-empty-desktop.png)

## Docker

```sh
docker compose build
docker compose run --rm -it --entrypoint python arena -m tq_arena.server --init-vault
docker compose up -d --wait
```

The second command asks for a name and a password (at least 12 characters). Then open <http://localhost:7860> and sign in.

- The volume `arena-data` keeps your chats and settings when the container is made again. Two running copies must not share it.
- No GPU is needed. The container connects to your model server.
- A server on the same computer has the address `http://host.docker.internal:8086/v1` inside the container. It must listen on
  an address that Docker can reach. A server that listens only on 127.0.0.1 does not answer there.
- `ARENA_PORT=7862 docker compose up -d --wait` uses another port.
- `ARENA_BIND=0.0.0.0 docker compose up -d --wait` opens tqArena to your network. Do this only in a network that you trust.
- The image is called `tqarena:local`. `ARENA_IMAGE` gives it another name. Nothing is uploaded.
- The container runs as user 10001. A folder that you mount yourself must be writable for that user.

More: [Production](production.md#docker)

## Set up from the terminal

`uv run tqarena setup` lists the model servers and coding programs on this computer, and you choose a model there.

Without any question:

```sh
uv run tqarena setup --auto --no-open
```

This saves a running local model as the default for new browsers and prints the address of the chat.

| Option | What it does |
|---|---|
| `--serve` | also starts tqArena |
| `--port 7862` | uses another port |
| `--endpoint 127.0.0.1:8086` | looks at this address on your computer |
| `--model MODEL_ID` | takes exactly this model |
| `--unlock-file FILE` | signs in when a password is set. The file has the name and the password on two lines, and only you may read it (mode 600) |

The command ends with an error when no matching model is ready.

On Linux and macOS, tqArena also finds a tqLLM server that describes itself in
`~/.local/state/tqllm/servers/<port>.json`. The file must be private. tqArena checks the process, address, port, context length and model list. If the server runs with a shorter
context than you asked for, it must say that this is allowed. This was tested with a test file; other servers are found by port.

## Check and repair

`uv run tqarena doctor` looks at everything and changes nothing: does tqArena answer, is there room for its data, do the
models answer, and does each coding agent hear the task board. Below every problem it says what to do. It ends with code 1
when there is a problem, so a script can use it.

After an update run `uv run tqarena setup` again. It keeps your settings and brings the listener of your agents to the same
version.

| Option of doctor | What it does |
|---|---|
| `--url ADDRESS` | Checks a tqArena at another address |
| `--backups FOLDER` | Also checks how old the newest backup is |

