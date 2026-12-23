// The preview of a web page, 3D scene or drawing: the panel beside the chat, the preview inside each compared window, and
// answers side by side. scene.js makes the documents; this file shows them and says in words what they report.
// Uses the page's own functions ($, panes, post, sendRun, ...) from index.html.
"use strict";
const PREVIEW_SANDBOX = "allow-scripts allow-pointer-lock allow-modals";
const PREVIEW_KINDS = {
  "3D scene": {open: "Run scene", icon: "cube", file: "scene.html"},
  "Web page": {open: "Preview", icon: "preview", file: "page.html"},
  "Drawing": {open: "Preview", icon: "picture", file: "drawing.svg"},
};
const previewKind = (src, title) => scene.label(src, title);
const nextTo = matchMedia("(min-width:801px)");
let previewAsk = null;  // for an answer in a Room: sends a text to the person who wrote it
let previewState = null;
let previewHome = null;  // the chat or Room the open preview belongs to
let previewMenu;

/* Frames. Each load has its own number, so a slow older document never replaces a newer one. */
const frameLoads = new WeakMap();
async function showInFrame(frame, src, title, allow) {
  const load = (frameLoads.get(frame) || 0) + 1;
  frameLoads.set(frame, load);
  let doc = "";
  if (src) {
    try { doc = await scene.preview(src, title, allow); } catch (error) {
      if (frame === $("#mFrame")) report({level: "error", message: error.message});
      return;
    }
  }
  if (frameLoads.get(frame) === load) frame.srcdoc = doc;
}

/* What the page in the frame reports */
function report({level, message, line}) {
  const state = previewState;
  if (!state) return;
  const text = String(message ?? "").trim();
  if (level === "drawn") state.drawing = "drawn";
  else if (level === "empty" || level === "waiting") state.drawing = level;
  else if (level === "ready") state.ready = true;
  else if (level === "nowebgl") state.noDrawing = true;
  else if (level === "blocked" || level === "missing") {
    // Relative names point at tqArena itself in this kind of frame: the answer talks about a file it did not include.
    if (/^https?:/.test(text)) (text.startsWith(location.origin + "/") ? state.lost : state.blocked).add(text);
  } else if (level === "error" && text) {
    const known = state.errors.find(error => error.text === text);
    if (!known && state.errors.length < 20) state.errors.push({text, line: Number(line) || 0});
  }
  showPreviewStatus();
}
const fileName = address => decodeURIComponent(new URL(address).pathname.split("/").filter(Boolean).pop() || new URL(address).hostname);
const list = words => words.length < 2 ? words.join("") : words.slice(0, -1).join(", ") + " and " + words.at(-1);
function showPreviewStatus() {
  const state = previewState, box = $("#previewError"), status = $("#previewStatus");
  const kind = previewKind(mSrc, mTitle), is3d = kind === "3D scene";
  const button = (id, text, run, props = {}) => ui.el("button", {id, onclick: run, ...props}, text);
  const restart = button("previewRestart", "Restart", () => refreshPreview(), {icon: "retry"});
  const fix = () => previewPane || previewAsk ? button("previewFix", "Ask the model to fix it", () => action(askForFix), {class: "pri", icon: "edit"}) : null;
  const errorText = error => error.text + (error.line ? ` (line ${error.line})` : "");
  let word = ["ready", is3d && !state.drawing ? "Starting" : "Running"], head = "", text = "", buttons = [], more = [];
  if (state.noDrawing) {
    word = ["down", "Cannot draw here"];
    head = "This browser cannot draw 3D here.";
    text = "Download the scene and open it in another browser.";
    buttons = [button("previewDownload", "Download", () => $("#mDl").click(), {class: "pri", icon: "download"})];
  } else if (state.blocked.size) {
    const sites = [...new Set([...state.blocked].map(address => new URL(address).origin))];
    word = ["setup", "Needs the internet"];
    head = `This ${is3d ? "scene" : "page"} asks for ${list([...new Set([...state.blocked].map(fileName))].slice(0, 4))} from ${list(sites.map(site => new URL(site).host))}.`;
    text = "The preview has no internet access, so it was not loaded.";
    buttons = [fix() && button("previewFix", "Ask the model to do without", () => action(askForFix), {class: "pri", icon: "edit"}),
      button("previewAllow", sites.length === 1 ? "Load it this time" : "Load them this time", () => { state.allow.push(...sites); refreshPreview(true); }, {icon: "globe"})];
    more = state.errors.map(errorText);
  } else if (state.lost.size) {
    word = ["down", "Stopped"];
    head = `A file is missing: ${list([...state.lost].map(fileName).slice(0, 4))}.`;
    text = "The answer uses it but does not contain it.";
    buttons = [fix(), restart];
    more = state.errors.map(errorText);
  } else if (state.errors.length) {
    word = ["down", state.drawing === "drawn" ? "Running with an error" : "Stopped"];
    head = is3d ? "The scene has an error." : "The page has an error.";
    text = errorText(state.errors[0]).slice(0, 300);
    buttons = [fix(), restart];
    more = state.errors.slice(1).map(errorText);
  } else if (state.drawing === "empty") {
    word = ["setup", "Empty picture"];
    head = "The scene runs, but there is nothing to see.";
    text = "Often the camera looks the wrong way, or the light is missing.";
    buttons = [fix(), restart];
  }
  status.dataset.state = word[0];
  status.textContent = word[1];
  const key = JSON.stringify([head, text, more]);
  if (box.dataset.key === key) return;  // the same words again: keep the focus on the buttons
  box.dataset.key = key;
  box.hidden = !head;
  box.replaceChildren(...head ? [ui.el("b", {}, head), ui.el("span", {}, text),
    more.length ? ui.el("details", {}, ui.el("summary", {}, `${more.length} more ${more.length === 1 ? "message" : "messages"}`), ...more.slice(0, 8).map(line => ui.el("code", {}, line))) : null,
    ui.el("div", {class: "row"}, ...buttons.filter(Boolean))].filter(Boolean) : []);
}
// A visible message to the model that wrote the page, with the first errors and, after an edit, the current code.
async function askForFix() {
  const state = previewState, is3d = previewKind(mSrc, mTitle) === "3D scene", problems = [
    ...[...state.blocked].map(address => `The preview has no internet access, so this was not loaded: ${address}`),
    ...[...state.lost].map(address => `This file is not part of your answer: ${fileName(address)}`),
    ...state.errors.slice(0, 3).map(error => error.text + (error.line ? ` (line ${error.line})` : "")),
    ...(state.drawing === "empty" && !state.errors.length ? ["The scene runs without an error, but the picture is empty: every pixel has the same colour."] : []),
  ];
  let text = `The preview of your ${is3d ? "3D scene" : "page"} shows this problem:\n${problems.map(line => "- " + line).join("\n")}\n\n`
    + "Fix it and return the complete corrected file in one code block."
    + (is3d || state.blocked.size ? ` three.js ${scene.VERSION} is available without internet, with its add-ons under three/addons/. Nothing else can be loaded.` : "");
  const pane = previewPane, left = leaveCheck(pane ? [pane] : []);
  await saveSourceRevision();
  if (pane && left()) return notice("You opened another chat before the message was ready, so it was not sent.", true);
  const last = [...(pane?.history || [])].reverse().find(m => m.role === "assistant");
  if (revisions[currentRevision]?.local || (pane && previewMessageId !== last?.id)) text += `\n\nCurrent source:\n${mSrc}`;
  if (!pane) {
    const ask = previewAsk;
    closeModal();
    return ask(text);
  }
  if (panes.some(p => p.ctrl)) return notice("Wait for the answer, or stop it first.", true);
  if (!nextTo.matches) document.body.classList.add("preview-chat");
  await sendRun([pane], text, {attachments: []});
}

/* The panel */
// It stands beside the chat or Room of its answer. Elsewhere it is out of the way, and it is back when that chat is.
const previewPlace = () => {
  const place = document.body.dataset.place;
  return place + ":" + (place === "chat" ? sessionId : place === "room" ? window.currentArenaRoom?.()?.id || "" : "");
};
window.placePreview = () => {
  const open = $("#modal").classList.contains("open"), away = open && previewHome !== previewPlace();
  $("#modal").classList.toggle("away", away);
  document.body.classList.toggle("preview-open", open && !away);
};
const previewShown = () => $("#modal").classList.contains("open") && !$("#modal").classList.contains("away");
function pvDocked() {
  return document.body.classList.contains("pv-dock") && !$("#modal").classList.contains("open");
}
function gatherRevisions(p) {
  if (!p) return [];
  const seen = new Set(), out = [];
  for (const m of p.allMessages?.length ? p.allMessages : p.history) {
    const found = m.role === "assistant" && !seen.has(m.id) && extractArtifact(m.content);
    if (!found) continue;
    seen.add(m.id);
    out.push({...found, messageId: m.id, local: false});
    for (const version of p.artifacts || []) if (version.message_id === m.id) out.push({...version, messageId: version.message_id, local: true});
  }
  return out;
}
const paneArtifact = p => gatherRevisions(p).at(-1) || null;
// Edit state without the panel open (sendAll reads mSrc and revisions).
function syncPreviewState(src, title, p, messageId) {
  previewPane = p;
  previewMessageId = messageId;
  revisions = gatherRevisions(p);
  if (!revisions.some(r => r.src === src)) revisions.push({src, title, messageId, local: true});
  currentRevision = revisions.findLastIndex(r => r.src === src);
  mSrc = src;
  mTitle = title;
  $("#mCode").value = src;
}
// again: keep the sites that were allowed for this page.
function refreshPreview(again = false) {
  mSrc = $("#mCode").value;
  previewState = {errors: [], blocked: new Set(), lost: new Set(), allow: again ? previewState.allow : previewState?.src === mSrc ? previewState.allow : [], src: mSrc};
  showPreviewStatus();
  showInFrame($("#mFrame"), mSrc, mTitle, previewState.allow);
}
function openArtifact(src, title = "HTML preview", p = null, messageId = null, ask = null) {
  syncPreviewState(src, title, p, messageId);
  previewAsk = ask;
  loadRevision(currentRevision);
  $("#mEdit").hidden = !p || p === editTarget;
  document.body.classList.remove("preview-chat");
  previewHome = previewPlace();
  $("#modal").classList.add("open");
  placePreview();
  $("#artifactTabs").hidden = false;
  $("#mFinish").hidden = !editTarget;
}
function loadRevision(index) {
  const version = revisions[index];
  if (!version) return;
  currentRevision = index;
  previewMessageId = version.messageId;
  mSrc = version.src;
  mTitle = version.title;
  $("#mTitle").textContent = previewKind(mSrc, mTitle);
  $("#mCode").value = version.src;
  $("#mRevision").replaceChildren(...revisions.map((r, i) => new Option(`${r.local ? "Your edit" : "Version"} ${i + 1}`, i, i === index, i === index)));
  $("#mRevision").hidden = revisions.length < 2;
  $("#mTab").hidden = version.title === "SVG preview";
  refreshPreview();
}
async function saveSourceRevision() {
  const src = $("#mCode").value;
  if (src === mSrc) return src;
  let version = {src, title: mTitle, messageId: previewMessageId, local: true};
  if (previewPane && previewMessageId) {
    const stored = await post(`/api/sessions/${encodeURIComponent(sessionId)}/panes/${encodeURIComponent(previewPane.paneId)}/artifacts`,
      {message_id: previewMessageId, src, title: mTitle});
    previewPane.artifacts.push(stored);
    version = {...stored, messageId: stored.message_id, local: true};
  }
  revisions.push(version);
  loadRevision(revisions.length - 1);
  return src;
}
function closeModal() {
  if (!$("#modal").classList.contains("open")) return;
  if (document.fullscreenElement) document.exitFullscreen();
  const shown = previewShown();
  $("#modal").classList.remove("open", "away");
  $("#artifactTabs").hidden = !editTarget;
  showInFrame($("#mFrame"), "");
  document.body.classList.remove("preview-open", "preview-chat");
  if (!shown) return;
  if (document.body.dataset.place === "room") $("#roomPrompt").focus(); else $("#prompt").focus();
}
const closePreview = () => action(async () => { await saveSourceRevision(); closeModal(); });
$("#mClose").onclick = closePreview;
$("#modal").addEventListener("keydown", event => {
  if (event.key === "Escape" && !event.defaultPrevented) { event.stopPropagation(); closePreview(); }
});
$("#mEdit").onclick = () => {
  if (!nextTo.matches) document.body.classList.add("preview-chat");
  beginArtifactEdit(previewPane, null, null, previewMessageId);
};
$("#mFinish").onclick = () => action(async () => {
  await saveSourceRevision();
  setEditTarget(null);
  notice("Done. Your messages are normal chat again.");
  $("#prompt").focus();
});
$("#finishComposer").onclick = () => $("#mFinish").click();
$("#mSrc").onclick = () => $("#mSrc").setAttribute("aria-pressed", String($("#modal").classList.toggle("split")));
$("#mRun").onclick = $("#mReload").onclick = () => action(async () => { await saveSourceRevision(); refreshPreview(); });
$("#mRevision").onchange = event => loadRevision(Number(event.target.value));
$("#mCopy").onclick = () => action(async () => { await copyText($("#mCode").value); notice("Code copied."); });
async function downloadArtifact(src, title) {
  const kind = PREVIEW_KINDS[previewKind(src, title)];
  download(await scene.file(src, title), "tqarena-" + kind.file, title === "SVG preview" ? "image/svg+xml" : "text/html");
}
$("#mDl").onclick = () => action(async () => { await saveSourceRevision(); await downloadArtifact($("#mCode").value, mTitle); });
$("#mFull").hidden = !document.fullscreenEnabled;
$("#mFull").onclick = () => action(async () => { await $("#mFrame").requestFullscreen(); $("#mFrame").focus(); });
$("#previewChat").onclick = () => {
  document.body.classList.add("preview-chat");
  $("#prompt").focus();
};
$("#mMini").onclick = () => {
  const mini = document.body.classList.toggle("preview-mini");
  $("#mMini span").textContent = mini ? "Larger" : "Smaller";
};
$("#artifactPreview").onclick = () => {
  document.body.classList.remove("preview-chat");
  previewHome = previewPlace();
  $("#modal").classList.add("open");
  placePreview();
  refreshPreview();
};
$("#mTab").onclick = () => action(async () => {
  const doc = await scene.preview($("#mCode").value, mTitle, previewState?.allow);
  const page = `<!doctype html><html><head><title>tqArena preview</title><style>html,body,iframe{margin:0;width:100%;height:100%;border:0}</style></head><body><iframe title="Preview" sandbox="${PREVIEW_SANDBOX}" srcdoc="${esc(doc)}"></iframe></body></html>`;
  const url = URL.createObjectURL(new Blob([page], {type: "text/html"}));
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60000);
});
previewMenu = ui.menu($("#mMore"), $("#previewMenu"), {align: "end"});
window.addEventListener("message", event => {
  if (event.data?.type !== "tqa-preview" || typeof event.data.level !== "string") return;
  if (event.source === $("#mFrame").contentWindow) return report(event.data);
  const p = panes.find(x => x.element && $(".pv-stage iframe", x.element)?.contentWindow === event.source);
  if (p && event.data.level === "error" && !p.pvError) { p.pvError = String(event.data.message); renderPanePreview(p); }
});
// A new answer with a page, scene or drawing opens beside the chat; old answers and phones keep the button in the message.
function showNewAnswer(p, message) {
  const found = message.status === "completed" && extractArtifact(message.content);
  if (!found) return;
  const open = document.body.classList.contains("preview-open") && previewPane === p;
  if (open || (savedUI.previewAuto !== false && panes.length === 1 && nextTo.matches && document.body.dataset.place === "chat"))
    openArtifact(found.src, found.title, p, message.id);
  else if (previewPane === p && pvDocked()) syncPreviewState(found.src, found.title, p, message.id);
}

/* The preview inside a compared window. Drawn at 800 x 600 or more and scaled down, so pages with a fixed size fit. */
function fitPanePreview(el) {
  const stage = $(".pv-stage", el), frame = stage && $("iframe", stage);
  if (!frame || !stage.clientWidth) return;
  const w = stage.clientWidth, h = stage.clientHeight, s = Math.min(1, w / 800, h / 600);
  frame.style.width = w / s + "px";
  frame.style.height = h / s + "px";
  frame.style.transform = `scale(${s})`;
}
function renderPanePreview(p) {
  const el = p?.element;
  if (!el || !$(".pv", el)) return;
  const found = paneArtifact(p), frame = $(".pv-stage iframe", el), docked = document.body.classList.contains("pv-dock");
  const src = docked && found?.src || null;
  if (src !== p.pvSrc) {
    p.pvSrc = src;
    p.pvError = null;
    showInFrame(frame, src, found?.title);
  }
  $(".pv-t", el).replaceChildren(ui.el("b", {}, found ? previewKind(found.src, found.title) : ""), found ? `Version ${gatherRevisions(p).length}` : "",
    p.pvError ? ui.el("span", {class: "status", "data-state": "down", title: p.pvError}, "Has an error") : "");
  $(".pv-empty", el).hidden = !!found;
  el.classList.toggle("pv-none", !found);  // nothing to preview: the answer gets the whole window
  $(".pv-edit", el).disabled = $(".pv-exp", el).disabled = !found;
  fitPanePreview(el);
}

/* Answers side by side */
const lastPage = p => extractArtifact([...p.history].reverse().find(m => m.role === "assistant")?.content);
let compareAnchor = null;
function openCompare() {
  compareAnchor = document.activeElement === document.body ? $("#compareToggle") : document.activeElement;
  $("#cmpCols").replaceChildren(...panes.map(p => {
    const m = lastRun.get(p) || p.metrics, found = lastPage(p), frame = found && ui.el("iframe", {title: "Preview of " + modelLabel(p), sandbox: PREVIEW_SANDBOX});
    if (found) showInFrame(frame, found.src, found.title);
    return ui.el("div", {class: "col"}, ui.el("div", {class: "hd"}, ui.el("b", {}, modelLabel(p)), m && !document.body.classList.contains("easy") && ui.el("span", {}, fmt(m.decode_tps, 1) + " tok/s")),
      frame || ui.el("div", {class: "none"}, "No page, scene or drawing in the last answer"));
  }));
  $("#cmp").classList.add("open");
  $("#cmpClose").focus();
}
function closeCompare() {
  $("#cmp").classList.remove("open");
  $("#cmpCols").replaceChildren();
  compareAnchor?.focus();
}
$("#bCompare").onclick = openCompare;
$("#cmpClose").onclick = closeCompare;
$("#cmpReload").onclick = () => { const at = compareAnchor; openCompare(); compareAnchor = at; };
$("#cmpAuto").checked = savedUI.compareAuto ?? false;
$("#cmpAuto").onchange = event => { savedUI.compareAuto = event.target.checked; persist(); };
