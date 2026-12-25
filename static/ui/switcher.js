/* The one list of everything you can talk in: Rooms, tasks and chats with agents (tq_arena/conversations.py). The sidebar draws it
   with list(); a press on the title opens the same list as a sheet. What was read is remembered in this browser. */
"use strict";
window.arenaSwitcher = (() => {
  const {el} = ui, SEEN = "tqa.room.seen", FEW = 8;
  const STATE = {queued: "Waiting", claimed: "Taken", planned: "Planned", building: "In work", gating: "Being checked",
    review: "Ready for you", blocked: "Blocked", done: "Done", cancelled: "Cancelled"};
  const GROUPS = [["Pinned", item => item.pinned], ["Rooms", item => item.kind === "room"], ["Tasks", item => item.kind === "task"], ["Chat with agents", item => item.kind === "dm"]];
  let items = [];
  const whole = new Set();  // groups that show all their rows

  /* Read or not */
  function readSeen() {
    try { const map = JSON.parse(localStorage.getItem(SEEN)); return map && typeof map === "object" ? map : null; } catch { return null; }
  }
  function writeSeen(map) { try { localStorage.setItem(SEEN, JSON.stringify(map)); } catch { /* then nothing is marked */ } }
  function seen(id, seq) {
    const map = readSeen();  // none yet: load() makes the first one, with everything read
    if (!map || document.hidden || !id || (map[id] || 0) >= seq) return;
    writeSeen({...map, [id]: seq});
    document.dispatchEvent(new Event("arena-seen"));
  }
  // The last message that was read here. The first visit: all of them.
  const readTo = id => { const map = readSeen(); return map ? map[id] || 0 : Infinity; };
  const isUnread = (item, map = readSeen() || {}) => Boolean(item.id) && item.news_seq > (map[item.id] || 0);

  async function load() {
    const reply = await fetch("/api/conversations");
    if (!reply.ok) throw new Error("The rooms could not be loaded.");
    items = (await reply.json()).conversations;
    // The first visit with this browser: all that is there counts as read. A Room that comes later is new.
    const map = readSeen(), known = items.filter(item => item.id && (!map || map[item.id]));
    if (!map || Object.keys(map).length > known.length + 50) writeSeen(Object.fromEntries(known.map(item => [item.id, map ? map[item.id] : item.news_seq])));
    return items;
  }

  function title(item) {
    const names = (item?.participants || []).map(person => "@" + (person.slug || person));
    return (item?.summary || item?.title || "").trim() || (names.length ? names.slice(0, 2).join(", ") + (names.length > 2 ? " +" + (names.length - 2) : "") : "New room");
  }
  function note(item) {
    if (item.kind === "task") return STATE[item.state] + (item.owner ? ", @" + item.owner : "");
    const people = item.participants.map(name => "@" + name).join(" ");
    if (item.kind === "room" && people) return people;
    if (!item.last_text) return "No messages yet";
    return (item.last_author === "human" ? "You: " : "") + item.last_text.replace(/[*_`#>|]+/g, "").replace(/\s+/g, " ").trim();
  }
  function time(at) {
    if (!at) return "";
    const day = new Date(at * 1000), today = day.toDateString() === new Date().toDateString();
    return day.toLocaleString([], today ? {hour: "2-digit", minute: "2-digit"} : {day: "numeric", month: "short"});
  }

  function row(item, unread, {isCurrent, open, menu}) {
    const name = title(item), current = isCurrent(item), fresh = unread && !current;
    const button = el("button", {class: "side-open" + (fresh ? " unread" : ""), "aria-current": current ? "true" : undefined, onclick: () => open(item)},
      el("span", {}, item.status && agentStatus.dot(agentStatus.now(item)[0]), name), el("small", {title: item.status && agentStatus.now(item)[1]}, note(item)));
    const side = el("span", {class: "side-when"}, el("time", {}, time(item.active)), fresh && el("i", {role: "img", "aria-label": "Unread"}));
    const node = el("div", {class: "side-row", "data-id": item.id || item.agent, "data-kind": item.kind}, button, side,
      item.pinned && el("span", {class: "side-pin", icon: "pin", title: "Pinned"}, el("span", {class: "sr-only"}, "Pinned")));
    const actions = menu?.(item);
    if (actions) {
      const more = ui.iconButton("more", "Menu for " + name, undefined, {class: "side-more"});
      ui.menu(more, () => actions, {align: "end", label: "Menu for " + name});
      node.append(more);
    }
    return node;
  }
  /* The groups, newest activity first. redraw: called when a group shows all its rows. */
  function list({words = "", redraw, ...options}) {
    const map = readSeen() || {}, need = words.trim().toLowerCase(), used = new Set();
    return GROUPS.flatMap(([name, belongs]) => {
      const mine = items.filter(item => belongs(item) && !used.has(item));
      mine.forEach(item => used.add(item));
      const found = mine.filter(item => (title(item) + " " + (item.project || "")).toLowerCase().includes(need));
      // Unread ones and the open one are never behind the button.
      const shown = need || whole.has(name) ? found : found.filter((item, i) => i < FEW || isUnread(item, map) || options.isCurrent(item));
      if (!found.length) return [];
      return [el("section", {"aria-label": name}, el("h3", {}, name), ...shown.map(item => row(item, isUnread(item, map), options)),
        shown.length < found.length && el("button", {class: "ghost side-whole", onclick: () => { whole.add(name); redraw(); }}, `Show all ${found.length}`))];
    });
  }

  /* The list over the page. go(item) opens one. */
  function sheet({isCurrent, go, create}) {
    const rows = el("div", {class: "side-scroll"}), none = el("p", {class: "help", role: "status", hidden: true});
    const search = el("input", {type: "search", "aria-label": "Search rooms, tasks and people", placeholder: "Search", autocomplete: "off", oninput: () => draw()});
    const draw = () => {
      rows.replaceChildren(...list({words: search.value, redraw: draw, isCurrent, open: item => { box.close(); go(item); }}));
      none.hidden = rows.children.length > 0;
      none.textContent = search.value.trim() ? "Nothing found." : "No rooms yet.";
    };
    const box = ui.dialog("switcher", "Go to", [el("div", {class: "row"}, search, create && el("button", {icon: "plus", onclick: () => { box.close(); create(); }}, "New room")), rows, none]);
    box.addEventListener("keydown", event => {
      const all = [...rows.querySelectorAll(".side-open")], at = all.indexOf(document.activeElement);
      if (event.key === "Enter" && event.target === search && all.length && search.value.trim()) { event.preventDefault(); all[0].click(); }
      if (!["ArrowDown", "ArrowUp"].includes(event.key) || !all.length) return;
      event.preventDefault();
      (event.key === "ArrowUp" && at <= 0 ? search : all[Math.min(all.length - 1, at + (event.key === "ArrowDown" ? 1 : -1))]).focus();
    });
    // A phone would cover the list with its keyboard, so the field gets the focus only where there is a mouse.
    if (matchMedia("(pointer:fine)").matches) search.focus(); else box.querySelector(".dialog-head button").focus();
    draw();
    load().then(draw).catch(error => { none.hidden = false; none.textContent = error.message; });
    return box;
  }
  return {STATE, load, list, sheet, seen, readTo, title, isUnread, SEEN, get items() { return items; }};
})();
