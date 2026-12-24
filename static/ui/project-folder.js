// The project folder of a chat: what the + menu offers for it, and the dialog that chooses it.
"use strict";
function folderMenu(item) {
  const folder = chatWorkdir;
  return [
    item("folder-changes", "edit", "Changes", "What is different in this folder: undo, commit, pull request", () => folderChanges.open(folder)),
    item("chat-copy", "copy", "Own copy for this chat", "Its own branch and files, so chats do not get in each other's way", () => chatCopy.open(folder)),
    item("old-sessions", "history", "Old sessions", "From Claude Code, Codex, Antigravity and OpenCode in this folder", () => oldSessions.open(folder)),
    item("change-workspace", "folder", "Change folder or what the model can do", "", () => openWorkspacePicker()),
  ];
}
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
}
$("#wsPresetSelect").onchange = () => {
  if ($("#wsPresetSelect").value) $("#wsPathInput").value = $("#wsPresetSelect").value;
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
