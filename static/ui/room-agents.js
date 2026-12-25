/* Connected agents (Claude Code, Antigravity, ...) in a Room: who is in, who hears you, who is answering. The models are in rooms.js. */
"use strict";
window.roomAgents = (() => {
  const {el} = ui;
  const path = (room, name) => `/api/rooms/${encodeURIComponent(room.id)}/agents/${encodeURIComponent(name)}`;
  const mayChange = () => window.arenaAccount?.role !== "viewer";

  function change(button, room, name, method, show) {
    return ui.busy(button, "", async () => {
      try { show(await api(path(room, name), {method})); } catch (error) { notice(error.message, true); }
    });
  }

  /* The members in the list of people, and a button for each agent that could join. */
  async function people(room, list, show) {
    for (const name of room.agents || []) {
      const out = ui.iconButton("trash", `Remove @${name}`, () => change(out, room, name, "DELETE", show), {disabled: !mayChange()});
      list.append(el("li", {"data-room-agent": name}, el("span", {class: "dot"}, name[0].toUpperCase()),
        el("span", {class: "who"}, el("span", {}, "@" + name), el("small", {}, "Connected agent")), out));
    }
    if (!mayChange()) return;
    let agents;
    try { ({agents} = await api("/api/loom/presence")); } catch { return; }
    if (window.currentArenaRoom?.()?.id !== room.id || !list.isConnected) return;
    list.querySelectorAll("[data-room-join]").forEach(node => node.remove());
    const taken = new Set([...(room.agents || []), ...room.participants.map(person => person.slug)]);
    for (const {agent, ...here} of agents.filter(item => !taken.has(item.agent))) {
      const join = el("button", {icon: "plus", onclick: () => change(join, room, agent, "PUT", show)}, `Add @${agent}`);
      list.append(el("li", {"data-room-join": agent}, join, el("small", {class: "mute"}, agentStatus.now(here)[1])));
    }
  }

  /* Asks for the agents and gives them to show(). It never ends without a word: after a moment it says that it is still asking,
     and an error has a button to try again. */
  function load(box, show) {
    box.hidden = true;
    const late = setTimeout(() => { box.replaceChildren(el("p", {class: "help", role: "status"}, "Looking for connected agents...")); box.hidden = false; }, 500);
    api("/api/loom/presence").then(({agents}) => {
      clearTimeout(late);
      box.replaceChildren();
      box.hidden = true;
      show(agents);
    }, () => {
      clearTimeout(late);
      box.replaceChildren(el("div", {class: "row wrap"}, el("span", {class: "help", role: "status"}, "The connected agents could not be loaded."),
        el("button", {icon: "retry", onclick: () => load(box, show)}, "Try again")));
      box.hidden = false;
    });
  }

  /* In "Add a person" of an open Room: agents are one click, a model needs the form below. */
  function choices(room, done) {
    const box = el("div", {class: "stack", hidden: true});
    load(box, agents => {
      const free = agents.filter(({agent}) => !room.agents?.includes(agent) && !room.participants.some(person => person.slug === agent));
      if (!free.length || !mayChange()) return;
      box.append(el("b", {}, "Connected agents"), el("div", {class: "row wrap"}, free.map(({agent}) => {
        const join = el("button", {icon: "plus", onclick: () => change(join, room, agent, "PUT", done)}, `Add @${agent}`);
        return join;
      })), el("b", {}, "Or a model"));
      box.hidden = false;
    });
    return box;
  }

  /* In "New room": a Room with connected agents only, no model needed. */
  function starter(title, done) {
    const box = el("div", {class: "stack", hidden: true, id: "roomWithAgents"});
    load(box, agents => {
      if (!agents.length || !mayChange()) return;
      const ticks = agents.map(({agent, status}) => el("input", {type: "checkbox", value: agent, checked: ["listening", "working"].includes(status)}));
      const start = el("button", {class: "pri", icon: "chat", onclick: () => ui.busy(start, "Creating...", async () => {
        const chosen = ticks.filter(tick => tick.checked).map(tick => tick.value);
        if (!chosen.length) return notice("Choose at least one agent.", true);
        try {
          const room = await api("/api/rooms", {method: "POST", body: "{}"});
          if (title()) await api(`/api/rooms/${room.id}`, {method: "PATCH", body: JSON.stringify({title: title()})});
          for (const name of chosen) await api(path(room, name), {method: "PUT"});
          await done(room.id);
        } catch (error) { notice(error.message, true); }
      })}, "Talk with these agents");
      box.append(el("b", {}, "Your connected agents"), el("div", {class: "row wrap"}, ticks.map(tick => el("label", {class: "check"}, tick, "@" + tick.value)), start),
        el("b", {}, "Or a discussion between models"));
      box.hidden = false;
    });
    return box;
  }

  const summary = room => (room.agents || []).map(name => "@" + name).join(", ");

  const suggest = (room, needle) => (room?.agents || []).filter(name => name.startsWith(needle))
    .map(name => ({insert: `@${name} `, label: "@" + name, hint: "Connected agent"}));

  /* One line above the message box: listening, got the message, answering. */
  let timer = null;
  function watch(room) {
    clearTimeout(timer);
    let line = document.getElementById("roomAgentsLine");
    if (!room.agents?.length) return line?.remove();
    if (!line) {
      line = el("div", {id: "roomAgentsLine", class: "presence small mute", role: "status"});
      document.getElementById("roomComposer").before(line);
    }
    async function look() {
      try {
        const [here, all] = await Promise.all([api(`/api/loom/presence/${room.id}`), api("/api/loom/presence")]);
        const asked = new Map(here.agents.map(item => [item.agent, item]));
        const rows = room.agents.map(name => agentStatus.line(asked.get(name) || all.agents.find(item => item.agent === name) || {agent: name, status: "never"}));
        const text = JSON.stringify(rows);
        if (line.dataset.shown !== text) {
          line.dataset.shown = text;
          line.replaceChildren(...rows.map(([look, name, rest]) => el("span", {class: "row"},
            agentStatus.dot(look), el("span", {}, name, el("span", {class: look === "ok" ? "calm" : undefined}, rest)))));
        }
      } catch { /* the Room itself reports a lost connection */ }
      if (window.currentArenaRoom?.()?.id === room.id) timer = setTimeout(look, 2000);
    }
    look();
  }
  return {people, choices, starter, summary, suggest, watch};
})();
