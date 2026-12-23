// Documents in a chat: the chips on the message bar, the card in each window, which passages an answer used, the links to
// them, and Settings, Documents. The file is read once on the server; every local window gets its passages from /api/chat.
// The list of all documents is in library.js.
"use strict";
window.documents = (() => {
  const el = ui.el, owner = () => !["member", "viewer"].includes(window.arenaAccount?.role);
  const send = (path, method, body) => api(path, {method, body: body && JSON.stringify(body)});
  const passages = count => count === 1 ? "1 passage" : count + " passages";
  const size = bytes => bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB";
  const progress = {}, NO_SEARCH_MODEL = "No local embedding engine";
  let here = [], loadedFor = null, settings = null, topics = [];
  const nameOf = id => settings?.engines.find(engine => engine.id === id)?.name || id;

  function topic(name, count) {
    const index = topics.findIndex(item => item.name === name);
    const node = el("span", {class: "doc-topic" + (name ? "" : " none")}, name || "No label", count !== undefined && " " + count);
    if (name) node.style.setProperty("--h", index < 0 ? 0 : Math.round(index * 360 / Math.max(topics.length, 1) + 200) % 360);
    return node;
  }
  const FIELDS = [["Tickers", "tickers"], ["Themes", "themes"], ["People", "people"], ["Places", "places"], ["Economy", "macro"], ["Mood", "sentiment"]];

  /* Settings, and which connections can chat */
  function use(value) {
    settings = value;
    topics = value.categories;
    applyRoles(Object.fromEntries(value.engines.map(engine => [engine.id, engine.role])));
  }
  const loadSettings = async (refresh = false) => use(await api("/api/documents/settings" + (refresh ? "?refresh=true" : "")));
  // A model for search by meaning cannot chat, so it leaves the lists; a window that is still on one moves to a chat model.
  function applyRoles(roles) {
    if (JSON.stringify(window.arenaEngineRoles || {}) === JSON.stringify(roles)) return;
    window.arenaEngineRoles = roles;
    const canChat = cfg.engines.filter(engine => roles[engine.id] !== "embedding").map(engine => engine.id);
    let moved = false;
    for (const pane of panes) {
      if (!pane.element) continue;
      if (roles[pane.engine] === "embedding" && canChat.length && !pane.ctrl) {
        pane.engine = canChat[0];
        pane.model = "";
        resetModelSettings(pane);
        loadModels(pane, pane.element);
        moved = true;
      }
      const list = $(".eng", pane.element);
      if (list) { list.innerHTML = engineOptions(pane.engine); list.value = pane.engine; }
    }
    if (moved) persist();
  }

  /* Reading a document: once, with progress */
  const isOn = () => panes.some(pane => pane.tools.includes("documents"));
  function turnOn() {
    for (const pane of panes) if (!pane.tools.includes("documents")) pane.tools = [...pane.tools, "documents"];
    persist();
  }
  // Time left for this step, from the speed so far; shown once a few passages are done.
  function timeLeft(job, event) {
    const now = Date.now();
    if (job.phase !== event.phase) { Object.assign(job, {phase: event.phase, since: now, from: event.done}); return ""; }
    const done = event.done - job.from, seconds = (now - job.since) / 1000;
    if (done < 4 || seconds < 3) return "";
    const left = (event.total - event.done) * seconds / done;
    return left < 60 ? ", under a minute left" : ", about " + Math.round(left / 60) + " min left";
  }
  function stateText(doc) {
    const job = progress[doc.id], event = job?.last;
    if (job?.running) return !event || event.type === "start" ? "Reading..." : `${event.phase === "extract" ? "Reading" : "Preparing search"}: ${event.done} of ${passages(event.total)}${timeLeft(job, event)}`;
    return isOn() ? "Ready" : "Off";
  }
  async function process(id, restart = false) {
    const job = progress[id] = {running: true, last: null, errors: []};
    drawHere();
    try {
      const res = await fetch(`/api/documents/${id}/process`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({restart})});
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || "The document could not be read.");
      const reader = res.body.getReader(), decoder = new TextDecoder();
      let buffer = "", last = null;
      while (true) {
        const next = await reader.read();
        if (next.done) break;
        buffer += decoder.decode(next.value, {stream: true});
        let end;
        while ((end = buffer.indexOf("\n\n")) >= 0) {
          const line = buffer.slice(0, end).split("\n").find(text => text.startsWith("data: "));
          buffer = buffer.slice(end + 2);
          if (!line) continue;
          last = JSON.parse(line.slice(6));
          if (last.type === "progress" || last.type === "start") { job.last = last; drawChips(); drawCard(id); }
        }
      }
      // Search by words works without a search model, so its absence is a note and not a problem.
      job.wordsOnly = (last?.errors || []).includes(NO_SEARCH_MODEL);
      job.errors = (last?.errors || []).filter(error => error !== NO_SEARCH_MODEL);
    } catch (error) { job.errors.push(error.message); }
    finally { job.running = false; await loadChat(true); }
    return job;
  }

  /* The open chat */
  function drawChips() {
    $("#docChips").replaceChildren(...here.map(doc => {
      const job = progress[doc.id], off = !job?.running && !isOn();
      const state = off ? el("button", {class: "doc-state link", title: "Answers in this chat will use the document again", onclick: () => { turnOn(); drawHere(); renderToolChips(); }}, "Off. Use it")
        : el("span", {class: "doc-state", role: "status"}, stateText(doc));
      const node = el("div", {class: ["attachment", job?.running && "busy", job?.errors.length && "warn"].filter(Boolean).join(" "), icon: "file", "data-doc-id": doc.id},
        el("span", {title: [doc.name, ...(job?.errors || [])].join("\n")}, doc.name), state,
        ui.iconButton("close", `Remove ${doc.name} from this chat`, () => action(() => detach(doc))));
      return node;
    }), ...(here.length ? [el("p", {class: "help"}, "Answers use " + (here.length > 1 ? "these documents" : "this document") + " and link to the passages.")] : []));
  }
  function drawHere() {
    drawChips();
    for (const pane of panes) if (pane.element) drawCards(pane, $(".body", pane.element));
  }
  async function detach(doc) {
    here = (await send(`/api/documents/chat/${encodeURIComponent(sessionId)}/${doc.id}`, "DELETE")).documents;
    drawHere();
    notice(doc.name + (window.arenaAccount?.role === "member" ? " is removed from this chat." : " is removed from this chat. It stays in the Library."));
  }
  function docCard(doc) {
    const job = progress[doc.id], labels = doc.summary;
    // "other" and "neutral" say nothing about a document.
    const says = ([name]) => !["other", "neutral", "none"].includes(String(name).toLowerCase()), topics = labels.categories.filter(says);
    const line = [doc.pages && (doc.pages === 1 ? "1 page" : doc.pages + " pages"), passages(doc.passages), job?.running && stateText(doc)].filter(Boolean).join(", ");
    const found = FIELDS.filter(([, key]) => labels[key]?.some(says)).map(([label, key]) => el("span", {}, el("b", {}, label + ": "), labels[key].filter(says).map(([name, count]) => name + (count > 1 ? ` (${count})` : "")).join(", ")));
    const notes = [labels.extraction ? `Labels by ${labels.extraction.model} on ${nameOf(labels.extraction.engine)}, for ${labels.extracted} of ${passages(labels.total)}.` : !job?.running && "It has no labels.",
      doc.embeddings.length ? `Search by meaning with ${doc.embeddings.map(item => nameOf(item.engine_id)).join(" and ")}.` : !job?.running && "Searched by words."].filter(Boolean).join(" ");
    const again = el("button", {icon: "retry", disabled: job?.running, onclick: () => action(() => process(doc.id, true))}, "Read again");
    return el("details", {class: "doc-card", "data-doc-id": doc.id}, el("summary", {}, el("b", {icon: "file"}, doc.name), " ", el("small", {}, line)),
      el("div", {class: "stack"}, topics.length > 0 && el("div", {class: "row"}, ...topics.map(([name, count]) => topic(name, count))),
        found.length > 0 && el("div", {class: "doc-fields"}, ...found), el("p", {class: "help"}, notes),
        ...(job?.errors || []).map(error => el("p", {class: "field-error", icon: "warn"}, "You can still ask about it. " + error)),
        el("div", {class: "row"}, el("button", {onclick: () => window.arenaOpenDocuments(doc.id)}, "Show passages"), again,
          el("button", {class: "ghost", onclick: () => arenaShell.go("settings", {section: "documents"})}, "Document settings"), el("button", {class: "ghost", onclick: () => action(() => detach(doc))}, "Remove from this chat"))));
  }
  function drawCards(pane, body) {
    if (!body) return;
    const open = new Set($$(":scope > .doc-card[open]", body).map(card => card.dataset.docId));
    $$(":scope > .doc-card", body).forEach(card => card.remove());
    for (const doc of here) {
      const card = docCard(doc), after = doc.after?.[pane.paneId];
      card.open = open.has(doc.id);
      const anchor = (after && $$(":scope > article", body).find(item => item.dataset.messageId === after)) || $$(":scope > .doc-card", body).at(-1);
      if (anchor) anchor.after(card); else body.prepend(card);
    }
  }
  function drawCard(id) {
    const doc = here.find(item => item.id === id);
    for (const card of doc ? $$(`.doc-card[data-doc-id="${id}"]`) : []) { const next = docCard(doc); next.open = card.open; card.replaceWith(next); }
  }
  async function loadChat(keep = false) {
    const id = sessionId;
    if (!owner()) { here = []; return drawChips(); }
    const result = await api("/api/documents/chat/" + encodeURIComponent(id));
    if (id !== sessionId) return;
    here = result.documents;
    loadedFor = id;
    if (here.length && !settings) loadSettings().then(drawHere, () => {});
    if (here.length && !keep) turnOn();
    if (!keep) for (const doc of here) if (doc.processing?.state === "running" && !progress[doc.id]?.running) process(doc.id);
    drawHere();
    renderToolChips();
  }

  /* Adding one. file: a File. chat: also use it in the open chat. */
  async function add(file, {chat = true} = {}) {
    if (file.size > 20 * 1024 * 1024) throw new Error(file.name + " is larger than 20 MB.");
    const form = new FormData();
    form.append("file", file);
    if (chat) {
      form.append("session_id", sessionId);
      form.append("after", JSON.stringify(Object.fromEntries(panes.map(pane => [pane.paneId, pane.headId || pane.history.at(-1)?.id || null]))));
    }
    notice(`Adding ${file.name}...`);
    const doc = await api("/api/documents", {method: "POST", body: form});
    if (chat) turnOn();
    if (!settings) await loadSettings().catch(() => {});
    if (chat) await loadChat(true);
    const done = process(doc.id).then(job => {
      notice(job.errors.length ? `${doc.name} is ready, but: ${job.errors.join(" ")}` : `${doc.name} is ready. Ask about it in the chat.`);
      return job;
    });
    return {doc, done};
  }
  async function bind(doc) {
    const path = "/api/workspace/bindings/" + encodeURIComponent("chat:" + sessionId), {documents: bound} = await api(path);
    await send(path, "PUT", {documents: [...bound.filter(item => item.id !== doc.id), {id: doc.id, after: Object.fromEntries(panes.map(pane => [pane.paneId, pane.headId || null]))}]});
    turnOn();
    await loadChat(true);
  }
  $("#docClipInput").onchange = event => action(async () => {
    const file = event.target.files[0];
    event.target.value = "";
    if (file) await (await add(file)).done;
  });

  /* What an answer used */
  window.arenaDocCards = (pane, body) => { if (here.length && loadedFor === sessionId) drawCards(pane, body); };
  window.arenaDocTurn = (block, info) => {
    $$(":scope > :is(.doc-turn,.doc-blocked)", block).forEach(node => node.remove());
    if (info.blocked) return block.append(el("p", {class: "doc-blocked"}, info.blocked + ". This window answers without the document."));
    for (const doc of info.documents || []) {
      const ranks = doc.rankings || [];
      const how = doc.mode === "whole" ? "the whole document was sent" : doc.mode === "retrieval" ? `${doc.used.length} of ${passages(doc.passages)} were sent` : "the first passages were sent, because search was not available";
      const open = (event, row) => { if (event.type === "keydown" && event.key !== "Enter") return; action(() => openPassage(doc.id, row.index)); };
      block.append(el("details", {class: "doc-turn", open: ranks.length > 1}, el("summary", {}, el("b", {icon: "file"}, doc.name), " ", el("small", {}, how + (ranks.length > 1 ? `. Two search models: ${ranks.map(rank => rank.engine_name).join(" and ")}` : ""))),
        ranks.length ? el("div", {class: "doc-rank"}, ...ranks.map(rank => el("div", {}, el("h4", {}, rank.engine_name), rank.error && el("p", {class: "field-error", icon: "warn"}, rank.error),
          el("ol", {}, ...(rank.rows || []).map(row => el("li", {tabindex: "0", title: "Open the passage", onclick: event => open(event, row), onkeydown: event => open(event, row)},
            el("span", {class: "help"}, `${row.rank}. ${row.page ? "Page " + row.page + ", p" : "P"}assage ${row.index + 1}, match ${row.score.toFixed(2)} `, row.category && topic(row.category)),
            el("span", {class: "help clip"}, row.snippet.replace(/\s+/g, " ")))))))) : el("p", {class: "help"}, "Found by words.")));
    }
  };
  // [p.2 #5], [#5] and [d2 p.2 #5] in an answer become small links to the passage.
  window.arenaDocCites = (target, info) => {
    const docs = info?.documents || [];
    if (!docs.length || info.blocked) return;
    cites(target, /\[(?:d(\d+)\s+)?(?:p\.?\s?(\d+)\s+)?#(\d+)\]/g, match => {
      const doc = docs[(Number(match[1]) || 1) - 1], index = Number(match[3]) - 1;
      if (!doc || index < 0 || index >= doc.passages) return null;
      return {text: String(index + 1), label: `From ${doc.name}${match[2] ? ", page " + match[2] : ""}, passage ${index + 1}`, run: () => openPassage(doc.id, index)};
    });
  };
  // A model often writes [K1] without the address of the passage. The run knows which passage that was.
  window.arenaKnowledgeCites = (target, runId) => {
    let run;
    cites(target, /\[K(\d+)\]/g, match => ({text: "K" + match[1], label: "K" + match[1], run: async () => {
      run ||= api(`/api/runs/${encodeURIComponent(runId)}?include_sources=true`);
      const source = (await run).sources?.[Number(match[1]) - 1];
      if (!source) return notice("This passage is no longer in the Library.", true);
      return showPassage(source.title, `Passage ${source.ordinal + 1}`, [el("pre", {}, source.text)]);
    }}));
  };
  function cites(target, pattern, link) {
    const walker = document.createTreeWalker(target, NodeFilter.SHOW_TEXT, {acceptNode: node => node.parentElement.closest("pre,code,a") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT}), nodes = [];
    while (walker.nextNode()) if (new RegExp(pattern.source).test(walker.currentNode.nodeValue)) nodes.push(walker.currentNode);
    for (const node of nodes) {
      const text = node.nodeValue, parts = [];
      let from = 0;
      for (const match of text.matchAll(pattern)) {
        const to = link(match);
        if (!to) continue;
        parts.push(text.slice(from, match.index), el("a", {class: "doc-cite", href: "#", title: to.label, "aria-label": to.label, onclick: event => { event.preventDefault(); event.stopPropagation(); action(to.run); }}, to.text));
        from = match.index + match[0].length;
      }
      if (from) node.replaceWith(...parts, text.slice(from));
    }
  }

  /* One passage, in a panel beside the chat */
  const panel = $("#passageDialog");
  function showPassage(title, where, parts) {
    $("#passageTitle").textContent = title;
    $("#passageWhere").textContent = where;
    $("#passageBody").replaceChildren(...parts);
    if (!panel.open) panel.showModal();
    panel.scrollTop = 0;
  }
  $("#passageClose").onclick = () => panel.close();
  async function openPassage(id, index) {
    const passage = await api(`/api/documents/${id}/passages/${index}`);
    if (!topics.length && owner()) await loadSettings().catch(() => {});
    showPassage(passage.document_name, `${passage.page ? "Page " + passage.page + ", p" : "P"}assage ${index + 1}`, [passageView(passage, false)]);
  }
  function passageView(passage, short = true) {
    const fields = passage.fields || {};
    const text = el("p", {class: short ? "doc-text clip" : "doc-text"}, passage.text);
    const more = short && passage.text.length > 240 && el("button", {class: "link", "aria-expanded": "false", onclick: () => {
      const all = text.classList.toggle("clip");
      more.textContent = all ? "Show all" : "Show less";
      more.setAttribute("aria-expanded", String(!all));
    }}, "Show all");
    return el("article", {class: "doc-passage"}, el("div", {class: "row help"}, short && `Passage ${passage.index + 1}${passage.page ? ", page " + passage.page : ""}`, topic(passage.category),
      passage.confidence !== null && passage.confidence !== undefined && el("span", {}, `${Math.round(passage.confidence * 100)}% sure`), typeof fields.sentiment === "string" && el("span", {}, fields.sentiment)),
      fields.summary && el("p", {class: "help"}, fields.summary),
      el("div", {class: "doc-fields"}, ...FIELDS.filter(([, key]) => Array.isArray(fields[key]) && fields[key].length).map(([label, key]) => el("span", {}, el("b", {}, label + ": "), fields[key].join(", ")))), text, more);
  }
  // Links to a passage of a collection, which the server writes as addresses.
  document.addEventListener("click", event => {
    const link = event.target.closest?.("a[href]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || !/^\/api\/knowledge\/documents\/[a-f0-9]{32}\/chunks\/\d+$/.test(url.pathname)) return;
    event.preventDefault();
    action(async () => {
      const source = await api(url.pathname);
      showPassage(source.title, `Passage ${source.ordinal + 1} of ${source.chunk_count}`, [el("pre", {}, source.text)]);
    });
  });

  /* Settings, Documents */
  let drawing = 0;
  async function drawSettings() {
    const box = $("#docSettings"), turn = ++drawing;
    try { await loadSettings(true); } catch (error) { return box.replaceChildren(el("p", {class: "field-error", icon: "warn"}, error.message)); }
    if (turn !== drawing) return;
    // Only connections that can do the job, with the one in use chosen. None at all is said in words.
    function pick(label, key, role, help, none) {
      const fit = settings.engines.filter(engine => engine.local && engine.role === role);
      if (!fit.length) return {node: el("div", {class: "field"}, el("b", {}, label), el("p", {class: "help"}, none)), get value() { return settings[key]; }};
      const list = el("select", {id: "doc-" + key}, key === "compare_engine_id" && new Option("None", ""), ...fit.map(engine => new Option(engine.name + (engine.model ? ` (${engine.model})` : ""), engine.id)));
      list.value = settings.resolved[key] || "";
      return {node: ui.field(label, list, help), get value() { return list.value; }};
    }
    const searchModel = pick("Model for search by meaning", "embedding_engine_id", "embedding", "Finds passages that mean the same, even with other words.",
      "None found. tqArena searches by words. Connect a server with an embedding model to also search by meaning.");
    const second = pick("Second search model, to compare", "compare_engine_id", "embedding", "Shows what both find for each question, side by side.", "Needs two search models.");
    const labels = pick("Model for labels", "extraction_engine_id", "chat", "Reads each passage once and labels it. Without a choice here, tqArena uses the first connection that answers.", "No connection on this computer or network can do this.");
    const kind = el("select", {id: "doc-profile"}, new Option("Finance: tickers, mood, economy and themes", "finance"), new Option("Anything else: themes, people and places", "general"));
    kind.value = settings.profile || "finance";
    kind.onchange = () => action(async () => { use(await send("/api/documents/settings", "PUT", {profile: kind.value})); await drawSettings(); $("#doc-profile")?.focus(); });
    const rows = el("div", {class: "stack"});
    function row(name = "", about = "") {
      const input = el("input", {maxlength: 40, placeholder: "Label", "aria-label": "Label"}), text = el("input", {maxlength: 200, placeholder: "When a passage gets it", "aria-label": "When a passage gets it"});
      [input.value, text.value] = [name, about];
      const node = el("div", {class: "doc-cat"}, input, text, ui.iconButton("close", "Remove this label", () => node.remove()));
      rows.append(node);
      return input;
    }
    topics.forEach(item => row(item.name, item.description));
    const line = el("span", {class: "stat", role: "status"});
    const save = el("button", {class: "pri", id: "docSave", onclick: () => ui.busy(save, "Saving...", async () => {
      const value = {embedding_engine_id: searchModel.value || null, compare_engine_id: second.value || null, extraction_engine_id: labels.value || null};
      if (window.addins.has("documents")) value.categories = $$(".doc-cat", rows).map(node => ({name: node.children[0].value, description: node.children[1].value})).filter(item => item.name.trim());
      try { use(await send("/api/documents/settings", "PUT", value)); line.className = "stat ok"; line.textContent = "Saved. For a document that is already here, press Read again."; }
      catch (error) { line.className = "stat bad"; line.textContent = error.message; }
    })}, "Save");
    box.replaceChildren(el("p", {class: "help"}, "Documents stay on this computer and your own network. A hosted model never gets them."), searchModel.node, second.node, labels.node,
      el("div", {id: "docLabels", class: "stack"}, el("h3", {}, "Labels"), ui.field("What your documents are about", kind), rows, el("div", {class: "row"}, el("button", {icon: "plus", onclick: () => row().focus()}, "Add a label"))),
      el("div", {class: "row"}, save, line));
    window.addins.apply();
  }
  window.arenaDocSettings = () => arenaReady.then(drawSettings);

  window.arenaDocsSession = () => {
    here = [];
    loadedFor = null;
    drawChips();
    for (const pane of panes) if (pane.element) $$(".doc-card", pane.element).forEach(card => card.remove());
    action(loadChat);
  };
  window.arenaDocsPane = pane => { if (here.length && !pane.tools.includes("documents")) pane.tools.push("documents"); };
  window.arenaDocsTool = () => !owner() || !here.length ? null : {id: "documents", label: "Documents", detail: here.length === 1 ? "Uses " + here[0].name : `Uses the ${here.length} documents in this chat`};
  window.arenaAuthReady.then(() => arenaReady).then(async () => {
    if (!owner()) return;
    await api("/api/documents/roles").then(result => applyRoles(result.roles)).catch(() => {});
    await loadChat().catch(() => {});
  });
  return {add, bind, redraw: drawHere, process, passageView, topic, passages, size, loadSettings, progress, showPassage, inChat: id => here.some(doc => doc.id === id), refresh: () => loadChat(true)};
})();
