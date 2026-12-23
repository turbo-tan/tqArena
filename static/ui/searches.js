// Web searches in an answer: one line, "Searched the web", with the icons of the sites and the number of sources.
// Pressing it shows every search with its results.
"use strict";
window.webSearches = (() => {
  const el = ui.el;
  const parsed = value => { try { return typeof value === "string" ? JSON.parse(value) : value; } catch { return null; } };

  function read(call) {
    const result = parsed(call.result), list = Array.isArray(result) ? result : result?.results || result?.sources || [];
    const sources = [];
    for (const item of Array.isArray(list) ? list : []) {
      const url = item?.url || item?.link;
      if (!/^https?:\/\//i.test(url || "")) continue;
      try { sources.push({url, title: item.title || url, host: new URL(url).hostname}); } catch {}
    }
    return {query: parsed(call.arguments)?.query || "", running: call.result == null, sources, error: result?.error || (call.result != null && !sources.length && "Nothing found.")};
  }
  // The first letter of the site, until its icon is there. Sites without an icon keep the letter.
  function siteIcon(host) {
    const box = el("span", {class: "site-icon", "aria-hidden": "true"}, host.replace(/^www\./, "").charAt(0).toUpperCase());
    const image = new Image();
    image.alt = "";
    image.onload = () => box.replaceChildren(image);
    image.src = "/api/site-icon/" + encodeURIComponent(host);
    return box;
  }
  function draw(line) {
    const searches = [...line.calls.values()].map(read), running = searches.some(search => search.running);
    const sources = new Map(searches.flatMap(search => search.sources).map(source => [source.url, source]));
    const hosts = [...new Set([...sources.values()].map(source => source.host))].slice(0, 4);
    const count = sources.size ? sources.size + (sources.size === 1 ? " source" : " sources") : running ? "" : "nothing found";
    line.classList.toggle("running", running);
    line.replaceChildren(
      el("summary", {icon: "globe"}, running ? "Searching the web" : "Searched the web",
        hosts.length > 0 && el("span", {class: "site-icons"}, ...hosts.map(siteIcon)), count && el("span", {class: "count"}, count)),
      ...searches.map(search => el("div", {class: "search"}, el("b", {}, search.query || "Web search"),
        search.running ? el("p", {class: "help"}, "Searching...") : !search.sources.length && el("p", {class: "help"}, /no results/i.test(search.error) ? "Nothing found." : search.error),
        ...search.sources.map(source => el("a", {class: "citation", href: source.url, target: "_blank", rel: "noopener noreferrer"},
          siteIcon(source.host), el("span", {}, source.title), el("small", {}, source.host.replace(/^www\./, "")))))));
  }
  return {
    // Adds a search to the line of this answer, or brings its result.
    add(parent, call) {
      const id = call.id || "", own = [...parent.children].filter(node => node.matches(".searches"));
      let line = own.find(node => node.calls.has(id));
      if (!line) {
        const last = own.at(-1);
        const written = last && [...parent.children].slice([...parent.children].indexOf(last) + 1).some(node => node.matches(".md") && node.textContent.trim());
        line = written ? null : last || parent.searches;
      }
      if (!line) {
        line = el("details", {class: "toolc searches"});
        line.calls = new Map();
        parent.append(line);
      }
      parent.searches = line;
      line.calls.set(id || "search-" + line.calls.size, call);
      draw(line);
      return line;
    },
  };
})();
