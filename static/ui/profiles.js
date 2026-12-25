// Model profiles: the cards under Settings, the one form that creates or changes a profile, and the model field that this form,
// the Room dialogs and Smart Compare share. The list itself is modelProfiles in index.html.
"use strict";
window.profiles = (() => {
  const reachable = engine => engineStatus[engine.id]?.ok !== false;
  const chatEngines = () => shownEngines().filter(engine => window.arenaEngineRoles?.[engine.id] !== "embedding").sort((a, b) => reachable(b) - reachable(a));
  const engineName = id => cfg.engines.find(engine => engine.id === id)?.name || id;
  const TOOL_NAMES = {web_search: "Web search", generate_image: "Pictures", web_extract: "Read web pages", todo: "To-do list", memory: "Memory", documents: "Documents"};
  const toolName = id => TOOL_NAMES[id] || (id.startsWith("mcp:") && cfg.mcp_servers?.find(server => "mcp:" + server.id === id)?.name) || id;
  // The name of a call as the model wrote it, "machine_info__disk_usage", in words: "Machine info: disk usage".
  function callName(name) {
    if (TOOL_NAMES[name]) return TOOL_NAMES[name];
    const [, id, tool] = name.match(/^(.+?)__(.+)$/) || [], words = text => text.replace(/_+/g, " ").trim();
    if (!tool) return words(name) || "Tool";
    const server = (cfg.mcp_servers || []).find(item => item.id === id || item.id.replace(/[^A-Za-z0-9_]/g, "_") === id);
    return (server?.name || words(id).replace(/^./, c => c.toUpperCase())) + ": " + words(tool);
  }

  // One list of the models of all connections, and of the saved profiles when withProfiles is set.
  // value: {profile_id} or {engine, model}. An empty model is whatever the server has loaded.
  let listed = new Map();
  function modelField({id, label = "Model", value = {}, withProfiles = false, onchange = () => {}} = {}) {
    const select = ui.el("select", {id, "aria-label": label});
    const typed = ui.el("input", {"aria-label": "Model name", placeholder: "Model name", maxlength: 300, autocomplete: "off", spellcheck: "false", hidden: true});
    const node = ui.el("div", {class: "field"}, ui.el("span", {"aria-hidden": "true"}, label), select, typed);
    const key = item => item.profile_id ? "p:" + item.profile_id : item.engine ? `m:${item.engine}|${item.model || ""}` : "";
    const read = () => {
      const [kind, rest] = [select.value.slice(0, 1), select.value.slice(2)];
      if (kind === "p") { const saved = modelProfiles.find(item => item.id === rest); return {profile_id: rest, engine: saved?.engine, model: saved?.model || ""}; }
      if (kind === "t") return {engine: rest, model: typed.value.trim()};
      const cut = rest.indexOf("|");
      return kind === "m" ? {engine: rest.slice(0, cut), model: rest.slice(cut + 1)} : {};
    };
    const names = new Map(chatEngines().map(engine => [engine.id, new Set(engine.model ? [engine.model] : [])]));
    if (value.engine && !value.profile_id) (names.get(value.engine) || names.set(value.engine, new Set()).get(value.engine)).add(value.model || "");
    let chosen = Boolean(key(value));
    function draw(wanted) {
      const place = new Map(chatEngines().map((engine, index) => [engine.id, index]));  // those that answer first
      const groups = [...names].sort(([a], [b]) => (place.get(a) ?? 99) - (place.get(b) ?? 99)).map(([engineId, ids]) => {
        const engine = cfg.engines.find(item => item.id === engineId), group = ui.el("optgroup", {label: engineName(engineId) + (engine && !reachable(engine) ? " (not reachable)" : "")});
        const models = ids.size ? [...ids] : [""];
        group.append(...models.map(model => new Option(model || "The loaded model", `m:${engineId}|${model}`)), new Option("Another model name...", "t:" + engineId));
        return group;
      });
      // Two connections can have the same model, so then the entry says which one it is.
      const text = item => [item.name, item.model && item.model !== item.name && `(${item.model})`,
        modelProfiles.some(other => other !== item && other.name === item.name && other.model === item.model) && "on " + engineName(item.engine)].filter(Boolean).join(" ");
      const profileGroup = (label, items) => items.length && ui.el("optgroup", {label}, ...items.map(item => new Option(text(item), "p:" + item.id)));
      if (withProfiles) {
        const own = profileGroup("Model profiles", modelProfiles.filter(item => !item.person)), made = profileGroup("People in your Rooms", modelProfiles.filter(item => item.person));
        if (own) groups.unshift(own);
        if (made) groups.push(made);
      }
      select.replaceChildren(...groups);
      if ([...select.options].some(option => option.value === wanted)) select.value = wanted;
      else if (chatEngines()[0]) select.value = [...select.options].find(option => option.value.startsWith("m:" + chatEngines()[0].id + "|"))?.value ?? "";
    }
    draw(key(value));
    select.onchange = () => {
      chosen = true;
      typed.hidden = !select.value.startsWith("t:");
      if (!typed.hidden) typed.focus();
      onchange(read());
    };
    typed.oninput = () => onchange(read());
    // Right after the page opened it is not known yet which connections answer.
    const known = chatEngines().every(engine => engineStatus[engine.id]) ? Promise.resolve() : new Promise(resolve => {
      document.addEventListener("tqa-engine-status", resolve, {once: true});
      setTimeout(resolve, 4000);
      refreshEngineStatus();
    });
    const ready = known.then(() => Promise.all(chatEngines().filter(engine => reachable(engine) && names.has(engine.id)).map(async engine => {
      if (!listed.has(engine.id)) listed.set(engine.id, api(`/api/engines/${encodeURIComponent(engine.id)}/models`).then(result => (result.data || []).map(model => model.id).filter(Boolean), () => []));
      (await listed.get(engine.id)).forEach(model => names.get(engine.id).add(model));
    }))).then(() => {
      // Another list may have been opened or a choice made while the names came in.
      if (document.activeElement !== select || !select.matches(":open")) draw(chosen ? select.value : "");
      onchange(read());
    });
    return {node, select, read, ready};
  }

  async function refresh() {
    modelProfiles = (await api("/api/profiles")).profiles;
    document.dispatchEvent(new CustomEvent("arena-profiles"));
    return modelProfiles;
  }
  function drawCards() {
    const list = $("#profileCards");
    const card = item => ui.el("article", {class: "card", "data-profile": item.id},
      ui.el("div", {class: "card-head"}, ui.el("h3", {}, item.name), ui.el("span", {class: "sp"}),
        ui.el("button", {icon: "edit", "aria-label": "Edit " + item.name, onclick: () => edit(item)}, "Edit")),
      ui.el("p", {class: "help"}, [item.model || "The loaded model", engineName(item.engine)].join(" on ")),
      ui.el("p", {class: "help"}, [item.default && "Used for new chats with this model", item.params?.system && "Has instructions", item.params?.thinking && "Thinks first",
        item.tools?.length && "Can use: " + item.tools.map(toolName).join(", ")].filter(Boolean).join(". ") || "No own settings"));
    const people = modelProfiles.filter(item => item.person);
    list.replaceChildren(...modelProfiles.filter(item => !item.person).map(card),
      ...(people.length ? [ui.el("details", {class: "fold", id: "peopleProfiles", open: people.length === modelProfiles.length}, ui.el("summary", {}, `People in your Rooms (${people.length})`), ui.el("div", {class: "card-list"}, ...people.map(card)))] : []));
    if (!modelProfiles.length) list.replaceChildren(ui.empty("No profiles yet. Save one to use a model again with the same instructions and options.",
      ui.el("button", {class: "pri", icon: "plus", onclick: () => edit()}, "New profile")));
  }

  // The form. Settings that it does not show, such as creativity, stay as they are.
  function edit(profile = null, saved = () => {}) {
    listed = new Map();
    const params = profile?.params || {};
    const name = ui.el("input", {id: "rpName", maxlength: 80, autocomplete: "off", placeholder: "For example Researcher"});
    const system = ui.el("textarea", {id: "rpSystem", rows: 4, placeholder: "For example: Answer in short sentences. Name your sources."});
    const think = ui.el("input", {type: "checkbox", id: "rpThink"}), budget = ui.el("input", {id: "rpBudget", type: "number", min: 0, step: 1, placeholder: "No limit"});
    const preset = ui.el("input", {type: "checkbox", id: "rpDefault"});
    const thinking = ui.el("div", {class: "stack", hidden: true}, ui.el("label", {class: "check"}, think, "Think before answering"),
      ui.field("Thinking limit in tokens", budget, "", {id: "rpBudgetField"}));
    const noSwitch = ui.el("p", {class: "help", id: "rpNoThink", hidden: true}, "This connection does not say that thinking can be switched, so the model decides itself. To change that: Settings, Connections, Edit, Advanced.");
    const offered = ["web_search", "generate_image", ...(cfg.mcp_servers || []).map(server => "mcp:" + server.id)];
    const tools = ui.el("fieldset", {class: "choices", id: "rpToolsList"}, ui.el("legend", {}, "Tools"), ...offered.map(id => {
      const box = ui.el("input", {type: "checkbox", value: id});
      box.checked = Boolean(profile?.tools?.includes(id));
      return ui.el("label", {class: "check"}, box, toolName(id) + (id === "generate_image" && !imageStatus.ready ? " (needs a picture server)" : ""));
    }));
    const error = ui.el("p", {id: "profileError", class: "field-error", role: "alert", icon: "warn", hidden: true});
    const fail = text => { error.textContent = text; error.hidden = !text; if (text) error.scrollIntoView({block: "nearest"}); };
    let can = false, asked = 0;
    async function capabilities({engine, model}) {
      const turn = ++asked;
      const caps = engine ? await api(`/api/engines/${encodeURIComponent(engine)}/capabilities?model=${encodeURIComponent(model)}`).catch(() => ({})) : {};
      if (turn !== asked) return;
      can = caps.thinking === true;
      thinking.hidden = !can;
      noSwitch.hidden = can || !engine;
    }
    const model = modelField({id: "rpModel", value: profile ? {engine: profile.engine, model: profile.model} : {}, onchange: capabilities});
    think.onchange = () => { $("#rpBudgetField").hidden = !think.checked; };
    name.value = profile?.name || "";
    system.value = params.system || "";
    think.checked = Boolean(params.thinking);
    budget.value = params.thinking_budget ?? "";
    preset.checked = Boolean(profile?.default);
    const save = ui.el("button", {class: "pri", id: "rpSave", type: "submit"}, "Save profile");
    const form = ui.el("form", {class: "stack", method: "dialog"},
      ui.field("Profile name", name), model.node,
      ui.field("Instructions (optional)", system, "The model gets them before every chat."),
      thinking, noSwitch, tools, ui.el("label", {class: "check"}, preset, "Use for new chats with this model"),
      profile && ui.el("p", {class: "help"}, "Changes apply wherever this profile is used."), error,
      ui.el("div", {class: "dialog-actions"}, profile && ui.el("button", {class: "ghost danger start", id: "roomProfileDelete", icon: "trash", onclick: () => remove()}, "Delete"),
        ui.el("button", {id: "rpCancel", onclick: () => box.close()}, "Cancel"), save));
    const box = ui.el("dialog", {id: "profilePage", "aria-labelledby": "profilePageTitle"},
      ui.el("div", {class: "dialog-head"}, ui.el("h2", {id: "profilePageTitle"}, profile ? "Edit " + profile.name : "New profile"), ui.iconButton("close", "Close", () => box.close(), {id: "closeProfilePage"})), form);
    form.onsubmit = event => {
      event.preventDefault();
      fail("");
      if (!name.value.trim()) { fail("Enter a profile name first."); return name.focus(); }
      const chosen = model.read();
      if (!chosen.engine) return fail("Connect a model first.");
      const next = {...params};
      if (can) next.thinking = think.checked; else delete next.thinking;
      if (can && think.checked && budget.value !== "") next.thinking_budget = Number(budget.value); else delete next.thinking_budget;
      if (system.value.trim()) next.system = system.value.trim(); else delete next.system;
      const kept = (profile?.tools || []).filter(id => !offered.includes(id)), picked = $$("input:checked", tools).map(input => input.value);
      ui.busy(save, "Saving...", async () => {
        try {
          const result = await api(profile ? "/api/profiles/" + encodeURIComponent(profile.id) : "/api/profiles", {method: profile ? "PUT" : "POST",
            body: JSON.stringify({...chosen, name: name.value.trim(), params: next, tools: [...kept, ...picked], default: preset.checked})});
          await refresh();
          box.close();
          notice(result.name + " is saved.");
          saved(result);
        } catch (problem) { fail(problem.message); }
      });
    };
    async function remove() {
      fail("");
      try {
        const rooms = (await api("/api/rooms")).rooms.filter(room => room.participants.some(person => person.profile_id === profile.id));
        if (rooms.length) return fail(`This profile is used by ${rooms.length} ${rooms.length === 1 ? "Room" : "Rooms"}: ${rooms.slice(0, 3).map(arenaShell.roomTitle).join(", ")}. Give those people another model first.`);
        if (!await ui.confirm({title: "Delete this profile?", text: profile.name + " is deleted. Your chats stay.", action: "Delete profile"})) return;
        await api("/api/profiles/" + encodeURIComponent(profile.id), {method: "DELETE"});
        await refresh();
        box.close();
        notice("Profile deleted.");
      } catch (problem) { fail(problem.message); }
    }
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
    $("#rpBudgetField").hidden = !think.checked;
    name.focus();
  }
  $("#openProfiles").onclick = () => edit();
  document.addEventListener("arena-profiles", drawCards);
  return {modelField, edit, refresh, drawCards, engineName, toolName, callName, chatEngines, forget: () => { listed = new Map(); }};
})();
