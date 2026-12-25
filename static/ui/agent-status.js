/* Is an agent there? One rule for every page: the server decides (tq_arena/presence.py), the words and the dot are here. */
"use strict";
window.agentStatus = (() => {
  function ago(t) {
    const m = Math.round((Date.now() / 1000 - t) / 60);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : m < 2880 ? "yesterday" : `${Math.round(m / 1440)} days ago`;
  }
  const seen = agent => agent.last_seen ? ", last seen " + ago(agent.last_seen) : "";
  // [look of the dot, words]
  const now = agent => ({listening: ["ok", "Listening"], working: ["run", "Working"], never: ["", "Never connected"]})[agent.status] || ["", "Away" + seen(agent)];
  /* About the last message in a conversation: [look, "@name", what it does]. */
  function line(agent) {
    const name = "@" + agent.agent, inbox = agent.state === "waiting" ? ". Your message waits" : "";
    if (agent.state === "answering") return ["run", name, " is answering"];
    if (agent.state === "received") return ["", name, ` got your message ${ago(agent.since)}, no answer yet`];
    if (agent.status === "listening") return inbox ? ["ok", "Sending to " + name, ""] : ["ok", name, " is listening"];
    if (agent.status === "working") return ["run", name, " is working" + inbox];
    if (agent.status === "never") return ["", name, " has never connected" + inbox];
    return ["", name, " is away" + seen(agent) + inbox];
  }
  const dot = look => ui.el("span", {class: ("dot " + look).trim(), "aria-hidden": "true"});
  return {ago, now, line, dot};
})();
