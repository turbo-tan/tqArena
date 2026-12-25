# Install tqArena with a model engine

One command installs tqArena and tqLLM, the program that runs a model on your graphics card. Nothing here needs administrator
rights, except a missing graphics driver.

1. Install [uv](https://docs.astral.sh/uv/) once. It also gets Python for you.
2. Get a copy of this repository: download and unpack it, or use `git clone`.
3. Open a new terminal in that folder:

```sh
uv tool install --python 3.13 ".[engine]"
tqarena
```

The install needs about 2 GB on the disk. The model comes later, and only after you say yes. If the terminal does not know
`tqarena`, run `uv tool update-shell` and open a new terminal.

## What runs where

| Computer | What you get |
|---|---|
| Linux (Ubuntu 22.04 or newer) or Windows with WSL, NVIDIA card with 16 GB or more, driver 580 or newer | tqArena offers a model that fits the card |
| NVIDIA board or chip that shares the main memory, 24 GB or more | the same |
| Mac with Apple Silicon, macOS 26, 24 GB or more | the same |
| NVIDIA card with 8 or 12 GB, a smaller Mac | tqArena works. There is no tested model for the engine yet: connect a model server on another computer |
| macOS 15, older Linux, Windows without WSL, AMD, no graphics card | `uv tool install --python 3.13 .` (without `[engine]`), then connect a model server |

## The first start

1. `tqarena` starts the program and opens the page in your browser. Keep the terminal window open.
2. The page looks for a model server on this computer. One that runs already is offered first; tqArena never stops it.
3. Without one, a card shows the model for your graphics card, the size of the download, the free space and the folders.
   Nothing is downloaded before you press **Download and start**. Less than 10 percent free disk space is refused.
4. The model downloads and loads, and an empty chat opens.

The next time `tqarena` starts the same model again, without a download, until you press **Stop the model** in Settings,
Connections. When a newer engine wants another model, the page asks again.

<a href="clips/first-start.mp4"><img src="clips/first-start.webp" alt="The first page finds a model, and the first question is answered" width="640"></a>

`tqarena doctor` tells you what is wrong when something does not work. [More](getting-started.md#check-and-repair)

## Where things are

| What | Folder |
|---|---|
| Chats, settings and documents | `~/.tqarena` (another one: `TQ_ARENA_DATA_DIR`). When you run it from the source folder: `data/` there |
| Models | `~/.cache/tqllm/models`, shared with a separately installed tqLLM |
| What the engine wrote last | `engine.log` in the folder of the chats |

To update tqArena, get a new copy of the repository and run the install command in it again. `uv tool upgrade tq-arena` updates only
the engine and the other parts; it needs the folder that you installed from. Start tqArena again after it. `uv tool uninstall tq-arena` removes both
and keeps the two folders above. Delete them yourself when you do not need them.

## When something is wrong

| The page says | Do this |
|---|---|
| No NVIDIA driver, or an older one than 580 | Install the driver that the page names, restart, press **Check again**. With WSL: update the driver in Windows, not in Ubuntu |
| The model did not start | The free memory of the card is shown. Close other programs that use the card, then **Try again**. The last lines of the engine are under Details |
| The download stopped | **Try again**. It goes on where it stopped |

## How it works

`tq_arena/engine.py` runs the `tqllm` command of the same Python: `tqllm pull`, then `tqllm serve --foreground --host 127.0.0.1
--port N`, as a child process. The port is 8086, or the next free one from 8088. `engine.json` in the data folder holds the
process number and its start time, so an engine that a crash left behind is found and used again. tqArena stops this process when it
ends, also when the terminal window is closed. It never uses `tqllm stop` and never stops a server that it did not start.

The model is the engine's own default for the card. tqArena keeps no list of models: it reads the names from the installed `tqllm`
package and the sizes from huggingface.co. Only the owner can start a download, and without a sign-in only from this computer.
