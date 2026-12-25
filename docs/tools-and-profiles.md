# Tools and profiles

![Add-ins](screenshots/add-ins.png)

## Tools

**Add-ins** says which tools tqArena offers. To use one, press **+** in a chat and switch it on there. A tool that is off in
Add-ins is offered in no chat, and the server refuses it.

Tools and the **project folder** (read only, or can change files) belong to one chat. They are saved with it. A new chat, a copy
and an imported chat start without them. Only a profile that is **used for new chats with this model** brings its tools along.

- **Web search** uses DuckDuckGo, without a key ([step by step](web-search.md)). SearXNG and Tavily are possible too: **Change** on the card. **Test** tries it.
- **Pictures** need a picture server: [Pictures](image-generation.md).
- The model must support tools, and it decides itself when to use one. Errors of a tool are shown in the chat.

### Session history
<a id="old-sessions-of-a-folder"></a>

A chat with a project folder has a small folder icon beside **+** and in the list of chats. It is coloured when the model can
change files. Hold the mouse on it to see the path, and press it for everything below.

**Session history** lists what Claude Code, Codex, Antigravity and OpenCode did in that folder
and in its git working copies on this computer. Search, choose one app, and read the messages.

- **Restore session** starts a new chat with the first request and the end of that session. The folder is on, read only.
- **Copy command** gives the command that opens the same session in its own app.
- Your model gets the text only when you restore a session. tqArena never changes the files of these apps.
- A session shows its last 200 messages. Only the owner sees the session history.

### Changes in a folder

**Changes** shows what is different in the project folder. The folder must be in a git repository.

- Press a file to see the lines. **Everything since main** shows the whole branch.
- **Undo** takes the ticked files back to the last commit. **Put back** restores them. They are kept in the repository under
  `refs/tqarena/undo/`, also when you close the window.
- **Commit** takes only the ticked files, with your own name from git. Give a new branch name to leave the main branch alone.
- **Open a pull request** sends the branch to GitHub. It needs the `gh` program, signed in as you.
- Only the owner can do this. A model cannot press these buttons.

### A copy of the folder for one chat

**Own copy for this chat** gives the chat its own files and its own git branch. Two chats can then work on one project
at the same time.

- The copy starts from the last commit. It is in `.tqarena/copies/` in your project, and git does not see it there.
- **Bring back** merges its commits into the branch that your project folder has now. If both places changed the same lines,
  nothing happens and you see which files clash.
- **Remove** deletes the copy only when everything in it is committed. A branch that is not merged stays.
- Files that git leaves out, such as installed packages, are not copied.
- The list of other copies shows what earlier chats left behind.

## Your own tool servers

A tool server is a program or a web address that gives models more tools (MCP).

1. **Add-ins > Your tool servers > Add**. Try the text tools example first (`plugins/mcp/text_tools.py`), or choose **A program on
   this computer** (one command line) or **A web address**.
2. A program runs with your rights. tqArena shows the exact command and starts it only after you tick **I trust this program**. A
   changed command asks again.
3. The card shows the tools. It has **Test**, **Edit**, **Remove** and a switch that ends the program.
4. Press **+** in a chat and switch the tool on.

Saved headers and secret values are encrypted when a login is set, and are never sent back to the page.

In Docker, a program runs inside the container. Put what it needs into your own image, and mount files read-only. A web address may
be anywhere the container can reach; the computer itself is `host.docker.internal`.

<a href="clips/tool-server.mp4"><img src="clips/tool-server.webp" alt="The text tools example is added and a model uses it" width="640"></a>

Exercise: [add a small tool](../demo/04-mcp/README.md).

## Model profiles

A profile is a model with a name, instructions, options and tools. Rooms and Smart Compare use profiles.

- **Settings > Model profiles > New profile** makes one. Tick **Use for new chats with this model** to start new chats with it.
- With **Settings > Chat > Expert controls** on, **Model options** of a window chooses a profile, changes it for this chat only, or
  saves it as new. **Tools for this window** sets the tools of one window.
- A chat you already have keeps its settings. If you change its model, its tools stay.
- Profiles are saved with tqArena, not in your browser. They never contain keys or passwords.

Design note: [model profiles, tools and Docker](model-profiles-and-docker.md).
