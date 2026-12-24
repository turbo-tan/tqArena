/* Under a chat or task: does the agent hear you, has it got your message, is it answering? New messages appear while you type. */
window.arenaPresence = (() => {
  const {el} = ui;
  const minutes = t => {
    const m = Math.round((Date.now() / 1000 - t) / 60);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
  };
  function words(a) {
    const name = "@" + a.agent, seen = a.last_seen ? `, last seen ${minutes(a.last_seen)}` : "";
    if (a.state === "answering") return ["run", `${name} is answering`];
    if (a.state === "received") return ["", `${name} got your message ${minutes(a.since)}, no answer yet`];
    if (a.state === "waiting") return a.listening ? ["ok", `Sending to ${name}`] : ["", `${name} is not connected now${seen}. Your message waits in its inbox.`];
    return a.listening ? ["ok", `${name} is listening`] : ["", `${name} is not connected now${seen}`];
  }
  const dot = look => el("span", {class: `dot ${look}`, "aria-hidden": "true"});

  const known = {};  // room -> the last rows, so a redrawn page starts with them

  /* A line for this room. `redraw` gets the messages when a new one has arrived. */
  function line(room, lastSeq, redraw) {
    const node = el("div", {class: "presence small mute", role: "status"});
    let shown = "";
    const draw = rows => node.replaceChildren(...rows.map(([look, words]) => el("span", {class: "row"}, dot(look), words)));
    if (known[room]) draw(known[room]);
    async function look() {
      try {
        const now = await api("GET", `/api/loom/presence/${room}`);
        const rows = now.agents.map(words), text = JSON.stringify(rows);
        if (text !== shown) {
          shown = text;
          draw(known[room] = rows);
        }
        if (now.last_seq > lastSeq) {
          lastSeq = now.last_seq;
          redraw((await api("GET", `/api/rooms/${room}`)).messages);
        }
      } catch { /* the page itself reports a lost connection */ }
      if (node.isConnected) setTimeout(look, 2000);
    }
    setTimeout(look);
    return node;
  }

  /* The messages of a room with that line below them. */
  function thread(room, rid, message) {
    const said = messages => messages.filter(m => m.content), list = el("div", {class: "messages"});
    const draw = messages => list.replaceChildren(...said(messages).map(message));
    draw(room.messages);
    return [list, line(rid, Math.max(0, ...said(room.messages).map(m => m.seq)), draw)];
  }

  /* Last step of the setup: a real message to the agent, and its answer. */
  function check(agent) {
    const node = el("div", {class: "stack"}, el("b", {}, "Does it hear you?"),
      el("p", {class: "help"}, `Send a test message. Start a new session of the app first, so that it knows the new settings.`));
    const answer = el("div", {class: "stack"});
    const send = el("button", {icon: "send", onclick: () => ui.busy(send, "Sending...", async () => {
      const {room} = await api("POST", `/api/loom/chats/${agent}`, {});
      const {seq} = await api("POST", `/api/rooms/${room}/comment`, {content: "Test from the setup: please answer here with \"I hear you\"."});
      answer.replaceChildren(line(room, seq, messages => {
        const reply = messages.filter(m => m.author === agent && m.seq > seq && m.content).pop();
        if (reply) answer.replaceChildren(el("p", {class: "status", role: "status", "data-state": "ready"}, `@${agent} answered: ${reply.content.slice(0, 200)}`));
      }));
    })}, "Send a test message");
    node.append(el("div", {}, send), answer);
    return node;
  }

  /* Dots in the list of agents: green is listening. */
  async function mark(list) {  // every 4 s as long as the list is on the page, also while the person types
    const {agents} = await api("GET", "/api/loom/presence");
    for (const a of agents) {
      const at = list.querySelector(`[data-agent="${CSS.escape(a.agent)}"] .dot`);
      if (!at) continue;
      at.classList.toggle("ok", a.listening);
      at.parentElement.title = a.listening ? "Listening now" : a.last_seen ? `Not connected now, last seen ${minutes(a.last_seen)}` : "Never connected";
    }
    setTimeout(() => list.isConnected && mark(list).catch(() => {}), 4000);
  }
  return {thread, check, mark, dot};
})();
