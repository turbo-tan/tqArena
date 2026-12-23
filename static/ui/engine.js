// The tqLLM engine that came with tqArena (tq_arena/engine.py): offer a model, download it, start and stop it.
// One card, shown on the first screen and in Settings, Connections. Nothing is downloaded before the button is pressed.
"use strict";
window.localEngine = (() => {
  const el = ui.el, settings = $("#engLocal"), gb = bytes => (bytes / 1e9).toFixed(1) + " GB";
  let now = null, timer = 0, first = null;  // first: {box, done}, the place on the first screen and what follows there
  const owner = () => (window.arenaAccount?.role || "owner") === "owner";
  const onScreen = () => Boolean(first?.box.getClientRects().length);
  const busy = () => ["downloading", "starting"].includes(now?.phase);

  async function ask(path = "", body) {
    const before = now?.phase;
    now = await api("/api/local-engine" + path, body === undefined ? {} : {method: "POST", body: JSON.stringify(body)});
    draw();
    // A chat that waits for this engine says "is loading", not "did not answer".
    if (before !== now.phase) panes.filter(p => p.element && p.down).forEach(p => setEngineDown(p, p.element, p.downError));
    clearTimeout(timer);
    if (busy()) timer = setTimeout(follow, 1000);
  }
  async function follow() {
    const before = now?.phase;
    try { await ask(); }
    catch { timer = setTimeout(follow, 3000); return; }  // tqArena itself is restarting
    if (before === now.phase || busy()) return;
    if (now.phase === "running") {
      if (onScreen()) return action(() => open(true));  // whoever waits on the first screen goes on to the chat
      cfg = await api("/api/config");
    }
    refreshEngineStatus(true);
  }
  // byItself: nobody pressed a button, so somebody who went to another place meanwhile stays there.
  async function open(byItself = false) {
    const to = await post("/api/local-engine/connect"), done = onScreen() ? first.done : useConnection;
    first = null;
    await done(to.engine_id, to.model, {byItself});
  }

  const press = (label, wait, work, props = {}) => {
    const button = el("button", {...props, onclick: () => ui.busy(button, wait, async () => {
      try { await work(); }
      catch (error) { notice(error.message, true); await ask("?refresh=true").catch(() => {}); }
    })}, label);
    return button;
  };
  const again = label => press(label, "Checking...", () => ask("?refresh=true"), {icon: "retry"});
  const stop = label => press(label, "Stopping...", async () => { await ask("/stop", {}); refreshEngineStatus(true); }, {icon: "stop"});
  const facts = rows => el("dl", {class: "facts"}, ...rows.filter(Boolean).flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]));
  const places = () => facts([["Chats are in", now.chats], now.machine?.folder && ["Models are in", now.machine.folder]]);

  // {title, status: [state, word], parts} for what is going on now; null when there is nothing to show.
  function content() {
    const found = now?.machine;
    if (now?.phase === "downloading") {
      const {done, total} = now.progress;
      return {title: "Downloading the model", status: ["checking", "Downloading"], parts: [
        el("progress", {max: total, value: done, "aria-label": "Download"}), el("p", {role: "status"}, `${gb(done)} of ${gb(total)}`),
        el("p", {class: "help"}, "Keep tqArena open. The model starts by itself when the download is complete."), stop("Stop the download")]};
    }
    if (now?.phase === "starting") return {title: "Starting the model", status: ["checking", "Loading"], parts: [
      el("p", {role: "status"}, "The model is loading into memory. This can take a few minutes."), stop("Stop")]};
    if (now?.phase === "running") return {title: "tqLLM on this computer", status: ["ready", "Running"], parts: [
      el("p", {}, now.model), press("Start chatting", "Connecting...", () => open(), {class: "pri"}), el("p", {class: "help"}, `Answers at ${now.address}. It stops when tqArena stops, and starts with it the next time.`), places(), stop("Stop the model")]};
    if (now?.phase === "failed") return {title: now.message, status: ["down", "Not running"], parts: [
      now.free_card_gb !== null && el("p", {}, `Free memory on the graphics card: ${now.free_card_gb} GB. Other programs that use the card can be closed.`),
      now.log && el("details", {class: "fold"}, el("summary", {}, "Details"), el("pre", {}, now.log)), found?.state === "offer" ? start(found, "Try again") : again("Check again"),
      found?.message && el("p", {}, found.message)]};
    if (!found || found.state === "not_installed") return null;
    if (found.state !== "offer") return {title: "tqLLM can not run a model here yet", status: ["setup", "Needs attention"], parts: [el("p", {}, found.message), again("Check again")]};
    const load = found.download_bytes;
    return {title: found.model, status: ["setup", load ? "Not downloaded" : "Not running"], parts: [
      el("p", {}, `Chosen for ${found.machine.card} (${found.machine.memory_gb} GB).`),
      facts([["Download", load ? gb(load) : "Nothing, it is on this computer"], load && ["Free on the disk", gb(found.free_bytes)], ["Models are in", found.folder], ["Chats are in", now.chats]]),
      found.fits_disk ? start(found, load ? "Download and start" : "Start")
        : el("p", {class: "field-error", icon: "warn"}, "There is not enough free space: 10 percent of the disk has to stay free."),
      !found.fits_disk && again("Check again"),
      el("p", {class: "help"}, (load ? "The files come from huggingface.co. " : "") + "The model runs on this computer, and your chats stay here. It starts with tqArena the next time, until you stop it here or in Settings, Connections.")]};
  }
  const start = (found, label) => press(label, "Starting...", () => ask("/start", {model: found.model, download_bytes: found.download_bytes}), {class: "pri"});

  function draw() {
    for (const box of [first?.box, settings]) {
      if (!box) continue;
      const show = content(), key = JSON.stringify([now?.phase, now?.message, now?.machine, now?.model]), old = box.firstElementChild;
      box.hidden = !show;
      if (show && old?.dataset.key === key && now.phase === "downloading") {  // only the numbers move, the button keeps the focus
        $("progress", box).value = now.progress.done;
        $("[role=status]", box).textContent = `${gb(now.progress.done)} of ${gb(now.progress.total)}`;
      } else if (show && old?.dataset.key !== key) {
        box.replaceChildren(el("section", {class: "card local-engine", "data-key": key, "aria-label": show.title},
          el("div", {class: "card-head"}, el("h3", {}, show.title), el("span", {class: "status", "data-state": show.status[0]}, show.status[1])), ...show.parts));
      } else if (!show) box.replaceChildren();
    }
  }
  // The model became ready while no page was open: an empty chat that still points to an example connection gets it.
  const waiting = () => {
    const engine = cfg.engines.find(e => e.id === panes[0]?.engine);
    return arenaShell.place === "chat" && panes.length === 1 && !panes[0].history.length && (!engine || isExampleEngine(engine));
  };
  arenaReady.then(async () => {
    if (!owner()) return;
    await ask();
    if (now.phase === "running" && waiting()) await open(true);
  }).catch(() => {});
  return {
    // Fills the place on the first screen. True when there is something to show.
    async offer(box, done) {
      if (!owner()) return false;
      first = {box, done};
      try { await ask(); } catch { return false; }
      if (now.phase === "running" && arenaShell.place === "chat") { await open(true); return true; }
      return Boolean(content());
    },
    preparing: engine => engine?.id === now?.engine_id && busy(),
  };
})();
