// The Add-ins place (?view=addins): the tools a model may use, your own tool servers, and the features that add buttons.
// The switches here are for all of tqArena; which chat uses a tool is chosen with + in that chat.
// Every card saves its own entry at once with changeConfig. A program on this computer starts only after the exact command
// was shown and approved in the form below.
"use strict";
window.addins = (() => {
  const SEARCH = {duckduckgo: "DuckDuckGo", searxng: "SearXNG", tavily: "Tavily", mock: "the test search"};
  const el = ui.el;
  const starting = new Map();  // id of a tool server -> the word shown while it starts
  let examples = [], facts = {}, section = "";
  const visible = () => arenaShell.place === "addins" && !section;

  /* Cards. A card is built again only when what it shows has changed, so the focus, an open part and a running test survive. */
  function card({name, status, control, about, may, error, extra, actions = [], menu}) {
    const more = menu && ui.iconButton("more", "More for " + name, undefined, {"data-act": "more"});
    if (more) ui.menu(more, menu, {align: "end"});
    return el("article", {class: "card addin", "aria-label": name},
      el("div", {class: "card-head"}, el("h3", {}, name), el("span", {class: "sp"}),
        status && el("span", {class: "status", "data-state": status[0]}, status[1]), control),
      el("p", {}, about), may && el("p", {class: "help"}, may), error, extra,
      (more || actions.some(Boolean)) && el("div", {class: "row addin-actions"}, ...actions, el("span", {class: "stat", role: "status"}), more));
  }
  function place(list, specs) {
    const known = new Map([...list.children].map(node => [node.dataset.addin, node]));
    const nodes = specs.map(({id, key, make}) => {
      const now = JSON.stringify(key), old = known.get(id);
      if (old?.dataset.key === now) return old;
      const node = make(), focus = old?.contains(document.activeElement) ? document.activeElement.dataset.act : "";
      node.dataset.addin = id;
      node.dataset.key = now;
      if (old) {
        const before = [...old.querySelectorAll("details")].map(part => part.open);
        node.querySelectorAll("details").forEach((part, index) => { part.open = Boolean(before[index]); });
        old.replaceWith(node);
        if (focus) node.querySelector(`[data-act="${focus}"]`)?.focus();
      }
      return node;
    });
    if (nodes.length !== list.children.length || nodes.some((node, index) => list.children[index] !== node)) list.replaceChildren(...nodes);
  }
  const say = (button, text, ok = true) => {
    const line = button.closest(".addin").querySelector(".stat");
    line.className = "stat " + (ok ? "ok" : "bad");
    line.textContent = text;
  };
  function testButton(work) {
    const button = el("button", {"data-act": "test", onclick: () => ui.busy(button, "Testing...", async () => {
      try { say(button, await work()); } catch (error) { if (button.isConnected) say(button, error.message, false); else notice(error.message, true); }
    })}, "Test");
    return button;
  }
  function offerSwitch(id, name) {
    const toggle = el("input", {type: "checkbox", role: "switch", class: "switch", "data-act": "switch", "aria-label": name, onchange: async () => {
      const on = toggle.checked;
      toggle.disabled = true;
      try { await changeConfig(next => { next.tools_off = [...(next.tools_off || []).filter(item => item !== id), ...(on ? [] : [id])]; }); }
      catch (error) { toggle.checked = !on; notice(error.message, true); }
      toggle.disabled = false;
      toggle.focus();
      renderToolMenu();
      draw();
    }});
    toggle.checked = toolOn(id);
    return toggle;
  }

  /* Tools for models */
  function searchState() {
    const search = cfg.web_search || {}, provider = search.provider || "duckduckgo";
    const missing = (provider === "searxng" && !search.url) || (provider === "tavily" && !search.api_key_configured);
    return {provider, missing};
  }
  function toolCards() {
    const {provider, missing} = searchState(), picture = imageStatus.ready;
    const state = (id, status) => toolOn(id) ? status : ["off", "Off"];
    const builtIn = (id, name, about, may) => ({id, key: [toolOn(id)], make: () => card({name, status: state(id, ["ready", "Built in"]), control: offerSwitch(id, name), about, may})});
    return [
      {id: "web_search", key: [provider, missing, toolOn("web_search")], make: () => card({
        name: "Web search", status: state("web_search", missing ? ["setup", "Needs setup"] : ["ready", "Ready"]), control: offerSwitch("web_search", "Web search"),
        about: "Looks things up on the web while a model answers.", may: `Sends the search words to ${SEARCH[provider]}.`,
        actions: [testButton(async () => {
          const found = await post("/api/tools/web-search/test", {query: "three.js documentation"});
          return `Search works: ${found.results.length} ${found.results.length === 1 ? "result" : "results"}.`;
        }), el("button", {id: "wsSetup", "data-act": "setup", onclick: searchDialog}, missing ? "Set up" : "Change")]})},
      builtIn("web_extract", "Read web pages", "Opens a page and gives its text to the model.", "Opens public web pages that the model names. Links in your own messages are always read, as attachments."),
      {id: "generate_image", key: [imageStatus, cfg.image_server, toolOn("generate_image")], make: () => {
        const node = card({name: "Pictures",
          status: state("generate_image", picture ? ["ready", "Ready"] : imageStatus.checking ? ["checking", "Checking"] : cfg.image_server ? ["down", "Not reachable"] : ["setup", "Needs setup"]),
          control: offerSwitch("generate_image", "Pictures"),
          about: "Ask for a picture in any chat, and it is drawn on your own computer.",
          may: picture ? `Sends the picture text to ${imageStatus.address}.` : cfg.image_server ? imageStatus.message : "Needs a tqLLM server with an image model.",
          actions: [testButton(async () => {
            await refreshImageStatus();
            const now = imageStatus;
            queueMicrotask(draw);
            if (!now.ready) throw new Error(now.message || "No picture server answers.");
            return now.message;
          }), el("button", {id: "imgSetup", "data-act": "setup", icon: "picture", onclick: () => pictures.setup()}, picture || cfg.image_server ? "Change" : "Set up pictures")]});
        $(".status", node).id = "pictureStatus";
        return node;
      }},
      builtIn("todo", "Checklist", "Keeps a list of steps while a model works on something longer.", "Reads and writes this chat only."),
      builtIn("memory", "Earlier messages", "Looks back in a long chat for what was said before.", "Reads this chat only."),
      builtIn("folder", "Project folder", "Lets a model work in one folder on this computer. Each chat has its own folder.",
        "Reads the files in it. Where you allow it, it also changes files and runs commands with your user rights."),
    ];
  }
  function searchDialog() {
    const search = cfg.web_search || {};
    const provider = el("select", {id: "search-provider"}, ...[["duckduckgo", "DuckDuckGo (no key)"], ["searxng", "SearXNG (your own server)"], ["tavily", "Tavily (needs a key)"], ...(cfg.test_mode ? [["mock", "Test search"]] : [])]
      .map(([value, label]) => new Option(label, value)));
    const url = el("input", {id: "search-url", autocomplete: "off", spellcheck: "false", placeholder: "http://127.0.0.1:8888"});
    const key = el("input", {id: "search-key", type: "password", autocomplete: "off", placeholder: search.api_key_configured ? "Saved. Type here to replace it" : ""});
    provider.value = search.provider || "duckduckgo";
    url.value = search.url || "";
    const urlField = ui.field("Address", url, "Where your SearXNG server answers."), keyField = ui.field("API key", key, "Kept on this computer. It is not shown again.");
    const line = el("span", {class: "stat", role: "status"}), show = () => { urlField.hidden = provider.value !== "searxng"; keyField.hidden = provider.value !== "tavily"; };
    const draft = () => ({...search, provider: provider.value, url: url.value.trim(), ...(key.value ? {api_key: key.value} : {})});
    provider.onchange = () => { line.textContent = ""; show(); };
    show();
    const tell = (text, ok) => { line.className = "stat " + (ok ? "ok" : "bad"); line.textContent = text; };
    const test = el("button", {id: "wsTest", onclick: () => ui.busy(test, "Testing...", async () => {
      try { await post("/api/tools/web-search/test", {query: "three.js documentation", config: draft()}); tell("Search works.", true); } catch (error) { tell(error.message, false); }
    })}, "Test");
    const clear = search.api_key_configured && el("button", {class: "ghost danger start", onclick: () => save({clear_api_key: true, api_key: ""}, clear)}, "Forget the key");
    const use = el("button", {id: "wsSave", class: "pri", onclick: () => {
      if (provider.value === "searxng" && !url.value.trim()) { tell("Enter the address of your SearXNG server first.", false); return url.focus(); }
      if (provider.value === "tavily" && !key.value && !search.api_key_configured) { tell("Enter your Tavily key first.", false); return key.focus(); }
      save({}, use);
    }}, "Save");
    function save(change, button) {
      return ui.busy(button, "Saving...", async () => {
        try {
          if (key.value && !change.clear_api_key && !await window.arenaEnsureCredentials()) return tell("Set a password to keep the key safe. Your entry is still here.", false);
          await changeConfig(next => {
            next.web_search = {...next.web_search, ...draft(), ...change};
            if (change.clear_api_key) next.web_search.provider = "duckduckgo";
          });
          box.close();
          notice("Web search is saved.");
          draw();
        } catch (error) { tell(error.message, false); }
      });
    }
    const box = dialog("searchDialog", "Web search", [el("p", {class: "help"}, "The search words go to the service you choose here."), ui.field("Search with", provider), urlField, keyField,
      el("div", {class: "row"}, test, line), el("div", {class: "dialog-actions"}, clear, el("button", {onclick: () => box.close()}, "Cancel"), use)]);
    provider.focus();
  }
  function dialog(id, title, parts, props = {}) {
    const box = el("dialog", {id, "aria-labelledby": id + "Title", ...props},
      el("div", {class: "dialog-head"}, el("h2", {id: id + "Title"}, title), ui.iconButton("close", "Close", () => box.close())), ...parts);
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
    return box;
  }

  /* Tool servers (MCP). In words here: a program on this computer, or a web address. */
  const nameOf = server => server.name || server.id;
  const quote = part => /^[\w@%+=:,./~\\-]+$/.test(part) ? part : `"${part.replace(/(["\\])/g, "\\$1")}"`;
  const commandLine = server => [server.command, ...(server.args || [])].filter(Boolean).map(quote).join(" ");
  // One command line into its parts, like a terminal does it. A backslash is only special before a space, a quote or itself,
  // so C:\tools\run.exe stays whole. Nothing is run by a shell: the parts go to the program as they are shown.
  function splitCommand(line) {
    const parts = [];
    let part = "", inside = "", any = false;
    for (let i = 0; i < line.length; i++) {
      const char = line[i], next = line[i + 1];
      if (char === "\\" && inside !== "'" && next !== undefined && (inside ? '"\\' : " \t\"'\\").includes(next)) { part += next; any = true; i++; }
      else if (inside) { if (char === inside) inside = ""; else part += char; }
      else if (char === '"' || char === "'") { inside = char; any = true; }
      else if (/\s/.test(char)) { if (any) parts.push(part); part = ""; any = false; }
      else { part += char; any = true; }
    }
    if (inside) throw new Error(`A ${inside} is missing at the end of the command.`);
    if (any) parts.push(part);
    return parts;
  }
  function reason(raw, server) {
    if (/FileNotFoundError|No such file/.test(raw)) return `The program ${server.command} was not found on this computer.`;
    if (/PermissionError/.test(raw)) return `This computer does not allow running ${server.command}.`;
    if (/TimeoutError/.test(raw)) return "It did not answer in time.";
    if (/ConnectError|Connection refused|ConnectionError|All connection attempts failed/.test(raw)) return `Nothing answers at ${server.url}.`;
    if (/\b40[13]\b/.test(raw)) return "The server refused the sign-in. Check its header fields.";
    if (server.transport !== "http") return "The program stopped before it was ready.";
    return `${server.url} does not answer like a tool server.`;
  }
  function serverCard(server) {
    const live = toolStatus.mcp?.[server.id], waiting = starting.get(server.id), on = server.enabled !== false, name = nameOf(server);
    const status = waiting ? ["checking", waiting] : !on ? ["off", "Off"] : live?.ok ? ["ready", "Ready"] : live ? ["down", "Not reachable"] : ["checking", "Checking"];
    const tools = live?.tools || [], program = server.transport !== "http", raw = live?.error || "";
    return {id: server.id, key: [server, live, waiting], make: () => {
      const toggle = el("input", {type: "checkbox", role: "switch", class: "switch", "data-act": "switch", "aria-label": name, disabled: Boolean(waiting), onchange: () => action(() => turn(server, toggle.checked))});
      toggle.checked = on;
      const again = el("button", {"data-act": "test", icon: "retry", onclick: () => ui.busy(again, "Starting...", () => restart(server))}, "Try again");
      const failed = on && !waiting && live && !live.ok && el("div", {class: "error-box", role: "alert"}, el("span", {}, `${name} did not start: `, reason(raw, server)),
        raw && el("details", {}, el("summary", {}, "Details"), el("code", {}, raw)));
      const names = kind => (server[kind + "_configured"] || []).join(", ");
      const extra = el("details", {class: "fold"}, el("summary", {"data-act": "details"}, "Details"), el("dl", {class: "facts"},
        ...[[program ? "Command" : "Address", program ? commandLine(server) : server.url], names("env") && ["Environment", names("env") + " (values saved)"], names("headers") && ["Header fields", names("headers") + " (values saved)"],
          ["Short name", server.id]].filter(Boolean).flatMap(([label, value]) => [el("dt", {}, label), el("dd", {}, el("code", {}, value))]),
        ...(tools.length ? [el("dt", {}, "Tools"), el("dd", {}, el("ul", {}, ...tools.map(tool => el("li", {}, el("b", {}, tool), live.about?.[tool] && " " + live.about[tool]))))] : [])));
      return card({name, status, control: toggle, about: tools.length ? `Gives models ${tools.length === 1 ? "1 tool" : tools.length + " tools"}: ${tools.slice(0, 6).join(", ")}${tools.length > 6 ? " and more" : ""}.` : live?.ok ? "It answers, but offers no tools." : program ? "A program that gives models more tools." : "A web address that gives models more tools.",
        may: program ? "Runs a program on this computer, with your user rights." : `Sends the tool's input to ${new URL(server.url).host}.`, error: failed, extra,
        actions: waiting ? [] : !on ? [] : live?.ok ? [testButton(async () => {
          const result = await post(`/api/tools/${encodeURIComponent(server.id)}/restart`);
          await refreshTools();
          if (!result.ok) throw new Error(reason(result.error || "", server));
          return `Works: ${result.tools.length === 1 ? "1 tool" : result.tools.length + " tools"}.`;
        })] : live ? [again, el("button", {"data-act": "edit", onclick: () => serverDialog({server})}, "Edit")] : [],
        menu: () => [{label: "Edit", icon: "edit", run: () => serverDialog({server})}, "line", {label: "Remove", icon: "trash", danger: true, run: () => action(() => remove(server))}]});
    }};
  }
  async function during(server, word, work) {
    starting.set(server.id, word);
    draw();
    try { return await work(); }
    finally { starting.delete(server.id); await refreshTools(); draw(); renderToolMenu(); }
  }
  const turn = (server, on) => during(server, on ? "Starting..." : "Stopping...", () => changeConfig(next => {
    const entry = next.mcp_servers.find(item => item.id === server.id);
    if (!entry) throw new Error(nameOf(server) + " is no longer in the settings. Reload the page.");
    entry.enabled = on;
  }));
  const restart = server => during(server, "Starting...", () => post(`/api/tools/${encodeURIComponent(server.id)}/restart`));
  async function remove(server) {
    if (!await ui.confirm({title: `Remove ${nameOf(server)}?`, action: "Remove", text: "Its setup and saved keys are deleted. Chats keep their old results."})) return;
    await during(server, "Stopping...", () => changeConfig(next => { next.mcp_servers = next.mcp_servers.filter(item => item.id !== server.id); }));
    panes.forEach(pane => { pane.tools = pane.tools.filter(id => id !== "mcp:" + server.id); });
    renderToolMenu();
    persist();
    notice(nameOf(server) + " is removed.");
    $("#mcpAdd").focus();
  }

  // Names with secret values. The server never sends the values back, so they are kept as they are, replaced as a whole, or cleared.
  function secretFields(label, saved, help, changed) {
    const rows = el("div", {class: "stack pairs"}), kept = el("div", {class: "row"});
    let mode = saved?.length ? "keep" : "new";
    function add(name = "", value = "") {
      const row = el("div", {class: "pair"}, el("input", {"aria-label": label + ", name", placeholder: "NAME", autocomplete: "off", spellcheck: "false", oninput: changed}),
        el("input", {"aria-label": label + ", value", type: "password", placeholder: "Value", autocomplete: "off", oninput: changed}),
        ui.iconButton("close", "Remove this value", () => { row.remove(); changed(); }));
      [row.children[0].value, row.children[1].value] = [name, value];
      rows.append(row);
      return row;
    }
    const more = el("button", {class: "ghost", icon: "plus", onclick: () => add().firstChild.focus()}, "Add a value");
    function draw() {
      kept.hidden = mode === "new";
      more.hidden = mode === "keep";
      if (mode === "keep") kept.replaceChildren(el("span", {class: "help"}, `Saved: ${saved.join(", ")}. The values are not shown again.`),
        el("button", {onclick: () => { mode = "new"; saved.forEach(name => add(name)); draw(); changed(); }}, "Replace"), el("button", {class: "ghost danger", onclick: () => { mode = "new"; rows.replaceChildren(); draw(); changed(); }}, "Clear"));
    }
    draw();
    const node = el("div", {class: "field"}, el("b", {}, label), kept, rows, more, el("small", {class: "help"}, help));
    const read = () => Object.fromEntries([...rows.children].map(row => [row.children[0].value.trim(), row.children[1].value]).filter(([name]) => name));
    return {node, get touched() { return mode === "new" && Boolean(saved?.length || Object.keys(read()).length); },
      names: () => mode === "keep" ? saved : Object.keys(read()), read,
      fill: values => { mode = "new"; rows.replaceChildren(); Object.entries(values).forEach(([name, value]) => add(name, String(value))); draw(); },
      empty: () => [...rows.children].find(row => row.children[0].value.trim() && !row.children[1].value)};
  }
  const slug = text => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32) || "tools";
  function freeId(text) {
    const taken = new Set((cfg.mcp_servers || []).map(server => server.id)), base = slug(text);
    let id = base;
    for (let n = 2; taken.has(id); n++) id = base + "-" + n;
    return id;
  }
  // server: change this one. draft: start values for a new one. kind: "program" or "address".
  function serverDialog({server = null, draft = server || {}, kind = draft.transport === "http" ? "address" : "program", problem = ""} = {}) {
    const program = kind === "program";
    const name = el("input", {id: "toolName", maxlength: 60, autocomplete: "off", placeholder: program ? "For example My files" : "For example Company search"});
    const command = el("textarea", {id: "toolCommand", rows: 2, autocomplete: "off", spellcheck: "false", placeholder: "npx -y @modelcontextprotocol/server-filesystem /home/me/notes"});
    const url = el("input", {id: "toolAddress", type: "url", autocomplete: "off", spellcheck: "false", placeholder: "http://127.0.0.1:8000/mcp"});
    const short = el("input", {id: "toolShort", maxlength: 40, autocomplete: "off", spellcheck: "false", placeholder: "Made from the name"});
    const paste = el("textarea", {id: "toolJson", rows: 4, spellcheck: "false", placeholder: '{"mcpServers": {"notes": {"command": "npx", "args": ["..."]}}}'});
    const trust = el("input", {type: "checkbox", id: "toolTrust"});
    const values = secretFields(program ? "Environment values" : "Header fields", server?.[program ? "env_configured" : "headers_configured"],
      program ? "For keys the program needs. Kept on this computer and given only to this program." : "For example Authorization. Kept on this computer and sent only to this address.", () => sync());
    const error = el("p", {id: "toolError", class: "field-error", role: "alert", icon: "warn", hidden: true});
    const fail = (text, field) => { error.textContent = text; error.hidden = !text; if (text) { error.scrollIntoView({block: "nearest"}); field?.focus(); } };
    const exact = el("div", {class: "command-parts"}), note = el("p", {class: "help"});
    const approve = el("div", {class: "approve", role: "group", "aria-label": "Permission to start the program"},
      el("p", {}, el("b", {}, "This starts a program on your computer with your user rights."), " Only continue if you trust it."),
      el("div", {class: "field"}, el("span", {}, "Exactly this is started"), exact), note, el("label", {class: "check"}, trust, "I trust this program"));
    const go = el("button", {class: "pri", id: "toolSave", type: "submit"});
    name.value = draft.name || (server ? server.id : "");
    command.value = commandLine(draft);
    url.value = draft.url || "";
    short.value = server?.id || "";
    if (!server && draft.env) values.fill(draft.env);
    if (!server && draft.headers) values.fill(draft.headers);
    let approved = "";
    const parts = () => { try { return splitCommand(command.value.trim()); } catch { return []; } };
    // What the tick stands for. When any of it changes, the tick is taken back.
    const wants = () => JSON.stringify([parts(), values.touched ? values.read() : "saved"]);
    const before = server ? wants() : null;
    function sync() {
      const asked = program && wants() !== before;
      if (trust.checked && approved !== wants()) trust.checked = false;
      approve.hidden = !asked;
      const list = parts(), names = values.names();
      exact.replaceChildren(...(list.length ? list.map(part => el("code", {}, part || '""')) : [el("span", {class: "help"}, "Enter a command first.")]));
      note.textContent = names.length ? "It also gets these environment values: " + names.join(", ") + "." : "It gets no extra environment values.";
      go.textContent = !program ? (server ? "Save" : "Add") : asked ? (server ? "Start and save" : "Start and add") : "Save";
    }
    trust.onchange = () => { approved = wants(); fail(""); };
    command.oninput = sync;
    paste.oninput = () => {
      if (!paste.value.trim()) return fail("");
      let entry, label;
      try {
        const data = JSON.parse(paste.value), all = data.mcpServers || data.servers || (data.command || data.url ? {"": data} : data);
        [label, entry] = Object.entries(all)[0];
        if (!entry || typeof entry !== "object" || !(entry.command || entry.url)) throw 0;
      } catch { return fail("This is not a tool server setup. It needs a command or an address (url).", paste); }
      const next = {name: name.value || label || entry.id || "", ...(entry.url ? {transport: "http", url: entry.url, headers: entry.headers} : {transport: "stdio", command: String(entry.command), args: (entry.args || []).map(String), env: entry.env})};
      const target = entry.url ? "address" : "program";
      box.close();
      serverDialog({server: null, draft: next, kind: target});
    };
    const form = el("form", {class: "stack", method: "dialog"},
      ui.field("Name", name),
      program ? ui.field("Command", command, "One line, as you would type it in a terminal. Put quotes around parts with spaces.") : ui.field("Address", url, "The address the tool server gives you. It often ends in /mcp."),
      el("details", {class: "fold", open: Boolean(!server && (draft.env || draft.headers))}, el("summary", {}, "Advanced"), el("div", {class: "stack"}, values.node,
        ui.field("Short name", short, "Letters, digits and - only. Models see the tools as SHORTNAME__tool, with _ for every -." + (server ? " After a change, chats and profiles that use this server must switch it on again, and saved values must be entered again." : "")),
        !server && ui.field("Setup from another app (JSON)", paste, "Many tool servers show a setup with mcpServers. Paste it here to fill in this form."))),
      program && approve, error,
      el("div", {class: "dialog-actions"}, el("button", {onclick: () => box.close()}, "Cancel"), go));
    form.onsubmit = event => {
      event.preventDefault();
      fail("");
      const entry = {...(server || {enabled: true}), name: name.value.trim(), transport: program ? "stdio" : "http"};
      delete entry.env_configured;
      delete entry.headers_configured;
      if (!entry.name) return fail("Enter a name first.", name);
      if (program) {
        let list;
        try { list = splitCommand(command.value.trim()); } catch (problem) { return fail(problem.message, command); }
        if (!list.length) return fail("Enter a command first.", command);
        [entry.command, ...entry.args] = list;
      } else {
        const text = url.value.trim(), address = /^https?:\/\//i.test(text) ? text : "http://" + text;
        if (!text || !URL.canParse(address)) return fail("Enter an address such as http://127.0.0.1:8000/mcp.", url);
        entry.url = address;
      }
      const id = short.value.trim() || (server ? server.id : freeId(entry.name));
      if (!/^[A-Za-z0-9_-]{1,40}$/.test(id) || id.includes("__")) return fail("The short name can have letters, digits and - only.", short);
      if ((cfg.mcp_servers || []).some(item => item.id === id && item.id !== server?.id)) return fail(`The short name ${id} is taken. Choose another one.`, short);
      const empty = values.touched && values.empty();
      if (empty) return fail(`Enter a value for ${empty.children[0].value.trim()}, or remove it.`, empty.children[1]);
      if (values.touched) entry[program ? "env" : "headers"] = values.read();
      entry.id = id;
      if (program && !approve.hidden && (!trust.checked || approved !== wants())) return fail('Tick "I trust this program" first. Nothing has been started.', trust);
      action(() => store(entry));
    };
    async function store(entry) {
      if (values.touched && Object.keys(values.read()).length && !await window.arenaEnsureCredentials()) return fail("Set a password to keep these values safe. Your entry is still here.");
      box.close();
      const id = entry.id;
      starting.set(id, "Starting...");
      const shown = (cfg.mcp_servers || []).filter(item => item.id !== (server?.id ?? id));
      cfg = {...cfg, mcp_servers: [...shown, {...entry, env: undefined, headers: undefined}]};  // the card is there while the program starts
      draw();
      $(`#mcpList [data-addin="${CSS.escape(id)}"]`)?.scrollIntoView({block: "nearest"});
      try {
        await changeConfig(next => {
          const index = next.mcp_servers.findIndex(item => item.id === server?.id);
          if (index < 0) next.mcp_servers.push(entry); else next.mcp_servers[index] = entry;
        });
      } catch (error) {  // not saved: back to the form with what was typed
        cfg = await api("/api/config").catch(() => cfg);
        serverDialog({server, draft: entry, kind, problem: error.message});
      } finally {
        starting.delete(id);
        await refreshTools();
        draw();
        renderToolMenu();
      }
    }
    const box = dialog("toolDialog", server ? "Edit " + nameOf(server) : program ? "Add a program" : "Add a web address", [form]);
    // Typed text is not thrown away by a slip on Escape.
    const typed = () => [name.value, command.value, url.value, short.value].join("\n") + JSON.stringify(values.read());
    const first = typed();
    box.addEventListener("cancel", event => {
      if (typed() === first) return;
      event.preventDefault();
      ui.confirm({title: "Close without saving?", text: "What you typed here is lost.", action: "Close"}).then(yes => { if (yes) box.close(); });
    });
    sync();
    if (problem) fail(problem);
    (name.value ? (program ? command : url) : name).focus();
    if (!server && draft.command) (program ? trust : url).focus();
  }
  const addMenu = () => [
    ...examples.map(item => ({label: item.title, help: item.about, icon: "tool", run: () => serverDialog({draft: {name: item.name, transport: "stdio", command: item.command, args: item.args}})})),
    examples.length && "line",
    {label: "A program on this computer", help: "You give a command line", icon: "code", run: () => serverDialog({kind: "program"})},
    {label: "A web address", help: "A tool server that is already running", icon: "globe", run: () => serverDialog({kind: "address"})},
  ].filter(Boolean);
  ui.menu($("#mcpAdd"), addMenu, {align: "end"});

  /* Features: they add places and buttons. The choice is kept in this browser under tqa.extras. */
  const FEATURES = [
    ["tasks", "Tasks and agents", "Give work to AI agents and follow it on a board, with crews in Rooms and your machines.", "Agents work only with a key that you give them.", () => arenaShell.go("tasks")],
    ["jobs", "Scheduled prompts", "Sends a prompt again and again on a timer.", "Runs by itself while tqArena runs. Can cost money with hosted models.", () => open("schedules")],
    ["blind", "Smart Compare", "Two answers, names hidden until you vote.", "Votes stay on this computer.", () => arenaShell.go("blind")],
    ["agents", "Coding tools", "Lets Pi or OpenCode use the models in tqArena, and shows their sessions here.", "A program needs a key that you make here.", () => open("coding")],
    ["setup", "Setup helper", "A model explains tqArena settings and suggests changes.", "You approve each change. It never sees passwords or keys.", () => window.setupHelper.open()],
    ["code", "Python sandbox", "Runs Python in a sealed container.", "No network, and none of your files.", () => open("python")],
    ["documents", "Document labels", "Labels each passage of a document by topic.", "Uses a local model. Nothing leaves your network.", () => arenaShell.go("settings", {section: "documents"})],
    ["loop", "Draft and improve in Rooms", "Several models draft an answer separately, then one merges the drafts.", "Uses each model in the Room several times.", () => arenaShell.go("room")],
    ["organise", "Chat folders and tags", "Pin chats, and sort them into folders.", "Changes only how All chats is sorted.", () => arenaShell.go("chats")],
    ["accounts", "Accounts for other people", "Each person gets private chats and only the models you allow.", "Needs a password on this tqArena.", () => arenaShell.go("settings", {section: "privacy"})],
  ];
  // What shows only while its feature is on. The rest of a feature is reached with Open on its card.
  const TARGETS = {
    tasks: '#loomMode,[data-room-tab="crew"]', blind: "#quickBlind", documents: "#docLabels", loop: "#roomLoopToggle,.synth-rule",
    setup: "#engineAiSetup", accounts: "#accountsPanel",
  };
  const inUse = new Set();
  let saved = null, chosen = [];
  try { saved = localStorage.getItem("tqa.extras"); } catch {}
  // The old advanced view showed every feature. A browser that used it keeps them all.
  if (saved === null && !document.body.classList.contains("easy")) chosen = FEATURES.map(([id]) => id);
  else try { chosen = JSON.parse(saved || "[]"); } catch {}
  chosen = new Set(Array.isArray(chosen) ? chosen : []);
  const keep = () => { try { localStorage.setItem("tqa.extras", JSON.stringify([...chosen])); } catch {} };
  if (saved === null) keep();
  const has = id => chosen.has(id) || inUse.has(id);
  function apply() {
    for (const [id, targets] of Object.entries(TARGETS)) for (const item of $$(targets)) {
      item.dataset.extra = id;
      item.toggleAttribute("data-extra-on", has(id));
    }
  }
  function featureCard([id, name, about, may, show]) {
    const on = has(id), used = inUse.has(id), fact = facts[id];
    return {id: "feature-" + id, key: [on, used, fact], make: () => {
      const toggle = el("input", {type: "checkbox", role: "switch", class: "switch", value: id, "data-act": "switch", "aria-label": name, disabled: used, title: used ? "In use, so it cannot be switched off" : undefined, onchange: () => {
        if (toggle.checked) chosen.add(id); else chosen.delete(id);
        keep();
        apply();
        draw();
        document.dispatchEvent(new CustomEvent("arena-features"));
      }});
      toggle.checked = on;
      return card({name, status: fact && on ? fact : used ? ["ready", "In use"] : on ? ["ready", "On"] : ["off", "Off"], control: toggle, about, may,
        actions: on ? [el("button", {"data-act": "open", onclick: show}, "Open")] : []});
    }};
  }
  // A feature that already holds work or protects this tqArena never disappears from the menus.
  async function look() {
    const role = window.arenaAccount?.role || "owner";
    // People with an account of their own have no Add-ins page, so what they may use is simply there.
    if (role !== "owner") { ["organise", "blind"].forEach(id => inUse.add(id)); return apply(); }
    const read = path => api(path).catch(() => ({}));
    const [jobs, tasks, keys, caps, users = {}] = await Promise.all(["/api/schedules", "/api/loom/tasks", "/api/provider/keys", "/api/media/capabilities", ...(window.arenaAccount?.authenticated ? ["/api/team/users"] : [])].map(read));
    const set = (id, on) => { if (on) inUse.add(id); else inUse.delete(id); };
    const live = (keys.keys || []).filter(key => !key.revoked).length, active = (jobs.items || []).filter(item => item.enabled).length;
    set("jobs", jobs.items?.length);
    set("tasks", tasks.tasks?.length || cfg.calendar_available);
    set("agents", keys.keys?.length);
    set("accounts", users.users?.length);
    facts = {jobs: jobs.items?.length ? [active ? "ready" : "off", active ? active + " active" : "Paused"] : null, agents: live ? ["ready", live === 1 ? "1 key" : live + " keys"] : null,
      code: "python" in caps ? caps.python ? ["ready", "Ready"] : ["setup", "Needs setup"] : null};
    apply();
    draw();
  }

  /* The page */
  const search = $("#addinsSearch");
  function draw() {
    if (!visible() || !cfg.engines) return;
    if (document.querySelector(".menu:popover-open")) return;  // an open menu keeps its button; the next change draws again
    const servers = cfg.mcp_servers || [], tools = toolCards();
    place($("#addinTools"), tools);
    place($("#mcpList"), servers.map(serverCard));
    $("#mcpNone").hidden = servers.length > 0;
    place($("#extrasList"), FEATURES.map(featureCard));
    search.parentElement.hidden = tools.length + servers.length + FEATURES.length <= 12;
    filter();
  }
  function filter() {
    const words = search.value.trim().toLowerCase();
    let shown = 0;
    for (const group of $$("#addinsHome .addin-group")) {
      const cards = $$(".addin", group);
      cards.forEach(node => { node.hidden = !node.textContent.toLowerCase().includes(words); });
      const left = cards.filter(node => !node.hidden).length;
      shown += left;
      group.hidden = Boolean(words) && !left;
    }
    $("#addinsNothing").hidden = !words || shown > 0;
  }
  search.oninput = filter;
  const PAGES = {coding: ["Coding tools", () => window.coding.show()], schedules: ["Scheduled prompts", () => window.schedules.show()], python: ["Python sandbox", () => window.sandbox.show()]};
  const open = (name, options = {}) => arenaShell.go("addins", {section: name, ...options});
  $("#addinsBack").onclick = event => { event.preventDefault(); open(undefined); };
  async function show({section: wanted}, isNew) {
    section = Object.hasOwn(PAGES, wanted || "") ? wanted : "";
    $("#addinsHome").hidden = Boolean(section);
    $("#addinsPage").hidden = !section;
    for (const part of $$("#addinsPage > [data-page]")) part.hidden = part.dataset.page !== section;
    if (section !== "coding") forgetKey();
    arenaShell.title(section ? PAGES[section][0] : "");
    if (isNew || section) $("#dTools").scrollTop = 0;
    await arenaReady;
    if (section) return action(PAGES[section][1]);
    if (!examples.length) api("/api/tools/examples").then(result => { examples = result.examples; }, () => {});
    imageStatus = {...imageStatus, checking: imageStatus.ready === undefined};
    draw();
    await Promise.all([refreshTools(), refreshImageStatus(), look()]);
    draw();
    if (wanted === "pictures") { $("#imgSetup").scrollIntoView({block: "center"}); $("#imgSetup").focus(); }
  }
  // A key that was just made is shown once: leaving its page takes it away.
  const forgetKey = () => $('#addinsPage > [data-page="coding"]').replaceChildren();
  arenaShell.register("addins", {show, hide: forgetKey});
  apply();
  arenaReady.then(look);
  return {draw, has, look, apply, dialog, splitCommand};
})();
