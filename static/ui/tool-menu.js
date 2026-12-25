// The tools under + beside a message box: the same lines and chips in a chat, for its windows, and in a Room, for all models in it.
// Uses the page's own names (cfg, toolStatus, imageStatus, toolOn, chip, api, notice) from index.html, only when it draws.
"use strict";
window.toolMenus = (() => {
  const role = () => window.arenaAccount?.role || "owner";
  // Everything tqArena has. What the owner switched off in Add-ins is in the list too; toolOn() tells.
  function all() {
    const picture = imageStatus.ready !== false;
    return [
      {id: "web_search", icon: "globe", label: "Web search", detail: "Looks things up with " + ({searxng: "SearXNG", tavily: "Tavily"}[cfg.web_search?.provider] || "DuckDuckGo")},
      {id: "generate_image", icon: "picture", label: "Pictures", detail: picture ? "Draws on your own picture server" : "Needs a picture server. Press to set it up", setup: !picture},
      {id: "web_extract", icon: "link", label: "Read web pages", detail: "Opens public web pages while it answers"},
      {id: "memory", icon: "book", label: "Earlier messages", detail: "Looks back in this chat", chat: true},
      {id: "todo", icon: "tasks", label: "Checklist", detail: "Keeps a list of steps in this chat", chat: true},
      ...[window.arenaDocsTool?.()].filter(Boolean).map(tool => ({icon: "file", chat: true, ...tool})),
      ...(cfg.mcp_servers || []).map(server => ({
        id: "mcp:" + server.id, icon: "tool", label: server.name || server.id,
        detail: toolStatus.mcp?.[server.id]?.ok ? toolStatus.mcp[server.id].tools?.join(", ") || "Ready" : "Not reachable. See Add-ins",
      })),
    ];
  }
  const item = (cls, icon, label, help, run) => ui.el("button", {class: cls, role: "menuitem", icon, onclick: run},
    ui.el("span", {}, label, help && ui.el("small", {}, help)));
  // One tool with its switch. state: "true", "false" or "mixed".
  function line(tool, state, press) {
    if (tool.setup && !tool.stopped) return role() === "owner" && item("tool-setup", tool.icon, tool.label, tool.detail, () => pictures.setup());
    return ui.el("button", {class: "tool-option", role: "menuitemcheckbox", icon: tool.icon, "data-tool": tool.id, disabled: tool.stopped,
      "aria-checked": state, "aria-label": tool.label, "aria-description": tool.note, onclick: press},
      ui.el("span", {}, tool.label, ui.el("small", {}, [tool.detail, tool.note].filter(Boolean).join(". "))));
  }
  const more = () => role() === "owner" && item("configure", "addins", "More tools", "Web search, pictures and tool servers", () => arenaShell.go("addins"));
  function chips(box, tools, off) {
    box.replaceChildren(...tools.map(tool => {
      const node = chip(tool.label, off && (() => off(tool)), "Switch off " + tool.label, {icon: tool.icon, title: tool.detail});
      node.dataset.toolChip = tool.id;
      return node;
    }));
  }
  // The menu is drawn again after a press and when news arrive; the keyboard stays on the same line. Nothing is replaced
  // when nothing changed: a tap on a line that is replaced between press and release would be lost.
  function redraw(menu, nodes) {
    nodes = nodes.filter(Boolean);
    if (nodes.length === menu.children.length && nodes.every((node, at) => node.isEqualNode(menu.children[at]))) return;
    const focused = menu.contains(document.activeElement) ? document.activeElement.dataset.tool : null;
    menu.replaceChildren(...nodes);
    if (focused) menu.querySelector(`[data-tool="${CSS.escape(focused)}"]`)?.focus();
  }
  return {all, item, line, more, chips, redraw, role};
})();

// The server keeps the choice with the Room (tq_arena/room_tools.py). Other windows on the same Room hear of a change at once.
window.roomTools = (() => {
  const el = ui.el, at = names => names.map(name => "@" + name).join(", ");
  let room = null, people = [], saving = Promise.resolve(), waiting = 0, changes = 0;
  const section = () => document.getElementById("roomToolItems") || (() => {
    const node = el("div", {id: "roomToolItems", role: "group", "aria-label": "Tools for this Room"});
    document.querySelector("#roomPlusMenu hr").before(node);
    return node;
  })();
  const chipBox = () => document.getElementById("roomToolChips") || (() => {
    const node = el("div", {id: "roomToolChips", class: "chips", "aria-label": "Tools for this Room"});
    document.getElementById("roomPrompt").before(node);
    return node;
  })();
  const isOn = id => Boolean(room?.tools?.includes(id));
  const mayChange = () => toolMenus.role() !== "viewer";
  // Connected agents such as Claude Code bring their own tools, so the switches are only for models.
  const onlyAgents = () => Boolean(room.agents?.length && !room.participants.length);
  function options() {
    const given = toolMenus.role() === "owner" ? null : toolStatus.builtin || [];  // other accounts: only what the owner gave them
    const far = people.filter(p => p.tools && !p.local).map(p => p.slug);
    return toolMenus.all().filter(tool => !tool.chat && (!given || tool.id.startsWith("mcp:") || given.includes(tool.id))).map(tool => {
      const off = !toolOn(tool.id), local = ["web_extract", "generate_image"].includes(tool.id);
      return {...tool, off, stopped: off || !mayChange(), detail: off ? toolMenus.role() === "owner" ? "Switched off in Add-ins" : "Switched off by the owner" : tool.detail,
        note: !off && local && far.length ? `Not for ${at(far)}: needs a tqLLM model on your own computers` : undefined};
    });
  }
  function notes() {
    const without = people.filter(p => !p.tools).map(p => p.slug), agents = room.agents || [];
    return [
      onlyAgents() && "No model is in this Room. Add a person to use tools from here.",
      without.length && (without.length === 1 ? `${at(without)} answers without tools: the model or its server cannot use them.`
        : `${at(without)} answer without tools: their models or servers cannot use them.`),
      agents.length && `${at(agents)} ${agents.length === 1 ? "uses its" : "use their"} own tools.`,
    ].filter(Boolean).map(text => el("p", {class: "menu-note"}, text));
  }
  function draw(now = room) {
    const other = now?.id !== room?.id;
    if (now && !other && waiting) now.tools = room.tools;  // the whole Room arrived while a change of this window is on its way
    room = now;
    if (other) people = [];
    if (!room) { document.getElementById("roomToolChips")?.replaceChildren(); return; }
    const tools = onlyAgents() ? [] : options();
    toolMenus.redraw(section(), [el("div", {class: "menu-title"}, "In this Room the models may use"),
      ...tools.map(tool => toolMenus.line(tool, String(isOn(tool.id) && !tool.off), () => set(tool.id, !isOn(tool.id)))), ...notes(), tools.length && toolMenus.more()]);
    toolMenus.chips(chipBox(), tools.filter(tool => isOn(tool.id) && !tool.off && !tool.setup), mayChange() && (tool => set(tool.id, false)));
    if (other && document.querySelector("#roomPlusMenu:popover-open")) ask();  // opened while the Room was loading
  }
  // The last change of this window wins over what arrives while it is on its way; the answer has what other windows did.
  function set(tool, on) {
    const target = room;
    target.tools = [...(target.tools || []).filter(id => id !== tool), ...(on ? [tool] : [])];
    waiting++;
    changes++;
    draw();
    saving = saving.then(async () => {
      const path = `/api/rooms/${encodeURIComponent(target.id)}/tools`;
      let kept;
      try { kept = await api(path, {method: "PATCH", body: JSON.stringify({tool, on})}); }
      catch (error) {
        notice("The change for this Room could not be saved: " + error.message, true);
        kept = await api(path).catch(() => null);
      }
      waiting--;
      if (kept) arrived(target.id, kept.tools);
    });
  }
  function arrived(id, tools) {
    if (waiting || room?.id !== id) return;
    room.tools = tools;
    draw();
  }
  function open() {
    draw();
    if (room) ask();
  }
  async function ask() {
    const id = room.id, before = changes;
    if (toolMenus.role() === "owner") refreshImageStatus();
    const found = await api(`/api/rooms/${encodeURIComponent(id)}/tools`).catch(() => null);
    if (!found || room?.id !== id) return;
    people = found.people;
    if (before !== changes) draw(); else arrived(id, found.tools);  // the answer can be older than a change of this window
  }
  return {draw, open, arrived};
})();
