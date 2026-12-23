// Two features with a page of their own under Add-ins: prompts on a timer, and Python in a sealed container.
"use strict";
window.schedules = (() => {
  const el = ui.el, page = $("#schedulesPage");
  const WORDS = {idle: ["ready", "Waiting"], running: ["checking", "Running"], completed: ["ready", "Last run worked"], failed: ["down", "Last run failed"], interrupted: ["setup", "Last run was stopped"]};
  let timer;
  const every = minutes => minutes % 1440 === 0 ? [minutes / 1440, "day"] : minutes % 60 === 0 ? [minutes / 60, "hour"] : [minutes, "minute"];
  const everyText = minutes => { const [count, unit] = every(minutes); return count === 1 ? `Every ${unit}` : `Every ${count} ${unit}s`; };
  const fields = item => Object.fromEntries(["name", "engine_id", "model", "prompt", "interval_minutes", "max_tokens", "enabled", "collection_ids"].map(key => [key, item[key]]));
  const save = (item, change) => api("/api/schedules/" + item.id, {method: "PUT", body: JSON.stringify({...fields(item), ...change})});

  function card(item, last) {
    const running = item.status === "running", call = path => post(`/api/schedules/${item.id}/${path}`, {});
    const status = running ? WORDS.running : !item.enabled ? ["off", "Paused"] : WORDS[item.status] || WORDS.idle;
    const toggle = el("input", {type: "checkbox", role: "switch", class: "switch", "aria-label": item.name, disabled: running, onchange: () => action(async () => {
      try { await save(item, {enabled: toggle.checked}); } finally { await show(); }
    })});
    toggle.checked = item.enabled;
    const now = el("button", {icon: "play", onclick: () => action(async () => { await ui.busy(now, "Starting...", () => call("run")); await show(); })}, "Run now");
    const more = ui.iconButton("more", "More for " + item.name);
    ui.menu(more, () => [{label: "Edit", icon: "edit", disabled: running, run: () => edit(item)}, "line", {label: "Delete", icon: "trash", danger: true, run: () => action(async () => {
      if (!await ui.confirm({title: `Delete ${item.name}?`, text: "The chats it made stay in All chats.", action: "Delete schedule"})) return;
      await api("/api/schedules/" + item.id, {method: "DELETE"});
      await show();
    })}], {align: "end"});
    return el("article", {class: "card addin", "aria-label": item.name}, el("div", {class: "card-head"}, el("h3", {}, item.name), el("span", {class: "sp"}), el("span", {class: "status", "data-state": status[0]}, status[1]), toggle),
      el("p", {class: "clip"}, item.prompt),
      el("p", {class: "help"}, `${everyText(item.interval_minutes)}, with ${item.model} on ${window.profiles.engineName(item.engine_id)}. At most ${item.max_tokens} tokens for each answer.`),
      item.enabled && !running && el("p", {class: "help"}, "Next run: " + new Date(item.next_run * 1000).toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit"})),
      item.error && el("p", {class: "field-error", icon: "warn"}, item.error),
      el("div", {class: "row addin-actions"}, running ? el("button", {icon: "stop", onclick: () => action(async () => { await call("stop"); await show(); })}, "Stop") : now,
        last && el("button", {onclick: () => action(() => openResult(last))}, "Open the last result"), el("span", {class: "sp"}), more));
  }
  async function openResult(result) { arenaShell.go("chat"); await openSession(result.session_id); }
  function edit(item = null) {
    const name = el("input", {id: "jobName", maxlength: 100, autocomplete: "off", placeholder: "For example Morning summary"}), prompt = el("textarea", {id: "jobPrompt", rows: 4, maxlength: 12000});
    const count = el("input", {id: "jobEvery", type: "number", min: 1, step: 1}), unit = el("select", {"aria-label": "Unit"}, new Option("minutes", 1), new Option("hours", 60), new Option("days", 1440));
    const budget = el("input", {id: "jobTokens", type: "number", min: 1, max: 4096}), enabled = el("input", {type: "checkbox", id: "jobOn"});
    const model = window.profiles.modelField({id: "jobModel", value: item ? {engine: item.engine_id, model: item.model} : {}});
    const [amount, word] = every(item?.interval_minutes ?? 1440);
    [name.value, prompt.value, count.value, unit.value, budget.value, enabled.checked] = [item?.name || "", item?.prompt || "", amount, {minute: 1, hour: 60, day: 1440}[word], item?.max_tokens ?? 512, item ? item.enabled : false];
    const error = el("p", {class: "field-error", role: "alert", icon: "warn", hidden: true}), fail = (text, field) => { error.textContent = text; error.hidden = !text; field?.focus(); };
    const go = el("button", {class: "pri", type: "submit"}, item ? "Save" : "Create schedule");
    const form = el("form", {class: "stack", method: "dialog"}, ui.field("Name", name), model.node, ui.field("Prompt", prompt),
      el("div", {class: "field"}, el("label", {for: "jobEvery"}, "Repeat every"), el("div", {class: "row every"}, count, unit), el("small", {class: "help"}, "From 5 minutes to 7 days.")),
      ui.field("Longest answer in tokens", budget), el("label", {class: "check"}, enabled, "Run it on this timer"),
      el("p", {class: "help"}, "It runs only while tqArena is running and unlocked. A hosted model can cost money each time. A run that failed is not repeated by itself."), error,
      el("div", {class: "dialog-actions"}, el("button", {onclick: () => box.close()}, "Cancel"), go));
    form.onsubmit = event => {
      event.preventDefault();
      fail("");
      const chosen = model.read(), minutes = Number(count.value) * Number(unit.value);
      if (!name.value.trim()) return fail("Enter a name first.", name);
      if (!chosen.engine || !chosen.model) return fail("Choose a model by its name.", model.select);
      if (!prompt.value.trim()) return fail("Enter a prompt first.", prompt);
      if (!Number.isInteger(minutes) || minutes < 5 || minutes > 10080) return fail("Repeat from every 5 minutes to every 7 days.", count);
      return ui.busy(go, "Saving...", async () => {
        const value = {name: name.value, engine_id: chosen.engine, model: chosen.model, prompt: prompt.value, interval_minutes: minutes, max_tokens: Number(budget.value), enabled: enabled.checked, collection_ids: item?.collection_ids || []};
        try {
          if (item) await save(item, value); else await post("/api/schedules", value);
          box.close();
          await show();
          window.addins.look();
        } catch (problem) { fail(problem.message); }
      });
    };
    const box = window.addins.dialog("scheduleDialog", item ? "Edit " + item.name : "New schedule", [form]);
    name.focus();
  }
  async function show() {
    clearTimeout(timer);
    const {items, notifications} = await api("/api/schedules");
    const locked = !window.arenaAccount?.authenticated && el("div", {class: "note"}, el("b", {}, "Timers need a password."), el("p", {}, "You can prepare schedules now. They run once this tqArena has a password."),
      el("button", {icon: "lock", onclick: () => $("#vaultControl").click()}, "Set a password"));
    const head = el("div", {class: "section-head"}, el("p", {class: "help grow"}, "A prompt that is sent again and again. Every run makes a chat that you can read later."),
      el("button", {class: "pri", icon: "plus", onclick: () => edit()}, "New schedule"));
    const results = notifications.length > 0 && el("section", {class: "card", "aria-label": "Recent results"}, el("h3", {}, "Recent results"), ...notifications.map(note => el("div", {class: "list-row"},
      el("div", {class: "grow"}, el("b", {}, note.name), el("small", {class: "help"}, new Date(note.created * 1000).toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit"}))),
      el("span", {class: "status", "data-state": note.status === "completed" ? "ready" : "down"}, note.status === "completed" ? "Done" : note.status === "failed" ? "Failed" : "Stopped"),
      el("button", {class: "ghost", onclick: () => action(() => openResult(note))}, "Open"))));
    page.replaceChildren(...[locked, head, items.length ? el("div", {class: "card-list"}, ...items.map(item => card(item, notifications.find(note => note.schedule_id === item.id))))
      : ui.empty("No schedules yet."), results].filter(Boolean));
    if (items.some(item => item.status === "running")) timer = setTimeout(() => { if (page.checkVisibility() && !document.querySelector(".menu:popover-open")) action(show); }, 2500);
  }
  return {show};
})();

window.sandbox = (() => {
  const el = ui.el, page = $("#pythonPage");
  async function show() {
    if (page.childElementCount) return;  // the code that was typed stays
    const {python} = await api("/api/media/capabilities");
    if (!python) {
      const again = el("button", {icon: "retry", onclick: () => ui.busy(again, "Checking...", async () => { page.replaceChildren(); await show(); })}, "Check again");
      return page.replaceChildren(el("section", {class: "card"}, el("div", {class: "card-head"}, el("h3", {}, "Not set up yet"), el("span", {class: "sp"}), el("span", {class: "status", "data-state": "setup"}, "Needs setup")),
        el("p", {}, "Python runs in a sealed container, so tqArena needs Docker and an image that you trust."),
        el("ol", {class: "steps"}, el("li", {}, "Install Docker on the computer that runs tqArena."), el("li", {}, "Load an image with Python, for example ", el("code", {}, "docker pull python:3.13-slim"), "."),
          el("li", {}, "Start tqArena with ", el("code", {}, "TQ_ARENA_CODE_IMAGE=python:3.13-slim"), ". tqArena never downloads an image by itself.")), el("div", {class: "row"}, again)));
    }
    const code = el("textarea", {id: "sandboxCode", class: "code-field", rows: 10, spellcheck: "false"}), output = el("pre", {class: "output", "aria-label": "Python output", role: "status", hidden: true});
    code.value = "print(sum(range(10)))";
    const run = el("button", {class: "pri", icon: "play", onclick: () => ui.busy(run, "Running...", async () => {
      output.hidden = false;
      try {
        const result = await post("/api/code/executions", {code: code.value});
        output.textContent = (result.output || "No output.") + (result.exit_code ? `\nIt ended with an error (code ${result.exit_code}).` : "");
      } catch (error) { output.textContent = error.message; }
    })}, "Run");
    page.replaceChildren(el("section", {class: "card"}, ui.field("Python code", code, "No network and no files of yours. It stops after 20 seconds."), el("div", {class: "row"}, run), output));
  }
  return {show};
})();
