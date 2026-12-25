// Shared by the pages of Tasks: tasks, agents and memory (loom.html), the machine calendar and the machine list.
// They are separate pages with one header. The shell shows them in its frame; opened on their own they have a way back.
"use strict";
window.arenaTasks = (() => {
  const {el} = ui, $ = id => document.getElementById(id);
  const embedded = new URLSearchParams(location.search).get("embedded") === "1";
  $("tasksHeader").hidden = embedded;
  const HERE = ["tasks", "chats", "agents", "memory"];
  let csrf = "";
  // Reads who is signed in once; every change carries its token.
  const ready = fetch("/api/auth/status").then(reply => reply.json()).then(status => { csrf = status.csrf || ""; return status; });

  async function api(method, path, body) {
    await ready.catch(() => {});
    const reply = await fetch(path, {method, headers: {"content-type": "application/json", ...(csrf ? {"x-arena-csrf": csrf} : {})},
      body: body === undefined ? undefined : JSON.stringify(body)});
    const data = await reply.json().catch(() => null);
    if (reply.ok) return data;
    const reason = data?.detail || data?.error?.message || data?.error;
    throw Object.assign(new Error(typeof reason === "string" ? reason : "That did not work. Check what you entered."), {status: reply.status});
  }

  function address(tab, task, chat) {
    const url = new URL({calendar: "/ops/calendar", machines: "/ops/slots"}[tab] || "/loom", location.origin);
    if (embedded) url.searchParams.set("embedded", "1");
    if (task) url.searchParams.set("task", task);
    if (chat) url.searchParams.set("chat", chat);
    if (HERE.includes(tab)) url.hash = tab;
    return url.href;
  }
  const open = tab => location.assign(address(tab));

  // The row with the title and the tabs (task-bar.js). In the frame the shell draws it, so that there is one row and not two.
  // pick(tab): changes the part inside the open page; the other tabs load their own page.
  let bar = null, at = {}, heading = null;
  function header(current, {machines = true, pick} = {}) {
    at.machines = machines;
    if (!embedded) {
      const go = tab => { if (pick && HERE.includes(tab)) pick(tab); else if (tab !== at.tab) open(tab); };
      bar = arenaTaskBar.make({panel: "view", go, page: () => shared.page});
      heading = el("span", {class: "place-title"});
      $("tasksHeader").replaceChildren(el("a", {href: "/?view=tasks", class: "button ghost back", icon: "back", "aria-label": "Back to tqArena"}, el("span", {}, "Back to tqArena")),
        heading, el("span", {class: "sp"}), bar.node);
      const count = () => { if (!document.hidden) window.arenaSwitcher?.load().then(() => bar.show({})).catch(() => {}); };
      document.addEventListener("arena-seen", () => bar.show({}));
      count();
      setInterval(count, 15000);
    }
    select(current);
    if (!HERE.includes(current)) tell(current);
  }
  // isOpen: a task or a chat is open. Its name is in the page then.
  function select(current, isOpen = false) {
    at.tab = current;
    bar?.show({...at, open: isOpen});
    if (heading) { heading.textContent = arenaTaskBar.name(current, matchMedia("(max-width:800px)").matches); heading.hidden = isOpen; }
  }
  // The address of the shell follows what its frame shows.
  function tell(tab, task = null, chat = null) {
    if (embedded && window.parent !== window) window.parent.postMessage({type: "arena-task-route", task, chat, tab, machines: Boolean(at.machines)}, location.origin);
  }
  /* The title of a task or of a chat with an agent. Alone on its page it opens the list of all conversations; in the frame the title of
     the shell does that. open: {task} or {chat}; go(tab, task, chat) moves inside this page. */
  function title(level, text, open, go) {
    if (embedded) return el(level, {class: "in-frame"}, text);
    return el(level, {}, el("button", {class: "ghost switches", "aria-haspopup": "dialog", title: "Go to another room, task or person",
      onclick: () => arenaSwitcher.sheet({isCurrent: item => item.kind === "task" ? item.id === open.task : item.kind === "dm" && item.agent === open.chat,
        go: item => item.kind === "room" ? location.assign("/?room=" + item.id) : go(item.kind === "task" ? "tasks" : "chats", item.kind === "task" ? item.id : null, item.agent)})}, text));
  }
  // A web page or drawing in a message opens in the preview of the app page, beside the task.
  function previewable(node, text) {
    const app = embedded && window.parent !== window ? window.parent : null, found = app?.extractArtifact?.(text);
    if (found) node.append(el("div", {class: "row"}, el("button", {class: "pri", icon: "preview", onclick: () => app.openArtifact(found.src, found.title)}, "Preview")));
    return node;
  }
  // page: what the open page offers to the row: {add(tab), projects()}. The shell reads it too.
  const shared = {title, previewable, api, ready, embedded, address, open, header, select, tell, page: null};
  return shared;
})();
