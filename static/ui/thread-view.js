/* A long conversation in three views: By topic, Quiet lines, Newest open. The messages are put into sections and runs of steps
   once (group); a view only decides what is folded. Folded messages stay on the page, so the search of the browser finds them.
   Never folded: what is unread and what is still being written. */
"use strict";
window.arenaThread = (() => {
  const {el} = ui, KEY = "tqa.thread.view", CHANGED = "arena-thread-view";
  const VIEWS = {topic: "By topic", quiet: "Quiet lines", newest: "Newest open"};
  const QUIET = 20 * 60, FULL = 7;  // agents alone: a new section after so many quiet seconds or answers
  const LONG = 14, SPARE = 90;      // a read message is cut after so many lines, if that hides more than SPARE pixels
  const threads = new Set();
  let target = new URLSearchParams(location.search).get("message");  // the page was opened with a link to one message

  const view = () => { try { return VIEWS[localStorage.getItem(KEY)] ? localStorage.getItem(KEY) : "topic"; } catch { return "topic"; } };
  function choose(name) {
    try { localStorage.setItem(KEY, name); } catch { /* then it holds for this page only */ }
    changed();
  }
  function changed() {
    for (const thread of living()) thread.restart();
    document.dispatchEvent(new Event(CHANGED));
  }
  addEventListener("storage", event => { if (event.key === KEY) changed(); });
  function living() {
    for (const thread of threads) if (!thread.box.isConnected) threads.delete(thread);
    return [...threads];
  }

  /* items: {id, seq, at, node, name, colour, text, mine, step, change, live}. mine: written by the person; step: work, not an answer;
     change: the result or the state of a task. Returns sections {key, head, rest}, each a list of runs {key, items}. */
  function group(items) {
    const sections = [];
    let before = null, answers = 0;
    for (const item of items) {
      const last = sections.at(-1), opens = item.mine || item.change;
      const joins = last && item.change && item.step && !last.rest.length && last.head.at(-1)?.step;  // several changes in a row
      if (!last || opens && !joins || !opens && (item.at - before.at >= QUIET || answers >= FULL)) {
        sections.push({key: item.id, head: [], rest: []});
        answers = 0;
      }
      (opens ? sections.at(-1).head : sections.at(-1).rest).push(item);
      if (!opens && !item.step) answers++;
      before = item;
    }
    const runs = list => list.reduce((out, item) => {
      const last = out.at(-1);
      if (item.step && !item.open && last?.steps) last.items.push(item);
      else out.push({key: item.id, items: [item], steps: Boolean(item.step && !item.open)});
      return out;
    }, []);
    return sections.map(section => ({key: section.key, head: runs(section.head), rest: runs(section.rest)}));
  }

  const plain = text => (text || "").replace(/```[\s\S]*?(```|$)/g, " ").replace(/^[\s|:-]+$/gm, " ").replace(/[*_`#>|]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 160);
  const many = (n, word) => n + " " + word + (n === 1 ? "" : "s");
  const time = at => at ? new Date(at * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) : "";
  const dot = colour => { const node = el("i", {class: "tv-dot"}); node.style.setProperty("--who", colour || "var(--muted)"); return node; };

  /* box: holds the messages. readTo: the last message that was read before this visit. moved(): the person changed what is open. */
  function attach(box, {readTo = Infinity, moved = () => {}} = {}) {
    const opened = new Map(), rows = new Map(), kept = new Set();
    let items = [], all = false, wide = 0, place = null;
    box.classList.add("tv");

    const isOpen = (key, usually) => opened.has(key) ? opened.get(key) : all || usually;
    function toggle(key, now) { opened.set(key, !now); arrange(); moved(); }
    function row(key, kind, open, label, covers) {
      let node = rows.get(key);
      if (!node) rows.set(key, node = el("button", {type: "button", "data-row": key}));
      node.className = "tv-row " + kind;
      node.setAttribute("aria-expanded", String(open));
      node.onclick = () => toggle(key, open);
      node.covers = covers;
      const signature = JSON.stringify([open, label.map(part => part?.outerHTML || part)]);
      if (node.signature !== signature) {
        node.signature = signature;
        node.replaceChildren(...label.filter(Boolean), el("i", {class: "tv-chevron"}));
      }
      return node;
    }
    function show(item, visible) {
      if (visible) item.node.removeAttribute("hidden");
      else if (item.node.getAttribute("hidden") !== "until-found") item.node.setAttribute("hidden", "until-found");
      return item.node;
    }

    const stepWords = list => (list.length > 1 ? many(list.length, "step") + ": " : "") + plain(list.at(-1).text);
    // One run: a message, or steps behind one line.
    function run({key, items: list, steps}) {
      if (!steps || list.length === 1 && list[0].change) return list.map(item => show(item, true));
      const open = isOpen("run:" + key, false);
      return [row("run:" + key, "tv-steps", open, [el("span", {class: "tv-words"}, stepWords(list))], list), ...list.map(item => show(item, open))];
    }
    const LAYOUT = {
      quiet: sections => sections.flatMap(section => [...section.head, ...section.rest].flatMap(run)),
      newest: sections => sections.flatMap(section => [...section.head, ...section.rest]).flatMap(part => {
        const [item] = part.items;
        if (part.steps || item.open) return run(part);
        const open = isOpen("one:" + item.id, kept.has(item.id));
        return [row("one:" + item.id, "tv-one", open, [dot(item.colour), el("b", {}, item.name), el("span", {class: "tv-words"}, plain(item.text)), el("time", {}, time(item.at))], [item]),
          show(item, open)];
      }),
      topic: sections => sections.flatMap(({key, head, rest}) => {
        const stays = part => !part.steps && (part.items[0].open || kept.has(part.items[0].id));
        const folds = rest.filter(part => !stays(part)), out = head.flatMap(run);
        if (!folds.length || folds.length === 1 && folds[0].steps) return [...out, ...rest.flatMap(run)];
        const inside = folds.flatMap(part => part.items), answers = inside.filter(item => !item.step), steps = inside.length - answers.length;
        const open = isOpen("topic:" + key, false), last = answers.at(-1) || inside.at(-1);
        const people = [...new Map(answers.map(item => [item.name, item.colour])).values()].slice(0, 4);
        const count = [answers.length && many(answers.length, "answer"), steps && many(steps, "step")].filter(Boolean).join(", ");
        const line = row("topic:" + key, "tv-topic", open, [el("span", {class: "tv-people"}, people.map(dot)),
          el("span", {class: "tv-words"}, el("b", {}, count), open ? "" : `. ${last.name}: ${plain(last.text)}`), !head.length && el("time", {}, time(inside[0].at))], inside);
        for (const part of rest) {
          if (part === folds[0]) out.push(line);
          out.push(...(open || stays(part) ? run(part) : part.items.map(item => show(item, false))));
        }
        return out;
      }),
    };

    function arrange() {
      const name = view(), said = items.filter(item => !item.step);
      for (const item of items) item.open = item.live || !item.mine && !item.step && item.seq > readTo || item.step && !item.change && (item.seq > readTo || item === items.at(-1));
      // What was open because it was the newest stays open while the person reads, also when more arrives.
      const newest = [...(name === "topic" ? said.slice(-2) : said.slice(-1)), said.filter(item => !item.mine).at(-1)];
      for (const item of newest) if (item) kept.add(item.id);
      const wanted = LAYOUT[name](group(items)), first = items.findIndex(item => item.open && item.seq > readTo);
      if (first > 0) {
        const line = rows.get("new") || el("div", {class: "tv-new", role: "separator"}, "New since your last visit");
        rows.set("new", line);
        wanted.splice(wanted.indexOf(items[first].node), 0, line);
      }
      const keep = new Set(wanted);
      for (const node of [...box.children]) if (!keep.has(node)) node.remove();
      wanted.forEach((node, i) => { if (box.children[i] !== node) box.insertBefore(node, box.children[i] || null); });
      box.dataset.view = name;
      cut();
    }

    /* A long message that was read ends after some lines. */
    function cut() {
      if (!box.clientWidth) return;
      const found = items.filter(item => !item.step && !item.node.hidden).map(item => {
        const body = item.node.querySelector(".room-body,.body");
        return body && [item, body, body.scrollHeight - LONG * parseFloat(getComputedStyle(body).lineHeight) > SPARE];
      }).filter(Boolean);
      for (const [item, body, long] of found) {
        const free = item.open || kept.has(item.id), open = isOpen("cut:" + item.id, false), old = item.node.querySelector(":scope>.tv-more");
        body.classList.toggle("tv-cut", long && !free && !open);
        if (!long || free) { old?.remove(); continue; }
        const more = old || el("button", {type: "button", class: "ghost tv-more"});
        more.textContent = open ? "Show less" : "Show more";
        more.setAttribute("aria-expanded", String(open));
        more.onclick = () => toggle("cut:" + item.id, open);
        if (!old) body.after(more);
      }
    }

    function scroller() {
      for (let node = box; node && node !== document.body; node = node.parentElement) if (/auto|scroll/.test(getComputedStyle(node).overflowY)) return node;
      return document.scrollingElement;
    }
    const topOf = page => page === document.scrollingElement ? 0 : page.getBoundingClientRect().top;
    /* The message at the top stays at the top. It is remembered until the person scrolls: a view can fold it, the next one shows it again. */
    function still(change) {
      const page = scroller(), top = topOf(page);
      if (!place || Math.abs(page.scrollTop - place.at) > 1) {
        const node = [...box.children].find(child => child.getBoundingClientRect().height && child.getBoundingClientRect().bottom > top + 1);
        place = {item: node?.covers?.[0] || items.find(one => one.node === node), top: node?.getBoundingClientRect().top};
      }
      change();
      const {item} = place, now = item?.node.hidden ? [...box.children].find(child => child.covers?.includes(item)) : item?.node;
      if (now) page.scrollTop += now.getBoundingClientRect().top - place.top;
      moved();
      place.at = page.scrollTop;
    }

    function reveal(id) {
      const item = items.find(one => one.id === id);
      if (!item) return false;
      for (const {key, head, rest} of group(items)) {
        const part = [...head, ...rest].find(one => one.items.includes(item));
        if (part) for (const fold of ["topic:" + key, "run:" + part.key, "one:" + id, "cut:" + id]) opened.set(fold, true);
      }
      arrange();
      return true;
    }
    box.addEventListener("beforematch", event => {
      const item = items.find(one => one.node.contains(event.target));
      if (item) { reveal(item.id); moved(); }
    });
    new ResizeObserver(() => { if (box.clientWidth !== wide) { wide = box.clientWidth; cut(); } }).observe(box);

    const thread = {
      box, reveal,
      /* The same box shows another conversation. */
      begin(seen) { readTo = seen; items = []; all = false; place = null; for (const store of [opened, rows, kept]) store.clear(); },
      draw(next) {
        items = next;
        if (readTo === Infinity) readTo = Math.max(0, ...items.map(item => item.seq || 0));
        arrange();
        if (!target || !items.some(item => item.id === target)) return;
        const id = target;
        target = null;
        // After the page has put its messages in place and has gone to the newest one.
        requestAnimationFrame(() => {
          if (!reveal(id)) return;
          const {node} = items.find(item => item.id === id);
          node.scrollIntoView({block: "center"});
          node.classList.add("tv-target");
          moved();
        });
      },
      restart() { still(() => { opened.clear(); kept.clear(); all = false; arrange(); }); },
      all(open) { still(() => { opened.clear(); kept.clear(); all = open; arrange(); }); },
      /* How many unread messages are below what is on the screen now. */
      below() {
        const page = scroller(), end = topOf(page) + page.clientHeight;
        return items.filter(item => item.open && item.seq > readTo && item.node.getBoundingClientRect().top > end - 24).length;
      },
    };
    threads.add(thread);
    return thread;
  }

  /* The menu "View". doc: the page that shows the conversation. */
  const everything = open => living().filter(thread => thread.box.clientWidth).forEach(thread => thread.all(open));
  const choices = () => [{title: "View"}, ...Object.entries(VIEWS).map(([name, label]) => ({label, checked: view() === name, run: () => choose(name)})), "line",
    {label: "Expand all", icon: "down", run: () => everything(true)}, {label: "Collapse all", icon: "shrink", run: () => everything(false)}];
  function button() {
    const node = el("button", {type: "button", class: "ghost tv-view", title: "How the conversation is shown"}), words = () => { node.textContent = "View: " + VIEWS[view()]; };
    words();
    document.addEventListener(CHANGED, words);
    ui.menu(node, choices, {align: "end", label: "View"});
    return node;
  }

  /* "Jump to latest", with the number of unread ones that are further down. */
  const count = (node, n) => {
    node.setAttribute("aria-label", n ? `Jump to latest, ${n} new` : "Jump to latest");
    node.replaceChildren(...n ? [el("em", {}, n + " new")] : []);
  };
  function down(thread, end) {
    const node = el("button", {type: "button", icon: "down", onclick: () => end.scrollIntoView({block: "end"})}), bar = el("div", {class: "tv-down", hidden: true}, node);
    const look = () => {
      if (!bar.isConnected) return removeEventListener("scroll", look, true);
      const far = end.getBoundingClientRect().bottom > innerHeight + 48;
      bar.hidden = !far;
      if (far) count(node, thread.below());
    };
    addEventListener("scroll", look, true);
    new ResizeObserver(look).observe(thread.box);
    return bar;
  }

  /* The time of a message is a link to it. */
  function stamp(message, words, where) {
    const url = new URL(where, location.origin);
    url.searchParams.set("message", message.id);
    return el("a", {class: "tv-time", href: url.href, title: "Copy a link to this message", onclick: event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || !navigator.clipboard) return;
      event.preventDefault();
      navigator.clipboard.writeText(url.href).then(() => ui.notice?.("Link copied."), () => location.assign(url.href));
    }}, words);
  }
  return {VIEWS, view, choose, choices, button, attach, group, count, down, stamp, time};
})();
