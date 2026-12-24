// Changes in the project folder: the files, what is different in each, undo, commit and pull request.
// The server (tq_arena/changes.py) does the work with the user's own git and gh.
"use strict";
window.folderChanges = (() => {
  const el = ui.el, BASE = "/api/changes";
  const WORDS = {new: "New", changed: "Changed", deleted: "Deleted", conflict: "Conflict"};
  const files = n => n === 1 ? "1 file" : `${n} files`;
  const ask = (path, values) => api(`${BASE}${path}?${new URLSearchParams(values)}`);

  function lines(text) {
    const box = el("div", {class: "change-text", tabindex: "0", role: "region", "aria-label": "Differences"});
    const start = text.search(/^@@/m);
    if (start < 0) return el("p", {class: "help"}, /^Binary files/m.test(text) ? "This is not a text file." : "Only the name or the rights of this file are different.");
    for (const line of text.slice(start).replace(/\n$/, "").split("\n"))
      box.append(el("div", {class: {"+": "add", "-": "del", "@": "at"}[line[0]]}, line || " "));
    return box;
  }

  async function open(folder) {
    const body = el("div", {class: "stack"}), undone = el("div", {class: "stack", role: "status"});
    const box = ui.dialog("folderChanges", "Changes", [el("p", {class: "help"}, "In " + folder), undone, body], {class: "wide"});
    let against = "", state = null, turn = 0, message = "", branch = "";
    const picked = new Set(), opened = new Set();

    async function load() {
      const mine = ++turn;
      if (!state) body.replaceChildren();
      const loaded = ui.loading(body);
      try {
        const found = await ask("", {folder, against});
        if (mine !== turn) return;
        const before = new Set(state?.files.map(f => f.path));
        for (const f of found.files) if (!before.has(f.path) && f.kind !== "conflict") picked.add(f.path);
        for (const path of [...picked]) if (!found.files.some(f => f.path === path && f.kind !== "conflict")) picked.delete(path);
        state = found;
        draw();
      } catch (error) { if (mine === turn) body.replaceChildren(ui.empty(error.message)); } finally { loaded(); }
    }

    function row(file) {
      const difference = el("div", {hidden: true}), name = "Choose " + file.path;
      const tick = !against && el("input", {type: "checkbox", "aria-label": name, checked: picked.has(file.path), disabled: file.kind === "conflict",
        onchange: () => { tick.checked ? picked.add(file.path) : picked.delete(file.path); buttons(); }});
      const show = el("button", {class: "change-file", "aria-expanded": "false", onclick: () => toggle(difference.hidden)},
        el("b", {}, file.path), el("small", {}, WORDS[file.kind], file.lines && `, ${file.lines[0]} added, ${file.lines[1]} removed`));
      async function toggle(on) {
        show.setAttribute("aria-expanded", String(on));
        difference.hidden = !on;
        on ? opened.add(file.path) : opened.delete(file.path);
        if (!on) return;
        difference.replaceChildren();
        const loaded = ui.loading(difference);
        try {
          const found = await ask("/diff", {folder, path: file.path, against});
          difference.replaceChildren(lines(found.diff), ...(found.cut ? [el("p", {class: "help"}, "The rest of this file is not shown.")] : []));
        } catch (error) { difference.replaceChildren(el("p", {class: "help"}, error.message)); } finally { loaded(); }
      }
      if (opened.has(file.path)) toggle(true);
      return el("div", {class: "change"}, el("div", {class: "change-head"}, tick, show), difference);
    }

    const undoButton = el("button", {class: "danger", onclick: event => undo(event.currentTarget)}), commitButton = el("button", {class: "pri", onclick: event => commit(event.currentTarget)});
    function buttons() {
      undoButton.textContent = `Undo ${files(picked.size)}`;
      commitButton.textContent = `Commit ${files(picked.size)}`;
      undoButton.disabled = commitButton.disabled = !picked.size;
    }

    function draw() {
      const own = state.branch && state.branch !== state.base;
      const look = el("select", {"aria-label": "Compare with", onchange: () => { against = look.value; state = null; opened.clear(); load(); }},
        new Option("Not committed yet", ""), state.base && new Option(`Everything since ${state.base}`, "branch"));
      look.value = against;
      const parts = [el("div", {class: "row"}, look, el("button", {icon: "retry", onclick: load}, "Look again"),
        el("span", {class: "help"}, state.branch ? `Branch ${state.branch}` : "No branch", state.commits > 0 && own && `, ${state.commits} ahead of ${state.base}`))];
      parts.push(state.files.length ? el("div", {class: "changes"}, ...state.files.map(row)) : ui.empty(against ? "This branch has no changes." : "Everything is committed."));
      if (state.left_out) parts.push(el("p", {class: "help"}, `${state.left_out} more files are not shown.`));
      if (!against && state.files.length) {
        const text = el("textarea", {rows: 2, value: message, placeholder: "What did you change?", oninput: () => { message = text.value; }});
        const name = el("input", {value: branch, placeholder: state.branch || "", autocomplete: "off", oninput: () => { branch = name.value.trim(); }});
        parts.push(ui.field("Message", text), ui.field("New branch (optional)", name), el("div", {class: "dialog-actions"}, undoButton, commitButton));
        buttons();
      }
      if (own && state.commits > 0 && state.github) parts.push(el("div", {class: "dialog-actions"}, el("button", {onclick: request}, "Open a pull request")));
      body.replaceChildren(...parts);
    }

    async function undo(button) {
      const paths = [...picked];
      if (!await ui.confirm({title: `Undo ${files(paths.length)}?`, text: "They go back to the last commit, and new files are removed. You can put the changes back.", action: "Undo"})) return;
      await ui.busy(button, "Undoing...", async () => {
        try {
          const saved = await post(BASE + "/undo", {folder, paths});
          const back = el("div", {class: "row"}, el("span", {}, `${files(saved.files)} undone.`), el("button", {onclick: event => ui.busy(event.currentTarget, "Putting back...", async () => {
            try {
              await post(BASE + "/put-back", {folder, undo: saved.undo});
              back.remove();
              await load();
            } catch (error) { ui.notice(error.message, true); }
          })}, "Put back"));
          undone.append(back);
          await load();
        } catch (error) { ui.notice(error.message, true); }
      });
    }

    async function commit(button) {
      if (!message.trim()) { ui.notice("Write what you changed.", true); return body.querySelector("textarea").focus(); }
      await ui.busy(button, "Committing...", async () => {
        try {
          const made = await post(BASE + "/commit", {folder, paths: [...picked], message, branch});
          message = branch = "";
          ui.notice(`Commit ${made.commit} is on ${made.branch || "no branch"}.`);
        } catch (error) { ui.notice(error.message, true); }
        await load();
      });
    }

    function request() {
      const title = el("input", {}), text = el("textarea", {rows: 5});
      const send = el("button", {class: "pri", onclick: () => ui.busy(send, "Sending...", async () => {
        if (!title.value.trim()) return title.focus();
        try {
          const made = await post(BASE + "/pull-request", {folder, title: title.value, text: text.value});
          form.close();
          undone.append(el("p", {}, "The pull request is open: ", el("a", {href: made.url, target: "_blank", rel: "noopener"}, made.url)));
        } catch (error) { ui.notice(error.message, true); }
      })}, "Send to GitHub");
      const form = ui.dialog("pullRequest", "Open a pull request", [
        el("p", {class: "help"}, `Sends branch ${state.branch} (${state.commits === 1 ? "1 commit" : state.commits + " commits"}) to ${state.github} and asks to add it to ${state.base}. People who can see that repository will see it.`),
        ui.field("Title", title), ui.field("Description", text), el("div", {class: "dialog-actions"}, send)]);
      title.focus();
    }
    await load();
  }
  return {open};
})();
