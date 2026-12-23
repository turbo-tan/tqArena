// The Setup helper: a chat with one of your models about tqArena settings. The model can only suggest; the server applies a
// change after "Apply changes" here, and starts a program only after its command was approved (tq_arena/setup_assistant.py).
"use strict";
window.setupHelper = (() => {
  const el = ui.el, box = $("#aiSetup"), thread = $("#setupThread"), prompt = $("#setupPrompt"), KEY = "tqa.setup.id";
  let session = null, proposal = null, run = null, starting = false, model = null;
  const status = (text, bad = false) => { $("#setupStatus").textContent = text; $("#setupStatus").className = "stat" + (bad ? " bad" : ""); };
  const put = (path, method, body) => api(path, {method, body: body && JSON.stringify(body)});
  let asked = "";  // the model that was chosen when this chat began
  const forget = () => { session = null; try { localStorage.removeItem(KEY); } catch {} };

  function sync() {
    const open = proposal?.status === "proposed", working = Boolean(run) || starting;
    $("#setupSend").disabled = $("#setupStart").disabled = working;
    if (model) model.select.disabled = working;
    $("#setupSend").hidden = Boolean(run);
    $("#setupStop").hidden = !run;
    $("#setupApply").disabled = $("#setupDiscard").disabled = working || !open;
    $("#setupActions").hidden = !open;
  }
  function say(who, text) {
    const body = el("div", {class: "md"});
    thread.append(el("article", {"data-role": who === "You" ? "user" : "assistant"}, el("b", {}, who), body));
    if (text) { if (who === "You") body.textContent = text; else renderMd(body, text, null, null, false); }
    thread.scrollTop = thread.scrollHeight;
    return body;
  }

  /* What would change, in words */
  const KINDS = {engine: "connection", profile: "model profile", mcp: "tool server", search: "Web search"};
  const FIELDS = {base_url: "Address", url: "Address", model: "Model", kind: "Type", name: "Name", command: "Command", args: "With", enabled: "Switched on", transport: "Kind",
    provider: "Search with", engine: "Connection", params: "Options", tools: "Tools", default: "Used for new chats", capabilities: "The model can", id: "Short name"};
  const word = value => value === undefined || value === null || value === "" ? "not set" : value === true ? "yes" : value === false ? "no" : Array.isArray(value) ? value.join(" ") : typeof value === "object" ? JSON.stringify(value) : String(value);
  function changeCard({kind, value, before, after}) {
    // The server does not repeat the arguments of a program, because saved ones can hold secrets: these are the suggested ones.
    const was = before || {}, now = {...after, ...(value.args?.length ? {args: value.args} : {})}, isNew = !Object.keys(was).length;
    const keys = [...new Set([...Object.keys(value), ...Object.keys(now)])].filter(key => key in FIELDS && JSON.stringify(was[key]) !== JSON.stringify(now[key]) && !(key === "id" && now.name));
    const name = kind === "search" ? "" : " " + (now.name || now.id || value.id);
    return el("div", {class: "change"}, el("b", {}, kind === "search" ? "Change Web search" : (isNew ? "Add the " : "Change the ") + KINDS[kind] + name),
      el("dl", {class: "facts"}, ...keys.flatMap(key => [el("dt", {}, FIELDS[key]), el("dd", {}, !isNew && el("s", {}, word(was[key])), !isNew && " ", word(now[key]))])));
  }
  const WORDS = {proposed: ["setup", "Waiting for you"], applied: ["ready", "Applied"], discarded: ["off", "Not used"]};
  function show(next) {
    proposal = next || null;
    const root = $("#setupReview"), commands = proposal?.commands || [];
    $("#setupAllowCommands").checked = false;
    $("#setupCommandConsent").hidden = !commands.length;
    if (!proposal) root.replaceChildren(el("p", {class: "help"}, "No changes suggested yet. Nothing changes until you press Apply changes."));
    else {
      const [state, text] = WORDS[proposal.status] || ["off", proposal.status];
      root.replaceChildren(el("div", {class: "row"}, el("span", {class: "status", "data-state": state}, text)), el("p", {}, proposal.reason), ...proposal.changes.map(changeCard),
        ...commands.map(command => el("div", {class: "approve"}, el("p", {}, el("b", {}, "This starts a program on your computer with your user rights."), " Only continue if you trust it."),
          el("div", {class: "command-parts"}, ...[command.command, ...command.args].map(part => el("code", {}, part))))),
        el("details", {class: "fold"}, el("summary", {}, "Details"), el("pre", {}, JSON.stringify(proposal.changes, null, 2))));
    }
    sync();
  }
  const review = async () => { if (session) show((await api("/api/setup/sessions/" + session.id)).proposal); };

  async function start() {
    if (run || starting) return;
    const chosen = model.read();
    if (!chosen.engine) throw new Error("Choose a model by its name first.");
    starting = true;
    sync();
    try {
      asked = JSON.stringify(chosen);
      session = await post("/api/setup/sessions", {engine_id: chosen.engine, model: chosen.model});
      try { localStorage.setItem(KEY, session.id); } catch {}
      thread.replaceChildren();
      show(null);
      say("tqArena", "Ask about a setting, or say what you want to change. You check every change before it is made. Do not write passwords or keys here.");
      status("");
    } finally { starting = false; sync(); }
  }
  async function restore() {
    let id = null;
    try { id = localStorage.getItem(KEY); } catch {}
    if (!id) return;
    try {
      session = await api("/api/setup/sessions/" + id);
      const history = await api("/api/sessions/" + session.id).catch(() => null);
      thread.replaceChildren();
      for (const message of history?.panes?.find(pane => pane.pane_id === "setup")?.history || []) {
        if (message.role === "user") say("You", message.content || "");
        else if (message.role === "assistant" && message.content) say("Helper", message.content);
      }
      await review();
    } catch { forget(); }
  }
  const guarded = work => async () => { try { await work(); } catch (error) { status(error.message, true); if (!box.open) notice(error.message, true); } };
  const open = guarded(async () => {
    await arenaReady;
    if (!cfg.engines.length) throw new Error("Connect a model first. The setup helper needs one to answer.");
    if (!session) await restore();
    const pane = panes.find(item => item.paneId === activePaneId) || panes[0];
    model = window.profiles.modelField({id: "setupModel", label: "Answered by", value: session ? {engine: session.engine_id, model: session.model} : {engine: pane?.engine, model: pane?.model}});
    $("#setupModelPlace").replaceChildren(model.node);
    if (session) asked = JSON.stringify(model.read());
    if (!box.open) box.showModal();
    if (session) await review(); else await start();
    prompt.focus();
  });

  // What the server says, without the names that Python gives to errors.
  const plain = text => /Tool round limit/.test(text) ? "The helper read the settings too many times and stopped. Ask again, with one change at a time." : String(text).replace(/^(?:\w*(?:Error|Exception): )+/, "");
  $("#setupStart").onclick = guarded(start);
  $("#setupClose").onclick = () => box.close();
  $("#engineAiSetup").onclick = open;
  box.addEventListener("close", () => run?.abort());
  $("#setupStop").onclick = () => run?.abort();
  prompt.oninput = () => ui.fit(prompt);
  prompt.onkeydown = event => {
    if (event.isComposing || event.keyCode === 229 || event.key !== "Enter" || event.shiftKey) return;
    if (!(event.ctrlKey || event.metaKey) && !(enterToSend ?? document.body.classList.contains("easy"))) return;
    event.preventDefault();
    if (!$("#setupSend").disabled) $("#setupSend").click();
  };
  $("#setupSend").onclick = guarded(async () => {
    const content = prompt.value.trim();
    if (run || starting) return;
    if (!content) { prompt.focus(); throw new Error("Write a message first."); }
    // Another model gets a new chat: the server ties a setup chat to the model it began with.
    if (!session || JSON.stringify(model.read()) !== asked) { forget(); show(null); await start(); }
    say("You", content);
    prompt.value = "";
    ui.fit(prompt);
    const output = say("Helper");
    let text = "", buffer = "";
    run = new AbortController();
    sync();
    status("Answering...");
    try {
      const reader = await openChatStream({engine_id: session.engine_id, model: session.model, session_id: session.id, pane_id: "setup", messages: [{role: "user", content}],
        params: {max_tokens: 2048, max_tool_rounds: 4}, tools: []}, run.signal), decoder = new TextDecoder();
      while (true) {
        const next = await reader.read();
        if (next.done) break;
        buffer += decoder.decode(next.value, {stream: true});
        let end;
        while ((end = buffer.indexOf("\n\n")) >= 0) {
          const lines = buffer.slice(0, end).split("\n");
          buffer = buffer.slice(end + 2);
          for (const line of lines) {
            if (!line.startsWith("data: ") || line === "data: [DONE]") continue;
            const event = JSON.parse(line.slice(6));
            if (event.type === "content") { text += event.text; renderMd(output, text, null, null, false); thread.scrollTop = thread.scrollHeight; }
            if (event.type === "tool_call") status(event.name.endsWith("propose") ? "Preparing changes..." : "Reading the settings...");
            if (event.type === "tool_result") {
              let failed;
              try { failed = JSON.parse(event.result).error; } catch {}
              if (failed) output.before(el("p", {class: "help"}, "This suggestion was not possible: " + plain(failed)));
              await review();
            }
            if (event.type === "error") throw new Error(event.message);
          }
        }
      }
      if (run.signal.aborted) throw new DOMException("Aborted", "AbortError");
      status("");
    } catch (error) {
      if (error.name === "AbortError") status("Stopped"); else status(plain(error.message), true);
      if (!text) output.closest("article").remove();
      if (!prompt.value) { prompt.value = content; ui.fit(prompt); }
    } finally {
      run = null;
      sync();
      await review();
    }
  });
  $("#setupApply").onclick = guarded(async () => {
    if (!proposal || run) return;
    if (!$("#setupCommandConsent").hidden && !$("#setupAllowCommands").checked) { $("#setupAllowCommands").focus(); throw new Error('Tick "I trust this program" first. Nothing has been changed.'); }
    await ui.busy($("#setupApply"), "Applying...", async () => {
      const result = await post(`/api/setup/sessions/${session.id}/apply`, {proposal_id: proposal.id, confirm_stdio: $("#setupAllowCommands").checked});
      status(result.message.replace("a plugin connection failed. Check Tools.", "a tool server did not start. See Add-ins."));
      cfg = await api("/api/config");
      await window.profiles.refresh();
      engineStatus = {};
      renderEngines();
      refreshEngineStatus();
      panes.forEach(pane => { const list = $(".eng", pane.element); if (list) list.innerHTML = engineOptions(pane.engine); });
      renderTabs();
      renderToolMenu();
      await refreshTools();
      window.addins.draw();
      await review();
    });
    sync();
  });
  $("#setupDiscard").onclick = guarded(async () => {
    if (!session) return;
    await put(`/api/setup/sessions/${session.id}/proposal`, "DELETE");
    show(null);
    status("Not used. Your settings are as before.");
  });
  show(null);
  return {open};
})();
