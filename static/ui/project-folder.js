// The project folder of a chat: its icon in the message box and in the list of chats, and the dialog that chooses it.
"use strict";
window.chatFolder = (() => {
  const button = $("#projectFolder");
  let known = {};  // chat id: {workdir, workspace_mode}, for the list of chats
  function name(path) {
    const [, project, copy] = path.match(/([^/]+)\/\.tqarena\/copies\/([^/]+)/) || [];
    return copy ? `${project}, own copy ${copy}` : path.split("/").filter(Boolean).pop() || path;
  }
  // The open chat is shown as it is now, the others as they were saved.
  const of = id => id === sessionId ? (folderOn() ? {workdir: chatWorkdir, workspace_mode: chatWorkspaceMode} : null) : known[id] || null;
  const words = place => `${name(place.workdir)} (${folderMode(place.workspace_mode)})`;

  // What can be done with the folder of a chat. A chat that is not open is opened first.
  function items(id) {
    const place = of(id);
    if (!place) return [];
    const act = work => async () => {
      try {
        if (id !== sessionId) await openSession(id);
        if (id === sessionId && folderOn()) work(chatWorkdir);
      } catch (error) { ui.notice(error.message, true); }
    };
    return [{title: words(place)},
      {label: "Changes", icon: "edit", help: "Undo, commit, pull request", run: act(folder => folderChanges.open(folder))},
      {label: "Session history", icon: "history", help: "From Claude Code, Codex, Antigravity and OpenCode", run: act(folder => oldSessions.open(folder))},
      {label: "Own copy for this chat", icon: "copy", help: "Its own branch and files", run: act(folder => chatCopy.open(folder))}, "line",
      {label: "Change folder or access", icon: "folder", run: act(() => openWorkspacePicker())},
      {label: "Stop using this folder", icon: "close", run: act(stopFolder)}];
  }
  function mark(node, place) {
    node.dataset.mode = place.workspace_mode;
    node.title = `${place.workdir}\n${place.workspace_mode === "edit" ? "The model can change files" : "The model can only read"}`;
  }
  function draw() {
    const place = of(sessionId);
    if (place) known[sessionId] = place;
    else delete known[sessionId];
    button.hidden = !place;
    if (place) {
      mark(button, place);
      $("span", button).textContent = "Project folder " + words(place);
    }
    arenaShell.redraw();
  }
  // The small folder beside a chat in the list.
  function icon(id) {
    const place = of(id);
    if (!place) return null;
    const node = ui.iconButton("folder", "Project folder " + words(place), undefined, {class: "side-folder"});
    mark(node, place);
    ui.menu(node, () => items(id), {align: "end", label: "Project folder"});
    return node;
  }
  ui.menu(button, () => items(sessionId), {label: "Project folder"});
  draw();
  return {draw, icon, key: ids => ids.map(id => { const p = of(id); return p && [p.workdir, p.workspace_mode]; }),
    load: async () => { known = await api("/api/chat-folders"); }};
})();
// A chat gets the folder only after the server has checked and kept it.
async function saveChatFolder(id, workdir, mode) {
  const saving = settingsSaved.then(() => api(`/api/sessions/${encodeURIComponent(id)}/settings`, {method: "PUT", body: JSON.stringify({workdir, workspace_mode: mode})}));
  settingsSaved = saving.catch(() => {});
  const saved = await saving;
  if (sessionId !== id) return false;
  chatWorkdir = saved.workdir;
  chatWorkspaceMode = saved.workspace_mode;
  renderToolMenu();
  return true;
}
let pickerChat = null;  // the chat for which the folder dialog is open
function closeWorkspacePicker() {
  pickerChat = null;
  $("#workspacePicker").close();
}
async function openWorkspacePicker() {
  const known = $("#wsPresetSelect"), folder = $("#wsPathInput"), left = leaveCheck([]);
  let folders = [], usual = "";
  try {
    const r = await api("/api/workspaces");
    folders = r.workspaces || [];
    usual = r.default || "";
  } catch {}
  if (left()) return;
  pickerChat = sessionId;
  known.replaceChildren(...folders.map(w => new Option(`${w.label} (${w.path})`, w.path)), new Option("Another folder", ""));
  folder.value = chatWorkdir || usual || folders[0]?.path || "";
  known.value = folders.some(w => w.path === folder.value) ? folder.value : "";
  $("#wsModeSelect").value = chatWorkspaceMode === "off" ? "readonly" : chatWorkspaceMode;
  $("#wsPickerError").hidden = true;
  $("#workspacePicker").showModal();
  folder.focus();
  showSessions();
}
// The newest sessions in the history of the folder that is chosen, so its work can go on at once.
let sessionsTimer, sessionsTurn = 0;
async function showSessions() {
  const box = $("#wsSessions"), folder = $("#wsPathInput").value.trim(), turn = ++sessionsTurn;
  let sessions = [];
  if (folder) try { sessions = (await api("/api/agent-sessions?folder=" + encodeURIComponent(folder))).sessions; } catch {}
  if (turn !== sessionsTurn) return;
  const open = session => { closeWorkspacePicker(); oldSessions.open(folder, session); };
  box.hidden = !sessions.length;
  box.replaceChildren(...(sessions.length ? [ui.el("div", {class: "row"}, ui.el("b", {class: "row", icon: "history"}, "Session history of this folder"), ui.el("span", {class: "sp"}),
    sessions.length > 3 && ui.el("button", {type: "button", class: "ghost", onclick: () => open()}, `Show all ${sessions.length}`)),
    ui.el("div", {class: "session-rows"}, ...sessions.slice(0, 3).map(session => oldSessions.row(session, folder, () => open(session))))] : []));
}
$("#wsPathInput").oninput = () => {
  const known = $("#wsPresetSelect"), folder = $("#wsPathInput").value.trim();
  known.value = [...known.options].some(o => o.value === folder) ? folder : "";
  clearTimeout(sessionsTimer);
  sessionsTimer = setTimeout(showSessions, 300);
};
$("#wsPresetSelect").onchange = () => {
  if ($("#wsPresetSelect").value) $("#wsPathInput").value = $("#wsPresetSelect").value;
  showSessions();
};
$("#wsPickerClose").onclick = closeWorkspacePicker;
$("#wsPickerClear").onclick = () => {
  stopFolder();
  closeWorkspacePicker();
};
$("#wsPathInput").onkeydown = event => {
  if (event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  $("#wsPickerApply").click();
};
$("#wsPickerApply").onclick = event => {
  const folder = $("#wsPathInput").value.trim(), mode = $("#wsModeSelect").value, id = pickerChat;
  const refuse = text => { $("#wsPickerError").textContent = text; $("#wsPickerError").hidden = false; $("#wsPathInput").focus(); };
  if (id !== sessionId) return closeWorkspacePicker();
  if (mode !== "off" && !folder) return refuse("Enter a folder first.");
  ui.busy(event.currentTarget, "Saving...", async () => {
    try {
      if (await saveChatFolder(id, folder, mode)) closeWorkspacePicker();
    } catch (error) { if (pickerChat === id) refuse(error.message); }
  });
};
