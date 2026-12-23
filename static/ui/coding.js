// Coding tools (Add-ins, Coding tools): Pi and OpenCode use the models here with a key, and their sessions can be followed in a
// side panel. window.coding.show() fills the page; window.openArenaClient(id) opens one session.
"use strict";
window.coding = (() => {
  const el = ui.el, byId = $, page = $("#codingPage");
  let config, moderator, saved = [];
  const line = (id, props = {}) => el("p", {id, class: "stat", role: "status", ...props});
  const say = (id, text, ok = true) => { const node = byId("#" + id); node.className = "stat " + (ok ? "ok" : "bad"); node.textContent = text; };
  // Shows the work on the button and the outcome beside it.
  const work = (button, label, status, run) => ui.busy(button, label, async () => {
    try { say(status, await run() || ""); } catch (error) { say(status, error.message, false); }
  });

  // The server keeps keys and who may use the models only behind a password.
  const needsPassword = async () => { if (!await window.arenaEnsureCredentials()) throw new Error("Set a password first. Without one, anybody on your network could use this."); };

  /* Which models, how much, and the keys */
  function access() {
    const enabled = el("input", {type: "checkbox", id: "providerEnabled"}), main = el("select", {id: "providerDefault"});
    const tokens = el("input", {id: "providerTokens", type: "number", min: 1, max: 16000}), context = el("input", {id: "providerContext", type: "number", min: 1024, max: 262144});
    enabled.checked = config.enabled;
    [tokens.value, context.value] = [config.max_tokens, config.context_limit];
    const list = el("fieldset", {class: "choices", id: "providerProfiles"}, el("legend", {}, "Models they may use"), ...saved.map(profile => {
      const check = el("input", {type: "checkbox", class: "provider-profile", value: profile.id, onchange: writers});
      check.checked = config.profile_ids.includes(profile.id);
      const probe = el("button", {class: "ghost", onclick: () => work(probe, "Checking...", "providerError", async () => {
        await post(`/api/provider/profiles/${profile.id}/verify-tools`, {});
        return `${profile.name} can use tools.`;
      })}, "Check tools");
      return el("div", {class: "row choice-row"}, el("label", {class: "check"}, check, profile.name + (profile.model && profile.model !== profile.name ? ` (${profile.model})` : "")), probe);
    }));
    if (!saved.length) list.append(el("div", {class: "row"}, el("span", {class: "help"}, "You have no model profile yet. Coding tools use profiles."), el("button", {icon: "plus", onclick: () => window.profiles.edit(null, show)}, "New profile")));
    function writers() {
      const before = main.value || config.default_profile_id, chosen = $$("input:checked", list).map(input => input.value);
      main.replaceChildren(...saved.filter(profile => chosen.includes(profile.id)).map(profile => new Option(profile.name, profile.id)));
      if (chosen.includes(before)) main.value = before;
      mainField.hidden = chosen.length < 2;
    }
    const mainField = ui.field("Writes the final answer", main, "tqArena can let one model draft, another review, and this one write the answer.");
    writers();
    const save = el("button", {class: "pri", id: "providerSave", onclick: () => {
      const chosen = $$("input:checked", list).map(input => input.value);
      if (enabled.checked && !chosen.length) return say("providerError", "Choose at least one model first.", false);
      return work(save, "Saving...", "providerError", async () => {
        await needsPassword();
        config = await api("/api/provider/config", {method: "PUT", body: JSON.stringify({...config, enabled: enabled.checked, profile_ids: chosen,
          default_profile_id: main.value || chosen[0] || "", max_tokens: Number(tokens.value), context_limit: Number(context.value)})});
        await drawExport();
        return "Saved.";
      });
    }}, "Save");
    return el("section", {class: "card", "aria-label": "Access"}, el("h3", {}, "Use your models in a coding tool"),
      el("p", {class: "help"}, "The tool asks tqArena for answers. It runs its own commands and asks you there before it changes files."),
      el("label", {class: "check"}, enabled, "Coding tools may use my models"), list, mainField,
      el("details", {class: "fold"}, el("summary", {}, "Limits"), el("div", {class: "stack"},
        ui.field("Longest answer in tokens", tokens), ui.field("Longest request in bytes", context, "Counted carefully, so that a request always fits the model."))),
      el("div", {class: "row"}, save, line("providerError")));
  }
  async function drawKeys() {
    const {keys} = await api("/api/provider/keys"), can = {infer: "Use models", connector: "Show sessions"};
    byId("#providerKeys").replaceChildren(...keys.map(key => el("div", {class: "list-row"}, el("div", {class: "grow"}, el("b", {}, key.name),
      el("small", {class: "help"}, key.scopes.map(scope => can[scope] || scope).join(", "))),
      key.revoked ? el("span", {class: "status", "data-state": "off"}, "Removed")
        : el("button", {class: "ghost danger", icon: "trash", "aria-label": "Remove key " + key.name, onclick: () => action(async () => {
          if (!await ui.confirm({title: `Remove the key ${key.name}?`, text: "The coding tool that uses it stops working at once.", action: "Remove key"})) return;
          await api("/api/provider/keys/" + key.id, {method: "DELETE"});
          await drawKeys();
          window.addins.look();
        })}, "Remove"))));
  }
  function keyCard() {
    const name = el("input", {id: "providerKeyName", maxlength: 80, autocomplete: "off", placeholder: "For example OpenCode on my laptop"});
    const infer = el("input", {id: "providerKeyInfer", type: "checkbox"}), connector = el("input", {id: "providerKeyConnector", type: "checkbox"});
    infer.checked = true;
    const make = el("button", {id: "providerKeyCreate", class: "pri", icon: "plus", onclick: () => {
      const scopes = [infer.checked && "infer", connector.checked && "connector"].filter(Boolean);
      if (!name.value.trim()) { say("keyStatus", "Enter a name for the key first.", false); return name.focus(); }
      if (!scopes.length) return say("keyStatus", "Choose what the key may do.", false);
      return work(make, "Making...", "keyStatus", async () => {
        await needsPassword();
        const made = await post("/api/provider/keys", {name: name.value, scopes});
        const copy = el("button", {icon: "copy", onclick: () => action(async () => { await copyText(made.key); copy.lastChild.textContent = "Copied"; })}, el("span", {}, "Copy"));
        byId("#providerNewKey").replaceChildren(el("b", {}, "Copy this key now. It is not shown again."), el("div", {class: "command"}, el("code", {}, made.key), copy));
        byId("#providerNewKey").hidden = false;
        name.value = "";
        await drawKeys();
        window.addins.look();
      });
    }}, "Make a key");
    return el("section", {class: "card", "aria-label": "Keys"}, el("h3", {}, "Keys"), el("p", {class: "help"}, "One key per coding tool, so you can remove one without the others. Between two computers use https or an SSH tunnel."),
      el("div", {id: "providerKeys"}), el("div", {id: "providerNewKey", class: "note", role: "status", hidden: true}),
      ui.field("Name of the new key", name), el("div", {class: "row"}, el("label", {class: "check"}, infer, "Use models"), el("label", {class: "check"}, connector, "Show its sessions here")),
      el("div", {class: "row"}, make, line("keyStatus")));
  }
  function setupCard() {
    const block = (id, title) => {
      const copy = el("button", {icon: "copy", onclick: () => action(async () => { await copyText(byId("#" + id).textContent); copy.lastChild.textContent = "Copied"; })}, el("span", {}, "Copy"));
      return el("details", {class: "fold"}, el("summary", {}, title), el("div", {class: "command tall"}, el("pre", {id}), copy));
    };
    return el("section", {class: "card", "aria-label": "Set up the coding tool"}, el("h3", {}, "Set up the coding tool"),
      el("p", {class: "help"}, "Put your key in the environment variable TQ_ARENA_API_KEY on the computer with the coding tool, and add this to its settings."),
      block("providerExportOpencode", "OpenCode settings"), block("providerExportPi", "Pi settings"),
      el("p", {class: "help"}, "To follow OpenCode sessions here, it also needs a small plugin and a key with \"Show its sessions here\"."),
      el("div", {class: "row"}, el("a", {class: "button", "data-icon": "download", href: "/api/provider/opencode-plugin", download: ""}, "Download the OpenCode plugin"),
        el("button", {id: "clientsOpen", icon: "code", onclick: () => openClients().catch(fail)}, "Coding sessions")));
  }
  async function drawExport() {
    const value = await api("/api/provider/export");
    byId("#providerExportOpencode").textContent = JSON.stringify(value.opencode, null, 2);
    byId("#providerExportPi").textContent = JSON.stringify(value.pi, null, 2);
  }
  function moderatorCard() {
    const backend = el("select", {id: "moderatorBackend"}, new Option("Simple rules on this computer", "rules"), new Option("A local model", "openai"), new Option("Jev, a hosted service", "jev"));
    const profile = el("select", {id: "moderatorProfile"}, ...saved.map(item => new Option(item.name, item.id)));
    const ref = el("input", {id: "moderatorRef", placeholder: "TYPESAFE_API_KEY", autocomplete: "off", spellcheck: "false"});
    backend.value = moderator.backend;
    profile.value = moderator.profile_id;
    ref.value = moderator.credential_ref?.env || "";
    const profileField = ui.field("Model", profile), refField = ui.field("Environment variable with the Jev key", ref, "Sends who is in the Room and what was asked last to TypeSafe. This can cost money.");
    backend.onchange = () => { profileField.hidden = backend.value !== "openai"; refField.hidden = backend.value !== "jev"; };
    backend.onchange();
    const save = el("button", {id: "moderatorSave", onclick: () => work(save, "Saving...", "moderatorStatus", async () => {
      await needsPassword();
      moderator = await api("/api/moderator", {method: "PUT", body: JSON.stringify({backend: backend.value, profile_id: profile.value, credential_ref: ref.value.trim() ? {env: ref.value.trim()} : null, model: "jev-latest"})});
      return "Saved.";
    })}, "Save");
    return el("section", {class: "card", "aria-label": "Who chooses the next speaker"}, el("h3", {}, "Who chooses the next speaker"),
      el("p", {class: "help"}, "For Rooms and for coding tools when several models work together. It only chooses who answers next. When it fails, the rules decide."),
      ui.field("Chosen by", backend), profileField, refField, el("div", {class: "row"}, save, line("moderatorStatus")));
  }
  async function show() {
    await window.arenaAuthReady;
    [config, moderator, {profiles: saved}] = await Promise.all([api("/api/provider/config"), api("/api/moderator"), api("/api/profiles")]);
    const locked = !window.arenaAccount?.authenticated && el("div", {class: "note"}, el("b", {}, "Set a password first."),
      el("p", {}, "Coding tools reach your models from outside this page, so tqArena needs a password before it makes keys."), el("button", {class: "pri", icon: "lock", onclick: () => $("#vaultControl").click()}, "Set a password"));
    page.replaceChildren(...[locked, access(), keyCard(), setupCard(), moderatorCard()].filter(Boolean));
    await Promise.all([drawKeys(), drawExport()]);
  }

  /* Sessions of coding tools. The panel shows one session and sends follow-ups; the tool itself runs and approves everything. */
  const panel = $("#clientPanel"), select = $("#clientSession"), followup = $("#clientFollowup"), ID = /^[a-f0-9]{64}$/;
  const STATES = {idle: ["ready", "Ready"], busy: ["checking", "Working"], retry: ["checking", "Trying again"], permission: ["setup", "Needs your approval in the coding tool"]};
  let timer = null, seen = "", changesSeen = "", loading = false, pinned = "", generation = 0, sending = false;
  const fail = error => { $("#clientError").textContent = error?.message || ""; $("#clientError").hidden = !error; };
  const guarded = run => async (...args) => { fail(); try { await run(...args); } catch (error) { fail(error); } };
  const lock = off => { $("#clientSend").disabled = $("#clientStop").disabled = off; };
  const state = (kind, text) => { $("#clientState").dataset.state = kind; $("#clientState").textContent = text; };

  function drawChanges(session) {
    const next = JSON.stringify([session.id, session.changes]);
    if (next === changesSeen) return;
    changesSeen = next;
    const files = session.changes || [];
    $("#clientChangeFiles").replaceChildren(...(files.length ? files.map(({path, patch}) => el("details", {class: "fold"}, el("summary", {}, path), el("pre", {}, patch)))
      : [el("p", {class: "help"}, session.changes ? "No changed files yet." : "Switch on diff sharing in OpenCode to see changed files here.")]));
    $("#clientChanges").hidden = false;
  }
  function message(role, content, label) {
    const body = el("div", {class: "md"});
    renderMd(body, content);
    return el("details", {class: "client-msg", "data-role": role, open: !$("#clientCompact").checked},
      el("summary", {}, el("b", {}, label), " " + content.replace(/\s+/g, " ").slice(0, 110)), body);
  }
  async function refresh() {
    if (loading || !panel.open) return;
    const id = select.value, turn = generation, current = () => panel.open && turn === generation && id === select.value;
    if (!id) { state("off", "No coding tool is connected. Set one up under Add-ins, Coding tools."); return lock(true); }
    loading = true;
    try {
      const session = await api("/api/client-sessions/" + id);
      if (!current()) return;
      if (pinned) select.options[0].textContent = session.title;
      const [kind, word] = session.connected ? STATES[session.status] || ["ready", session.status] : ["down", "Not connected"];
      state(kind, word);
      $("#clientWhere").textContent = [session.host, session.project, "changed " + new Date(session.updated * 1000).toLocaleTimeString()].filter(Boolean).join(", ");
      lock(!session.connected || sending);
      drawChanges(session);
      const now = JSON.stringify([id, session.messages, session.arena_traces]);
      if (now !== seen) {
        seen = now;
        $("#clientThread").replaceChildren(...session.messages.map(item => message(item.role, item.content, {user: "You", assistant: "Model"}[item.role] || item.role)));
        const steps = session.arena_traces.flatMap(trace => trace.events.filter(event => event.type === "expert_done" || event.type === "moderator")
          .map(event => message("assistant", event.content || JSON.stringify(event, null, 2), {draft: "Draft", review: "Review", final: "Answer"}[event.phase] || event.phase || "Next speaker")));
        $("#clientTraces").replaceChildren(...steps);
        $("#clientSteps").hidden = !steps.length;
      }
      $("#clientCommands").replaceChildren(...session.commands.slice(0, 5).map(command =>
        el("p", {class: "help"}, `${command.action}: ${command.status}${command.detail ? ", " + command.detail : ""}`)));
    } catch (error) {
      if (!current()) return;
      lock(true);
      state("down", "This session is not available");
      throw error;
    } finally { loading = false; }
  }
  function clear() {
    seen = changesSeen = "";
    $("#clientChanges").hidden = $("#clientSteps").hidden = true;
    $("#clientChanges").open = false;
    $("#clientWhere").textContent = "";
    for (const id of ["clientThread", "clientTraces", "clientCommands", "clientChangeFiles"]) $("#" + id).replaceChildren();
    lock(true);
  }
  async function list() {
    const turn = generation, before = select.value;
    clear();
    if (pinned) select.replaceChildren(new Option("OpenCode session", pinned));
    else {
      const {sessions} = await api("/api/client-sessions");
      if (!panel.open || turn !== generation) return;
      select.replaceChildren(...sessions.map(session => new Option(`${session.title} (${session.connected ? session.host : "not connected"})`, session.id)));
      if (sessions.some(session => session.id === before)) select.value = before;
    }
    if (select.value !== before) followup.value = "";
    await refresh();
  }
  async function openClients(session = "", fromTask = false) {
    await window.arenaAuthReady;
    if (panel.open) return;
    pinned = session;
    generation++;
    $("#clientTitle").textContent = fromTask ? "Coding session of this task" : pinned ? "Coding session" : "Coding sessions";
    select.disabled = Boolean(pinned);
    select.replaceChildren();
    followup.value = "";
    fail();
    clear();
    state("checking", "Loading");
    panel.showModal();
    timer = setInterval(() => { if (panel.open) guarded(refresh)(); }, 1500);
    await list();
    if (pinned && panel.open && !$("#clientSend").disabled) followup.focus();
  }
  $("#clientsClose").onclick = () => panel.close();
  panel.addEventListener("close", () => { clearInterval(timer); timer = null; generation++; });
  $("#clientsRefresh").onclick = guarded(list);
  select.onchange = guarded(async () => { followup.value = ""; clear(); await refresh(); });
  $("#clientCompact").onchange = () => { for (const item of $$("#clientThread > details")) item.open = !$("#clientCompact").checked; };
  for (const act of ["Send", "Stop"]) $("#client" + act).onclick = guarded(async () => {
    const id = select.value;
    if (!ID.test(id) || sending || (pinned && pinned !== id)) return;
    if (act === "Send" && !followup.value.trim()) { followup.focus(); throw new Error("Enter a message first."); }
    const turn = generation;
    sending = true;
    lock(true);
    try {
      await post(`/api/client-sessions/${id}/commands`, {action: act.toLowerCase(), text: act === "Send" ? followup.value : ""});
      if (act === "Send" && turn === generation && select.value === id) followup.value = "";
    } finally { sending = false; await refresh(); }
  });
  const openLinked = session => guarded(() => openClients(session, true))();
  window.openArenaClient = session => { if (ID.test(session)) return guarded(() => openClients(session))(); };
  addEventListener("message", event => {
    if (event.origin !== location.origin || event.source !== $("#loomFrame").contentWindow || $("#loomView").hidden ||
        event.data?.type !== "arena-task-client" || typeof event.data.session !== "string" || !ID.test(event.data.session)) return;
    void openLinked(event.data.session);
  });
  const entry = new URL(location.href), linked = entry.searchParams.get("client_session");
  if (linked && ID.test(linked)) {
    entry.searchParams.delete("client_session");
    history.replaceState(null, "", entry);
    void openLinked(linked);
  }
  return {show};
})();
