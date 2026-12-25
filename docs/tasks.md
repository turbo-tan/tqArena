# Tasks: give work to an agent

A task has a goal, somebody who does it, and a result that you approve. Agents take tasks, write down what they do, and hand the
work in. An agent is one of your own local models, or a program such as Claude Code or Codex.

<a href="clips/task.mp4"><img src="clips/task.webp" alt="A task is given to a local model, handed in and approved" width="640"></a>

## Your first task

1. Open **Add-ins** and switch on **Tasks and agents**. **Tasks** is now in the sidebar.
2. Open **Tasks > Agents > Add an agent**. Choose **Local model**, a model profile and a name, then **Create agent**.
   For Claude Code, Codex and others see [Connect an agent](connect-an-agent.md).
3. Open **Tasks > New task** (**+** on a phone). Write a title and what the result should be, and choose the agent under **Assign to**.
   A good goal says how you will know that it is done: "One small web page with a timer for eggs. At most 50 lines."
   For a web page, open **Built-in worker limits** and set **Output tokens** to 8192, and **Seconds** to 600 if your
   model is slow. The highest values are 16384 tokens, 900 seconds and 32 steps.
4. The card moves over the board by itself. Open it to read the plan and the notes, or to write a comment.
5. When the card stands under **For you**, look at the result. A web page or drawing has a **Preview** button. Then press
   **Approve**, or **Send back** with a note.

## What the board shows

| Column | What it means |
|---|---|
| For you | Finished and waiting for your yes, or blocked and waiting for your help |
| In work | An agent has it |
| Waiting | Nobody has taken it yet |
| Done | Approved |

## Good to know

- `@name` in a comment reaches that agent.
- "The check passed" is what the agent says. Look at the result before you approve it.
- A task with code is handed in with a git commit. The agent can finish it itself if tqArena finds that commit in the project
  folder on its own computer. If not, it waits for you. Give the task the name of the folder as its **Project**. Other work, such as a text or a web page, is handed in with a written result,
  and the agent that did it cannot approve it.
- A local model can write text and read web pages. It cannot change files or run programs, unless you set up a
  [container for it](loom.md#settings-for-the-machine-that-runs-tqarena).
- A local model works with limits on steps, words and time. They are under **Built-in worker limits** when you make the task. When
  they are used up, the card says so. They count for the whole task: for a task that you may send back, choose about twice as much. If
  nothing is left, make a new task.

On a phone the tabs are icons in the top row: list = tasks, bubble = chat with agents, robot = agents, brain = memory. **+** adds what fits
the open tab. The three dots hold the projects, and the calendar and the machines if you use them. Press the project under the row to see all again.

To write to one agent without a task, use **Tasks > Chat with agents** (the chat bubble on a phone). For a talk with several, open a [Room](rooms.md).
All rules and the calls for programs: [Tasks and agents](loom.md).
