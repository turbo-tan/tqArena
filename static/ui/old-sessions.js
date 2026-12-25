// Session history: the sessions of Claude Code, Codex, Antigravity and OpenCode in the project folder: a list, what was said, and how to go on.
// The server (tq_arena/agent_sessions.py) only reads the files of these apps.
"use strict";
window.oldSessions = (() => {
  const el = ui.el, PAGE = 30, BASE = "/api/agent-sessions";
  const day = seconds => new Date(seconds * 1000).toLocaleString([], {day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"});
  const address = (session, folder, act = "") => `${BASE}/${session.app}/${encodeURIComponent(session.id)}${act}?folder=${encodeURIComponent(folder)}`;

  const row = (s, folder, run) => el("button", {type: "button", class: "session-row", onclick: run},
    el("b", {}, s.title), el("small", {}, `${s.app_name}, ${day(s.updated)}`, s.folder !== folder && `, ${s.folder}`));

  async function open(folder, first) {
    const body = el("div", {class: "stack", id: "oldSessionsBody"});
    const box = ui.dialog("oldSessions", "Session history", [el("p", {class: "help"}, "In " + folder), body], {class: "wide"});
    let sessions = [], app = "", words = "", shown = PAGE;

    function list() {
      const apps = [...new Map(sessions.map(s => [s.app, s.app_name]))];
      const find = el("input", {type: "search", "aria-label": "Search the session history", placeholder: "Search the titles", oninput: () => { words = find.value.toLowerCase(); shown = PAGE; rows(); }});
      const which = el("select", {"aria-label": "App", onchange: () => { app = which.value; shown = PAGE; rows(); }});
      const table = el("div", {class: "session-rows"});
      which.append(new Option("All apps", ""), ...apps.map(([id, name]) => new Option(name, id)));
      find.value = words;
      which.value = app;
      function rows() {
        const found = sessions.filter(s => (!app || s.app === app) && s.title.toLowerCase().includes(words));
        table.replaceChildren(...(found.length ? found.slice(0, shown).map(s => row(s, folder, () => read(s))) : [ui.empty("No session has these words.")]),
          ...(found.length > shown ? [el("button", {onclick: () => { shown += PAGE; rows(); }}, `Show older (${found.length - shown} more)`)] : []));
      }
      rows();
      body.replaceChildren(el("div", {class: "row"}, find, which), table);
    }

    async function read(session) {
      body.replaceChildren();
      const loaded = ui.loading(body);
      const back = el("button", {icon: "back", onclick: list}, "All sessions");
      try {
        const saved = await api(address(session, folder));
        const command = el("button", {icon: "copy", title: saved.command, onclick: () => copyText(saved.command).then(() => ui.notice(`Copied. Paste it in a terminal to go on in ${saved.app_name}.`))}, `Copy command for ${saved.app_name}`);
        const here = el("button", {class: "pri", disabled: !saved.messages.length, onclick: event => ui.busy(event.currentTarget, "Copying...", () => goOn(session))}, "Restore session");
        body.replaceChildren(el("div", {class: "row"}, back), el("h3", {}, saved.title), el("p", {class: "help"}, `${saved.app_name}, ${day(saved.updated)}`),
          el("div", {class: "session-text", tabindex: "0", role: "region", "aria-label": "Messages"},
            saved.left_out > 0 && el("p", {class: "help"}, `${saved.left_out} older messages are not shown.`),
            ...saved.messages.map(message => el("article", {class: message.role}, el("b", {}, message.role === "user" ? "You" : saved.app_name), ui.markdown(message.content)))),
          el("p", {class: "help"}, "Restore session starts a new chat with the first request and the end of this session. The model can read the folder, and change nothing until you allow it."),
          el("div", {class: "dialog-actions"}, command, here));
        const text = body.querySelector(".session-text");
        text.scrollTop = text.scrollHeight;
      } catch (error) {
        body.replaceChildren(el("div", {class: "row"}, back), ui.empty(error.message));
      } finally { loaded(); }
    }

    async function goOn(session) {
      const pane = panes.find(p => p.paneId === activePaneId) || panes[0];
      const chosen = pane?.engine ? `&engine=${encodeURIComponent(pane.engine)}&model=${encodeURIComponent(pane.model || "")}` : "";
      try {
        const chat = await post(address(session, folder, "/continue") + chosen, {});
        box.close();
        await openSession(chat.id);
      } catch (error) { ui.notice(error.message, true); }
    }

    const loaded = ui.loading(body);
    try {
      const found = await api(`${BASE}?folder=${encodeURIComponent(folder)}`);
      sessions = found.sessions;
      if (found.failed.length) box.querySelector(".help").append(`. The sessions of ${found.failed.join(" and ")} could not be read.`);
      if (first) await read(first);
      else if (sessions.length) list();
      else body.replaceChildren(ui.empty("Claude Code, Codex, Antigravity and OpenCode have no session in this folder."));
    } catch (error) { body.replaceChildren(ui.empty(error.message)); } finally { loaded(); }
  }
  return {open, row};
})();
