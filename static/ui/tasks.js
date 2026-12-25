// Shared by the pages of Tasks: tasks, agents and memory (loom.html), the machine calendar and the machine list.
// They are separate pages with one header. The shell shows them in its frame; opened on their own they have a way back.
"use strict";
window.arenaTasks = (() => {
  const {el} = ui, $ = id => document.getElementById(id);
  const embedded = new URLSearchParams(location.search).get("embedded") === "1";
  const HERE = ["tasks", "chats", "agents", "memory"];
  const TABS = {tasks: "Tasks", chats: "Direct messages", agents: "Agents", memory: "Memory", calendar: "Calendar", machines: "Machines"};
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

  // pick(tab): changes the part inside the open page; the other tabs load their own page.
  function header(current, {machines = true, pick} = {}) {
    const names = Object.keys(TABS).filter(tab => machines || HERE.includes(tab));
    $("tasksHeader").replaceChildren(...[
      !embedded && el("a", {href: "/?view=tasks", class: "button ghost", icon: "back"}, "Back to tqArena"),
      el("div", {role: "tablist", "aria-label": "Tasks"}, names.map(tab => el("button", {role: "tab", id: "tab-" + tab, "aria-controls": "view",
        onclick: () => { if (pick && HERE.includes(tab)) pick(tab); else if (tab !== current) open(tab); }}, TABS[tab]))),
    ].filter(Boolean));
    select(current);
    if (!HERE.includes(current)) tell(current);
  }
  function select(current) {
    for (const tab of document.querySelectorAll("#tasksHeader [role=tab]")) {
      const on = tab.id === "tab-" + current;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
      if (on) tab.parentNode.scrollLeft = tab.offsetLeft - 60;
    }
  }
  // The address of the shell follows what its frame shows.
  function tell(tab, task = null, chat = null) {
    if (embedded && window.parent !== window) window.parent.postMessage({type: "arena-task-route", task, chat, tab}, location.origin);
  }
  /* The title of a task or a direct message. Alone on its page it opens the list of all conversations; in the frame the title of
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
  return {title, previewable, api, ready, embedded, address, open, header, select, tell};
})();
