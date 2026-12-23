// Settings, Privacy and accounts: the password lock (its button is made with the sign-in code in index.html), two-step
// sign-in, and accounts for other people.
"use strict";
window.accounts = (() => {
  const el = ui.el, isOwner = () => (window.arenaAccount?.role || "owner") === "owner";
  const line = () => el("p", {class: "stat", role: "status"});
  async function run(button, word, status, work) {
    status.textContent = "";
    await ui.busy(button, word, async () => { try { await work(); } catch (error) { status.className = "stat bad"; status.textContent = error.message; } });
  }

  const out = el("button", {id: "accountSignOut", hidden: true}, "Sign out");
  out.onclick = () => action(async () => {
    await api("/api/auth/session", {method: "DELETE"});
    Object.keys(localStorage).filter(key => key.startsWith("tqa.")).forEach(key => localStorage.removeItem(key));
    location.reload();
  });
  $("#privacyActions").append(out);

  /* Two-step sign-in */
  async function drawTwoStep() {
    const card = $("#twoStep");
    if (!window.arenaAccount?.authenticated) return card.replaceChildren(el("h3", {}, "Two-step sign-in"), el("p", {class: "help"}, "Set a password first. Then you can add a code from an app on your phone."));
    const state = await api("/api/auth/mfa/status"), status = line();
    const password = el("input", {type: "password", id: "mfaPassword", autocomplete: "current-password"}), step = el("div", {class: "stack"});
    const head = el("div", {class: "card-head"}, el("h3", {}, "Two-step sign-in"), el("span", {class: "sp"}), el("span", {class: "status", "data-state": state.enabled ? "ready" : "off"}, state.enabled ? "On" : "Off"));
    if (state.enabled) {
      const code = el("input", {id: "mfaCode", autocomplete: "one-time-code", maxlength: 64});
      const off = el("button", {class: "danger", onclick: async () => {
        if (!await ui.confirm({title: "Switch off two-step sign-in?", text: "After this, the password alone is enough to sign in.", action: "Switch off"})) return;
        await run(off, "Switching off...", status, async () => {
          await post("/api/auth/mfa/disable", {password: password.value, code: code.value});
          await drawTwoStep();
          notice("Two-step sign-in is off. Other devices were signed out.");
        });
      }}, "Switch off two-step sign-in");
      return card.replaceChildren(head, el("p", {class: "help"}, `You sign in with your password and a code from your phone. Recovery codes left: ${state.recovery_remaining}.`),
        el("details", {class: "fold"}, el("summary", {}, "Switch it off"), el("div", {class: "stack"}, ui.field("Your password", password), ui.field("Code from your app, or a recovery code", code), el("div", {class: "row"}, off), status)));
    }
    const begin = el("button", {onclick: () => run(begin, "Preparing...", status, async () => {
      if (!password.value) { password.focus(); throw new Error("Enter your password first."); }
      const setup = await post("/api/auth/mfa/setup", {password: password.value});
      password.value = "";
      const secret = el("input", {id: "mfaSecret", readonly: true}), code = el("input", {id: "mfaConfirm", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 6});
      secret.value = setup.secret;
      const confirm = el("button", {class: "pri", onclick: () => run(confirm, "Checking...", status, async () => {
        const result = await post("/api/auth/mfa/confirm", {code: code.value});
        const codes = result.recovery_codes.join("\n");
        head.lastChild.dataset.state = "ready";
        head.lastChild.textContent = "On";
        step.replaceChildren(el("div", {class: "note"}, el("b", {}, "Save these recovery codes now. They are not shown again."), el("p", {}, "Each one works once, when you do not have your phone."), el("pre", {id: "recoveryCodes"}, codes)),
          el("div", {class: "row"}, el("button", {icon: "download", onclick: () => download(codes, "tqarena-recovery-codes.txt", "text/plain")}, "Download the codes"), el("button", {onclick: () => action(drawTwoStep)}, "I saved them")));
        notice("Two-step sign-in is on. Other devices were signed out.");
      })}, "Switch on");
      step.replaceChildren(ui.field("Key for your app", secret, "Type it into an authenticator app on your phone, or open the link on the phone."), el("a", {href: setup.uri}, "Open in the authenticator app"),
        ui.field("Six-digit code from the app", code), el("div", {class: "row"}, confirm));
      code.focus();
    })}, "Set up two-step sign-in");
    step.append(ui.field("Your password", password), el("div", {class: "row"}, begin));
    card.replaceChildren(head, el("p", {class: "help"}, "Asks for a code from an app on your phone when you sign in."), el("details", {class: "fold"}, el("summary", {}, "Set it up"), el("div", {class: "stack"}, step, status)));
  }
  function drawPassword() {
    const card = $("#passwordCard");
    card.hidden = isOwner();
    if (isOwner()) return;
    const old = el("input", {type: "password", id: "passwordOld", autocomplete: "current-password"}), next = el("input", {type: "password", id: "passwordNew", autocomplete: "new-password", minlength: 12}), code = el("input", {id: "passwordCode", autocomplete: "one-time-code", maxlength: 64});
    const status = line(), go = el("button", {onclick: () => run(go, "Saving...", status, async () => {
      if (next.value.length < 12) { next.focus(); throw new Error("Use at least 12 characters."); }
      await post("/api/auth/password", {old_password: old.value, new_password: next.value, code: code.value});
      location.reload();
    })}, "Change password");
    card.replaceChildren(el("h3", {}, "Your password"), el("details", {class: "fold"}, el("summary", {}, "Change it"), el("div", {class: "stack"}, ui.field("Old password", old), ui.field("New password", next, "At least 12 characters."),
      ui.field("Code from your app", code, "Only with two-step sign-in."), el("div", {class: "row"}, go), status)));
  }

  /* Accounts for other people */
  const ROLES = {member: "Can chat", viewer: "Can only read"};
  async function drawAccounts() {
    const panel = $("#accountsPanel");
    if (!isOwner()) return panel.replaceChildren();
    const locked = !window.arenaAccount?.authenticated;
    const {users} = locked ? {users: []} : await api("/api/team/users");
    panel.replaceChildren(el("div", {class: "card-head"}, el("h3", {}, "Accounts for other people"), el("span", {class: "sp"}), !locked && el("button", {icon: "plus", id: "accountAdd", onclick: () => action(newAccount)}, "New account")),
      el("p", {class: "help"}, locked ? "Set a password first. Then you can make accounts for other people." : "Each person has private chats, documents and memory, and only the models that you allow."),
      ...users.map(user => el("div", {class: "list-row"}, el("div", {class: "grow"}, el("b", {}, user.username), el("small", {class: "help"}, `${ROLES[user.role] || user.role}, ${user.engine_ids.length === 1 ? "1 connection" : user.engine_ids.length + " connections"}`)),
        user.disabled ? el("span", {class: "status", "data-state": "off"}, "Off") : el("button", {class: "ghost danger", "aria-label": "Switch off " + user.username, onclick: () => action(async () => {
          if (!await ui.confirm({title: `Switch off ${user.username}?`, text: "This account is signed out everywhere and its running answers stop. It cannot be switched on again.", action: "Switch off account"})) return;
          await post(`/api/team/users/${user.id}/disable`, {});
          await drawAccounts();
        })}, "Switch off"))));
  }
  async function newAccount() {
    const {profiles: saved} = await api("/api/profiles");
    const name = el("input", {id: "accountName", autocomplete: "off", minlength: 3, maxlength: 80}), password = el("input", {id: "accountPassword", type: "password", autocomplete: "new-password"});
    const role = el("select", {id: "accountRole"}, new Option("Chat and make things", "member"), new Option("Only read", "viewer")), tokens = el("input", {id: "accountTokens", type: "number", min: 1, max: 4096});
    tokens.value = 2048;
    const pick = (title, id, rows) => el("fieldset", {class: "choices", id}, el("legend", {}, title), ...rows.map(([value, label]) => el("label", {class: "check"}, el("input", {type: "checkbox", value}), label)));
    const engines = pick("Connections they may use", "accountEngines", cfg.engines.map(engine => [engine.id, engine.name])), profiles = pick("Model profiles they may use", "accountProfiles", saved.map(item => [item.id, item.name]));
    const tools = pick("Tools they may use", "accountTools", [["web_search", "Web search"], ...(cfg.mcp_servers || []).map(server => ["mcp:" + server.id, server.name || server.id])]);
    const chosen = list => $$("input:checked", list).map(input => input.value), error = el("p", {class: "field-error", role: "alert", icon: "warn", hidden: true}), go = el("button", {class: "pri", type: "submit"}, "Create account");
    const form = el("form", {class: "stack", method: "dialog"}, ui.field("Name", name), ui.field("First password", password, "At least 12 characters. Give it to the person privately; they can change it."), ui.field("They can", role), engines, saved.length > 0 && profiles,
      el("details", {class: "fold"}, el("summary", {}, "Limits and tools"), el("div", {class: "stack"}, ui.field("Longest answer in tokens", tokens), tools, el("p", {class: "help"}, "A tool server can read or change files on this computer. Allow it only for people you trust."))),
      el("p", {class: "help"}, "While other accounts exist, saved model keys stay unlocked until you lock tqArena or restart it."), error,
      el("div", {class: "dialog-actions"}, el("button", {onclick: () => box.close()}, "Cancel"), go));
    form.onsubmit = event => {
      event.preventDefault();
      const fail = (text, field) => { error.textContent = text; error.hidden = false; field?.focus(); };
      if (name.value.trim().length < 3) return fail("Enter a name with at least 3 characters.", name);
      if (password.value.length < 12) return fail("Use a password with at least 12 characters.", password);
      ui.busy(go, "Creating...", async () => {
        try {
          await post("/api/team/users", {username: name.value.trim(), password: password.value, role: role.value, max_tokens: Number(tokens.value), engine_ids: chosen(engines), profile_ids: chosen(profiles), tool_ids: chosen(tools)});
          box.close();
          notice(`The account ${name.value.trim()} is ready.`);
          await drawAccounts();
          window.addins.look();
        } catch (problem) { fail(problem.message); }
      });
    };
    const box = window.addins.dialog("accountDialog", "New account", [form]);
    name.focus();
  }

  const show = () => action(async () => {
    await window.arenaAuthReady;
    const account = window.arenaAccount || {};
    out.hidden = !account.authenticated;
    $("#privacyWho").textContent = !account.authenticated ? "No password is set. Anyone who can open this page can read your chats." : isOwner() ? "A password protects your saved keys and chats." : `You are signed in as ${account.username}. Your answers can have up to ${account.max_tokens} tokens.`;
    drawPassword();
    await Promise.all([drawTwoStep(), drawAccounts()]);
  });
  // A secret that was shown does not stay in the page.
  const hide = () => $("#twoStep").replaceChildren();

  // A viewer reads and never sends: buttons that would send stay off.
  const readOnly = () => {
    if (window.arenaAccount?.role !== "viewer") return;
    for (const id of ["send", "roomSend", "roomMerge", "roomSynthTop", "roomLoopToggle", "roomAdd", "roomSave"]) { const button = $("#" + id); if (button && !button.disabled) button.disabled = true; }
  };
  window.arenaAuthReady.then(() => {
    readOnly();
    if (window.arenaAccount?.role === "viewer") new MutationObserver(readOnly).observe(document.body, {subtree: true, attributes: true, attributeFilter: ["disabled"]});
  });
  return {show, hide};
})();
