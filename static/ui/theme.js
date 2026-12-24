// Sets the look before the first paint, on every page. Loaded first in <head>.
// Saved choices of older versions are read as they are: tqa.ui.v2.theme (light, dark, now also system) and tq.glass (colour).
"use strict";
window.arenaTheme = (() => {
  const COLOURS = [
    ["blue", "Blue"], ["graphite", "Graphite"], ["violet", "Violet"], ["ocean", "Ocean"],
    ["eco", "Green"], ["pink", "Pink"], ["christmas", "Christmas"], ["classic", "Classic"], ["glass", "Blue glass"],
  ];
  const MODES = [["system", "System"], ["light", "Light"], ["dark", "Dark"]];
  const root = document.documentElement;
  const prefersDark = matchMedia("(prefers-color-scheme: dark)");
  const known = (list, name) => list.some(([id]) => id === name);
  function read(key) {
    try { return localStorage.getItem(key); } catch { return null; }
  }
  function savedUI() {
    try {
      const ui = JSON.parse(read("tqa.ui.v2") || "{}");
      return ui && typeof ui === "object" ? ui : {};
    } catch { return {}; }
  }
  function get() {
    const ui = savedUI(), colour = read("tq.glass"), season = read("tqa.season");
    return {
      mode: ui.themeVersion === 1 && known(MODES, ui.theme) ? ui.theme : "system",
      colour: known(COLOURS, colour) ? colour : "blue",
      // Browsers that had chosen Christmas keep the decoration until it is switched off.
      season: season ? season === "on" : colour === "christmas",
    };
  }
  let shown = "";
  function apply() {
    const {mode, colour, season} = get();
    const theme = mode === "system" ? (prefersDark.matches ? "dark" : "light") : mode;
    // tqa.ui.v2 also holds the draft, so most of its storage events change nothing here.
    const next = [mode, theme, colour, season].join();
    if (next === shown) return;
    shown = next;
    root.dataset.theme = theme;
    root.dataset.accent = colour;
    root.toggleAttribute("data-season", season);
    window.dispatchEvent(new CustomEvent("arena-theme", {detail: {mode, theme, colour, season}}));
  }
  function set({mode, colour, season}) {
    try {
      if (known(MODES, mode)) localStorage.setItem("tqa.ui.v2", JSON.stringify({...savedUI(), themeVersion: 1, theme: mode}));
      if (known(COLOURS, colour)) {
        // Choosing another colour does not silently change the decoration.
        if (read("tqa.season") === null) localStorage.setItem("tqa.season", get().season ? "on" : "off");
        localStorage.setItem("tq.glass", colour);
      }
      if (typeof season === "boolean") localStorage.setItem("tqa.season", season ? "on" : "off");
    } catch {}
    apply();
  }
  prefersDark.addEventListener("change", apply);
  // Other tabs and the pages shown in a frame follow at once: they get a storage event for every change.
  window.addEventListener("storage", event => {
    if (event.key === null || ["tqa.ui.v2", "tq.glass", "tqa.season"].includes(event.key)) apply();
  });
  apply();
  return {get, set, modes: MODES, colours: COLOURS};
})();
