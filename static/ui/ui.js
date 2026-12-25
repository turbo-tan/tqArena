// Behaviour of the shared parts in ui.css: menus, confirm and ask dialogs, notices, busy buttons, tabs, tooltips.
// Text from people, models and servers is always set with textContent.
"use strict";
window.ui = (() => {
  // el("button", {class: "pri", icon: "copy", onclick: fn}, "Copy")
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "icon") node.dataset.icon = value;
      else if (key.startsWith("on")) node[key] = value;
      else if (key in node && !key.includes("-") && typeof value !== "string") node[key] = value;
      else node.setAttribute(key, value === true ? "" : value);
    }
    if (tag === "button" && !props.type) node.type = "button";
    node.append(...children.flat().filter(child => child !== undefined && child !== null && child !== false));
    return node;
  }
  function iconButton(icon, label, run, props = {}) {
    return el("button", {...props, class: ["icon", "ghost", props.class].filter(Boolean).join(" "), icon, "aria-label": label, onclick: run});
  }
  // A label, its control, and a help line that is read after the name instead of being part of it.
  let fieldNumber = 0;
  function field(label, control, help, props = {}) {
    control.id ||= "ui-field-" + ++fieldNumber;
    const line = help instanceof Element ? help : help && el("small", {class: "help"}, help);
    if (line) { line.id ||= control.id + "-help"; control.setAttribute("aria-describedby", line.id); }
    return el("div", {class: "field", ...props}, el("label", {for: control.id}, label), control, line);
  }

  /* Menus */
  const visible = node => node.getClientRects().length > 0;
  const menuItems = menu => [...menu.querySelectorAll('[role^="menuitem"]')].filter(item => !item.disabled && visible(item));
  function place(menu, button, align) {
    const at = button.getBoundingClientRect(), box = menu.getBoundingClientRect(), edge = 8;
    const below = at.bottom + 6, above = at.top - 6 - box.height;
    const top = below + box.height <= innerHeight - edge ? below : above >= edge ? above : Math.max(edge, innerHeight - edge - box.height);
    const left = align === "end" ? at.right - box.width : at.left;
    menu.style.top = top + "px";
    menu.style.left = Math.max(edge, Math.min(left, innerWidth - box.width - edge)) + "px";
  }
  function fill(menu, items) {
    menu.replaceChildren(...items.filter(Boolean).map(item => {
      if (item === "line") return el("hr");
      if (item instanceof Node) return item;
      if (item.title) return el("div", {class: "menu-title"}, item.title);
      const radio = typeof item.checked === "boolean";
      return el("button", {
        id: item.id, role: radio ? "menuitemradio" : "menuitem", "aria-checked": radio ? String(item.checked) : undefined,
        class: item.danger ? "danger" : undefined, icon: item.icon, disabled: item.disabled, onclick: item.run,
      }, el("span", {}, item.label, item.help && el("small", {}, item.help)));
    }));
  }
  // source: an element that already holds the items, or a function that returns a list of them.
  function menu(button, source, {align = "start", onOpen, label} = {}) {
    const fixed = source instanceof Element ? source : null;
    let open = fixed, wasOpen = false;
    const isOpen = () => Boolean(open?.isConnected && open.matches(":popover-open"));
    const close = () => { if (isOpen()) open.hidePopover(); };
    const follow = () => { if (isOpen()) place(open, button, align); };
    function prepare(node) {
      node.classList.add("menu");
      node.setAttribute("role", "menu");
      node.setAttribute("popover", "auto");
      if (!node.hasAttribute("aria-label")) node.setAttribute("aria-label", label || button.getAttribute("aria-label") || button.textContent.trim());
      node.addEventListener("click", event => {
        // Close first: a dialog opened by the item then gives the focus back to the menu button.
        if (event.target.closest('[role="menuitem"],[role="menuitemradio"]')) close();
      }, true);
      node.addEventListener("keydown", event => {
        const items = menuItems(node), index = items.indexOf(document.activeElement);
        const next = {ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: items.length - 1}[event.key];
        if (event.key === "Escape") { event.stopPropagation(); event.preventDefault(); close(); }
        else if (event.key === "Tab") close();
        else if (next !== undefined && items.length) { event.preventDefault(); items[(next + items.length) % items.length].focus(); }
      });
      node.addEventListener("toggle", event => {
        const shown = event.newState === "open";
        button.setAttribute("aria-expanded", String(shown));
        if (shown) { window.addEventListener("resize", follow); return; }
        window.removeEventListener("resize", follow);
        if (document.activeElement === document.body || node.contains(document.activeElement)) button.focus({preventScroll: true});
        if (!fixed) node.remove();
      });
      return node;
    }
    const focusItem = items => (items.find(item => item.getAttribute("role") === "menuitemradio" && item.getAttribute("aria-checked") === "true") || items[0])?.focus({preventScroll: true});
    // New items for a menu that was opened before they were known.
    function refresh() {
      if (fixed || !isOpen()) return;
      fill(open, source());
      follow();
      focusItem(menuItems(open));
    }
    function show() {
      if (button.disabled || isOpen()) return;
      if (!fixed) {
        open = prepare(el("div"));
        fill(open, source());
        // Inside a modal dialog everything outside it is inert, so the menu goes in there.
        (button.closest("dialog") || document.body).append(open);
      }
      onOpen?.(open);
      button.setAttribute("aria-expanded", "true");
      open.showPopover();
      const items = menuItems(open);
      // A line only between items: the ones beside it can be hidden at the moment.
      open.querySelectorAll("hr").forEach(line => {
        line.hidden = ![Node.DOCUMENT_POSITION_PRECEDING, Node.DOCUMENT_POSITION_FOLLOWING]
          .every(side => items.some(item => line.compareDocumentPosition(item) & side));
      });
      place(open, button, align);
      focusItem(items);
    }
    if (fixed) prepare(fixed);
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    // A press outside closes the menu before the click arrives; without this the click would open it again.
    button.addEventListener("pointerdown", () => { wasOpen = isOpen(); });
    button.addEventListener("click", event => {
      event.preventDefault();
      const toggleOff = wasOpen || isOpen();
      wasOpen = false;
      if (toggleOff) close(); else show();
    });
    button.addEventListener("keydown", event => {
      if (event.key === "ArrowDown" && !isOpen()) { event.preventDefault(); show(); }
    });
    return {show, close, isOpen, refresh, get element() { return open; }};
  }

  /* A dialog with a title and a close button. It is gone from the page when it closes. */
  function dialog(id, title, parts, props = {}) {
    const box = el("dialog", {id, "aria-labelledby": id + "Title", ...props},
      el("div", {class: "dialog-head"}, el("h2", {id: id + "Title"}, title), iconButton("close", "Close", () => box.close())), ...parts);
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
    return box;
  }

  /* Small dialogs. They replace the browser's confirm, prompt and alert. */
  let dialogNumber = 0;
  function smallDialog(title, parts, buttons) {
    const id = "ui-dialog-" + ++dialogNumber;
    const box = el("dialog", {class: "small", "aria-labelledby": id},
      el("div", {class: "dialog-head"}, el("h2", {id}, title)), ...parts, el("div", {class: "dialog-actions"}, ...buttons));
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    return box;
  }
  function confirm({title, text, action = "Continue", danger = true}) {
    return new Promise(resolve => {
      let answer = false;
      const yes = el("button", {class: danger ? "pri danger" : "pri", onclick: () => { answer = true; box.close(); }}, action);
      const no = el("button", {onclick: () => box.close()}, "Cancel");
      const box = smallDialog(title, text ? [el("p", {}, text)] : [], [no, yes]);
      box.setAttribute("role", "alertdialog");
      box.addEventListener("close", () => resolve(answer));
      box.showModal();
      no.focus();
    });
  }
  function tell({title, text}) {
    return new Promise(resolve => {
      const box = smallDialog(title, [el("p", {}, text)], [el("button", {class: "pri", onclick: () => box.close()}, "Close")]);
      box.addEventListener("close", () => resolve());
      box.showModal();
    });
  }
  // Resolves to the text, or null when cancelled.
  function ask({title, label, value = "", action = "Save", help, required = true, maxLength}) {
    return new Promise(resolve => {
      let answer = null;
      const input = el("input", {type: "text", maxlength: maxLength, autocomplete: "off"});
      const error = el("p", {class: "field-error", role: "alert", hidden: true, icon: "warn"});
      input.value = value;
      const form = el("form", {class: "stack", method: "dialog"},
        el("label", {class: "field"}, el("span", {}, label), input), help && el("p", {class: "help"}, help), error,
        el("div", {class: "dialog-actions"}, el("button", {onclick: () => box.close()}, "Cancel"), el("button", {class: "pri", type: "submit"}, action)));
      const box = smallDialog(title, [form], []);
      box.querySelector(":scope > .dialog-actions").remove();
      form.onsubmit = event => {
        event.preventDefault();
        if (required && !input.value.trim()) {
          error.textContent = "Enter " + label.charAt(0).toLowerCase() + label.slice(1) + " first.";
          error.hidden = false;
          input.setAttribute("aria-invalid", "true");
          input.focus();
          return;
        }
        answer = input.value.trim();
        box.close();
      };
      box.addEventListener("close", () => resolve(answer));
      box.showModal();
      input.select();
    });
  }

  /* Notices: a success floats for five seconds, an error stays until it is closed or replaced. */
  let noticeTimer;
  function notice(message = "", error = false) {
    const box = document.getElementById("notice");
    if (!box) return;
    clearTimeout(noticeTimer);
    box.hidden = !message;
    if (!message) { box.replaceChildren(); return; }
    box.classList.add("notice");
    box.dataset.kind = error ? "error" : "ok";
    box.setAttribute("role", error ? "alert" : "status");
    box.replaceChildren(el("span", {}, String(message)));
    if (error) { box.append(iconButton("close", "Close this message", () => notice())); return; }
    const hide = () => { noticeTimer = setTimeout(() => (box.matches(":hover") || box.contains(document.activeElement) ? hide() : notice()), 5000); };
    hide();
  }

  // A result that moves buttons waits while one is pressed: released beside its button, a press is lost.
  let released = Promise.resolve();
  addEventListener("pointerdown", () => {
    released = new Promise(done => ["pointerup", "pointercancel"].forEach(type => addEventListener(type, () => setTimeout(done), {once: true})));
  }, true);
  async function whenReleased(work) {
    try { return await work; } finally { await released; }
  }

  // Shows work on the button that started it and stops a second press.
  async function busy(button, label, work) {
    if (button.getAttribute("aria-busy") === "true") return;
    const before = [...button.childNodes], icon = button.classList.contains("icon"), wasDisabled = button.disabled;
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    if (!icon) button.replaceChildren(label);
    try { return await work(); }
    finally {
      button.removeAttribute("aria-busy");
      button.disabled = wasDisabled;
      if (!icon && button.textContent === label) button.replaceChildren(...before);
    }
  }
  // Grey lines after 300 ms, "Still working" after ten seconds. Returns a function that ends it.
  function loading(parent, onStop) {
    const bars = el("div", {class: "skeleton", role: "status", "aria-label": "Loading"}, el("i"), el("i"), el("i"));
    const late = el("p", {class: "help"}, "Still working. ", onStop && el("button", {class: "link", onclick: onStop}, "Stop"));
    const timers = [setTimeout(() => parent.append(bars), 300), setTimeout(() => bars.append(late), 10000)];
    return () => { timers.forEach(clearTimeout); bars.remove(); };
  }
  function empty(text, button) {
    return el("div", {class: "empty-state"}, el("p", {}, text), button);
  }

  // Arrow keys in every row of tabs.
  document.addEventListener("keydown", event => {
    const tab = event.target.closest?.('[role="tab"]'), list = tab?.closest('[role="tablist"]');
    if (!list || !["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const tabs = [...list.querySelectorAll('[role="tab"]')].filter(item => !item.disabled && visible(item)), index = tabs.indexOf(tab);
    const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
      : (index + (event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : -1) + tabs.length) % tabs.length;
    event.preventDefault();
    tabs[next].focus();
    tabs[next].click();
  });

  // One tooltip for all icon buttons, for the pointer and for the keyboard.
  const tip = el("div", {class: "tooltip", popover: "manual", "aria-hidden": "true"});
  let tipTimer;
  const tipWatch = new MutationObserver(() => hideTip());
  function hideTip() {
    clearTimeout(tipTimer);
    tipWatch.disconnect();
    if (tip.isConnected && tip.matches(":popover-open")) tip.hidePopover();
  }
  function showTip(target) {
    if (!target.isConnected || target.getAttribute("aria-expanded") === "true") return;
    tip.textContent = target.getAttribute("aria-label") || "";
    if (!tip.textContent) return;
    (target.closest("dialog") || document.body).append(tip);
    if (!tip.matches(":popover-open")) tip.showPopover();
    tipWatch.observe(target, {attributes: true, attributeFilter: ["aria-label", "hidden", "disabled"]});
    const at = target.getBoundingClientRect(), box = tip.getBoundingClientRect();
    tip.style.left = Math.max(6, Math.min(at.left + at.width / 2 - box.width / 2, innerWidth - box.width - 6)) + "px";
    tip.style.top = (at.bottom + 6 + box.height < innerHeight ? at.bottom + 6 : at.top - box.height - 6) + "px";
  }
  document.addEventListener("pointerover", event => {
    const target = event.pointerType === "mouse" && event.target.closest?.("button.icon,a.icon");
    if (!target) return hideTip();
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => showTip(target), 450);
  });
  document.addEventListener("focusin", event => {
    hideTip();
    // A closing menu gives the focus back while it is still closing, and two popovers cannot change at the same moment.
    if (event.target.matches?.("button.icon:focus-visible,a.icon:focus-visible")) tipTimer = setTimeout(() => showTip(event.target));
  });
  document.addEventListener("focusout", hideTip);
  document.addEventListener("pointerdown", hideTip, true);
  document.addEventListener("keydown", event => { if (event.key !== "Tab") hideTip(); }, true);
  document.addEventListener("scroll", hideTip, true);

  // A message field shows what was typed, up to the height its style allows.
  function fit(field) {
    field.style.height = "auto";
    if (field.value) field.style.height = field.scrollHeight + field.offsetHeight - field.clientHeight + "px";
  }
  // HTML from a model, a notebook or an imported file, for this page: no styles, forms, frames or players, and a picture
  // from another site only after a press, because loading it tells that site that and when it was read.
  function safeHtml(html) {
    const part = DOMPurify.sanitize(html, {RETURN_DOM_FRAGMENT: true, FORBID_ATTR: ["style", "srcset", "background", "poster"],
      FORBID_TAGS: ["style", "form", "button", "iframe", "textarea", "select", "video", "audio", "source", "track"]});
    const outside = address => { try { const url = new URL(address, location.href); return !["data:", "blob:"].includes(url.protocol) && url.origin !== location.origin; } catch { return true; } };
    for (const node of part.querySelectorAll("*")) {
      if (node.localName === "input") { if (node.type === "checkbox" && node.disabled) continue; node.remove(); }  // the boxes of a task list stay
      if (node.namespaceURI === "http://www.w3.org/2000/svg") {
        for (const {name, value} of [...node.attributes])
          if (/url\(\s*["']?(?!#)/i.test(value) || (/^(xlink:)?href$/.test(name) && node.localName !== "a" && !value.startsWith("#") && outside(value))) node.removeAttribute(name);
      }
      const address = node.localName === "img" && node.getAttribute("src");
      if (!address || !outside(address)) continue;
      let site = "another site";
      try { site = new URL(address, location.href).host; } catch {}
      const show = el("button", {class: "remote-picture", icon: "picture", title: address, onclick: () => {
        show.replaceWith(el("img", {src: address, alt: node.alt, referrerpolicy: "no-referrer"}));
      }}, `Show the picture${node.alt ? ` "${node.alt}"` : ""} from ${site}`);
      node.replaceWith(show);
    }
    return part;
  }
  // Markdown as page content. A comment keeps its line breaks, and what looks like HTML in it, such as <id>, stays readable.
  function markdown(text, {comment = false} = {}) {
    if (!window.marked || !window.DOMPurify) return el("pre", {}, text);
    const options = {};
    if (comment) {
      options.gfm = options.breaks = true;
      options.renderer = new marked.Renderer();
      options.renderer.html = token => el("i", {}, token.text ?? token).innerHTML;
    }
    const part = safeHtml(marked.parse(text, options));
    for (const link of part.querySelectorAll("a")) { link.target = "_blank"; link.rel = "noopener noreferrer"; }
    return part;
  }
  /* Does this key press send the message? The same rule in every message box: Enter sends, Shift+Enter starts a new line.
     With the setting off only Ctrl+Enter sends. A page without the setting at hand reads the saved one. */
  function sends(event, setting) {
    if (event.key !== "Enter" || event.isComposing || event.keyCode === 229 || event.shiftKey) return false;
    if (event.ctrlKey || event.metaKey) return true;
    try { setting ??= JSON.parse(localStorage.getItem("tqa.ui.v2") || "{}").enterToSend; } catch { /* no saved settings */ }
    return setting ?? true;
  }
  return {fill, el, field, fit, sends, markdown, safeHtml, iconButton, menu, dialog, confirm, tell, ask, notice, busy, whenReleased, loading, empty};
})();
