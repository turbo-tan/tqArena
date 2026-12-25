# The design of tqArena

The rules for every page: where things are, which building block to use, and which words. A new user gets a first answer without help,
and every button and page looks and works the same way. When the code and this page disagree, fix one of them in the same commit.

Contents: 1 Principles. 2 Navigation. 3 Building blocks. 4 Flows. 5 Words. 6 Later decisions.

## 1. Principles

- One sidebar with a few places. Each thing has one home and one name.
- Plain HTML, CSS and JavaScript, no build step. Colours are only in `static/ui/theme.css`.
- Normal text has a contrast of at least 4.5 in both looks.
- Add-ins are managed in one place. Tools and the project folder belong to one chat.
- Nothing hosted is chosen by itself, and pages load nothing from other sites.

## 2. Navigation

### Places

```
+----------------------+------------------------------------------------------+
| tqArena          [<] | [=]  Title of the chat            [Compare] [ ... ]  |
| [+ New chat]         |------------------------------------------------------|
|                      |                                                      |
|  Chat                |        What would you like to do?                    |
|  Rooms               |        Ready: MODEL on CONNECTION                    |
|  Notebooks           |   [Ask a question]        [Make a picture]           |
|  Library             |   [Make a 3D scene]       [Ask about a document]     |
|  Tasks (when on)     |                                                      |
|                      |                                                      |
|  Search chats        |                                                      |
|  - chat ...          |                                                      |
|  All chats           |  +------------------------------------------------+  |
|                      |  | Message                                        |  |
|  Add-ins             |  | [+] [MODEL v] [Thinking]                [Send] |  |
|  Settings            |  +------------------------------------------------+  |
+----------------------+------------------------------------------------------+
```

| Place | What it is for | Address |
|---|---|---|
| Chat | ask one model, or compare up to four | `/` or `/?view=chat` |
| Rooms | several models and people in one discussion | `/?view=room` and `?room=ID` |
| Notebooks | code, results and text in cells | `/?view=notebooks`; `/notebook` keeps working alone |
| Library | documents, collections, memory, prompts | `/?view=library&section=documents` |
| Tasks | work for agents, machines and calendar | `/?view=tasks&section=agents` and the old `#loom` and `?task=` links |
| All chats | search the text of every chat, folders, import and export; run numbers with Expert controls | `/?view=chats` |
| Add-ins | everything that gives models or the app more abilities | `/?view=addins` |
| Settings | connections, profiles, looks, chat, documents, privacy | `/?view=settings&section=connections` |

Rules:

- One shell. The sidebar is the same in every place. Notebooks, Tasks and the calendar stay separate pages and are shown
  in the frame that Tasks uses (`?embedded=1` hides their own header). Opened directly they show a plain "Back to
  tqArena" link.
- The browser Back button moves between places. A place is `aria-current="page"` in `<nav aria-label="Places">`. Pressing
  the open place again does nothing.
- Each thing has one home. A second way in is allowed only where the user needs it at that moment, for example "Set up
  pictures" in a chat; it opens the same dialog.
- Leaving a page never drops a chat that is still being written.
- Members and viewers see only what they may use: no Notebooks, no Tasks, no Add-ins, and in Settings only Appearance,
  Chat and their own Privacy section. The server checks stay; hiding is only for clarity.

### Easy and Advanced become one switch

There is one layout. **Settings, Chat, "Expert controls"** (also in the chat menu) adds: Model options per window, speed
tiles and charts, windows 1 to 4, run numbers, and the extra room rules. It uses the saved key `tqa.mode` and the class
`body.easy`, so the choice survives and tests keep a way to turn it on. The header does not change with it.

Extra features become switches on Add-ins and keep the key `tqa.extras`. Once, for a browser that has
`tqa.mode=advanced` and no `tqa.extras`, all of them are switched on, because that view shows them all today. A feature
that is in use cannot be hidden, as today; its card says "In use".

### What a new user sees first

No models connected: the "Connect a model" screen (flow 4.1), with the sidebar beside it. Nothing else opens by itself.
With a model: the empty chat above, with the text box focused.

### Phones (under 800 px)

The sidebar slides over the page and closes after a choice. The header has the sidebar button, title and chat menu;
Compare moves into the chat menu. The message bar has +, Model and Send; Thinking moves into the Model menu. Dialogs and
side panels fill the screen. Compare windows are tabs. Every target is at least 44 x 44 px. Labels are never dropped to save space:
rows wrap or move into a menu.

## 3. Building blocks

### Files

| File | Holds | Used by |
|---|---|---|
| `static/ui/theme.css` | colours, type, spacing, radius, shadow, motion. Nothing else | every page |
| `static/ui/ui.css` | buttons, fields, menus, dialogs, cards, tabs, toasts, states, page layout, and the icon set as CSS masks | every page |
| `static/ui/theme.js` | sets the theme before the first paint; reads old saved choices; tells frames about a change | every page, first in `<head>` |
| `static/ui/chat.css`, `rooms.css` | layout of the chat page and of Rooms, colours only through theme.css | index.html |
| `static/ui/ui.js` | menu, dialog, confirm, toast, tabs, states, error text | every page |
| `static/ui/shell.js` | sidebar, places, addresses, Back button | index.html |
| `static/ui/scene.js` | local three.js, preview messages, offline download | index.html |
| `static/ui/tool-menu.js` | the tools under +, in a chat and in a Room | index.html, rooms.js |
| `static/ui/searches.js` | web searches in an answer: one line with site icons, the results behind it | index.html, rooms.js |
| `static/ui/preview.js`, `pictures.js` | preview panel and its versions; picture requests, the card without a server, Set up pictures | index.html |
| `static/ui/rooms.js`, `people.js`, `profiles.js` | Rooms; New room, team and person dialogs; profile cards, the profile form, the shared model field | index.html |
| `static/ui/notebook.js`, `notebook.css` | the Notebooks page | notebook.html |
| `static/ui/settings.js`; later `addins.js`, `library.js` | one place each | index.html |
| `static/vendor/three/` | three.js 0.160.1, the add-on files listed in 4.5, licence, `manifest.json` with SHA-256 | code previews |

How they are served. `GET /static/vendor/{name}` and `GET /static/ui/{name}` each have a fixed list of names (`UI_TYPES` in
server.py for the second), so a new file is a 404 until it is in the list. `/static/ui/` is sent with the right content type
and `Cache-Control: no-cache`. For `GET /static/vendor/three/{path:path}` the path must be a key of a list built from `manifest.json` at start (never joined from user input). Type and `nosniff` must be right or browsers refuse the
file. The three.js route also sends `Access-Control-Allow-Origin: *`: previews run in a sandbox without an origin, and
module scripts are refused without that header (tested, see 4.5). No other route gets it.

`/static/` is open without a login, so these files hold no data and no secrets. The wheel and the Docker image already
take all of `static`; a packaging test checks the new folders.

Content-Security-Policy: the app page is sent with `frame-src 'self'` only (and with `nosniff` and
`X-Frame-Options: SAMEORIGIN`), so nothing blocks these files. New code has no inline handlers and no `eval`, so a stricter policy
can be added later. Whoever adds one must know that a preview in `srcdoc` inherits the policy of the page: a strict
`script-src` would stop every preview. That needs a preview route of its own and is not part of this work.

Classic scripts, not modules: the page code shares plain functions such as `$` and `api`. Order in `<head>`: theme.js,
theme.css, ui.css, then the page's own layout (chat.css and rooms.css, or a `<style>` in the other pages).

### One file changes the look

`theme.css` is the only file with colour values. To change the whole look, edit the values there; to add a colour choice,
add one `[data-accent=...]` block for light and one for dark and its name to the list in theme.js. A test fails when a hex
colour appears in another UI file or page style (allowed: code highlighting, the generated page inside previews, SVG
pictures).

Until all pages are converted, theme.css also defines the old names as aliases: `--panel --panel2 --line --fg --mute
--acc` (index, Tasks) and `--raised --text --muted --accent` (calendar, notebook). So one file already themes every page after step A.

### Tokens

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | #f7f8fa | #14171c | page |
| `--surface` | #ffffff | #1b1f26 | cards, dialogs, message bar |
| `--raised` | #eef0f4 | #262b34 | secondary buttons, hover, own messages |
| `--line` | #d5d9e1 | #363d49 | dividers only |
| `--control` | #7b8494 | #7d8798 | borders of fields and switches |
| `--text` | #1a1f29 | #e9ecf1 | text |
| `--muted` | #565f6e | #a9b2c0 | help text |
| `--good` / `--warn` / `--bad` | #17693a / #805000 / #b3261e | #6fd195 / #f0b95a / #ff9a92 | states, always with a word or icon |
| `--on-bad` | #ffffff | #2b0b08 | text on a danger button |
| `--accent` | see below | see below | primary button, links, selected |
| `--on-accent` | #ffffff | #10141b | text on the primary button |
| `--accent-soft` | 12 % accent on surface | 18 % accent on surface | selected row, chip that is on |

| Colour choice (saved name) | Light | Dark |
|---|---|---|
| Blue (`blue`), default | #2458d3 | #8db2ff |
| Graphite (`graphite`) | #444c5a | #c3cad6 |
| Violet (`violet`) | #6a3fcb | #c0a4ff |
| Ocean (`ocean`) | #0b6b80 | #6fd0e6 |
| Green (`eco`) | #256b3c | #84d39b |
| Pink (`pink`) | #b02a6b | #ff9cc8 |
| Christmas (`christmas`) | #a8282c | #ff9d96 |
| Classic (`classic`) | #4a4fc4 | #a9b1ff |
| Blue glass (`glass`) | #1f5aa8 | #96d0ff; in dark the page has a soft blue light in the background (`--page`) |

Contrast, calculated for the eight plain colours in both themes on page, surface and raised (lowest value found):

| Pair | Needed | Light | Dark |
|---|---|---|---|
| text | 4.5 | 14.47 | 12.00 |
| help text | 4.5 | 5.65 | 6.64 |
| good, warn, bad text | 4.5 | 5.73 | 6.96 |
| text on the primary button | 4.5 | 6.12 | 8.74 |
| accent text and links | 4.5 | 5.37 | 6.73 |
| accent text on a selected row | 4.5 | 5.12 | 5.47 |
| field borders | 3.0 | 3.30 | 3.92 |

These are calculated from the values, not measured on a page. `tests/test_ui_theme.py` makes the same calculation from
theme.css.

Theme choice: System (default for a new browser), Light, Dark. Saved choices are kept: `tqa.ui.v2.theme` (with
`themeVersion: 1`, as before; older entries without it follow the system) and `tq.glass` are read as they are. All nine colours work in light and in dark. The Christmas
decoration (`season.css`: snow, trees, town, lights, sleigh, carrots while an answer is written) comes and goes with the colour Christmas. A separate switch, key `tqa.season`, changes it for any colour. It is behind the page, takes no clicks and stands still with reduced motion.
Blurred glass panels go: they caused the poor contrast. The colours stay.

Type: the system font, `ui-monospace` for code. No downloaded font. 13 px small help, 14 px controls, 16 px messages
and fields (phones do not zoom in), 20 px section titles, 26 px page titles. Line height 1.5, titles 1.25. Weights 400
and 600. Chat text is at most 72 characters wide.

Spacing: 4, 8, 12, 16, 24, 32, 48 px. Radius: 6 (small), 10 (buttons, fields, cards), 16 (dialogs, message bar), round for
chips. One shadow, for things that float. Motion: 120 ms for hover, 180 ms for panels; none with
`prefers-reduced-motion`. Focus: 2 px accent outline, 2 px away, on every control with `:focus-visible`; never removed.

### Parts

The class names that the pages use already are kept where they fit, so most markup does not change.

| Part | How it looks and works |
|---|---|
| Button | A plain `button` is **secondary**: raised, text label, 36 px high, 44 px on touch screens. `.pri` **primary**: accent fill, one per view. `.ghost` **quiet**: no fill until hover. `.danger`: red text; red fill only for the last step in a confirm dialog. Disabled buttons say why in text beside them, not only in a tooltip. While working: spinner, label such as "Testing...", `aria-busy`, no second press |
| Icon | From one set in ui.css, by name: `data-icon="copy"`. Nothing guesses icons from words. Default is icon and label |
| Icon button | `.icon`, only for: show sidebar, close, more, send, stop, copy, previous and next. Always an `aria-label` and a tooltip that also shows on keyboard focus |
| Menu | `ui.menu(button, items)`: arrow keys, Home, End, Escape, focus returns to the button, danger item last after a line. On phones it opens from the bottom |
| Dialog | the native `<dialog>`: title, close button, body, one primary action at the right. Escape closes. With unsaved text it asks first. Focus returns to the button that opened it. No dialog on top of another, except a confirm |
| Side panel | same parts, at the right: preview, Room settings, run details, document text. Full screen on phones |
| Confirm | `ui.confirm({title, text, action})`. The button names the act: "Delete chat". Replaces every browser `confirm`, `prompt` and `alert`. Renaming happens in place or in a small dialog |
| Field | label above, help below, error below in red with an icon, linked with `aria-describedby`. The right input type. Errors appear on leaving the field or on send, not while typing |
| Switch | for things that work at once; a checkbox only inside a form with Save |
| Card | title, one line, status, actions. Used for connections, add-ins, profiles, documents, found models |
| Status | dot, icon and word: Ready, Needs setup, Checking, Not reachable, Off, In use |
| Tabs | `role=tablist`, arrow keys, at most five; more become a list at the left |
| Toast | bottom, for things that worked: "Saved". `role=status`, 5 seconds, stays while the pointer or focus is on it. Errors never go only into a toast |
| Empty state | one sentence what this place is for, and one button |
| Loading | after 300 ms, grey lines in the shape of the content; after 10 seconds "Still working" and a way to stop |
| Error | in the place where it happened: what happened, what to do, a button, and "Details" with the original text |

No Undo in this version. The server deletes at once and gives saved keys back to nobody, so Undo could not restore them.
Every delete asks first and says what is lost.

## 4. Flows

### 4.1 First launch to first answer

1. The page opens and looks for models on this computer by itself: "Looking for models on this computer..."
2. It shows one card per server that answers: name, address, a model list when there is more than one, and **Start chatting**.
   Codex and other hosted services are not in this scan (`clients=false`). The two example connections are left out
   while nobody has changed them and they do not answer.
3. Below: "Enter an address" and "Use an API key". The API key page lists the hosted services, including ChatGPT / Codex, with one
   sentence: "Messages go to this company and can cost money."
4. Nothing found, and tqLLM was installed with tqArena (`tq-arena[engine]`): a card with the model for this graphics card, the
   size of the download, the free space and the folders. **Download and start** is the only thing that starts a download. Then the
   progress with a way to stop, "The model is loading", and the empty chat (`static/ui/engine.js`). The same card is in Settings,
   Connections. Without that engine: "No model server is running on this computer." Then **Look again**, **Enter an address**, and "How do I start one?"
   with the command and a copy button.
5. **Start chatting** saves the connection and opens the empty chat with the text box focused. No review step. Name and
   key are under "More options". A key can only be saved once tqArena has a password (server rule); the page then first shows "Set a password
   to keep keys safe" and comes back to the filled form. The profile for Rooms is made silently, as the ticked box does today; an existing
   profile is not changed.
6. The user types and sends. Waiting shows "MODEL is thinking" with Stop. An error stays in the chat with **Try again**.

Three actions from opening to an answer when a server runs: Start chatting, type, Send.

### 4.2 Compare two models

1. **Compare**, then "Compare with another model".
2. Choose the second model. It starts with another connection that is ready; never with one that is offline.
3. Two windows, each with its model name on top. One message goes to both. "Compare on" is shown on the Compare button.
4. Under the answers: Copy, Try again, "Keep this one" (closes the other window; its answers stay in the saved chat).
5. **Compare** again: add a window, preview answers side by side, "Stop comparing", and below a line Smart Compare.

Smart Compare: choose two profiles, ask, read A and B, vote, then see the names. If there is only one profile the page says
so and links to Settings, Model profiles.

### 4.3 Start a Room

1. **Rooms**. Empty: "In a Room, several models and agents share one discussion with you." **New room**.
2. One dialog: a name (optional; the first question names the Room otherwise), and people. Two people are filled in from the connected models; the same model may be used
   twice under two names. Each row: name, model, Lead, Remove. "Add person" adds a row. A role is optional.
3. **Create room**. The text box is focused, with the hint "Use @name to ask one person".
4. A message starts the discussion. Status: "NAME is writing", with **Stop**. Then **Summarise**.
5. Room settings is a side panel: People, Rules, Crew, This room.

The chat menu has "Turn into a Room"; it opens the same dialog and takes the messages along. "Keep this as a chat with peer
review" stays as a choice in it.

### 4.4 Make a picture

1. The starter card "Make a picture" puts "Draw a picture of " in the text box. It is shown only while a picture server answers.
   Or the user writes it.
2. The page checks the text for a request for a picture. The server's own check stays the last word: a request for code
   (three.js, SVG, a plot) never goes to the picture server.
3. **A picture server is ready:** the picture tool is added to this one message; nothing has to be ticked. "Making your
   picture", with the time and Stop. Then the picture with **Enlarge**, **Make another**, **Download**. "Make another" sends the same words again.
4. **No picture server:** before anything is sent, a card appears above the message bar, and the text stays: "Pictures
   need a picture server. None is connected." **Set up pictures**, **Draw it with code**, **Send as text**. "Draw it with code" asks
   the chat model for an SVG drawing, which opens in the preview. The card says: "A simple drawing, not a photo."
5. Set up pictures: tries 127.0.0.1:8087 first, then an address field, **Test**, and the start command
   `tqserve --image-model FOLDER --port 8087` with a copy button. After a good test the dialog closes and the message can be sent.
6. The model has to support tools. When it does not, the card says so and offers "Choose another model".

The picture tool stays in the + menu as "Pictures" for requests the page does not recognise, such as other languages.

### 4.5 Make a three.js scene and see it run

1. The starter card "Make a 3D scene" puts "Make a three.js scene of " in the text box. While the answer is written, the
   code is folded: "Writing the scene, 120 lines".
2. When it is complete, the preview opens beside the chat (on phones: a "Run scene" button, then full screen). It opens
   by itself only for a new answer in the open chat, not for old ones.
3. The bar: **Change**, **Code**, **Full screen**, Close, and the versions once there are two. Under More: Download first, then Restart, Open in tab,
   Copy, Smaller. On phones the bar keeps what fits.
4. Status line: "Running", or the first error in plain words with **Ask the model to fix it** (sends the error text to
   the same model as a new message that the user can see) and **Restart**.
5. Download gives one HTML file that runs without tqArena and without internet.

How it works (`scene.js`):

- three.js 0.160.1 (MIT) is in the app. It is the last line with both a classic and a module build. Add-ons:
  OrbitControls, GLTFLoader, RoomEnvironment, BufferGeometryUtils, EffectComposer and its passes (Render, Shader, UnrealBloom,
  Output, Mask) and their shaders. About 1.6 MB.
- Only in the preview copy, known addresses of three.js on public download sites are replaced by the local files. The answer itself is not
  changed. Bare imports get an import map. An answer that is only JavaScript is wrapped into a page.
- The three.js files are the unmodified ones from the npm package. The small addition for older code (old names of geometries,
  old colour and light settings) is in `scene.js`, and add-ons are turned into classic scripts in the page when a scene needs that.
- The sandbox stays as it is: `allow-scripts allow-pointer-lock allow-modals`, no same-origin. Addresses are absolute because "Open in
  tab" uses a page without a base address.
- The preview reports script errors, `console.error`, files it could not load and missing WebGL. three.js reports many
  mistakes only through `console.error`; without this the user sees an empty picture and no reason. Messages are accepted only from the
  open preview frame and shown as text.
- Drawings are kept after drawing (`preserveDrawingBuffer`), in the preview and in the download. Without it WebKit showed nothing for scenes that
  draw once.
- The preview loads nothing from the internet, and its code cannot open another site: the policy inside the preview stops requests, the
  `frame-src 'self'` policy of the page stops navigation, and calls between browsers (WebRTC) are taken away. That last one is a script measure, not a
  wall of the browser: a new frame made by the code may still have them. A scene that needs a library that is not in the app (for example cannon.js) says which one, and
  one press allows the internet for this preview only.

Tried in a prototype on 2026-12-22, with the internet blocked, Playwright Chromium, Firefox and WebKit, software drawing:

| Case | In the preview | Downloaded file, opened from disk |
|---|---|---|
| answer of a real local model, classic script r128 | runs in all three; its own mistake was reported | runs in all three |
| modules with import map, OrbitControls and bloom; also without `<head>` | all three | all three |
| modules with full addresses, no import map | all three | Chromium, Firefox; WebKit empty until the drawing fix is also put in the file |
| JavaScript only, classic and module; old r128 with OrbitControls | all three | same as above |
| library that is not in the app | reported by name in all three | not tried |
| Open in tab | two cases, all three | - |

Without the `Access-Control-Allow-Origin` header every module case failed. Six of the seven scenes were written by hand for
the test. Not tried: a real graphics card, a real phone, GLTF models, add-ons outside the list.

### 4.6 Ask about a document

1. **+**, "Document", or drop a file on the chat. A chip shows the name and "Reading...", then "Ready".
2. The user asks. The answer has small numbered links [K1]; pressing one opens the passage in a side panel.
3. The document card: passages, Process again, Document settings, Remove from this chat ("The file stays in the Library").
4. A document whose labels failed can still be asked: "Ready. Labels could not be made: MODEL did not answer." Labels use the
   first connection that answers, not the first in the list.
5. The Library has all documents. "Saved knowledge" in the + menu picks collections for this chat.

### 4.7 Use a Notebook

1. **Notebooks** shows the list and **New notebook**; also "Open the sales example" and "Import".
2. A new notebook has one empty code cell. Cell bar: **Run**, Ask, More (move, type, clear, add below, delete).
3. **Ask** opens one field: "Change this cell or explain it", with **Change** and **Explain**. A change is shown as a proposal: **Use and run**, "Use this code",
   Discard. An explanation never offers code to run.
4. State in words: Ready, Running, Stopped. Stop and Restart are in the notebook menu, and Stop is in sight while a cell runs.
5. Notebook menu: Rename, Restart, Turn off, Model for Ask, Export PDF, Name the models in the PDF, Export notebook, Delete.

### 4.8 Add-ins

One page. Three groups: **Tools for models**, **Your tool servers**, **More features**. A search field when there are more than 12 cards.

```
+-----------------------------------------------------------+
| Text tools                                  Ready   [on ] |
| Counts words and changes text.                            |
| Runs a program on this computer                           |
| 3 tools   [Test]  [Details]  [ ... ]                      |
+-----------------------------------------------------------+
```

| Card | Status | What it says it may do |
|---|---|---|
| Web search | Ready, Needs setup | Sends your search words to PROVIDER |
| Read web pages | Built in | Opens public web pages that the model names. Links in the user's own messages are always read, as attachments with their own chip |
| Pictures | Ready, Needs setup, Not reachable | Sends the picture text to ADDRESS |
| Checklist, Recall | Built in | Reads this chat only |
| Project folder | Built in, Off | Reads files in the folder of a chat; where the user allows it, changes files and runs commands. Each chat has its own folder |
| Tool server, program | Ready, Off, Not reachable | Runs a program on this computer, with your user rights. Command: ... |
| Tool server, address | Ready, Off, Not reachable | Sends the tool's input to ADDRESS |
| Coding tools | Off, N keys | Lets Pi or OpenCode use your models with a key |
| Setup helper | Built in | Suggests changes. You approve each one |
| Python sandbox | Ready, Needs setup | Runs Python in a sealed container: no network, no files |
| Scheduled prompts | N active, Off | Sends prompts by itself while tqArena runs. Can cost money with hosted models |
| Tasks and agents, Smart Compare, Document labels, Draft and improve in Rooms, Chat folders, Password and accounts | On, Off, In use | Shows this feature in the menus |

**Add a tool server**

1. **Add**: "Try the text tools example", "A program on this computer", "A web address".
2. Program: a name and one command line. The page splits it and shows the parts. Address: a name and the address. Header fields,
   environment and the raw JSON are under Advanced. Saved secrets show "Saved", with Clear.
3. Program only: "This starts a program on your computer with your user rights. Only continue if you trust it." It
   shows the exact command and the names (not values) of its environment settings. The user ticks "I trust this program", then
   **Start and add**. Nothing is saved or started before that. A changed command asks again.
4. The card appears with "Starting...", then Ready with its tools, or the reason and **Try again**.

**Test** starts the server again and lists its tools; for web search it runs a sample search, for pictures it asks the server if it can draw.
**The switch on a card** is for all of tqArena: it says whether tqArena offers the tool at all. Off means it is in no + menu, goes with no
message, and the server refuses it. The page has nothing for a single chat, only the line "To use a tool, press + in the chat".
**Use** in a chat: the + menu of that chat, "In this chat the model may use", with a switch per tool and one for the project folder.
Everything that is on is a chip on the message bar. The choice belongs to that chat (section 6). Tools are never switched on in a
chat without the user; a model profile that the user saved as the default with tools counts as the user's choice.
**Turn off**: the switch; saved at once, the program stops, the setup stays. **Remove** (in the menu) asks: "Remove Text
tools? Its setup and saved keys are deleted. Chats keep their old results."

Saving: every change reads `GET /api/config`, changes this one entry and sends it back with `PUT`. The server keeps saved keys of entries
whose key field is left out, so a field that the user did not touch must be left out, never sent empty (`env: {}` clears). It never sends unsaved edits of other cards. The
setup helper keeps its own approval of commands on the server.

## 5. Words

Short, everyday words. Buttons say what happens. The product is written **tqArena**. No "session", "pane", "artifact",
"engine", "endpoint", "MCP" or "stdio" outside Details and Advanced.

| Not this | This |
|---|---|
| TQ Arena, Arena host | tqArena, this computer |
| Engine, Model connection | Connection |
| Base URL / Kind | Address / Type |
| New session, Clear conversation (chat) | New chat |
| Clear conversation (Room) | Clear messages |
| Regenerate / Fork | Try again / Continue in a new chat |
| Artifact, Revision | Preview, Version |
| Synthesize, Synthesis chair | Summarise, Who writes the summary |
| Speakers per message / Follow-up limit | How many answer each message / Replies between models |
| Synthesis loop, Blind drafts, Adversarial critic | Draft and improve, Separate drafts, Critic |
| Participant, @mention username | Person, Name for @ |
| Model profile, Preset | Model profile |
| Knowledge, Workspace | Library |
| Index selected file | Add file |
| Embedding engine / Extraction engine | Model for search by meaning / Model for labels |
| MCP server, Save & connect | Tool server, Start and add |
| Reconnect | Test |
| Arena provider, Moderator | Coding tools, Who chooses the next speaker |
| Credential vault | Password lock |
| Lock / Sign out | Lock tqArena / Sign out |
| kernel idle, Interrupt, Shutdown | Ready, Stop, Turn off |
| Execution nodes, Slots | Machines, Bookings |
| temperature, top_p, max_tokens, seed | Creativity (temperature), Word choice range (top_p), Longest answer in tokens, Repeat number (seed) |

Help under the main fields:

- Address: "Where the model server listens, for example 127.0.0.1:8080."
- API key: "Kept on this computer. It is not shown again."
- Expert controls: "Speed numbers, model options and up to four windows."
- Enter to send: "Shift+Enter starts a new line. When off, Ctrl+Enter sends."

Errors say what happened, then what to do. The original text is under Details.

| Case | Text | Button |
|---|---|---|
| Server not reachable | NAME did not answer at ADDRESS. Is it running? | Try again, Choose another model |
| Key refused (401, 403 from the model) | NAME refused the API key. | Change key |
| Model not there | NAME no longer has the model MODEL. | Choose a model |
| Answer stopped | The connection closed before the answer was complete. The part above is saved. | Try again |
| Message too long | This chat is longer than MODEL can read. | Continue in a new chat, Choose another model |
| Tool server did not start | NAME did not start: REASON | Try again, Edit |
| Picture server too slow, or no image model | the server's sentence as it is | Try again, Set up pictures |
| No WebGL | This browser cannot draw 3D here. Download the scene and open it in another browser. | Download |
| Storage full | This browser has no room to keep your draft. Copy it before you close the page. | Copy |
| Not allowed (403) | Your account cannot do this. Ask the owner. (With a server `detail`: show that) | |
| 422, 503 with `detail` | the server's `detail` as it is. A 503 about a damaged configuration fills the page, without a sign-in form | |
| Empty reason, name or field | Enter a reason first. | focus goes to the field |

## 6. Later decisions

These win over the sections above.

### After the first user checks

Two checkers used the finished pages without help and tried to break them. Changed because of that; this wins over the sections above:

- Every long answer is followed to its end, also the second one and after Try again. Only scrolling up stops it. An empty chat has no "Jump to latest".
- A preview belongs to its chat or Room: it is out of the way in other places and still running when you come back. Its buttons are icons when the panel is narrow.
- "Compare with another model" is the main item, with "Connect another model" in that dialog. The number of windows needs Expert controls.
- Connecting in Settings stays in Settings; each connection card has "New chat". Every connection gets its own name.
- "Try again" on the banner sends the question that got no answer.
- A message in a Room that names somebody gets one answer. "Let NAME make pictures" is one press. Room messages say "You" and the person's name and can be copied.
- Pictures from other sites in an answer or notebook become a button that names the site; forms and players are removed.
- Other accounts see no server state, no starters they cannot use, and a page with words when they open an owner page.
- There is a skip link and a main landmark. Not done: arrow keys instead of Tab in the chat list, because the skip link passes it and every row stays reachable.
- Not done: another word for "passage"; it is the word in the answers, the Library and the settings. Answers that were not kept stay in the saved chat on purpose.

### Tools and the project folder belong to one chat

Asked by the owner: the folder and the tools go with the chat, with their switches under +; Add-ins keeps only the switch for all of
tqArena. Before, both were kept for the whole page, so a folder with "can change files" went along into the next chat. This wins over
the sections above.

| Question | Decision and reason |
|---|---|
| Where is the choice kept? | On the server with the chat, per account (`chat_settings.py`): the tools of each window, and one folder and mode for the chat. It is the same after a reload, a restart and in another browser. The browser keeps none of it, and what older versions left there is ignored |
| What does a new chat start with? | Nothing on. One exception: the tools of a model profile that the user saved as the default for new chats |
| Chats from before | Nothing on. The old value was that of the whole page, so nobody knows which chat it was meant for |
| Global switches | On at first, also for the project folder. It was already there for the owner, stays off in every chat until a folder is chosen, starts as read only, and works only for the owner, with models on the user's own computers and in the allowed folders. The danger was that it followed into other chats, and that is gone. Off at first would only hide it |
| Tool servers | Their own on/off switch is the global switch. A server that is removed is forgotten by all chats of every account, because another program could get the same id later |
| Off in Add-ins | Gone from + and the chips, and the server refuses it. Rooms and tasks go on without the tool. A chat remembers its choice for when the tool is back |
| Continue in a new chat, export, import | The copy starts with nothing on and the file names no folder and no tools. A copy can go to other people, or go on for another purpose. The page says so when something was on |
| Make a Room from a chat | Messages only, as before. A Room has no project folder. Its tools are its own, see below |
| Tools of a Room | One choice for all its models, under + like in a chat and kept with the Room (`room_tools.py`, `tool-menu.js`). It comes on top of the profile of each person. A new Room starts with Web search on, because its models should look things up without a search for the switch; the chip above the message box shows it. Older Rooms and threads of tasks start with nothing on, because nobody chose it there. No Checklist and no Earlier messages: the models read the whole discussion anyway |
| A tool that is off in Add-ins, in a Room | The line stays in the menu, grey, with "Switched off in Add-ins". Models without tools and connected agents are named there too |
| Compare | A new window starts with the tools of the chat and can be changed by itself. The folder is for all windows, because they are one chat. Smart Compare has no tools and no folder |
| Other accounts | Each account has its own choices, only for the tools it was given, and never a folder |
| A message on its way | Keeps the tools and folder it was sent with. Another chat can not be opened while an answer comes. If one is opened while the message is still being prepared, the message is not sent and stays in the box, also when the user comes back to the first chat in the meantime |
| Two windows on the same chat | Only what was changed is saved, so an old window does not switch anything on again. A message from a window with an old folder or mode, or with a tool that was switched off elsewhere, is refused with "Reload the page"; the text stays in the box |
| What the server believes | A folder and mode only when exactly these are saved with the chat. So a page from before this change, or a chat that was deleted, gets no folder. A call without a chat id starts a chat of its own and may name a folder in an allowed place, as before. Tools of a window must be among its saved ones; a chat for which nothing was ever saved takes the tools that the message names, because programs use the API that way |
| The folder dialog | Belongs to the chat for which it was opened, and closes when another chat opens |
| Another model in the same chat | Tools and folder stay, because they belong to the chat and not to the model. Only a new chat in which nothing was chosen yet follows the default profile of the new model. If the new model is not on the user's own computers, the server refuses the tools that need that, and the project folder, and says what to switch off |
