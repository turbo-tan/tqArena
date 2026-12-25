// The Notebooks page: a list of notebooks, and one open notebook with its cells.
// Code from a model is only a proposal until the owner uses it. Text is set with textContent, kernel HTML goes through ui.safeHtml.
"use strict";
(() => {
  const {el, iconButton, notice} = ui;
  const $ = (selector, node = document) => node.querySelector(selector);
  const OPEN = "tqa.notebook.open", CREDITS = "tqa.notebook.credits";
  const STATE = {idle: ["ready", "Ready"], busy: ["setup", "Running"], stopped: ["off", "Stopped"]};
  const running = new Set(), editing = new Set(), asking = new Set();
  const unanswered = new Map();  // cell id -> the question that no model answered, with the models that answer now
  const REQUEST = "This is a request, not Python code.";
  let csrf = "", notebook = null, engines = [], watching;

  async function api(path, method = "GET", data) {
    const headers = {"X-Arena-CSRF": csrf};
    if (data !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch("/api/" + path, {method, headers, body: data === undefined ? undefined : JSON.stringify(data)});
    const text = await response.text();
    let value = null;
    try { value = text ? JSON.parse(text) : null; } catch { value = {detail: text}; }
    if (!response.ok) throw Object.assign(new Error(value?.detail?.message || value?.detail || `The server answered with error ${response.status}.`), {others: value?.detail?.others});
    return value;
  }
  const call = (rest = "", method, data) => api(`notebooks/${notebook.id}${rest}`, method, data);
  // Runs an action and shows its error; every button goes through here.
  const act = work => async (...values) => { try { return await work(...values); } catch (error) { notice(error.message, true); } };
  // Kernel and imported HTML land in a page that can run code on this computer: sanitise all of it.
  const html = (className, text) => { const node = el("div", {class: className}); node.append(ui.safeHtml(text)); return node; };
  const markdown = (className, text) => html(className, marked.parse(text || ""));
  const kilobytes = size => `${(size / 1024).toFixed(1)} KB`;
  function save(url, name) {
    const link = el("a", {href: url, download: name});
    document.body.append(link); link.click(); link.remove();
  }

  /* List */
  async function showList() {
    notebook = null;
    clearTimeout(watching);
    sessionStorage.removeItem(OPEN);
    const data = await api("notebooks");
    engines = data.engines;
    $("#list").replaceChildren(...data.notebooks.map(item => el("a", {class: "card", href: "#" + item.id, "data-id": item.id,
      onclick: event => { event.preventDefault(); notice(); open(item.id); }}, el("b", {}, item.name),
      item.updated && el("small", {class: "help"}, new Date(item.updated * 1000).toLocaleDateString(undefined, {dateStyle: "medium"})))));
    if (!data.notebooks.length) $("#list").append(ui.empty("No notebooks yet."));
    $("#editor").hidden = true;
    $("#home").hidden = false;
  }
  const open = act(async id => {
    if (!engines.length) engines = (await api("notebooks")).engines;
    notebook = await api("notebooks/" + id);
    running.clear(); editing.clear(); asking.clear(); unanswered.clear();
    sessionStorage.setItem(OPEN, id);
    $("#home").hidden = true;
    $("#editor").hidden = false;
    $("#title").textContent = notebook.name;
    drawCells();
    showKernel(notebook.kernel);
    loadFiles();
    scrollTo(0, 0);
    if (notebook.kernel.state === "busy") watch();
  });
  // A cell can still run from before a reload: show its result when it ends.
  function watch() {
    const id = notebook.id;
    clearTimeout(watching);
    watching = setTimeout(act(async () => {
      const kernel = await api(`notebooks/${id}/kernel`);
      if (notebook?.id !== id || running.size) return;
      if (kernel.state === "busy") watch(); else await open(id);
    }), 1500);
  }
  function showKernel(kernel) {
    const [state, word] = STATE[running.size ? "busy" : kernel.state] || STATE.stopped;
    $("#kernelState").dataset.state = state;
    $("#kernelState").textContent = word;
    $("#interrupt").hidden = word !== "Running";
    $("#runAll").hidden = word === "Running";
    notebook.kernel = kernel;
  }
  // Pictures, reports and tables that cells wrote.
  const loadFiles = act(async () => {
    const id = notebook.id, {files} = await call("/files");
    if (notebook?.id !== id) return;
    $("#files").hidden = !files.length;
    $("#files summary").textContent = `Files (${files.length})`;
    $("#fileList").replaceChildren(...files.map(file =>
      el("li", {}, el("a", {href: file.url, download: file.name}, file.name), " ", el("small", {class: "help"}, kilobytes(file.size)))));
  });

  /* Cells */
  const cellOf = id => notebook.cells.find(cell => cell.id === id);
  const nodeOf = id => $(`.cell[data-id="${CSS.escape(id)}"]`);
  const sourceOf = id => $("textarea.code", nodeOf(id))?.value ?? cellOf(id).source;
  const drawCells = () => $("#cells").replaceChildren(...notebook.cells.map(drawCell));
  function redraw(cell) {
    const index = notebook.cells.findIndex(item => item.id === cell.id);
    if (index < 0) return;
    notebook.cells[index] = cell;
    const old = nodeOf(cell.id), typed = $(".ask input", old)?.value, fresh = drawCell(cell, index);
    if ($(".history", old)?.open) $(".history", fresh).open = true;
    if (typed) $(".ask input", fresh).value = typed;
    old.replaceWith(fresh);
    return fresh;
  }
  const patch = act(async (id, value) => redraw(await call("/cells/" + id, "PATCH", value)));
  const saveSource = act(async id => {
    const cell = cellOf(id), source = sourceOf(id);
    if (cell.source !== source) cell.source = (await call("/cells/" + id, "PATCH", {source})).source;
  });

  function codeField(cell, index) {
    const field = el("textarea", {class: "code", spellcheck: "false", "aria-label": `${cell.kind === "code" ? "Code" : "Text"} of cell ${index + 1}`});
    const size = () => { field.rows = Math.min(30, Math.max(2, field.value.split("\n").length)); };
    field.value = cell.source;
    size();
    field.oninput = () => {
      size();
      const node = nodeOf(cell.id), now = cellOf(cell.id);
      if (now.status === "request") { now.status = node.dataset.status = "idle"; $(".request", node)?.remove(); }  // the words changed
    };
    field.onchange = () => saveSource(cell.id);
    field.onkeydown = event => {
      if (event.key === "Enter" && event.shiftKey) { event.preventDefault(); run(cell.id); }
      else if (event.key === "Tab" && !event.shiftKey && cell.kind === "code") {
        event.preventDefault();
        field.setRangeText("    ", field.selectionStart, field.selectionEnd, "end");
      } else if (event.key === "Escape") $(".cell-bar button", nodeOf(cell.id)).focus();  // the way out for the keyboard: Tab indents
    };
    return field;
  }
  function drawCell(cell, index) {
    const code = cell.kind === "code", busy = running.has(cell.id), view = !code && cell.source.trim() && !editing.has(cell.id);
    const more = iconButton("more", `More for cell ${index + 1}`);
    const ask = el("button", {class: "ghost", icon: "chat", "aria-expanded": String(asking.has(cell.id)), onclick: () => toggleAsk(cell.id)}, "Ask");
    const main = busy ? el("button", {icon: "stop", class: "danger", onclick: () => kernel("interrupt")}, "Stop")
      : code ? el("button", {icon: "play", onclick: () => run(cell.id)}, "Run")
      : view ? el("button", {icon: "edit", onclick: () => { editing.add(cell.id); $("textarea", redraw(cell)).focus(); }}, "Edit")
      : el("button", {icon: "check", onclick: () => run(cell.id)}, "Done");
    ui.menu(more, () => cellMenu(cell, index), {align: "end"});
    const failed = cell.outputs.some(output => output.output_type === "error");
    return el("section", {class: "card cell", "data-id": cell.id, "data-status": cell.status || "idle", "aria-label": `Cell ${index + 1}`},
      view ? markdown("text-view", cell.source) : codeField(cell, index),
      el("div", {class: "cell-bar"}, main, ask, more,
        code && el("small", {class: "help"}, busy ? "Running" : failed ? "Failed" : cell.execution_count ? `Run ${cell.execution_count}` : "")),
      code && drawOutputs(cell), unanswered.has(cell.id) ? drawUnanswered(cell.id) : code && !busy && cell.status === "request" && drawRequest(cell.id), drawAsk(cell));
  }
  // Plain words in a code cell. The words stay in the cell until the proposed code is used.
  function drawRequest(id) {
    const write = el("button", {class: "pri", icon: "edit", onclick: () => question(id, "ask", write, true)}, "Write the code");
    return el("div", {class: "stack request", role: "status"}, el("b", {}, REQUEST),
      el("div", {class: "row"}, write, el("button", {onclick: () => run(id, true)}, "Run it as Python anyway")));
  }
  function drawUnanswered(id) {
    const {message, others, mode, fromCell} = unanswered.get(id);
    const again = button => question(id, mode, button, fromCell);
    return el("div", {class: "error-box unanswered", role: "alert"}, el("p", {}, message),
      el("div", {class: "row"}, others.map(other => el("button", {onclick: act(async event => {
        const button = event.currentTarget;
        await useModel(other.id);
        await again(button);
      })}, `Use ${other.name} instead`)), el("button", {icon: "retry", onclick: event => again(event.currentTarget)}, "Try again")));
  }
  function cellMenu(cell, index) {
    const code = cell.kind === "code";
    return [
      {label: "Move up", icon: "up", disabled: index === 0, run: () => move(cell.id, index - 1)},
      {label: "Move down", icon: "down", disabled: index === notebook.cells.length - 1, run: () => move(cell.id, index + 1)},
      {label: "Add code below", icon: "plus", run: () => add("code", index + 1)},
      {label: "Add text below", icon: "plus", run: () => add("markdown", index + 1)},
      "line",
      {label: code ? "Change to text" : "Change to code", icon: code ? "file" : "code",
        run: () => patch(cell.id, {kind: code ? "markdown" : "code", source: sourceOf(cell.id)})},
      code && {label: "Clear the output", icon: "close", disabled: !cell.outputs.length, run: () => patch(cell.id, {clear_outputs: true})},
      {label: "Clear questions and answers", icon: "close", disabled: !cell.chat.length, run: () => patch(cell.id, {clear_chat: true})},
      "line",
      {label: "Delete", icon: "trash", danger: true, run: () => remove(cell.id)},
    ];
  }
  function drawOutputs(cell) {
    const box = el("div", {class: "outputs"});
    for (const output of cell.outputs) {
      const data = output.data || {};
      if (output.output_type === "stream") box.append(el("pre", {class: output.name}, output.text));
      else if (output.output_type === "error") box.append(el("div", {class: "error-box"}, el("p", {}, `${output.ename}: ${output.evalue}`),
        el("div", {class: "row"}, el("button", {class: "pri", icon: "edit", onclick: event => question(cell.id, "fix", event.currentTarget)}, "Ask the model to fix it")),
        output.traceback?.length ? el("details", {}, el("summary", {}, "Details"), el("pre", {}, output.traceback.join("\n"))) : null));
      else if (data["image/png"] || data["image/jpeg"]) {
        const type = data["image/png"] ? "image/png" : "image/jpeg";
        box.append(el("img", {alt: "Picture made by this cell", src: `data:${type};base64,${data[type]}`}));
      } else if (data["image/svg+xml"] || data["text/html"]) box.append(html("html", data["image/svg+xml"] || data["text/html"]));
      else if (data["text/markdown"]) box.append(markdown("", data["text/markdown"]));
      else if (data["text/plain"]) box.append(el("pre", {}, data["text/plain"]));
      if (data["application/vnd.plotly.v1+json"]) box.append(el("p", {class: "help"}, "This is a Plotly chart. They are not shown here yet; use matplotlib."));
    }
    return box;
  }

  const run = act(async (id, asPython) => {
    const cell = cellOf(id), source = sourceOf(id);
    if (cell.kind !== "code") { editing.delete(id); return patch(id, {source}); }
    if (running.has(id)) return;
    const from = notebook.id;
    running.add(id);
    unanswered.delete(id);
    redraw({...cell, source});
    showKernel(notebook.kernel);
    let result = null, error = null;
    try { result = await call(`/cells/${id}/run`, "POST", {source, as_python: asPython === true}); } catch (reason) { error = reason; }
    if (notebook?.id !== from) return;  // another notebook was opened meanwhile
    running.delete(id);
    redraw(result?.cell || {...cell, source});
    showKernel(result?.kernel || await call("/kernel"));
    if (error) throw error;
    loadFiles();
    return result.cell;
  });
  const runAll = act(async () => {
    const id = notebook.id;
    for (const cell of [...notebook.cells]) {
      if (cell.kind !== "code") continue;
      const result = await run(cell.id);
      if (notebook?.id !== id) return;
      if (!result || result.status === "error" || result.status === "request") {
        nodeOf(cell.id)?.scrollIntoView({block: "center"});
        return result && notice(`${result.status === "request" ? REQUEST : "A cell stopped with an error."} The cells after it did not run.`, true);
      }
    }
    notice("All cells ran.");
  });
  const add = act(async (kind, index = notebook.cells.length) => {
    const cell = await call("/cells", "POST", {kind, index});
    notebook.cells.splice(index, 0, cell);
    drawCells();
    $("textarea", nodeOf(cell.id)).focus();
  });
  const move = act(async (id, index) => {
    await saveSource(id);
    await call("/cells/" + id, "PATCH", {index});
    notebook.cells = (await call()).cells;
    drawCells();
    $(".cell-bar button.icon", nodeOf(id)).focus();
  });
  const remove = act(async id => {
    if (sourceOf(id).trim() && !await ui.confirm({title: "Delete this cell?", text: "Its content and output are gone for good.", action: "Delete cell"})) return;
    await call("/cells/" + id, "DELETE");
    notebook.cells = notebook.cells.filter(cell => cell.id !== id);
    drawCells();
  });

  /* Ask: the model proposes code for one cell, or explains it. Nothing runs before "Use and run". */
  function drawAsk(cell) {
    const input = el("input", {type: "text", maxlength: 8000, "aria-label": "Change this cell or explain it",
      placeholder: cell.source.trim() ? "What should change?" : "What should this cell do?"});
    const send = el("button", {class: "pri", onclick: () => question(cell.id, "ask", send)}, cell.source.trim() ? "Change" : "Write it");
    const explain = el("button", {onclick: () => question(cell.id, "explain", explain)}, "Explain");
    const waiting = unanswered.get(cell.id);
    if (waiting && !waiting.fromCell) input.value = waiting.text;
    input.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); send.click(); } };
    return el("div", {class: "stack ask", hidden: !asking.has(cell.id) && !cell.chat.length},
      cell.chat.length ? el("details", {class: "fold history"}, el("summary", {}, `Questions and answers (${cell.chat.filter(message => message.role === "user").length || cell.chat.length})`),
        el("div", {class: "answers"}, cell.chat.map(message => drawAnswer(cell, message)))) : null,
      el("div", {class: "proposal-slot", hidden: true}),
      el("div", {class: "row ask-row", hidden: !asking.has(cell.id)}, input, send, cell.source.trim() ? explain : null));
  }
  function drawAnswer(cell, message) {
    if (message.role !== "assistant") return el("div", {class: "answer user"}, message.content);
    const node = markdown("answer", message.content), offer = message.code && message.mode !== "explain";
    if (offer) node.append(el("button", {onclick: () => propose(cell.id, message.code)}, "Show this change"));
    if (message.model) node.append(el("small", {class: "help"}, message.model));
    return node;
  }
  function toggleAsk(id) {
    asking.has(id) ? asking.delete(id) : asking.add(id);
    const fresh = redraw({...cellOf(id), source: sourceOf(id)});
    if (asking.has(id)) $(".ask input", fresh).focus();
    else $('[data-icon="chat"]', fresh).focus();
  }
  const useModel = async id => {
    const open = notebook, before = open.engine_id;
    open.engine_id = id;  // counts at once: a question asked right after the choice goes to this model
    try { await call("", "PATCH", {engine_id: id}); } catch (error) { open.engine_id = before; throw error; }
  };
  // fromCell: the cell itself holds the request, not the field of Ask.
  const question = act(async (id, mode, button, fromCell = false) => {
    const input = $(".ask input", nodeOf(id)), from = notebook.id;
    const text = mode === "fix" ? "" : (fromCell ? sourceOf(id) : input.value).trim();
    if (mode === "ask" && !text) { if (!fromCell) input.focus(); return; }
    await saveSource(id);
    const beside = [...button.parentElement.children].filter(node => node !== button && node.matches("button"));
    let answer;
    try {
      beside.forEach(node => { node.disabled = true; });
      answer = await ui.busy(button, mode === "explain" ? "Reading" : "Writing", () => call(`/cells/${id}/ask`, "POST", {text, mode, engine_id: notebook.engine_id || undefined}));
    } catch (error) {
      if (!error.others || notebook?.id !== from || !cellOf(id)) throw error;
      unanswered.set(id, {message: error.message, others: error.others, mode, fromCell, text});
      const box = $(".unanswered", redraw({...cellOf(id), source: sourceOf(id)}));
      if (document.activeElement === document.body) $("button:last-child", box).focus({preventScroll: true});  // the pressed button is gone
      box.scrollIntoView({block: "nearest"});
      return;
    } finally { beside.forEach(node => { node.disabled = false; }); }
    if (notebook?.id !== from || !cellOf(id) || !answer) return;
    unanswered.delete(id);
    input.value = "";
    asking.add(id);
    const status = fromCell && answer.code ? "idle" : cellOf(id).status;  // the proposal takes the place of the question
    const node = redraw({...cellOf(id), source: sourceOf(id), chat: answer.chat, status});
    if (answer.code && mode !== "explain") return propose(id, answer.code);
    $(".history", node).open = true;
    const answers = $(".answers", node);
    answers.scrollTop = answers.lastElementChild.offsetTop - answers.offsetTop;
    answers.scrollIntoView({block: "nearest"});
  });
  function lineDiff(before, after) {
    const a = before.split("\n"), b = after.split("\n");
    if (a.length * b.length > 250000) return [...a.map(line => ["del", line]), ...b.map(line => ["add", line])];
    const same = Array.from({length: a.length + 1}, () => new Uint32Array(b.length + 1));
    for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--)
      same[i][j] = a[i] === b[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
    const lines = [];
    let i = 0, j = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { lines.push(["", a[i]]); i++; j++; }
      else if (same[i + 1][j] >= same[i][j + 1]) lines.push(["del", a[i++]]);
      else lines.push(["add", b[j++]]);
    }
    return [...lines, ...a.slice(i).map(line => ["del", line]), ...b.slice(j).map(line => ["add", line])];
  }
  function propose(id, code) {
    const slot = $(".proposal-slot", nodeOf(id));
    const before = sourceOf(id).replace(/\n$/, ""), after = code.replace(/\n$/, "");
    const lines = before ? lineDiff(before, after) : after.split("\n").map(line => ["add", line]);
    const use = async () => patch(id, cellOf(id).kind === "code" ? {source: code} : {source: code, kind: "code"});
    slot.replaceChildren(el("div", {class: "stack proposal", role: "group", "aria-label": "Proposed code"},
      el("b", {}, before ? "Proposed change" : "Proposed code"),
      el("div", {class: "diff"}, lines.map(([kind, line]) => el("div", {class: kind}, {add: "+ ", del: "- "}[kind] || "  ", line))),
      el("div", {class: "row"},
        el("button", {class: "pri", onclick: act(async () => { if (await use()) { await run(id); nodeOf(id)?.scrollIntoView({block: "nearest"}); } })}, "Use and run"),
        el("button", {onclick: use}, "Use this code"),
        el("button", {class: "ghost", onclick: () => { slot.replaceChildren(); slot.hidden = true; }}, "Discard"))));
    slot.hidden = false;
    slot.scrollIntoView({block: "nearest"});
  }

  /* Notebook menu, import and export */
  const kernel = act(async action => { showKernel(await call("/kernel/" + action, "POST")); });
  const credits = () => localStorage.getItem(CREDITS) === "1";
  function notebookItems() {
    const chosen = notebook.engine_id || engines[0]?.id;
    return [
      {label: "Rename", icon: "edit", run: act(async () => {
        const name = await ui.ask({title: "Rename notebook", label: "Name", value: notebook.name, maxLength: 120});
        if (name) { notebook.name = (await call("", "PATCH", {name})).name; $("#title").textContent = notebook.name; }
      })},
      {label: "Restart", icon: "retry", help: "Forgets all variables", run: () => kernel("restart")},
      {label: "Turn off", icon: "stop", help: "Frees the memory; the next run starts it again", disabled: notebook.kernel.state === "stopped", run: () => kernel("shutdown")},
      "line",
      {title: engines.length ? "Model for Ask" : "Ask needs a local model. Add one under Settings, Connections."},
      ...engines.map(engine => ({label: engine.name, help: engine.model, checked: engine.id === chosen, run: act(() => useModel(engine.id))})),
      "line",
      {label: "Export PDF", icon: "download", help: "Text, results and pictures, without the code", run: exportPdf},
      el("label", {role: "menuitemcheckbox", "aria-checked": String(credits()), tabindex: "-1"}, el("span", {}, "Name the models in the PDF"),
        el("input", {type: "checkbox", id: "creditModels", tabindex: "-1", checked: credits(), onchange: event => {
          localStorage.setItem(CREDITS, event.target.checked ? "1" : "0");
          event.target.parentElement.setAttribute("aria-checked", String(event.target.checked));
        }})),
      {label: "Export notebook", icon: "download", help: "A .ipynb file, also for Jupyter", run: act(async () => {
        const url = URL.createObjectURL(new Blob([JSON.stringify(await call("/export"), null, 1)], {type: "application/x-ipynb+json"}));
        save(url, (notebook.name.replace(/[^\w.-]+/g, "_") || "notebook") + ".ipynb");
        URL.revokeObjectURL(url);
      })},
      "line",
      {label: "Delete notebook", icon: "trash", danger: true, run: act(async () => {
        if (!await ui.confirm({title: `Delete "${notebook.name}"?`, text: "Its cells, results and files are gone for good.", action: "Delete notebook"})) return;
        await call("", "DELETE");
        await showList();
      })},
    ];
  }
  const exportPdf = act(async () => {
    notice("Writing the PDF...");
    const file = await call("/pdf", "POST", {include_code: false, include_models: credits()});
    await loadFiles();
    save(file.url, file.name);
    notice(`${file.name} is saved, also under Files (${kilobytes(file.size)}).`);
  });
  const importNotebook = act(async file => {
    let data;
    try { data = JSON.parse(await file.text()); } catch { throw new Error(`${file.name} is not a notebook file (.ipynb).`); }
    const made = await api("notebooks/import", "POST", {notebook: data, name: file.name.replace(/\.ipynb$/i, "").slice(0, 120) || "Imported notebook"});
    await open(made.id);
    notice("Imported. The results are the saved ones; run the cells to renew them.");
  });
  async function salesReport(csv) {
    await open((await api("notebooks/sales-report", "POST", {csv})).id);
    notice("Press Run all, then choose Export PDF in the notebook menu.");
  }
  function chooseTable() {
    const file = el("input", {type: "file", accept: ".csv,text/csv", id: "salesCsv"});
    const error = el("p", {class: "field-error", role: "alert", icon: "warn", hidden: true});
    const form = el("form", {class: "stack"}, el("div", {class: "dialog-head"}, el("h2", {id: "salesTitle"}, "PDF report from a sales table")),
      ui.field("CSV file", file, "Up to 90 KB, UTF-8, with the columns region, units and price."), error,
      el("div", {class: "dialog-actions"}, el("button", {onclick: () => box.close()}, "Cancel"), el("button", {class: "pri", type: "submit", id: "buildReport"}, "Create report")));
    const box = el("dialog", {class: "small", "aria-labelledby": "salesTitle"}, form);
    form.onsubmit = async event => {
      event.preventDefault();
      try {
        const chosen = file.files[0];
        if (!chosen || chosen.size > 90000) throw new Error("Choose a CSV file up to 90 KB.");
        await salesReport(new TextDecoder("utf-8", {fatal: true, ignoreBOM: true}).decode(await chosen.arrayBuffer()));
        box.close();
      } catch (reason) { error.textContent = reason instanceof TypeError ? "The file is not UTF-8 text." : reason.message; error.hidden = false; }
    };
    box.onclose = () => box.remove();
    document.body.append(box);
    box.showModal();
  }
  ui.menu($("#importMenu"), () => [
    {label: "Notebook", icon: "notebook", help: "A .ipynb file", run: () => $("#importFile").click()},
    {label: "Sales table", icon: "file", help: "A CSV file, made into a PDF report", run: chooseTable},
  ]);
  ui.menu($("#notebookMenu"), notebookItems, {align: "end"});
  $("#importFile").onchange = async event => {
    const file = event.target.files[0];
    if (file) await importNotebook(file);
    event.target.value = "";
  };
  $("#newNotebook").onclick = act(async () => {
    await open((await api("notebooks", "POST", {name: "Untitled notebook"})).id);
    $("textarea.code").focus();
  });
  $("#sampleReport").onclick = act(() => salesReport("region,units,price\nNorth,4,12.50\nSouth,6,10\nNorth,2,8"));
  $("#showList").onclick = act(showList);
  $("#runAll").onclick = runAll;
  $("#interrupt").onclick = () => kernel("interrupt");
  document.querySelectorAll("[data-add]").forEach(button => { button.onclick = () => add(button.dataset.add); });

  act(async () => {
    const auth = await api("auth/status");
    if (auth.configured && (!auth.authenticated || auth.role !== "owner")) { $("#login").hidden = false; return; }
    csrf = auth.csrf || "";
    await showListOrLast(sessionStorage.getItem(OPEN));
  })();
  async function showListOrLast(last) {
    await showList();
    if (last && $(`#list [data-id="${CSS.escape(last)}"]`)) await open(last);
  }
})();
