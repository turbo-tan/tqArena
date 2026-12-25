/* The tabs of Tasks: icons in the header row on a phone, icons with words on a wide screen. The shell puts them in its own header;
   a page of Tasks that is open alone puts them in #tasksHeader (tasks.js). The list of projects is here too: both show it. */
"use strict";
window.arenaTaskBar = (() => {
  const {el} = ui, PINS = "tqa.projects.pinned";
  // The tabs on a phone. The others are in the menu there: they come only with machines.
  const TABS = {tasks: ["Tasks", "tasks"], chats: ["Chat with agents", "chat"], agents: ["Agents", "robot"], memory: ["Memory", "brain"]};
  const MORE = {calendar: ["Calendar", "clock"], machines: ["Machines", "cube"]};
  const ADD = {tasks: "New task", chats: "New chat", agents: "Add an agent"};
  const name = (tab, short) => short && tab === "chats" ? "Chat" : ({...TABS, ...MORE}[tab] || TABS.tasks)[0];

  /* The projects */
  function pinned() {
    try { const names = JSON.parse(localStorage.getItem(PINS)); return Array.isArray(names) ? names : []; } catch { return []; }
  }
  const projectName = p => (p.name || "No project") + " (" + p.open + ")" + (p.needs_you ? ", " + p.needs_you + " for you" : "");
  // The items of a menu: a search, "All projects" and one row for each project with its pin.
  function projectItems({list, current, choose}) {
    const none = el("p", {class: "help", hidden: true, role: "status"}, "No project with this name.");
    const rows = list.map(p => {
      const text = p.name || "No project";
      const pin = el("button", {class: "project-pin", role: "menuitemcheckbox", icon: "pin", "aria-checked": String(pinned().includes(p.name)), "aria-label": "Show " + text + " as a tab", onclick: () => {
        const names = pinned(), on = !names.includes(p.name);
        try { localStorage.setItem(PINS, JSON.stringify(on ? [...names, p.name] : names.filter(n => n !== p.name))); } catch { /* not kept */ }
        pin.setAttribute("aria-checked", String(on));
      }});
      return el("div", {class: "project-row", role: "none", "data-name": text.toLowerCase()},
        el("button", {role: "menuitemradio", "aria-checked": String(current === p.name), onclick: () => choose(p.name)}, el("span", {}, projectName(p))), pin);
    });
    const search = el("input", {type: "search", "aria-label": "Search projects", placeholder: "Search projects", autocomplete: "off", oninput: () => {
      const words = search.value.trim().toLowerCase();
      for (const node of rows) node.hidden = !node.dataset.name.includes(words);
      none.hidden = rows.some(node => !node.hidden);
    }, onkeydown: event => {
      // In the field, Home and End move the cursor. Enter takes the first project that is left.
      if (["Home", "End"].includes(event.key)) event.stopPropagation();
      if (event.key !== "Enter") return;
      event.preventDefault();
      rows.find(node => !node.hidden)?.querySelector("button").click();
    }});
    return [search, el("button", {role: "menuitemradio", "aria-checked": String(current === null), onclick: () => choose(null)}, el("span", {}, "All projects")), ...rows, none];
  }

  /* go(tab) opens a tab. page(): what the open page offers: {add(tab), projects()}, or nothing while it loads. */
  function make({panel, go, page}) {
    let at = {tab: "tasks"};
    // The page of Tasks says what it offers once it has loaded. A press before that is answered then, not lost.
    const loading = () => at.machines === undefined || (at.tab === "tasks" && !page());
    let menuWaits = false, addWaits = null;
    const waitToAdd = tab => { addWaits = tab; add.setAttribute("aria-busy", String(Boolean(tab))); };
    const count = el("span", {class: "count", "aria-hidden": "true", hidden: true});
    const tabs = Object.fromEntries(Object.entries({...TABS, ...MORE}).map(([tab, [text, icon]]) => [tab,
      el("button", {role: "tab", id: "tab-" + tab, class: tab in MORE ? "wide" : undefined, icon, "aria-controls": panel, "aria-label": text, title: text, onclick: () => go(tab)},
        el("span", {class: "word"}, text), tab === "chats" && count)]));
    const add = ui.iconButton("plus", ADD.tasks, () => loading() ? waitToAdd(at.tab) : page()?.add(at.tab), {class: "narrow"});
    const more = ui.iconButton("more", "Tasks menu", undefined, {class: "narrow upright"});
    const menu = ui.menu(more, () => {
      menuWaits = loading();
      const projects = at.tab === "tasks" && page()?.projects();
      return [...(at.machines ? Object.entries(MORE).map(([tab, [label, icon]]) => ({label, icon, run: () => go(tab)})) : []),
        projects && at.machines && "line", ...(projects ? projectItems(projects) : []), menuWaits && {title: "Loading..."}];
    }, {align: "end", label: "Tasks menu", onOpen: node => node.classList.add("project-menu")});
    const node = el("div", {class: "task-bar"}, el("div", {role: "tablist", "aria-label": "Tasks"}, Object.values(tabs)), add, more);

    // tab: the open one; open: a task or a chat is open; machines: there are a calendar and a list of machines.
    function show(now) {
      at = {...at, ...now};
      for (const [tab, button] of Object.entries(tabs)) {
        const on = tab === at.tab;
        button.setAttribute("aria-selected", String(on));
        button.tabIndex = on || (at.tab in MORE && tab === "tasks") ? 0 : -1;
        button.hidden = tab in MORE && !at.machines;
      }
      const unread = window.arenaSwitcher ? arenaSwitcher.items.filter(item => item.kind === "dm" && arenaSwitcher.isUnread(item)).length : 0;
      count.hidden = !unread;
      count.textContent = unread > 9 ? "9+" : unread;
      tabs.chats.setAttribute("aria-label", TABS.chats[0] + (unread ? ", " + unread + " unread" : ""));
      add.hidden = !ADD[at.tab];
      if (ADD[at.tab]) { add.setAttribute("aria-label", ADD[at.tab]); if (add.title) add.title = ADD[at.tab]; }
      more.hidden = !at.machines && (at.tab !== "tasks" || Boolean(at.open));
      node.classList.toggle("full", !add.hidden && !more.hidden);
      node.classList.toggle("many", Boolean(at.machines));
      node.classList.toggle("opened", Boolean(at.open));
      if (loading()) return;
      if (menuWaits) { menuWaits = false; menu.refresh(); }
      const wanted = addWaits;
      if (wanted) { waitToAdd(null); if (wanted === at.tab) page()?.add(wanted); }
    }
    // Somebody who left does not get the dialog of "+" later.
    const leave = () => { if (addWaits) waitToAdd(null); };
    return {node, show, leave};
  }
  return {make, name, pinned, projectName, projectItems, TABS: Object.keys(TABS)};
})();
