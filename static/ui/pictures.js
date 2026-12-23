// Pictures: notices when a message asks for one, says in plain words what is missing, sets up the picture server, and shows
// the picture with its actions. The model calls the tool generate_image; the server decides last (tq_arena/image_gen.py).
// Uses the page's own functions ($, panes, api, sendRun, ...) from index.html.
"use strict";
window.pictures = (() => {
  // Same words as CODE_DRAWING in tq_arena/image_gen.py (tests/test_image_gen_e2e.py compares them): the answer is code.
  const CODE = /\bthree\s?\.?\s?js\b|\bweb\s?(gl|gpu)\b|\bsvg\b|\bcss\b|\bhtml5?\b|\bp5(\.?js)?\b|\bd3(\.?js)?\b|\bbabylon\s?\.?js\b|\bpixi\s?\.?js\b|\bjavascript\b|\b(html|js|2d|javascript)\s+canvas\b|\bcanvas\s+(api|element|tag|2d)\b|\bglsl\b|\bshaders?\b|\bmatplotlib\b|\bplotly\b|\bseaborn\b|\bmermaid\b|\bgraphviz\b|\btikz\b|\b(in|with|using)\s+python\b|\bascii\s+art\b/i;
  const NOUN = "(?:picture|image|photo(?:graph)?|drawing|painting|illustration|sketch|portrait|wallpaper|poster|artwork|logo|postcard|cartoon)s?";
  const COUNT = "(?:an?|some|another|one|two|three|four|new|different|\\d)";
  const START = "^(?:(?:hi|hey|hello|please|pls|now|ok(?:ay)?|and|then|can you|could you|would you|will you|i want you to|i(?:'d| would) like you to)[\\s,]+)*";
  // "create a small picture of ...", "make me an image". Not "create a Docker image" or "make an image viewer".
  const MAKE = new RegExp(`\\b(?:draw|paint|sketch|illustrate|generate|create|make|design|render|produce|imagine|show|give|want|need|like)\\s+(?:(?:me|us)\\s+)?${COUNT}\\s+(?:(?!docker|container|disk|boot|iso|vm|system|recovery|base)[\\w-]+,?\\s+){0,4}?${NOUN}(?=\\s*(?:[.,;:!?]|$)|\\s+(?:of|with|showing|for|where|in|on|that|which|from|like|to|and|please)\\b)`, "i");
  const PICTURE_OF = new RegExp(`${START}(?:an?\\s+)?(?:[\\w-]+\\s+){0,2}${NOUN}\\s*(?:of\\b|:)`, "i");
  // "draw a fox". Not "draw a conclusion" and not a chart, which the model draws with code.
  const DRAW = new RegExp(`${START}(?:draw|paint|sketch|illustrate)\\s+(?:me\\s+|us\\s+)?(?:an?|the|some|my|our|two|three|\\d)\\s+(?!(?:\\w+\\s+){0,3}(?:conclusions?|comparisons?|parallels?|distinctions?|inferences?|lessons?|lines?\\s+between|attention|cards?|charts?|diagrams?|graphs?|plots?|tables?|flow\\s?charts?|timelines?|trees?\\s+of|maps?\\s+of\\s+(?:the\\s+)?(?:code|project))\\b)`, "i");
  const wanted = text => !CODE.test(text) && !/```/.test(text) && (DRAW.test(text) || MAKE.test(text) || PICTURE_OF.test(text));
  const owner = () => (window.arenaAccount?.role || "owner") === "owner";
  const COMMAND = "tqserve --image-model FOLDER --port 8087";
  const AS_CODE = "\n\nMake it as a drawing in SVG: return the complete SVG code in one code block.";

  /* The card above the message bar */
  function closeCard() { $$(".picture-card").forEach(card => card.remove()); }
  // Shows why a picture cannot be made now. The text stays in the box until a choice is made.
  function card(box, title, text, buttons) {
    closeCard();
    const node = ui.el("section", {class: "card picture-card", "aria-label": title, role: "group"},
      ui.el("div", {class: "card-head"}, ui.el("b", {icon: "picture"}, title), ui.el("span", {class: "sp"}), ui.iconButton("close", "Close", () => { closeCard(); field.focus(); })),
      ui.el("p", {}, text), ui.el("div", {class: "row"}, ...buttons));
    const field = $("textarea", box);
    box.before(node);
    node.addEventListener("keydown", event => { if (event.key === "Escape") { event.stopPropagation(); closeCard(); field.focus(); } });
    $(".row button", node).focus();
    return node;
  }
  // send(text): sends as it is, without asking again. Returns "send", "picture" or "stop".
  async function check(text, {box, send, people, targets = []}) {
    closeCard();
    if (!wanted(text)) return "send";
    const code = ui.el("button", {class: "picture-code", icon: "code", title: "A simple drawing, not a photo", onclick: () => { closeCard(); send(text + AS_CODE); }}, "Draw it with code");
    const plain = ui.el("button", {class: "picture-plain", onclick: () => { closeCard(); send(text); }}, "Send as text");
    const drawing = "Or the chat model draws it with code: a simple drawing, not a photo.";
    if (!owner()) {
      card(box, "Pictures need the owner's account", "Your account cannot use the picture server. " + drawing.replace("Or the", "The"), [code, plain]);
      return "stop";
    }
    if (!toolOn("generate_image")) {
      card(box, "Pictures are switched off", "tqArena does not offer pictures now. You can switch them on in Add-ins. " + drawing,
        [ui.el("button", {class: "pri", icon: "addins", onclick: () => { closeCard(); arenaShell.go("addins"); }}, "Open Add-ins"), code, plain]);
      return "stop";
    }
    await refreshImageStatus();
    if (imageStatus.ready !== true) {
      const saved = cfg.image_server;
      card(box, saved ? "The picture server is not ready" : "No picture server is connected",
        (saved && imageStatus.message ? imageStatus.message + ". " : "Chat models write text. A picture needs a second program on your computer or network: a tqLLM server with an image model. ") + drawing,
        [ui.el("button", {class: "pri picture-setup", icon: "picture", onclick: () => setup()}, "Set up pictures"), code, plain]);
      return "stop";
    }
    const without = targets.find(p => p.capabilities?.tools === false);
    if (without) {
      card(box, "This model cannot ask for pictures", `${modelLabel(without)} cannot use tools, and the picture server is a tool. ` + drawing,
        [ui.el("button", {class: "pri", onclick: () => { closeCard(); $("#quickBrowse").click(); }}, "Choose another model"), code, plain]);
      return "stop";
    }
    if (people && !people.some(person => person.profile?.tools.includes("generate_image"))) {
      const person = people.find(item => item.profile);
      // The answer then comes from the person who can do it.
      const allow = person && ui.el("button", {class: "pri picture-allow", icon: "picture", onclick: () => ui.busy(allow, "Switching on...", async () => {
        try {
          const {engine, model, name, params, tools, default: preset} = person.profile;
          await api("/api/profiles/" + encodeURIComponent(person.profile.id), {method: "PUT", body: JSON.stringify({engine, model, name, params, default: preset, person: person.profile.person, tools: [...tools, "generate_image"]})});
          await profiles.refresh();
        } catch (error) { return notice(error.message, true); }
        closeCard();
        send(person.named ? text : `@${person.slug} ${text}`);
      })}, `Let ${person.name} make pictures`);
      card(box, people.length === 1 ? `${people[0].name} cannot make pictures yet` : "Nobody in this room can make pictures yet",
        (person ? "One press switches Pictures on and sends your message. " : "") + drawing, [allow, code, plain].filter(Boolean));
      return "stop";
    }
    return "picture";
  }

  /* Set up pictures */
  async function save(address) {
    await changeConfig(next => { next.image_server = address; });
    await refreshImageStatus();
    window.addins.draw();
  }
  const ask = address => post("/api/tools/images/check", address === undefined ? {} : {address});
  function setup() {
    const address = ui.el("input", {id: "image-server", autocomplete: "off", spellcheck: "false", placeholder: "127.0.0.1:8087"});
    const status = ui.el("span", {id: "imgStat", class: "status", role: "status"});
    const show = (result, text) => { status.dataset.state = result.ready ? "ready" : "setup"; status.textContent = text || (result.ready ? "Ready to draw" : result.message); };
    const test = ui.el("button", {id: "imgTest", onclick: () => ui.busy(test, "Testing...", async () => {
      try { show(await ask(address.value.trim() || undefined)); } catch (error) { show({}, error.message); }
    })}, "Test");
    const use = ui.el("button", {id: "imgSave", class: "pri", onclick: () => ui.busy(use, "Saving...", async () => {
      const value = address.value.trim();
      try {
        const result = await ask(value || undefined);
        if (value && !result.ready) return show(result);
        await save(value);
        if (value || result.ready) { box.close(); notice(value ? "Pictures are ready." : "Saved."); closeCard(); }
        else show(result);
      } catch (error) { show({}, error.message); }
    })}, "Use this server");
    const copy = ui.el("button", {icon: "copy", onclick: () => action(async () => { await copyText(COMMAND); copy.lastChild.textContent = "Copied"; })}, ui.el("span", {}, "Copy"));
    const off = cfg.image_server && ui.el("button", {class: "ghost start", onclick: () => action(async () => {
      if (!await ui.confirm({title: "Remove the picture server?", text: "tqArena forgets its address. The server itself and your pictures stay.", action: "Remove"})) return;
      await save("");
      box.close();
    })}, "Remove");
    const box = ui.el("dialog", {id: "pictureSetup", "aria-labelledby": "pictureSetupTitle"},
      ui.el("div", {class: "dialog-head"}, ui.el("h2", {id: "pictureSetupTitle"}, "Set up pictures"), ui.iconButton("close", "Close", () => box.close())),
      ui.el("p", {}, "tqArena makes pictures with a tqLLM server that has an image model. It runs on this computer or in your network, beside your chat model. Nothing is sent to a company."),
      ui.field("Server address", address, "Leave it empty to use your tqLLM chat connection."),
      ui.el("div", {class: "row"}, test, status),
      ui.el("details", {class: "fold", open: !cfg.image_server}, ui.el("summary", {}, "How do I start one?"),
        ui.el("ol", {class: "steps"}, ui.el("li", {}, "You need a tqserve that can load an image model, and an image model on your disk, for example Qwen-Image. The tqLLM that comes with tqArena can not make pictures yet."),
          ui.el("li", {}, "Start the server in a terminal. Replace FOLDER with the folder of the image model:", ui.el("div", {class: "command"}, ui.el("code", {}, COMMAND), copy)),
          ui.el("li", {}, "Press Test here. The model loads first, which can take several minutes. Test says \"Ready to draw\" when it has finished."))),
      ui.el("div", {class: "dialog-actions"}, off, ui.el("button", {onclick: () => box.close()}, "Cancel"), use));
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
    address.value = cfg.image_server || "";
    address.focus();
    // The usual address is tried by itself, so the common case is one press.
    show({}, cfg.image_server ? "Checking..." : "Looking for one at 127.0.0.1:8087...");
    ask(cfg.image_server || "127.0.0.1:8087").then(result => {
      if (address.value !== (cfg.image_server || "")) return;
      if (result.ready && !cfg.image_server) address.value = "127.0.0.1:8087";
      show(result, result.ready || cfg.image_server ? undefined : "None found at 127.0.0.1:8087");
    }).catch(() => show({}, "The check did not work. Press Test."));
  }
  /* The picture in an answer */
  function enlarge(url, text) {
    const box = ui.el("dialog", {class: "wide picture-large", "aria-label": "Picture"},
      ui.el("div", {class: "dialog-head"}, ui.el("h2", {}, "Picture"), ui.iconButton("close", "Close", () => box.close())), ui.el("img", {src: url, alt: text}), ui.el("p", {class: "help"}, text));
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
  }
  // The words of the user that led to this answer.
  function again(node, words) {
    const author = node.closest(".room-message")?.dataset.author;
    if (author) return window.askArenaRoom(`@${author} Make another picture: ${words}`);
    const pane = panes.find(p => p.element?.contains(node)), id = node.closest(".msg")?.dataset.messageId;
    const answer = pane?.history.find(m => m.id === id), at = answer ? pane.history.indexOf(answer) : pane?.history.length;
    const asked = pane && [...pane.history.slice(0, at)].reverse().find(m => m.role === "user");
    if (!asked) return;
    if (pane.ctrl) return notice("Wait for the answer, or stop it first.", true);
    return sendRun([pane], asked.content, {attachments: [], picture: true});
  }
  function figure(image, text) {
    const node = ui.el("figure", {class: "gen-image"});
    if (!/^\/api\/attachments\/[0-9a-f]{32}\?inline=1$/.test(image?.url || "")) return node;  // only our own attachments
    const words = text || "generated picture";
    node.append(ui.el("img", {src: image.url, alt: words, loading: "lazy", onclick: () => enlarge(image.url, words)}),
      ui.el("figcaption", {class: "row"}, ui.el("button", {class: "ghost", icon: "expand", onclick: () => enlarge(image.url, words)}, "Enlarge"),
        ui.el("button", {class: "ghost picture-again", icon: "retry", onclick: () => action(() => again(node, words))}, "Make another"),
        ui.el("a", {class: "button ghost", icon: "download", href: image.url.replace("?inline=1", ""), download: `image-${image.size || ""}.png`}, "Download")));
    return node;
  }
  // The generate_image call of an answer, in place of the plain tool block.
  function block(call) {
    const node = ui.el("div", {class: "toolc picture-call"});
    node.dataset.toolId = call.id || "";
    let words = "", result = call.result;
    try { words = (typeof call.arguments === "string" ? JSON.parse(call.arguments) : call.arguments)?.prompt || ""; } catch {}
    if (result === null || result === undefined) {
      const time = ui.el("span", {}, ""), start = performance.now();
      const tick = setInterval(() => {
        if (!node.isConnected && performance.now() - start > 2000) return clearInterval(tick);
        time.textContent = Math.round((performance.now() - start) / 1000) + " s";
      }, 1000);
      node.append(ui.el("div", {class: "picture-wait", role: "status"}, ui.el("span", {class: "spinner"}, "Making your picture"), time, words && ui.el("small", {}, words)));
      return node;
    }
    try { if (typeof result === "string") result = JSON.parse(result); } catch {}
    const images = Array.isArray(result?.images) ? result.images : [];
    if (images.length) {
      const text = result.prompt || words;
      node.append(...images.map(image => figure(image, text)), ui.el("details", {class: "fold"}, ui.el("summary", {}, "How it was made"),
        ui.el("p", {class: "help"}, [text, images[0].size, Number.isFinite(call.ms) && fmt(call.ms / 1000, 1) + " s"].filter(Boolean).join(" - "))));
      return node;
    }
    const reason = String(result?.error || result || "The picture server gave no picture").replace(/^\w*Error:\s*/, "").replace("Set it up under Add-ins, Pictures.", "").trim();
    node.append(ui.el("div", {class: "error-box", role: "alert"}, ui.el("b", {}, "The picture was not made."), ui.el("span", {}, reason),
      ui.el("div", {class: "row"}, document.body.dataset.place !== "room" && ui.el("button", {icon: "retry", onclick: () => action(() => again(node))}, "Try again"),
        owner() && ui.el("button", {onclick: setup}, "Set up pictures"))));
    return node;
  }
  return {wanted, check, setup, block, closeCard};
})();
