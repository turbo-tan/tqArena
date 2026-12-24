// The Settings place: one list of sections, each at its own address (?view=settings&section=chat).
// Appearance and Chat are built here; the other sections fill the panels that index.html holds (documents.js, accounts.js).
"use strict";
(() => {
  const SECTIONS = [
    ["connections", "Connections", "plug", true], ["profiles", "Model profiles", "user", true], ["appearance", "Appearance", "palette"],
    ["chat", "Chat", "chat"], ["documents", "Documents", "file", true], ["privacy", "Privacy and accounts", "lock"],
  ];
  const isOwner = () => (window.arenaAccount?.role || "owner") === "owner";
  const tabs = $("#settingsTabs"), panels = $$("#settingsPanels > [data-settings]");
  let open = "connections";

  function setting(label, help, control) {
    const wrap = control.matches("input") ? "label" : "div";
    return ui.el(wrap, {class: "setting"}, ui.el("span", {}, label), help && ui.el("span", {class: "help"}, help), control);
  }
  function toggle(id, label, on, change) {
    const input = ui.el("input", {type: "checkbox", role: "switch", class: "switch", id, "aria-label": label});
    input.checked = on;
    input.onchange = () => change(input.checked);
    return input;
  }

  function drawAppearance() {
    const now = arenaTheme.get();
    const modes = ui.el("div", {class: "segments", role: "group", "aria-label": "Theme"}, ...arenaTheme.modes.map(([id, name]) =>
      ui.el("button", {"aria-pressed": String(now.mode === id), "data-mode": id, onclick: () => arenaTheme.set({mode: id})}, name)));
    const colours = ui.el("div", {class: "swatches", role: "group", "aria-label": "Colour"}, ...arenaTheme.colours.map(([id, name]) =>
      ui.el("button", {class: "swatch", "data-accent": id, "aria-pressed": String(now.colour === id), onclick: () => arenaTheme.set({colour: id})}, ui.el("i"), name)));
    const focus = document.activeElement?.closest?.("#appearancePanel") ? document.activeElement.dataset : null;
    $("#appearancePanel").replaceChildren(
      ui.el("div", {class: "section-head"}, ui.el("h2", {}, "Appearance")),
      ui.el("div", {class: "card"}, setting("Theme", "System follows your computer.", modes),
        ui.el("div", {class: "setting stacked"}, ui.el("span", {}, "Colour"), colours),
        setting("Christmas decoration", "Snow, lights, a sleigh, and carrots while an answer is written. It stands still when your computer asks for less motion.",
          toggle("seasonSwitch", "Christmas decoration", now.season, season => arenaTheme.set({season})))));
    if (focus) $(focus.mode ? `[data-mode="${focus.mode}"]` : focus.accent ? `.swatch[data-accent="${focus.accent}"]` : "#seasonSwitch", $("#appearancePanel"))?.focus();
  }
  function drawChat() {
    const easy = document.body.classList.contains("easy"), focus = document.activeElement?.id;
    $("#chatSettingsPanel").replaceChildren(
      ui.el("div", {class: "section-head"}, ui.el("h2", {}, "Chat")),
      ui.el("div", {class: "card"},
        setting("Enter sends the message", "Shift+Enter starts a new line. When off, Ctrl+Enter sends.",
          toggle("enterToSend", "Enter sends the message", enterToSend ?? true, on => { enterToSend = on; persist(); })),
        setting("Show thinking", "Shows how a model got to its answer, when it says so.",
          toggle("showThinking", "Show thinking", reasoningVisible, on => setReasoningVisible(on))),
        setting("Open previews by themselves", "A new web page, 3D scene or drawing opens beside the chat. Not on phones.",
          toggle("previewAuto", "Open previews by themselves", savedUI.previewAuto !== false, on => { savedUI.previewAuto = on; persist(); })),
        setting("Expert controls", "Speed numbers, model options and up to four windows.",
          toggle("expertControls", "Expert controls", !easy, on => setMode(on ? "advanced" : "easy")))));
    if (["enterToSend", "showThinking", "previewAuto", "expertControls"].includes(focus)) $("#" + focus).focus();
  }
  addEventListener("arena-theme", drawAppearance);
  document.addEventListener("arena-settings", drawChat);

  tabs.append(...SECTIONS.map(([id, label, icon]) => ui.el("button", {role: "tab", icon, "data-settings-tab": id, id: "settings-tab-" + id,
    "aria-controls": "settings-" + id, onclick: () => arenaShell.go("settings", {section: id})}, label)));
  for (const panel of panels) {
    panel.id ||= "settings-" + panel.dataset.settings;
    $("#settings-tab-" + panel.dataset.settings).setAttribute("aria-controls", panel.id);
    panel.setAttribute("aria-labelledby", "settings-tab-" + panel.dataset.settings);
  }
  function show({section}) {
    for (const [id, , , ownerOnly] of SECTIONS) $("#settings-tab-" + id).hidden = Boolean(ownerOnly) && !isOwner();
    if (SECTIONS.some(([id]) => id === section)) open = section;
    if (!isOwner() && SECTIONS.find(([id]) => id === open)[3]) open = "appearance";
    for (const tab of $$("[role=tab]", tabs)) {
      const on = tab.dataset.settingsTab === open;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
    }
    for (const panel of panels) panel.hidden = panel.dataset.settings !== open;
    if (open === "connections") arenaReady.then(() => { renderEngines(); refreshEngineStatus(); });
    if (open === "profiles") arenaReady.then(() => action(profiles.refresh));
    if (open === "documents") window.arenaDocSettings();
    if (open === "privacy") window.accounts.show(); else window.accounts.hide();
  }
  drawAppearance();
  drawChat();
  arenaShell.register("settings", {show, hide() { closeConnect(); window.accounts.hide(); }});
})();
