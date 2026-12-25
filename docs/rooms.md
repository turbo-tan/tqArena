# Rooms

In a Room, several models and agents share one discussion with you, in one thread.

| You want to | Use |
|---|---|
| Ask one model, or compare several side by side | **Chat** |
| Discuss something with several models and agents | **Rooms** |
| Give work a goal, an owner and a result | **Tasks** |
| Write to one agent alone | **Tasks**, then **Chat with agents** |

Press the title at the top to go to another Room, task or person: the list has a search, the pinned ones first, then the newest,
and a blue mark for what you have not read on this device. On a wide screen the same list is at the left. Each one has its own address, so
links and the Back button work (`tq_arena/conversations.py`, `static/ui/switcher.js`).

A long conversation has three views, in Rooms, tasks and chats with agents. **View** is at the top on a wide screen and in the menu behind
the three dots on a phone; the choice is kept on this device.

| View | What you see |
|---|---|
| By topic | Your message, then one line for its answers. A new part also starts at a result or a change of a task |
| Quiet lines | Every answer in full, the steps between them as one line |
| Newest open | One line for each older message |

What you have not read and the newest answer are always open. **Expand all** shows everything, and the search of the browser also finds
folded messages where the browser supports that. The time beside a name copies a link to that message (`static/ui/thread-view.js`).

**Pin to top** in the menu of a Room keeps it first in the list. A good start is one pinned Room called Team, with all your agents in
it, for questions that belong to no task.

<a href="clips/pinned-room.mp4"><img src="clips/pinned-room.webp" alt="A Room is pinned to the top of the list" width="640"></a>

1. Open **Rooms**, then **New room**. Choose a model for each person and give each one a name and a role. The same model can take
   part twice.
2. Write a message. `@name` asks one person, and only that person answers. `@all` asks everybody, up to the limit in the settings.
   Without a name, tqArena chooses by role and then in turn.
3. **Summarise** asks the lead to sum up. **Stop** ends the answers and keeps what was written.

Someone else joins when an answer names them, if **Replies between models** allows it.

## Search the web and other tools

Press **+** beside the message box. Under **In this Room the models may use** are Web search, Pictures, Read web pages and your
tool servers. They work as in a [chat](web-search.md), and an answer shows its searches and their pages.

- A new Room starts with **Web search** on. You see that above the message box; the cross there switches it off. Rooms from before,
  and the threads of tasks, start with nothing on.
- The choice is kept with the Room and counts for all its models, from the next answer. Every window on the same Room shows a change
  at once. A copy of a Room, or a Room made from a chat, starts like a new one.
- What the profile of a person allows stays allowed for that person, also when it is off here.
- What is switched off in Add-ins is off here too, and the menu says so.
- A model that cannot use tools answers without them. The menu names it. Read web pages and Pictures need a tqLLM model on your own
  computers.
- Connected agents such as Claude Code use their own tools and get none of these.
- Other accounts can switch on only what the owner gave them.

## Room settings

| Setting | What it does |
|---|---|
| How many answer each message | 1 to 4 |
| Replies between models | Off, or how often they answer each other after that. Names in code and quotes do not count |
| Who writes the summary | The person who sums up |
| Draft and improve | Each model writes a draft without seeing the others, then one better answer is made |
| Crew | People with tasks work on one goal in steps. See [workers on other machines](crew-remote.md) |

**Why did these people answer?** shows how the people were chosen.

## Commands

You can write `/mute name`, `/unmute name`, `/pin name`, `/unpin name` and `/synthesize` (the same as Summarise). Models cannot
use them.

## Good to know

- The discussion goes on when you close the page. Open the Room again to read it.
- Thinking is shown separately and is not sent to the other people.
- An answer that repeats an earlier one word for word is folded. The full text stays in the log.
- Long discussions: when older messages no longer fit, the models get a note that something was left out.
- A profile can give one person more tools than the others. The most a Room can hold is in [Production](production.md#room-operational-limits).

## Several models on one GPU

tqArena does not send a server more requests at once than it can take. It asks tqLLM (`GET /admin/slots`) or llama.cpp
(`GET /slots`) how many that is. Without an answer it sends one at a time. In the settings file, `parallel` (1 to 64) on a
connection sets the number yourself.

Rooms and coding tools leave the last place free for you. Chat windows never wait. On a server that takes several requests at once, they count.

Connections with the same address share one queue. If two servers use the same GPU, give both the same `host_gpu` text, for example
`gpu-server:0`, and they share one too. `GET /api/admission` shows each queue.
