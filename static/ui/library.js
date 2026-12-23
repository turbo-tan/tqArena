// The Library place (?view=library&section=...): documents, collections that a chat can search, memory and prompts.
// What one chat or Room uses from it is chosen in the small dialog below (window.arenaPickKnowledge), also in the + menu.
"use strict";
window.library = (() => {
  const SECTIONS = [["documents", "Documents", "file", true], ["collections", "Collections", "library"], ["memory", "Memory", "think"], ["prompts", "Prompts", "edit"]];
  const OLD = {knowledge: "collections", templates: "prompts"};  // names in older links
  const el = ui.el, page = $("#libraryPanel"), tabs = $("#libraryTabs");
  const isOwner = () => (window.arenaAccount?.role || "owner") === "owner", canEdit = () => window.arenaAccount?.role !== "viewer";
  const put = (path, body) => api(path, {method: "PUT", body: JSON.stringify(body)}), remove = path => api(path, {method: "DELETE"});
  let open = "documents", inside = null, turn = 0;

  // The chat or Room that was open last. The Library shows and changes what that one uses.
  function scope() {
    const room = arenaShell.talk === "room" && window.currentArenaRoom?.();
    return room ? {id: "room:" + room.id, name: "Room", place: "room"} : {id: "chat:" + sessionId, name: "chat", place: "chat"};
  }
  const bindingPath = id => "/api/workspace/bindings/" + encodeURIComponent(id);
  const head = (title, help, ...buttons) => el("div", {class: "section-head"}, el("div", {}, el("h2", {}, title), el("p", {class: "help"}, help)), ...buttons);
  const back = label => el("button", {class: "ghost back", icon: "back", onclick: () => { inside = null; action(draw); }}, label);
  const date = seconds => new Date(seconds * 1000).toLocaleDateString([], {dateStyle: "medium"});
  const documentsWord = count => count === 1 ? "1 document" : count + " documents";

  // A form in a dialog. save() returns nothing, or throws the words for the person.
  function form({id, title, parts, action: word, save, first}) {
    const error = el("p", {class: "field-error", role: "alert", icon: "warn", hidden: true}), go = el("button", {class: "pri", type: "submit"}, word);
    const node = el("form", {class: "stack", method: "dialog"}, ...parts, error, el("div", {class: "dialog-actions"}, el("button", {onclick: () => box.close()}, "Cancel"), go));
    node.onsubmit = event => {
      event.preventDefault();
      error.hidden = true;
      ui.busy(go, "Saving...", async () => {
        try { await save(); box.close(); } catch (problem) { error.textContent = problem.message; error.hidden = false; problem.field?.focus(); }
      });
    };
    const box = window.addins.dialog(id, title, [node]);
    (first || $("input,textarea,select", node)).focus();
    return box;
  }
  const missing = (text, field) => Object.assign(new Error(text), {field});

  /* One dialog to add a file or pasted text, for documents and for collections */
  function addDialog({title, accept, help, chat, save}) {
    const file = el("input", {type: "file", accept, id: "addFile"}), name = el("input", {id: "addTitle", maxlength: 120, placeholder: "For example Meeting notes"}), text = el("textarea", {id: "addText", rows: 7});
    const use = el("input", {type: "checkbox", id: "addToChat"});
    use.checked = true;
    form({id: "addDocument", title, action: "Add", first: file, parts: [ui.field("File", file, help), el("details", {class: "fold"}, el("summary", {}, "Paste text instead"), el("div", {class: "stack"}, ui.field("Title", name), ui.field("Text", text))),
      chat && el("label", {class: "check"}, use, "Use it in the open chat")], save: async () => {
      if (!file.files.length && !text.value.trim()) throw missing("Choose a file or paste some text first.", file);
      await save({file: file.files[0], title: name.value.trim() || "Pasted text", text: text.value, chat: use.checked});
    }});
  }

  /* Documents */
  async function drawDocuments(current) {
    if (inside) return drawDocument(current);
    const {documents: all} = await api("/api/documents");
    if (current !== turn) return;
    const add = () => addDialog({title: "Add a document", chat: true, accept: ".txt,.md,.html,.htm,.pdf,.docx", help: "Text, Markdown, web page, PDF or Word, up to 20 MB.", save: async value => {
      const file = value.file || new File([value.text], value.title.replace(/[^\w .,()'&-]+/g, " ").slice(0, 120) + ".txt", {type: "text/plain"});
      const {done} = await documents.add(file, {chat: value.chat});
      await draw();
      done.then(() => { if (open === "documents" && arenaShell.place === "library" && !inside) action(draw); });
    }});
    page.replaceChildren(head("Documents", "Files that your chats can answer from. They stay on this computer and your own network.", el("button", {class: "pri", icon: "plus", id: "documentAdd", onclick: add}, "Add a document")),
      all.length ? el("div", {class: "card-list"}, ...all.map(doc => {
        const more = ui.iconButton("more", "More for " + doc.name), here = documents.inChat(doc.id);
        ui.menu(more, () => [{label: "Show passages", icon: "file", run: () => openDocument(doc.id)}, {label: "Read again", icon: "retry", run: () => action(async () => { await documents.process(doc.id, true); await draw(); })}, "line",
          {label: "Delete", icon: "trash", danger: true, run: () => action(async () => {
            if (!await ui.confirm({title: "Delete document?", text: `${doc.name} and its labels are deleted, and it is removed from every chat. This cannot be undone.`, action: "Delete document"})) return;
            await remove("/api/documents/" + doc.id);
            await documents.refresh();
            await draw();
          })}], {align: "end"});
        const reading = documents.progress[doc.id]?.running;
        return el("article", {class: "card item", "aria-label": doc.name}, el("button", {class: "item-open", onclick: () => openDocument(doc.id)}, el("b", {icon: "file"}, doc.name),
          el("small", {}, [doc.pages && (doc.pages === 1 ? "1 page" : doc.pages + " pages"), documents.passages(doc.passages), documents.size(doc.size), reading && "being read", here && "in the open chat"].filter(Boolean).join(", "))),
          el("button", {onclick: () => action(async () => { if (!here) await documents.bind(doc); arenaShell.go("chat"); $("#prompt").focus(); })}, "Ask about it"), more);
      })) : ui.empty("No documents yet. Add one here, or with the plus button beside a message."));
  }
  const openDocument = id => { inside = id; action(draw); };
  async function drawDocument(current) {
    const doc = await api("/api/documents/" + inside).catch(() => { inside = null; return null; });
    await documents.loadSettings().catch(() => {});
    if (current !== turn) return;
    if (!doc) return draw();
    const count = new Map();
    for (const passage of doc.passages) count.set(passage.category || "", (count.get(passage.category || "") || 0) + 1);
    const list = el("div", {class: "card-list", id: "documentPassages"}), note = el("p", {class: "help"});
    const filter = el("select", {id: "documentTopic"}, new Option(`All (${doc.passages.length})`, "*"), ...[...count].map(([name, number]) => new Option(`${name || "No label"} (${number})`, name)));
    const show = () => {
      const some = doc.passages.filter(passage => filter.value === "*" || (passage.category || "") === filter.value);
      list.replaceChildren(...some.slice(0, 300).map(passage => documents.passageView(passage)));
      note.textContent = some.length > 300 ? `These are the first 300 of ${some.length} passages. Choose a label to see fewer.` : "";
    };
    filter.onchange = show;
    show();
    page.replaceChildren(back("All documents"), head(doc.name, [documents.passages(doc.passages.length), doc.pages && (doc.pages === 1 ? "1 page" : doc.pages + " pages"), documents.size(doc.size)].filter(Boolean).join(", ")),
      ...(count.size > 1 ? [ui.field("Label", filter)] : []), list, note);
  }

  /* What the open chat or Room uses */
  async function contextCard() {
    const now = scope(), [{collections}, binding] = await Promise.all([api("/api/knowledge"), api(bindingPath(now.id))]);
    const names = collections.filter(item => binding.collection_ids.includes(item.id)).map(item => item.name);
    if (binding.use_memory) names.push(binding.memory_project ? `memory of ${binding.memory_project}` : "your memory");
    const button = el("button", {id: "contextChange", onclick: () => window.arenaPickKnowledge(now.id)}, names.length ? "Change" : "Choose");
    return {collections, node: el("div", {class: "card item", id: "contextCard"}, el("div", {class: "grow"}, el("b", {}, `The open ${now.name} uses`), el("p", {class: "help"}, names.join(", ") || "Nothing from the Library")), canEdit() && button)};
  }

  /* Collections */
  async function drawCollections(current) {
    const {collections, node} = await contextCard();
    if (current !== turn) return;
    const chosen = collections.find(item => item.id === inside);
    if (chosen) return drawCollection(chosen, current);
    inside = null;
    page.replaceChildren(head("Collections", "Groups of documents. A model searches the ones you choose before it answers, and links to what it found.", canEdit() && el("button", {class: "pri", icon: "plus", id: "collectionAdd", onclick: newCollection}, "New collection")),
      node, collections.length ? el("div", {class: "card-list"}, ...collections.map(item => el("article", {class: "card item", "aria-label": item.name},
        el("button", {class: "item-open", onclick: () => { inside = item.id; action(draw); }}, el("b", {icon: "library"}, item.name), el("small", {}, `${documentsWord(item.document_count)}, ${item.embedding ? "searched by words and meaning" : "searched by words"}`)),
        el("button", {onclick: () => { inside = item.id; action(draw); }}, "Open")))) : ui.empty("No collections yet."));
  }
  function newCollection() {
    const name = el("input", {id: "collectionName", maxlength: 100, autocomplete: "off", placeholder: "For example Garden notes"});
    const engine = el("select", {id: "collectionEngine"}, new Option("No, search by words", ""), ...cfg.engines.filter(item => item.base_url !== "mock").map(item => new Option(item.name, item.id))), model = el("input", {id: "collectionModel", autocomplete: "off", spellcheck: "false"});
    const modelField = ui.field("Model name", model, "The texts and your questions are sent to this connection.");
    engine.onchange = () => { modelField.hidden = !engine.value; };
    modelField.hidden = true;
    form({id: "collectionDialog", title: "New collection", action: "Create", parts: [ui.field("Name", name), isOwner() && el("details", {class: "fold"}, el("summary", {}, "Advanced"), el("div", {class: "stack"}, ui.field("Also search by meaning", engine, "Needs a server with an embedding model."), modelField))], save: async () => {
      if (!name.value.trim()) throw missing("Enter a name first.", name);
      if (engine.value && !model.value.trim()) throw missing("Enter the name of the model for search by meaning.", model);
      inside = (await post("/api/knowledge", {name: name.value, ...(engine.value ? {embedding_engine_id: engine.value, embedding_model: model.value.trim()} : {})})).id;
      await draw();
    }});
  }
  async function drawCollection(item, current) {
    const {documents: docs} = await api(`/api/knowledge/${item.id}/documents`), path = "/api/knowledge/" + item.id;
    if (current !== turn) return;
    const add = () => addDialog({title: "Add to " + item.name, accept: ".txt,.md,.csv,.json,.py,.js,.html,.pdf", help: "Text, code or a PDF with text, up to 20 MB.", save: async value => {
      if (value.file) {
        const data = new FormData();
        data.append("file", value.file);
        await api(path + "/files", {method: "POST", body: data});
      } else await post(path + "/documents", {title: value.title, text: value.text});
      await draw();
    }});
    const words = el("input", {type: "search", id: "collectionSearch", "aria-label": "Search this collection", placeholder: "See what a question would find"}), found = el("div", {class: "stack", role: "status"});
    const search = el("form", {class: "row search-row", onsubmit: event => { event.preventDefault(); action(async () => {
      if (!words.value.trim()) return words.focus();
      const {sources} = await post("/api/knowledge/search", {collection_ids: [item.id], query: words.value});
      found.replaceChildren(...(sources.length ? sources.map(source => el("details", {class: "fold"}, el("summary", {}, `${source.title}, passage ${source.ordinal + 1}`), el("pre", {}, source.text))) : [el("p", {class: "help"}, "Nothing found.")]));
    }); }}, words, el("button", {type: "submit", icon: "search"}, "Search"));
    const more = ui.iconButton("more", "More for " + item.name);
    ui.menu(more, () => [{label: "Delete collection", icon: "trash", danger: true, run: () => action(async () => {
      if (!await ui.confirm({title: "Delete collection?", text: `${item.name} and its documents are deleted. Answers that quoted them stay.`, action: "Delete collection"})) return;
      await remove(path);
      inside = null;
      await draw();
    })}], {align: "end"});
    page.replaceChildren(back("All collections"), head(item.name, item.embedding ? "Searched by words and meaning." : "Searched by words.", canEdit() && el("button", {class: "pri", icon: "plus", onclick: add}, "Add a document"), canEdit() && more),
      docs.length ? el("div", {class: "card-list"}, ...docs.map(doc => el("div", {class: "card item"}, el("div", {class: "grow"}, el("b", {icon: "file"}, doc.title), el("p", {class: "help"}, documents.passages(doc.chunk_count))),
        canEdit() && ui.iconButton("trash", "Remove " + doc.title, () => action(async () => {
          if (!await ui.confirm({title: "Remove document?", text: doc.title + " is no longer searched. Answers that used it stay.", action: "Remove document"})) return;
          await remove(`${path}/documents/${doc.id}`);
          await draw();
        }))))) : ui.empty("Nothing in it yet."), ...(docs.length ? [search, found] : []));
  }

  /* Memory */
  async function drawMemory(current) {
    const [{node}, {items}] = await Promise.all([contextCard(), api("/api/workspace/memories")]);
    if (current !== turn) return;
    const projects = [...new Set(items.map(item => item.project).filter(Boolean))].sort(), list = el("div", {class: "card-list", id: "memoryList"});
    const filter = el("select", {id: "memoryFilter"}, new Option("Everything", "*"), new Option("Personal", ""), ...projects.map(name => new Option(name, name)));
    const show = () => list.replaceChildren(...items.filter(item => filter.value === "*" || (item.project || "") === filter.value).map(row));
    function row(item) {
      const toggle = el("input", {type: "checkbox", role: "switch", class: "switch", "aria-label": "Use this memory", disabled: !canEdit(), onchange: () => action(async () => {
        try { await put("/api/workspace/memories/" + item.id, {content: item.content, enabled: toggle.checked}); item.enabled = toggle.checked; } catch (error) { toggle.checked = item.enabled; throw error; }
      })});
      toggle.checked = item.enabled;
      const more = ui.iconButton("more", "More for this memory");
      ui.menu(more, () => [{label: "Edit", icon: "edit", run: () => edit(item, projects)}, item.source?.session_id && item.source.message_id && {label: "Open the message", icon: "chat", run: () => action(async () => {
        if (!await window.openSourceMessage(item.source)) throw new Error("This message is no longer in a saved chat.");
      })}, "line", {label: "Delete", icon: "trash", danger: true, run: () => action(async () => {
        if (!await ui.confirm({title: "Delete this memory?", text: item.content.slice(0, 200), action: "Delete"})) return;
        await remove("/api/workspace/memories/" + item.id);
        await draw();
      })}], {align: "end"});
      return el("article", {class: "card item"}, el("div", {class: "grow"}, el("p", {class: "memory-text"}, item.content), el("p", {class: "help"}, [item.project || "Personal", item.updated && date(item.updated)].filter(Boolean).join(", "))), toggle, canEdit() && more);
    }
    filter.onchange = show;
    show();
    const importMenu = el("button", {icon: "upload", id: "memoryImport"}, "Import");
    ui.menu(importMenu, () => [{label: "From a session file", help: "A JSONL file of a coding tool", run: () => importFile(projects)}, isOwner() && {label: "From Moraine", help: "Decisions from your recorded sessions", run: () => importMoraine(projects)}], {align: "end"});
    page.replaceChildren(head("Memory", "Facts and decisions that a chat can use when you allow it there.", ...(canEdit() ? [importMenu, el("button", {class: "pri", icon: "plus", id: "memoryAdd", onclick: () => edit(null, projects)}, "Add a memory")] : [])), node,
      ...(projects.length ? [ui.field("Show", filter)] : []), items.length ? list : ui.empty("Nothing saved yet. You can also press Remember this in the menu of your own message."));
  }
  function projectField(projects, value = "", help = "Leave it empty for things about you.") {
    const input = el("input", {id: "memoryProject", maxlength: 64, autocomplete: "off", list: "memoryProjects", placeholder: "For example reef-game"});
    input.value = value;
    const node = ui.field("Project", input, help);
    node.append(el("datalist", {id: "memoryProjects"}, ...projects.map(name => new Option(name, name))));
    return {node, input};
  }
  function edit(item, projects) {
    const content = el("textarea", {id: "memoryText", rows: 4, maxlength: 2000}), project = projectField(projects, item?.project);
    content.value = item?.content || "";
    form({id: "memoryDialog", title: item ? "Edit memory" : "Add a memory", action: "Save", parts: [ui.field("What to remember", content), project.node], save: async () => {
      if (!content.value.trim()) throw missing("Write what to remember first.", content);
      const value = {content: content.value, project: project.input.value.trim(), enabled: item ? item.enabled : true};
      if (item) await put("/api/workspace/memories/" + item.id, value); else await post("/api/workspace/memories", value);
      await draw();
    }});
  }
  function importFile(projects) {
    const file = el("input", {type: "file", accept: ".jsonl", id: "memoryFile"}), project = projectField(projects, "", "The project that gets the memories.");
    form({id: "memoryImportDialog", title: "Import from a session file", action: "Import", parts: [ui.field("File", file, "Takes your messages that begin with /remember. Up to 256 KB."), project.node], save: async () => {
      if (!file.files.length) throw missing("Choose a file first.", file);
      if (file.files[0].size > 262144) throw missing("This file is larger than 256 KB.", file);
      if (!project.input.value.trim()) throw missing("Enter a project first.", project.input);
      const result = await post("/api/workspace/project-memory/import", {project: project.input.value.trim(), session: await file.files[0].text()});
      await draw();
      notice(`${result.saved} saved${result.rejected ? `, ${result.rejected} not usable` : ""}.`);
    }});
  }
  function importMoraine(projects) {
    const project = projectField(projects, "", "The project that gets the memories."), folder = el("input", {id: "moraineRoot", autocomplete: "off", placeholder: "/home/me/project"});
    form({id: "memoryImportDialog", title: "Import from Moraine", action: "Import", first: project.input, parts: [project.node, ui.field("Project folder (optional)", folder, "Also takes sessions that ran in this folder but have no project name.")], save: async () => {
      if (!project.input.value.trim()) throw missing("Enter a project first.", project.input);
      const result = await post("/api/workspace/project-memory/import-moraine", {project: project.input.value.trim(), project_root: folder.value.trim()});
      await draw();
      notice(`${result.saved} saved, ${result.existing} were here already${result.rejected ? `, ${result.rejected} not usable` : ""}.${result.full ? " The memory is full. Delete some to import more." : ""}`);
    }});
  }

  /* Prompts */
  const blanks = text => [...new Set([...text.matchAll(/\{\{([a-zA-Z0-9_]+)\}\}/g)].map(match => match[1]))];
  function usePrompt(item) {
    const fill = text => {
      const now = scope();
      arenaShell.go(now.place);
      const field = $(now.place === "room" ? "#roomPrompt" : "#prompt");
      field.value = text;
      field.dispatchEvent(new Event("input", {bubbles: true}));
      field.focus();
    };
    const names = blanks(item.content);
    if (!names.length) return fill(item.content);
    const fields = names.map(name => el("input", {id: "blank-" + name, autocomplete: "off"}));
    form({id: "promptFill", title: item.name, action: "Use prompt", parts: names.map((name, index) => ui.field(name.replace(/_/g, " "), fields[index])), save: async () => {
      const values = Object.fromEntries(names.map((name, index) => [name, fields[index].value]));
      setTimeout(() => fill(item.content.replace(/\{\{([a-zA-Z0-9_]+)\}\}/g, (all, name) => values[name] ?? all)));
    }});
  }
  function editPrompt(item) {
    const name = el("input", {id: "promptName", maxlength: 100, autocomplete: "off", placeholder: "For example Review a text"}), content = el("textarea", {id: "promptText", rows: 7, maxlength: 20000});
    [name.value, content.value] = [item?.name || "", item?.content || ""];
    form({id: "promptDialog", title: item ? "Edit prompt" : "New prompt", action: "Save", parts: [ui.field("Name", name), ui.field("Text", content, "Write {{topic}} where you want to fill in a word each time.")], save: async () => {
      if (!name.value.trim()) throw missing("Enter a name first.", name);
      if (!content.value.trim()) throw missing("Write the prompt first.", content);
      const value = {name: name.value, content: content.value};
      if (item) await put("/api/workspace/templates/" + item.id, value); else await post("/api/workspace/templates", value);
      await draw();
    }});
  }
  async function drawPrompts(current) {
    const {items} = await api("/api/workspace/templates");
    if (current !== turn) return;
    page.replaceChildren(head("Prompts", "Texts that you use again. Using one fills the message box; you still press send.", canEdit() && el("button", {class: "pri", icon: "plus", id: "promptAdd", onclick: () => editPrompt()}, "New prompt")),
      items.length ? el("div", {class: "card-list"}, ...items.map(item => {
        const more = ui.iconButton("more", "More for " + item.name);
        ui.menu(more, () => [{label: "Edit", icon: "edit", run: () => editPrompt(item)}, "line", {label: "Delete", icon: "trash", danger: true, run: () => action(async () => {
          if (!await ui.confirm({title: "Delete prompt?", text: item.name + " is deleted.", action: "Delete prompt"})) return;
          await remove("/api/workspace/templates/" + item.id);
          await draw();
        })}], {align: "end"});
        return el("article", {class: "card item", "aria-label": item.name}, el("div", {class: "grow"}, el("b", {}, item.name), el("p", {class: "help clip"}, item.content)), canEdit() && el("button", {onclick: () => usePrompt(item)}, "Use"), canEdit() && more);
      })) : ui.empty("No prompts yet."));
  }

  /* What a chat or Room uses: the dialog */
  const picker = $("#knowledgePicker"), choices = $("#knowledgeChoices"), line = $("#knowledgePickerStatus"), save = $("#knowledgePickerSave"), memory = $("#knowledgeMemory"), project = $("#knowledgeProject");
  let target = "", loading = 0;
  $("#knowledgePickerClose").onclick = $("#knowledgePickerCancel").onclick = () => picker.close();
  $("#knowledgePickerLibrary").onclick = () => { picker.close(); arenaShell.go("library", {section: "collections"}); };
  memory.onchange = () => { $("#knowledgeProjectField").hidden = !memory.checked; };
  picker.addEventListener("close", () => { loading++; });
  window.arenaPickKnowledge = async id => {
    if (picker.open) return;
    target = id;
    const load = ++loading, room = id.startsWith("room:");
    $("#knowledgePickerHelp").textContent = `A model gets the parts that fit your question before it answers in this ${room ? "Room" : "chat"}.`;
    choices.replaceChildren();
    $("#knowledgeUsed").hidden = true;
    line.textContent = "Loading...";
    save.disabled = true;
    picker.showModal();
    try {
      const [{collections}, binding, {items}, used] = await Promise.all([api("/api/knowledge"), api(bindingPath(id)), api("/api/workspace/memories"), room ? {items: []} : api("/api/workspace/retrievals/" + encodeURIComponent(id.slice(5)))]);
      if (load !== loading) return;
      choices.replaceChildren(...collections.map(item => {
        const input = el("input", {type: "checkbox", value: item.id, "aria-label": item.name});
        input.checked = binding.collection_ids.includes(item.id);
        return el("label", {class: "check"}, input, el("span", {}, item.name, el("small", {class: "help"}, " " + documentsWord(item.document_count))));
      }));
      memory.checked = binding.use_memory;
      project.value = binding.memory_project || "";
      $("#knowledgeProjects").replaceChildren(...[...new Set(items.map(item => item.project).filter(Boolean))].map(name => new Option(name, name)));
      memory.onchange();
      const passages = used.items.slice(0, 3).flatMap(run => run.sources);
      $("#knowledgeUsed").hidden = !passages.length;
      $("#knowledgeUsedList").replaceChildren(...passages.map(source => el("details", {class: "fold"}, el("summary", {}, source.title), el("pre", {}, source.text))));
      line.textContent = collections.length ? "" : "You have no collections yet. Make one in the Library.";
      save.disabled = !canEdit();
    } catch (error) { if (load === loading) line.textContent = error.message; }
  };
  $("#knowledgePickerForm").onsubmit = event => {
    event.preventDefault();
    ui.busy(save, "Saving...", async () => {
      try {
        await put(bindingPath(target), {collection_ids: $$("input:checked", choices).map(input => input.value), use_memory: memory.checked, memory_project: project.value.trim()});
        picker.close();
        if (arenaShell.place === "library") await draw();
      } catch (error) { line.textContent = error.message; }
    });
  };

  /* The page */
  const DRAW = {documents: drawDocuments, collections: drawCollections, memory: drawMemory, prompts: drawPrompts};
  async function draw() { await DRAW[open](++turn); }
  tabs.append(...SECTIONS.map(([id, label, icon]) => el("button", {role: "tab", icon, id: "library-tab-" + id, "aria-controls": "libraryPanel", onclick: () => { inside = null; arenaShell.go("library", {section: id}); }}, label)));
  let wanted = null;
  async function show({section}, isNew) {
    const before = open, asked = OLD[section] || section;
    if (Object.hasOwn(DRAW, asked)) open = asked;
    if (!isOwner() && open === "documents") open = "collections";
    if (isNew || before !== open) inside = null;
    if (wanted) { inside = wanted; wanted = null; }
    for (const [id, , , ownerOnly] of SECTIONS) {
      const tab = $("#library-tab-" + id);
      tab.hidden = Boolean(ownerOnly) && !isOwner();
      tab.setAttribute("aria-selected", String(id === open));
      tab.tabIndex = id === open ? 0 : -1;
    }
    page.setAttribute("aria-labelledby", "library-tab-" + open);
    if (before !== open) page.replaceChildren();
    await arenaReady;
    const done = page.childElementCount ? () => {} : ui.loading(page);
    try { await draw(); } catch (error) { page.replaceChildren(el("p", {class: "field-error", icon: "warn"}, error.message)); } finally { done(); }
  }
  arenaShell.register("library", {show: (options, isNew) => action(() => show(options, isNew))});
  window.arenaOpenDocuments = id => { wanted = id || null; arenaShell.go("library", {section: "documents"}); };
  return {draw};
})();
