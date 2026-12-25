// The frame around every place: sidebar, addresses, the Back button, page titles, the chat and room lists.
// Page scripts register what a place does; arenaShell.start() opens the place the address asks for.
"use strict";
window.arenaShell = (() => {
  const byId = id => document.getElementById(id);
  const TITLES = {chat: "Chat", room: "Rooms", notebooks: "Notebooks", library: "Library", tasks: "Tasks",
    chats: "All chats", blind: "Smart Compare", addins: "Add-ins", settings: "Settings"};
  const VIEWS = {room: "roomView", notebooks: "notebookView", tasks: "loomView", chats: "historyView", blind: "blindCompare", library: "libraryView", addins: "dTools", settings: "settingsView"};
  // Places whose address is not their own name. The old address ?view=blind keeps working.
  const VIEW_NAMES = {blind: "smart-compare"};
  const TASK_TABS = ["tasks", "chats", "agents", "memory", "calendar", "machines"], ID = /^[a-f0-9]{32}$/;
  const actions = {}, narrow = matchMedia("(max-width: 800px)");
  // Places you look into for a moment: Close and Escape go back to where you were.
  const CLOSABLE = ["settings", "addins", "chats"];
  let current = "chat", talk = "chat", behind = "chat", heading = "", started = false;
  let taskAt = {tab: "tasks"};  // what the page of Tasks shows: its tab, and {task} or {chat: name of the agent}

  const tasksPage = () => byId("loomFrame").contentWindow;
  // Goes to a tab of Tasks: inside the page that is open already, which is one step for the Back button, or to its own page.
  function openTab(tab) {
    const page = tasksPage();
    if (page?.navigate && arenaTaskBar.TABS.includes(tab)) page.navigate(tab);
    else if (page?.arenaTasks) page.arenaTasks.open(tab);
    else go("tasks", {section: tab});
  }
  const taskBar = arenaTaskBar.make({panel: "loomFrame", go: openTab, page: () => tasksPage()?.arenaTasks?.page});
  const taskBack = ui.iconButton("back", "All tasks", () => openTab(taskAt.tab), {id: "taskBack"});
  byId("compareToggle").before(taskBar.node);
  byId("sidebarToggle").after(taskBack);

  byId("skipLink").onclick = event => {
    event.preventDefault();
    byId(current === "chat" ? "prompt" : current === "room" ? "roomPrompt" : "main").focus();
  };
  const run = work => Promise.resolve().then(work).catch(error => ui.notice(error.message, true));
  const store = (key, value) => { try { localStorage.setItem(key, value); } catch {} };
  const saved = key => { try { return localStorage.getItem(key); } catch { return null; } };

  /* Addresses */
  function readAddress(url = new URL(location.href)) {
    const query = url.searchParams, view = query.get("view");
    // Older links: ?room=ID, ?task=ID, #loom and #loom-agents, ?view=loom.
    if (ID.test(query.get("room") || "")) return {place: "room", room: query.get("room")};
    const oldTab = /^#loom(?:-(tasks|chats|agents|memory))?$/.exec(url.hash);
    if (query.has("task") || oldTab || view === "tasks" || view === "loom") {
      return {place: "tasks", task: query.get("task"), section: oldTab ? oldTab[1] || "tasks" : query.get("section"), chat: query.get("chat"), message: query.get("message")};
    }
    const named = Object.keys(VIEW_NAMES).find(place => VIEW_NAMES[place] === view) || view;
    if (Object.hasOwn(TITLES, named || "")) return {place: named, section: query.get("section")};
    return {place: null};
  }
  function address(place, {section, task, chat, room} = {}) {
    const url = new URL("/", location.origin);
    if (place !== "chat") url.searchParams.set("view", VIEW_NAMES[place] || place);
    if (section) url.searchParams.set("section", section);
    if (task) url.searchParams.set("task", task);
    if (chat) url.searchParams.set("chat", chat);
    if (room) url.searchParams.set("room", room);
    return url.href;
  }
  function setAddress(place, options, replace = false) {
    const href = address(place, options);
    if (href !== location.href) history[replace ? "replaceState" : "pushState"](null, "", href);
  }

  /* Places */
  // options: section (a part of the place), task, chat (an agent), room; push: false when the address is right already.
  function go(place, options = {}) {
    const role = document.body.dataset.arenaRole;
    if (role && role !== "owner" && ["notebooks", "tasks", "addins"].includes(place)) place = "chat";
    if (role === "viewer" && place === "blind") place = "chat";
    if (narrow.matches) closeSidebar();
    const before = current;
    current = place;
    heading = "";
    if (place === "chat" || place === "room") talk = place;
    if (place === "tasks" && (options.task || options.section)) taskAt = {...taskAt, task: options.task, chat: options.chat, tab: options.task ? "tasks" : options.section};
    if (!CLOSABLE.includes(place)) behind = place;
    if (before !== place) actions[before]?.hide?.();
    document.body.dataset.place = place;
    window.placePreview?.();
    document.body.classList.toggle("room-mode", place === "room");
    document.body.classList.toggle("loom-mode", place === "tasks");
    for (const [name, id] of Object.entries(VIEWS)) byId(id).hidden = name !== place;
    for (const link of document.querySelectorAll("#chatSidebar [data-place]")) {
      if (link.dataset.place === place) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    store("tqa.room.mode", String(place === "room"));
    store("tqa.loom.mode", String(place === "tasks"));
    if (options.push !== false) setAddress(place, options, options.replace);
    actions[place]?.show?.(options, before !== place);
    sync();
    if (before !== place) renderList();
  }
  addEventListener("popstate", () => {
    if (!started) return;
    const to = readAddress();
    go(to.place || "chat", {...to, push: false});
  });
  addEventListener("hashchange", () => {
    const to = readAddress();
    if (started && to.place === "tasks" && location.hash) go("tasks", {...to, replace: true, load: true});
  });
  document.addEventListener("click", event => {
    const link = event.target.closest?.("#chatSidebar a[data-place]");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
    event.preventDefault();
    if (link.dataset.place !== current || narrow.matches || (current === "addins" && heading)) go(link.dataset.place);
  });

  const closePlace = () => { if (CLOSABLE.includes(current)) go(behind); };
  byId("placeClose").onclick = closePlace;
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape" || event.defaultPrevented || event.isComposing || !CLOSABLE.includes(current)) return;
    // Escape first belongs to an open dialog or menu, and to a field somebody types in.
    if (event.target.closest?.("dialog,[popover],input:not([type=checkbox]),textarea,select") || document.querySelector("dialog[open],:popover-open")) return;
    closePlace();
  });

  /* Places that are pages of their own, shown in a frame */
  const OWN_PAGE = {calendar: "/ops/calendar", machines: "/ops/slots"};
  function frame(id, path) {
    const node = byId(id);
    return target => window.arenaAuthReady.then(() => {
      const href = new URL(OWN_PAGE[target?.section] || path, location.origin);
      href.searchParams.set("embedded", "1");
      if (target?.task) href.searchParams.set("task", target.task);
      else if (target?.section && !OWN_PAGE[target.section]) href.hash = target.section;
      if (target?.chat) href.searchParams.set("chat", target.chat);
      if (target?.message) href.searchParams.set("message", target.message);
      // Compared with what the frame shows now: its own links and tabs move it too.
      // replace(): the address of the shell is the one step for the Back button, the frame adds no second one.
      if (!node.getAttribute("src")) node.src = href.href;
      else if (target && href.href !== node.contentWindow.location.href) node.contentWindow.location.replace(href.href);
    });
  }
  const openTasks = frame("loomFrame", "/loom"), openNotebooks = frame("notebookFrame", "/notebook");
  actions.tasks = {show: ({task, section, chat, message, push, load}) => {
    openTasks(task || section || load || push === false ? {task, chat, message, section: TASK_TABS.includes(section) ? section : undefined} : undefined);
  }};
  actions.notebooks = {show: () => openNotebooks()};
  addEventListener("message", event => {
    const data = event.data;
    if (event.origin !== location.origin || event.source !== byId("loomFrame").contentWindow || current !== "tasks" ||
        data?.type !== "arena-task-route" || !TASK_TABS.includes(data.tab) ||
        (data.task !== null && (typeof data.task !== "string" || !ID.test(data.task)))) return;
    taskAt = {task: data.task, chat: typeof data.chat === "string" ? data.chat : null, tab: data.tab, machines: data.machines === true};
    setAddress("tasks", {task: data.task, chat: taskAt.chat, section: data.task || data.tab === "tasks" ? undefined : data.tab}, true);
    sync();
    redraw();
  });

  /* Sidebar */
  let desktopOpen = true, mobileOpen = false;
  const sidebar = byId("chatSidebar"), toggle = byId("sidebarToggle"), backdrop = byId("sidebarBackdrop");
  function setSidebar(open, focusToggle = false) {
    if (narrow.matches) mobileOpen = open; else desktopOpen = open;
    sync();
    if (open) { refresh(); if (narrow.matches) byId("sidebarClose").focus(); }
    else if (focusToggle) toggle.focus();
  }
  const closeSidebar = () => { if (narrow.matches && mobileOpen) setSidebar(false, true); };
  toggle.onclick = () => setSidebar(sidebar.hidden);
  byId("sidebarClose").onclick = backdrop.onclick = () => setSidebar(false, true);
  sidebar.addEventListener("keydown", event => {
    if (!narrow.matches) return;
    if (event.key === "Escape") { event.stopPropagation(); setSidebar(false, true); }
    if (event.key !== "Tab") return;
    const stops = [...sidebar.querySelectorAll("button:not(:disabled),a[href],input")].filter(node => node.getClientRects().length);
    const edge = event.shiftKey ? stops[0] : stops.at(-1);
    if (document.activeElement === edge) { event.preventDefault(); (event.shiftKey ? stops.at(-1) : stops[0]).focus(); }
  });
  narrow.addEventListener("change", () => { mobileOpen = false; sync(); });

  const placeName = () => heading || (current === "tasks" ? arenaTaskBar.name(taskAt.tab, narrow.matches) : TITLES[current]);
  function syncTasks() {
    const here = current === "tasks", open = here && Boolean(taskAt.task || taskAt.chat);
    taskBar.node.hidden = !here;
    taskBack.hidden = !open;
    taskBack.setAttribute("aria-label", taskAt.chat ? "All chats" : "All tasks");
    if (here) taskBar.show({tab: taskAt.tab || "tasks", machines: taskAt.machines, open});
    else taskBar.leave();
  }
  function sync() {
    const open = narrow.matches ? mobileOpen : desktopOpen, chat = current === "chat", room = current === "room";
    const named = chat || room || (current === "tasks" && Boolean(taskAt.task || taskAt.chat));
    document.body.classList.toggle("sidebar-open", open);
    sidebar.hidden = !open;
    backdrop.hidden = !open || !narrow.matches;
    toggle.hidden = open && !narrow.matches;
    toggle.setAttribute("aria-expanded", String(open));
    byId("placeTitle").hidden = named;
    byId("placeTitle").textContent = placeName();
    byId("chatTitle").hidden = !named;
    byId("moreMenuToggle").hidden = !(chat || room || named && narrow.matches);  // a task has its own row of buttons on a wide screen
    byId("moreMenuToggle").setAttribute("aria-label", room ? "Room menu" : chat ? "Chat menu" : "Conversation menu");
    byId("placeClose").hidden = !CLOSABLE.includes(current);
    byId("placeClose").setAttribute("aria-label", "Close " + TITLES[current]);
    byId("compareToggle").hidden = !chat;
    byId("groupStat").hidden = !chat;
    syncTasks();
    document.title = chat || room ? "tqArena" : placeName() + " - tqArena";
    syncTitle();
    window.syncChatComposer?.();
  }

  /* Lists of chats and rooms */
  const list = byId("sidebarChats"), search = byId("sidebarSearch"), status = byId("sidebarStatus");
  let chats = [], agents = [], found = null, refreshId = 0, listKey = "", lastShown;
  const roomTitle = arenaSwitcher.title;
  const roomOf = id => arenaSwitcher.items.find(item => item.id === id);
  // The conversation that is open now.
  const isOpen = item => current === "room" ? item.id && item.id === window.currentArenaRoom?.()?.id
    : current === "tasks" && (item.kind === "task" ? item.id === taskAt.task : item.kind === "dm" && item.agent === taskAt.chat);
  function openTalk(item) {
    closeSidebar();
    if (item.kind === "room") return window.openArenaRoom(item.id);
    const there = item.kind === "task" ? {task: item.id} : {section: "chats", chat: item.agent}, page = tasksPage();
    // The page of Tasks is open already: it goes there itself, which is one step for the Back button.
    if (current === "tasks" && page?.navigate) return page.navigate(there.section || "tasks", there.task, there.chat);
    go("tasks", there);
  }
  const mayTalk = () => document.body.dataset.arenaRole !== "viewer";
  const showSwitcher = () => arenaSwitcher.sheet({isCurrent: isOpen, go: item => run(() => openTalk(item)), create: mayTalk() && (() => byId("roomNew").click())});
  function talkItems(item) {
    if (!mayTalk() || !item.id) return null;
    const pin = {label: item.pinned ? "Unpin" : "Pin to top", icon: "pin", run: () => run(() => pinRoom(item))};
    if (item.kind === "dm") return [pin];
    const rename = {label: "Rename", icon: "edit", run: () => run(() => renameRoom(item))};
    return item.kind === "task" ? [rename, pin] : [rename, pin, "line",
      {label: "Delete room", icon: "trash", danger: true, run: () => run(() => window.deleteArenaRoom(item.id))}];
  }
  const isSavedChat = id => chats.some(chat => chat.id === id);
  function syncTitle() {
    const title = byId("chatTitle");
    let text = "New chat", known = false;
    if (current === "room") {
      const live = window.currentArenaRoom?.();
      text = live ? roomTitle({...roomOf(live.id), ...live}) : "Rooms";
    } else if (current === "tasks") {
      const item = arenaSwitcher.items.find(isOpen);
      text = item ? roomTitle(item) : taskAt.chat ? "@" + taskAt.chat : "Task";
    } else {
      const chat = chats.find(item => item.id === sessionId);
      text = chat?.title || (panes.find(p => p.paneId === activePaneId) || panes[0])?.history.find(m => m.role === "user")?.content || "New chat";
      known = Boolean(chat);
    }
    title.replaceChildren(ui.el("span", {}, text));
    // The title of a chat renames it. The title of a conversation opens the list of all of them.
    const list = current !== "chat";
    title.classList.toggle("switches", list);
    title.title = list ? "Go to another room, task or person" : known ? "Rename" : "";
    if (list) title.setAttribute("aria-haspopup", "dialog"); else title.removeAttribute("aria-haspopup");
    title.disabled = !list && (!known || document.body.dataset.arenaRole === "viewer");
  }
  function row(id, name, {open, current: isCurrent, items, folder}) {
    const button = ui.el("button", {class: "side-open", "aria-current": isCurrent ? "true" : undefined, onclick: () => run(open)},
      ui.el("span", {}, name));
    const node = ui.el("div", {class: "side-row", "data-id": id}, button, folder);
    if (items && document.body.dataset.arenaRole !== "viewer") {
      const more = ui.iconButton("more", "Menu for " + name, undefined, {class: "side-more"});
      ui.menu(more, items, {align: "end", label: "Menu for " + name});
      node.append(more);
    }
    return node;
  }
  function renderList() {
    if (!started) return;
    const talks = current === "room" || current === "tasks", words = search.value.trim().toLowerCase();
    byId("sidebarListTitle").textContent = talks ? "Go to" : "Chats";
    search.placeholder = talks ? "Search rooms and tasks" : "Search chats";
    search.setAttribute("aria-label", search.placeholder);
    byId("roomNew").hidden = !talks || !mayTalk();
    const roomChats = new Set(arenaSwitcher.items.map(room => room.session_id).filter(Boolean));
    const shown = talks ? arenaSwitcher.list({words, redraw: renderList, isCurrent: isOpen, open: item => run(() => openTalk(item)), menu: talkItems})
      : (found || chats).filter(chat => !roomChats.has(chat.id)).map(item => row(item.id, item.title || "Untitled chat", {
        current: current === "chat" && item.id === sessionId, open: () => { closeSidebar(); return openSession(item.id); },
        folder: chatFolder.icon(item.id), items: () => chatItems(item)}));
    list.replaceChildren(...shown);
    const here = list.querySelector("[aria-current=true]")?.parentNode;
    if (here?.dataset.id !== lastShown) { lastShown = here?.dataset.id; here?.scrollIntoView({block: "nearest"}); }
    status.hidden = Boolean(shown.length);
    if (!shown.length) status.textContent = words ? "Nothing found." : talks ? "No rooms yet." : "No saved chats yet.";
    byId("sidebarLive").hidden = !agents.length;
    byId("sidebarAgents").replaceChildren(...agents.map(session => {
      const [state, word] = !session.connected ? ["down", "Offline"]
        : ({busy: ["checking", "Working"], retry: ["checking", "Retrying"], permission: ["setup", "Needs approval"], idle: ["ready", "Ready"]})[session.status] || ["ready", "Connected"];
      const name = session.title || session.host || "Coding session";
      return ui.el("button", {class: "side-open", "aria-label": name + ", " + word, onclick: () => { closeSidebar(); window.openArenaClient?.(session.id); }},
        ui.el("span", {}, name), ui.el("span", {class: "status", "data-state": state}, word));
    }));
    syncTitle();
  }
  // The same three actions in the sidebar and on the All chats page.
  function chatItems(chat, after = () => {}) {
    return [
      {label: "Rename", icon: "edit", run: () => run(async () => { if (await renameChat(chat)) await after(); })},
      {label: "Export", icon: "download", run: () => run(() => exportChat(chat.id))},
      "line",
      {label: "Delete chat", icon: "trash", danger: true, run: () => run(async () => { if (await deleteChat(chat.id, chat.title)) await after(); })},
    ];
  }
  async function renameChat(chat) {
    const title = await ui.ask({title: "Rename chat", label: "Name", value: chat.title || "", maxLength: 200});
    if (title === null) return false;
    await api("/api/sessions/" + encodeURIComponent(chat.id), {method: "PATCH", body: JSON.stringify({title})});
    await refresh();
    return true;
  }
  async function renameRoom(room) {
    const summary = await ui.ask({title: "Rename room", label: "Name", value: (room.summary || room.title || "").trim(), maxLength: 120});
    if (summary === null) return;
    await api("/api/rooms/" + encodeURIComponent(room.id), {method: "PATCH", body: JSON.stringify({summary})});
    await refresh();
  }
  async function pinRoom(room) {
    await api("/api/rooms/" + encodeURIComponent(room.id) + "/pin", {method: "PUT", body: JSON.stringify({pinned: !room.pinned})});
    await refresh();
  }
  async function exportChat(id) {
    const data = await api(`/api/sessions/${encodeURIComponent(id)}/export`);
    download(JSON.stringify(data, null, 2), "tqarena-chat.json", "application/json");
  }
  async function deleteChat(id, title) {
    if (id === sessionId && panes.some(p => p.ctrl)) throw new Error("Stop the answer before you delete the chat.");
    if (!await ui.confirm({title: "Delete chat?", text: `${title ? `"${title}"` : "This chat"} and its messages are deleted. This cannot be undone.`, action: "Delete chat"})) return false;
    try { await api("/api/sessions/" + encodeURIComponent(id), {method: "DELETE"}); }
    catch (error) { if (!String(error.message).includes("Unknown session")) throw error; }
    if (id === sessionId) startNewSession({stay: current !== "chat"});
    await refresh();
    return true;
  }
  async function refresh() {
    if (!started || document.hidden) return;
    const id = ++refreshId;
    const [history, roomList, live] = await Promise.allSettled([api("/api/sessions?limit=30"), arenaSwitcher.load(), api("/api/client-sessions"), chatFolder.load()]);
    if (id !== refreshId) return;
    if (history.status === "fulfilled") chats = history.value;
    if (live.status === "fulfilled") agents = live.value.sessions;
    if (history.status === "rejected" && roomList.status === "rejected") {
      status.hidden = false;
      status.textContent = "The chats could not be loaded.";
      return;
    }
    if (found) await searchChats(false);
    redraw();
  }
  function redraw() {
    if (!started) return;
    syncTasks();
    const key = JSON.stringify([current, sessionId, window.currentArenaRoom?.()?.id, found,
      taskAt, chats.map(c => [c.id, c.title, c.updated]), arenaSwitcher.items, saved(arenaSwitcher.SEEN),
      agents.map(a => [a.id, a.title, a.status, a.connected]), chatFolder.key((found || chats).map(c => c.id))]);
    // Rebuild only after a change, so an open menu and the focus survive the timer.
    if (key === listKey || list.querySelector(".side-more[aria-expanded=true]")) syncTitle();
    else { listKey = key; renderList(); }
  }
  document.addEventListener("arena-seen", () => redraw());
  addEventListener("storage", event => { if (event.key === arenaSwitcher.SEEN) redraw(); });  // read in the frame or another tab
  let searchTimer;
  async function searchChats(draw = true) {
    const words = search.value.trim();
    const result = words && !["room", "tasks"].includes(current) ? await api("/api/sessions?limit=30&query=" + encodeURIComponent(words)) : null;
    if (words !== search.value.trim()) return;
    found = result;
    if (draw) renderList();
  }
  search.oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => run(searchChats), 180); };
  byId("roomNew").addEventListener("click", closeSidebar);
  byId("sidebarNew").onclick = () => { closeSidebar(); startNewSession(); };

  function start() {
    started = true;
    const to = readAddress(), url = new URL(location.href);
    const place = to.place || (saved("tqa.room.mode") === "true" ? "room" : saved("tqa.loom.mode") === "true" ? "tasks" : "chat");
    go(place, {...to, replace: true, push: to.place !== null || place !== "chat"});
    if (url.searchParams.get("setup") === "1") { setAddress("settings", {section: "connections"}, true); go("settings", {section: "connections", push: false}); openConnect(); }
    refresh();
    setInterval(() => { if (!sidebar.hidden || current === "tasks") refresh(); }, 15000);
  }
  return {
    go, start, sync, refresh, redraw, roomTitle, chatItems, exportChat, deleteChat, isSavedChat, narrow,
    get place() { return current; },
    // "chat" or "room": the one that was open last
    get talk() { return talk; },
    // The title of a part of a place, for example Add-ins, Coding tools
    title(text) { heading = text; sync(); },
    chat: id => chats.find(item => item.id === id),
    // The page that shows the conversation: this one, or the one of Tasks in its frame.
    threadView: () => current === "tasks" && byId("loomFrame").contentWindow?.arenaThread || arenaThread,
    pressTitle: () => current === "chat" ? window.arenaShell.rename() : showSwitcher(),
    // The address names the open Room. A step for the Back button only when a person chose another one.
    roomAddress(id, step = false) { if (current === "room") setAddress("room", {room: id}, !step); },
    // What a place does when it opens and closes: {show(options, isNew), hide()}
    register(place, handlers) { actions[place] = handlers; },
    rename: () => run(async () => {
      if (current === "room") {
        const live = window.currentArenaRoom?.();
        if (live) await renameRoom({...roomOf(live.id), ...live});
      } else {
        const chat = chats.find(item => item.id === sessionId);
        if (chat) await renameChat(chat);
      }
    }),
  };
})();
