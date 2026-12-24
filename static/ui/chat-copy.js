// A working copy of the project for one chat: make it, bring its work back, remove it (tq_arena/chat_copy.py).
"use strict";
window.chatCopy = (() => {
  const el = ui.el, BASE = "/api/copies";
  const files = n => n === 1 ? "1 file" : `${n} files`, commits = n => n === 1 ? "1 commit" : `${n} commits`;

  async function open(folder) {
    const chat = sessionId, body = el("div", {class: "stack"});
    const box = ui.dialog("chatCopy", "Own copy for this chat", [body]);

    async function load() {
      const loaded = ui.loading(body);
      try { draw(await api(`${BASE}?${new URLSearchParams({folder})}`)); }
      catch (error) { body.replaceChildren(ui.empty(error.message)); } finally { loaded(); }
    }
    // The page may show another chat by now: the folder is saved for the chat that this dialog was opened in.
    async function workIn(place) {
      await saveChatFolder(chat, place, chatWorkspaceMode);
      folder = place;
    }
    const button = (label, working, work, props = {}) => el("button", {...props, onclick: event => ui.busy(event.currentTarget, working, async () => {
      if (sessionId !== chat) return box.close();
      try { await work(); } catch (error) { ui.notice(error.message, true); }
    })}, label);

    function draw(state) {
      const mine = state.copy, target = state.source_branch || "the project folder";
      const parts = mine ? [
        el("p", {}, "This chat works in its own copy, on branch ", el("b", {}, mine.branch || "(none)"), ". Other chats do not see its files."),
        el("p", {class: "help"}, `${mine.unsaved ? files(mine.unsaved) + " not committed" : "Everything is committed"}, ${commits(mine.commits)} not in ${target} yet.`),
        mine.unsaved > 0 && el("p", {class: "help"}, "Commit or undo the open changes before you bring the work back or remove the copy."),
        el("div", {class: "dialog-actions"},
          button("Changes", "Opening...", async () => { box.close(); folderChanges.open(folder); }),
          button("Remove the copy", "Removing...", () => remove(mine, state, true), {class: "danger", disabled: mine.unsaved > 0}),
          button(`Bring back into ${target}`, "Merging...", async () => {
            const done = await post(BASE + "/bring-back", {folder});
            ui.notice(`${commits(done.commits)} added to ${done.branch || "the project folder"}.`);
            await load();
          }, {class: "pri", disabled: mine.unsaved > 0 || !mine.commits}))
      ] : [
        el("p", {}, "The model then changes files in a copy of the project, on a branch of its own. Your files and other chats stay as they are until you bring the work back."),
        el("p", {class: "help"}, "The copy starts from the last commit. Files that git leaves out, such as installed packages, are not in it.",
          state.source_unsaved > 0 && ` ${files(state.source_unsaved)} in your folder ${state.source_unsaved === 1 ? "is" : "are"} not committed, so the copy does not have ${state.source_unsaved === 1 ? "that change" : "those changes"}.`),
        !state.can_copy && el("p", {class: "help"}, "Make the first commit in this folder, then a copy can start from it."),
        el("div", {class: "dialog-actions"}, button("Make a copy", "Making the copy...", async () => {
          const made = await post(BASE, {folder, name: $("#chatTitle").textContent});
          await workIn(made.folder);
          ui.notice(`This chat now works on branch ${made.branch}.`);
          await load();
        }, {class: "pri", disabled: !state.can_copy}))
      ];
      if (state.others.length) parts.push(el("h3", {}, "Other copies of this project"), el("div", {class: "changes"}, ...state.others.map(other =>
        el("div", {class: "change-head"}, el("span", {class: "change-file"}, el("b", {}, other.branch || other.name),
          el("small", {}, `${files(other.unsaved)} not committed, ${commits(other.commits)} not in ${target}`)),
          button("Work in it", "Opening...", async () => { await workIn(other.folder); await load(); }),
          button("Remove", "Removing...", () => remove(other, state, false), {class: "danger", disabled: other.unsaved > 0, "aria-label": "Remove " + (other.branch || other.name)})))));
      body.replaceChildren(...parts.filter(Boolean));
    }

    async function remove(copy, state, mine) {
      const text = [copy.commits ? `${commits(copy.commits)} not brought back: the branch ${copy.branch} stays in the repository.` : "All its commits are in your project.",
        copy.ignored_count > 0 && `Files that git leaves out are deleted: ${copy.ignored.join(", ")}${copy.ignored_count > copy.ignored.length ? " and more" : ""}.`,
        mine && "This chat goes back to the project folder."].filter(Boolean).join(" ");
      if (!await ui.confirm({title: `Remove the copy ${copy.name}?`, text, action: "Remove"})) return;
      if (mine) await workIn(state.source);
      try { await post(BASE + "/remove", {folder: copy.folder}); ui.notice("The copy is removed."); } finally { await load(); }
    }
    await load();
  }
  return {open};
})();
