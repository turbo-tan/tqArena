/* Under a chat or task: does the agent hear you, has it got your message, is it answering? New messages appear while you type. */
window.arenaPresence = (() => {
  const {el} = ui;
  const {dot} = agentStatus;

  const known = {};  // room -> the last rows, so a redrawn page starts with them

  /* A line for this room. `redraw` gets the messages when a new one has arrived. */
  function line(room, lastSeq, redraw) {
    const node = el("div", {class: "presence small mute", role: "status"});
    let shown = "";
    const draw = rows => node.replaceChildren(...rows.map(([look, ...words]) => el("span", {class: "row"}, dot(look), words.join(""))));
    if (known[room]) draw(known[room]);
    async function look() {
      try {
        const now = await api("GET", `/api/loom/presence/${room}`);
        const rows = now.agents.map(agentStatus.line), text = JSON.stringify(rows);
        if (text !== shown) {
          shown = text;
          draw(known[room] = rows);
        }
        arenaSwitcher.seen(room, lastSeq);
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

  /* The messages of a room with that line below them. The page is redrawn every few seconds: the list and its messages stay.
     message(m): the node of one message. colourOf(name): of an agent. events: from changes(). */
  const drawn = {};
  // What happened to a task, from the history of its card (tq_arena/loom.py). Comments and results are messages already.
  const changes = (history = []) => history.flatMap(({t, by, note}) => {
    const state = arenaSwitcher.STATE[/^\w+ -> (\w+)$/.exec(note)?.[1]], given = /^(?:assigned|dispatched) to (@\S+)$/.exec(note)?.[1];
    const text = state || (given ? "Given to " + given : {claimed: "Taken", released: "Given back"}[note]);
    return text ? [{id: `${t}:${note}`, at: t, name: by === "human" ? "You" : "@" + by, text: text + ", " + (by === "human" ? "by you" : "@" + by)}] : [];
  });
  function thread(room, rid, {message, colourOf, events}) {
    const said = messages => messages.filter(m => m.content);
    let now = drawn[rid];
    if (!now?.list.isConnected) {
      const list = el("div", {class: "messages"});
      now = drawn[rid] = {list, nodes: new Map(), view: arenaThread.attach(list, {readTo: arenaSwitcher.readTo(rid)})};
    }
    const keep = (id, make) => { if (!now.nodes.has(id)) now.nodes.set(id, make()); return now.nodes.get(id); };
    const draw = messages => now.view.draw([...said(messages).map(m => ({id: m.id, seq: m.seq, at: m.created, text: m.content, mine: m.author === "human",
      change: ["gate", "result"].includes(m.kind), name: m.author === "human" ? "You" : "@" + m.author, colour: m.author === "human" ? "var(--text)" : colourOf(m.author), node: keep(m.id, () => message(m))})),
      ...events.map(item => ({...item, step: true, change: true, node: keep(item.id, () => el("div", {class: "tv-event"}, el("span", {}, item.text), el("time", {}, arenaThread.time(item.at))))}))]
      .sort((a, b) => a.at - b.at));
    draw(room.messages);
    const end = line(rid, Math.max(0, ...said(room.messages).map(m => m.seq)), draw);
    return [now.list, arenaThread.down(now.view, end), end];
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

  /* Dots in the list of agents. */
  async function mark(list) {  // every 4 s as long as the list is on the page, also while the person types
    const {agents} = await api("GET", "/api/loom/presence");
    for (const a of agents) {
      const at = list.querySelector(`[data-agent="${CSS.escape(a.agent)}"] .dot`);
      if (!at) continue;
      const [look, words] = agentStatus.now(a);
      at.className = ("dot " + look).trim();
      at.parentElement.title = words;
    }
    setTimeout(() => list.isConnected && mark(list).catch(() => {}), 4000);
  }
  return {thread, changes, check, mark, dot};
})();
