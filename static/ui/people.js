// The people of a Room: the dialog that starts a Room (or keeps a chat with peer review), and the one for a single person.
"use strict";
window.people = (() => {
  const NAMES = ["Avery", "Blair", "Casey", "Jules", "Morgan", "Quinn", "Reese", "Robin", "Sage", "Taylor", "Rowan", "Alex"];
  const freeName = used => NAMES.find(name => !used.some(other => other.trim().toLowerCase() === name.toLowerCase())) || "Person " + (used.length + 1);
  // The name after @: small letters, digits, - and _. The server makes the same from a name.
  function slugOf(name) {
    const slug = name.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^[-_]+|[-_]+$/g, "").slice(0, 32);
    return slug && !/^[a-z]/.test(slug) ? ("p-" + slug).slice(0, 32) : slug;
  }
  // Lead and contributor are what the server writes when no role was chosen.
  const shownRole = role => ["lead", "contributor"].includes(role) ? "" : role || "";
  function dialog(id, title, ...parts) {
    const box = ui.el("dialog", {id, "aria-labelledby": id + "Title"}, ui.el("div", {class: "dialog-head"}, ui.el("h2", {id: id + "Title"}, title), ui.iconButton("close", "Close", () => box.close())), ...parts);
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
    return box;
  }
  const errorLine = () => ui.el("p", {class: "field-error", role: "alert", icon: "warn", hidden: true});
  const say = (line, text) => { line.textContent = text; line.hidden = !text; };

  // The people to start with: those of the chat, those of the open Room, or two of the connected models.
  function firstPeople(source, pane) {
    if (source === "room") return (window.currentArenaRoom?.()?.participants || []).map(person => ({name: person.slug, role: person.role, value: {profile_id: person.profile_id}, more: {card: person.card, budget: person.budget, pinned: person.pinned}}))
      .sort((a, b) => (b.role === "lead") - (a.role === "lead"));
    if (source === "chat" && chatTeam.length > 1) return chatTeam.map(member => ({name: member.name, role: "", value: {engine: member.engine, model: member.model}}));
    if (source === "chat" && pane?.engine) return [{role: "", value: {engine: pane.engine, model: pane.model || cfg.engines.find(engine => engine.id === pane.engine)?.model
      || [...$(".model", pane.element).options].find(option => option.value && option.value !== "__custom__")?.value || ""}}];
    return [];
  }

  // source: "chat" takes the open chat along, "room" starts with the people and rules of the open Room.
  function start(source) {
    const fromChat = source === "chat", pane = fromChat ? panes.find(p => p.paneId === activePaneId) || panes[0] : null;
    if (panes.some(p => p.ctrl)) return notice("Wait for the answer, or stop it first.", true);
    if (!profiles.chatEngines().length) return arenaShell.go("settings", {section: "connections"});
    profiles.forget();
    const rows = [];
    let lead = null, number = 0;
    const name = ui.el("input", {id: "roomName", maxlength: 120, autocomplete: "off", placeholder: "The first question, if you leave this empty"});
    const list = ui.el("div", {class: "people-rows", id: "roomPeopleRows"}), problem = errorLine();
    const keep = ui.el("input", {type: "checkbox", id: "keepChat"});
    const add = ui.el("button", {id: "teamAdd", icon: "plus", onclick: () => { const row = addRow(); row.name.focus(); row.name.select(); }}, "Add person");
    const create = ui.el("button", {class: "pri", id: "roomCreate", type: "submit"}, "Create room");
    const canKeep = fromChat && panes.length === 1;
    const most = () => keep.checked ? 4 : 12, least = () => keep.checked ? 1 : 2;

    function draw() {
      list.replaceChildren(...rows.map(row => row.node));
      rows.forEach((row, index) => {
        row.node.setAttribute("aria-label", "Person " + (index + 1));
        row.lead.checked = row === lead;
        row.remove.disabled = rows.length <= least();
        row.roleField.hidden = keep.checked;
      });
      add.disabled = rows.length >= most();
      create.textContent = !keep.checked ? "Create room" : rows.length > 1 ? "Save team" : "Use one model";
      box?.querySelector("#roomNameField")?.toggleAttribute("hidden", keep.checked);
    }
    function addRow({name: given, role = "", value = {}, more} = {}) {
      const id = "person" + ++number, row = {more, started: value.profile_id};
      row.model = profiles.modelField({value, withProfiles: true});
      row.name = ui.el("input", {maxlength: 80, autocomplete: "off"});
      row.name.value = given || freeName(rows.map(other => other.name.value));
      row.role = ui.el("input", {maxlength: 500, autocomplete: "off", placeholder: "For example critic"});
      row.role.value = shownRole(role);
      row.lead = ui.el("input", {type: "radio", name: "roomLead", id: id + "lead", onchange: () => { lead = row; }});
      row.remove = ui.iconButton("trash", "Remove", () => {
        rows.splice(rows.indexOf(row), 1);
        if (lead === row) lead = rows[0];
        draw();
        rows.at(-1).name.focus();
      });
      row.roleField = ui.field("Role (optional)", row.role);
      row.node = ui.el("div", {class: "person-row", role: "group"}, ui.field("Name", row.name), row.model.node, row.roleField,
        ui.el("div", {class: "row"}, ui.el("label", {class: "check", title: "Speaks last and sums up"}, row.lead, "Lead, writes the summary"), ui.el("span", {class: "sp"}), row.remove));
      rows.push(row);
      lead ||= row;
      if (box) draw();
      return row;
    }
    let box = null;
    const begin = firstPeople(source, pane);
    begin.forEach(addRow);
    while (rows.length < 2) addRow();
    keep.checked = canKeep && chatTeam.length > 1;
    keep.onchange = draw;
    const form = ui.el("form", {class: "stack", method: "dialog"},
      ui.el("p", {class: "help"}, fromChat ? "The messages of this chat are copied into the Room, and the people discuss with you. The chat itself stays." : "The people discuss your question with each other. The same model can take part twice under two names."),
      ui.field("Room name (optional)", name, "", {id: "roomNameField"}), list, ui.el("div", {class: "row"}, add),
      canKeep && ui.el("label", {class: "check"}, keep, ui.el("span", {}, "Keep this as a chat with peer review ", ui.el("small", {class: "help"}, "The others comment, and the lead writes one answer."))),
      problem, ui.el("div", {class: "dialog-actions"}, ui.el("button", {onclick: () => box.close()}, "Cancel"), create));
    if (fromChat && arenaShell.isSavedChat(sessionId)) name.value = $("#chatTitle").textContent;
    box = dialog("roomDialog", fromChat ? "Discuss this chat with more models" : "New room", form);
    draw();
    // Without a choice so far, the second person gets another model than the first.
    if (begin.length < 2) Promise.all(rows.map(row => row.model.ready)).then(() => {
      const first = rows[0]?.model.select, second = rows[1]?.model.select;
      if (!first || !second || first.value !== second.value) return;
      const other = [...second.options].find(option => option.value.startsWith("m:") && option.value !== first.value && !option.value.endsWith("|"));
      if (other) second.value = other.value;
    });
    rows[0].name.focus();
    form.onsubmit = event => {
      event.preventDefault();
      say(problem, "");
      const ordered = [lead, ...rows.filter(row => row !== lead)];
      const names = rows.map(row => slugOf(row.name.value)), wrong = rows.findIndex((row, index) => !names[index] || names.indexOf(names[index]) !== index || ["all", "human", "system"].includes(names[index]));
      if (wrong >= 0) { say(problem, names[wrong] ? "Give each person a different name. \"All\", \"human\" and \"system\" are taken." : "Give each person a name with letters."); return rows[wrong].name.focus(); }
      const members = ordered.map((row, index) => ({...(row.model.read().profile_id === row.started ? row.more : {}), ...row.model.read(), name: row.name.value.trim(), role: row.role.value.trim() || (index ? "contributor" : "lead")}));
      if (members.some(member => !member.engine)) return say(problem, "Choose a model for each person.");
      ui.busy(create, "Saving...", async () => {
        try {
          if (keep.checked) await keepChat(pane, members); else await createRoom(members);
        } catch (error) { say(problem, error.message); }
      });
    };
    async function createRoom(members) {
      const saved = fromChat && (arenaShell.isSavedChat(sessionId) || pane.history.length);
      const {crew, chair, ...rules} = source === "room" && window.currentArenaRoom?.()?.settings || {};
      const room = await post("/api/rooms/promote", {members, title: name.value.trim(), settings: Object.keys(rules).length ? rules : undefined,
        session_id: saved ? sessionId : undefined, pane_id: pane?.paneId,
        messages: (pane?.history || []).map(({role, content, reasoning, status, attachments}) => ({role, content, reasoning, status, attachments}))});
      if (fromChat) { chatTeam = []; persist(); }
      box.close();
      await profiles.refresh().catch(() => {});
      await window.openArenaRoom(room.id);
      $("#roomPrompt").focus();
    }
    async function keepChat(p, members) {
      const team = members.length > 1 ? members.map(({engine, model, name}) => ({engine, model, name})) : [];
      if (arenaShell.isSavedChat(sessionId) || p.history.length) await api(`/api/sessions/${encodeURIComponent(sessionId)}/team`, {method: "PUT", body: JSON.stringify(team)});
      chatTeam = members;  // the lead answers in this window
      window.applyChatLead();
      chatTeam = team;
      renderGrid();
      persist();
      box.close();
      $("#prompt").focus();
    }
  }

  // One person of the open Room; without a slug a new one.
  function person(slug) {
    const room = window.currentArenaRoom?.(), now = room?.participants.find(item => item.slug === slug);
    if (!room) return;
    profiles.forget();
    const path = `/api/rooms/${encodeURIComponent(room.id)}/participants`;
    const name = ui.el("input", {id: "roomSlug", maxlength: 32, autocomplete: "off"}), role = ui.el("input", {id: "roomRole", maxlength: 500, autocomplete: "off", placeholder: "For example critic"});
    const hint = ui.el("small", {class: "help"}), problem = errorLine(), quiet = ui.el("input", {type: "checkbox", id: "roomQuiet"});
    const settings = ui.el("button", {class: "link", id: "openProfilePage", onclick: () => {
      const profile = modelProfiles.find(item => item.id === model.read().profile_id);
      if (profile) { box.close(); profiles.edit(profile, () => window.refreshArenaRoom()); }
    }}, "Instructions and tools of this profile");
    const model = profiles.modelField({id: "roomProfile", value: now ? {profile_id: now.profile_id} : {}, withProfiles: true, onchange: value => { settings.hidden = !value.profile_id || (window.arenaAccount?.role || "owner") !== "owner"; }});
    name.value = now?.slug || freeName(room.participants.map(item => item.slug));
    role.value = shownRole(now?.role);
    quiet.checked = Boolean(now?.muted);
    name.oninput = () => { hint.textContent = slugOf(name.value) ? `Write @${slugOf(name.value)} in a message to ask this person.` : "Use letters or digits."; };
    name.oninput();
    const save = ui.el("button", {class: "pri", id: "roomAdd", type: "submit", disabled: room.running}, now ? "Save" : "Add person");
    const form = ui.el("form", {class: "stack", method: "dialog"},
      ui.field("Name", name, hint), model.node, settings,
      ui.field("Role (optional)", role, "The model reads it as its task in this Room."),
      now && ui.el("label", {class: "check"}, quiet, "Pause: this person does not answer"),
      room.running && ui.el("p", {class: "help"}, "The models are answering. Changes can be saved after that."), problem,
      ui.el("div", {class: "dialog-actions"}, now && ui.el("button", {class: "ghost danger start", id: "roomRemove", icon: "trash", disabled: room.running, onclick: async () => {
        if (!await ui.confirm({title: `Remove @${slug}?`, text: "The messages stay. You can add this person again.", action: "Remove"})) return;
        try { window.showArenaRoom(await api(`${path}/${encodeURIComponent(slug)}`, {method: "DELETE"})); box.close(); } catch (error) { say(problem, error.message); }
      }}, "Remove"), ui.el("button", {onclick: () => box.close()}, "Cancel"), save));
    const box = dialog("personDialog", now ? "Edit @" + slug : "Add a person", form);
    name.focus();
    name.select();
    form.onsubmit = event => {
      event.preventDefault();
      say(problem, "");
      const next = slugOf(name.value), chosen = model.read();
      const wrong = !next ? "Enter a name with letters or digits first." : ["all", "human", "system"].includes(next) ? `"${next}" has a meaning of its own. Choose another name.`
        : next !== slug && room.participants.some(item => item.slug === next) ? `@${next} is already in this room. Choose another name.` : "";
      if (wrong) { say(problem, wrong); return name.focus(); }
      const same = now && chosen.profile_id === now.profile_id;
      const body = {slug: next, role: role.value.trim() || (shownRole(now?.role) ? "" : now?.role || ""), ...(chosen.profile_id ? {profile_id: chosen.profile_id} : {engine: chosen.engine, model: chosen.model, name: name.value.trim()})};
      if (!same) body.card = {...now?.card, family: chosen.model || profiles.engineName(chosen.engine)};
      if (now) body.muted = quiet.checked;
      ui.busy(save, "Saving...", async () => {
        try {
          window.showArenaRoom(await api(now ? `${path}/${encodeURIComponent(slug)}` : path, {method: now ? "PATCH" : "POST", body: JSON.stringify(body)}));
          box.close();
          profiles.refresh().then(() => window.refreshArenaRoom()).catch(() => {});
        } catch (error) { say(problem, error.message); }
      });
    };
  }
  return {start, person, shownRole, slugOf};
})();
