// Turns the web page, 3D scene or drawing in an answer into a document for the preview frame, and into one file to keep.
// - three.js comes from /static/vendor/three/. Known addresses of three.js on download sites are replaced in the copy that
//   runs; the answer itself is never changed.
// - The preview has no internet: a Content-Security-Policy in the document lets it load only the three.js files. The user can
//   allow single sites for the open preview. The frame's sandbox (no same-origin) keeps it away from cookies, storage and API.
//   The policy of the page itself (index() in tq_arena/server.py) keeps the frame from opening another site.
// - A small script in the document reports errors, blocked files and empty pictures to the page (see BRIDGE).
"use strict";
window.scene = (() => {
  const VERSION = "0.160.1", JSM = "examples/jsm/";
  const BASE = location.origin + "/static/vendor/three/";
  const SITE = `https://unpkg.com/three@${VERSION}/`;  // only named for files that tqArena does not have; loads if the user allows it
  const CORE = "three.min.js", MODULES = "three.module.min.js";
  const USES_THREE = /\bnew\s+THREE\s*\.|\bTHREE\s*\.\s*[A-Z]|(?:from|import)\s*\(?\s*["'](?:three(?:["'/])|https?:[^"']*\bthree\b)/;
  const texts = new Map();
  let files;

  async function list() {
    files ??= fetch(BASE + "manifest.json").then(r => r.ok ? r.json() : Promise.reject(new Error("three.js files are missing in this copy of tqArena")));
    try { return new Set(Object.keys((await files).files)); } catch (error) { files = undefined; throw error; }
  }
  async function text(name) {
    if (!texts.has(name)) texts.set(name, fetch(BASE + name).then(r => r.ok ? r.text() : Promise.reject(new Error(name + " could not be read"))));
    return texts.get(name);
  }
  function dataUrl(source, type = "text/javascript") {
    const bytes = new TextEncoder().encode(source);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
    return `data:${type};base64,${btoa(binary)}`;
  }
  const script = (source, attributes = "") => `<script${attributes} src="${dataUrl(source)}"><\/script>`;
  async function replaceAsync(source, pattern, replace) {
    const found = [...source.matchAll(pattern)], made = await Promise.all(found.map(replace));
    let out = "", at = 0;
    found.forEach((m, i) => { out += source.slice(at, m.index) + made[i]; at = m.index + m[0].length; });
    return out + source.slice(at);
  }

  /* What an answer holds */
  // JavaScript that draws with three.js but is not a page. Node scripts and React components are not scenes.
  function isScript(code, language = "") {
    if (!/^(?:js|javascript|mjs|three\.?js|)$/i.test(language) || /^\s*</.test(code)) return false;
    return USES_THREE.test(code) && /\bWebGLRenderer\b/.test(code) && !/\brequire\s*\(|@react-three|from\s*["']react["']/.test(code);
  }
  function label(src, title) {
    if (title === "SVG preview") return "Drawing";
    return title === "3D scene" || USES_THREE.test(src) || /\bthree(?:\.module)?(?:\.min)?\.js\b/.test(src) ? "3D scene" : "Web page";
  }

  /* Addresses of three.js. Gives {file}, {folder: true} for the add-on folder, or null. */
  function known(address) {
    const path = address.replace(/^https?:\/\/[^/]+\//, "").replace(/[?#].*$/, "");
    if (!/three/i.test(address) && !/^(?:\.{0,2}\/)*(?:[\w-]+\/)*(?:three|OrbitControls)[\w.]*\.js$/.test(address)) return null;
    let m = path.match(/(?:examples\/jsm|examples\/js|\baddons)\/(.*)$/);
    if (m) return m[1] ? {file: JSM + m[1], classic: /examples\/js\//.test(path)} : {folder: true};
    if (/examples\/jsm$|\/addons$/.test(path)) return {folder: true};
    if ((m = path.match(/examples\/(fonts\/[\w.-]+\.json)$/))) return {file: "examples/" + m[1]};
    if (/(?:^|\/)three(?:\.core)?\.module(?:\.min)?\.js$/.test(path)) return {file: MODULES};
    if (/(?:^|\/)three(?:\.min)?\.js$/.test(path)) return {file: CORE};
    if (/(?:^|\/)OrbitControls(?:\.min)?\.js$/.test(path)) return {file: JSM + "controls/OrbitControls.js", classic: true};
    if (/^(?:npm\/|v\d+\/|pin\/)?three(?:@[^/]*)?\/?(?:\+esm)?$/.test(path)) return {file: MODULES};
    return null;
  }
  function versionOf(source) {  // 128 for r128, three@0.128.0 and three.js/0.128.0
    const m = source.match(/three(?:\.js)?(?:@|\/)(?:0\.|r)?(\d{2,3})\b/i);
    return m ? Number(m[1]) : null;
  }
  // Older code expects the older light strength (before r155) and colours (before r152), and names that are gone.
  const OLD_NAMES = ["Box", "Circle", "Cone", "Cylinder", "Plane", "Ring", "Sphere", "Torus", "TorusKnot", "Icosahedron", "Octahedron",
    "Tetrahedron", "Dodecahedron", "Lathe", "Tube", "Extrude", "Shape"];
  const oldRenderer = (three, version) => `class extends ${three}.WebGLRenderer{constructor(o){super(o);this._useLegacyLights=true;`
    + `${version < 152 ? `this.outputColorSpace=${three}.LinearSRGBColorSpace;` : ""}}`
    + `get outputEncoding(){return this.outputColorSpace===${three}.SRGBColorSpace?${three}.sRGBEncoding:${three}.LinearEncoding}`
    + `set outputEncoding(v){this.outputColorSpace=v===${three}.sRGBEncoding?${three}.SRGBColorSpace:${three}.LinearSRGBColorSpace}`
    + `get physicallyCorrectLights(){return !this._useLegacyLights}set physicallyCorrectLights(v){this._useLegacyLights=!v}}`;
  const classicForOldCode = version => `(()=>{const T=THREE;${version < 152 ? "T.ColorManagement.enabled=false;" : ""}`
    + `T.WebGLRenderer=${oldRenderer("T", version)};for(const n of ${JSON.stringify(OLD_NAMES)})T[n+"BufferGeometry"]=T[n+"Geometry"]})()`;
  const modulesForOldCode = version => `import * as T from "three-original";export * from "three-original";`
    + (version < 152 ? "T.ColorManagement.enabled=false;" : "") + `export const WebGLRenderer=${oldRenderer("T", version)};`
    + `export const ${OLD_NAMES.map(n => `${n}BufferGeometry=T.${n}Geometry`).join(",")};`;

  /* Add-ons as classic scripts: the module file with its imports read from THREE and its exports put there. */
  async function classicAddon(name, done) {
    if (done.has(name)) return "";
    done.add(name);
    let source = await text(name), before = "";
    for (const m of source.matchAll(/from\s*["'](\.[^"']+)["']/g)) before += await classicAddon(new URL(m[1], "http://x/" + name).pathname.slice(1), done);
    const names = (list, from, to) => list.split(",").map(x => x.trim()).filter(Boolean).map(x => {
      const [a, b = a] = x.split(/\s+as\s+/);
      return a === b ? a : from ? `${a}:${b}` : `${b}:${a}`;
    }).join(",");
    source = source.replace(/import\s*\{([^}]*)\}\s*from\s*["'][^"']+["'];?/g, (_, list) => `const {${names(list, true)}}=THREE;`)
      .replace(/export\s*\{([^}]*)\};?/g, (_, list) => `Object.assign(THREE,{${names(list, false)}});`)
      .replace(/export\s+default\s+(\w+);?/g, (_, value) => /stats/.test(name) ? `window.Stats=${value};` : /lil-gui/.test(name) ? `window.lil={GUI:${value}};window.GUI=${value};` : "");
    return before + `(()=>{${source}\n})();\n`;
  }

  /* The document */
  async function prepare(src, {embed}) {
    const have = await list(), page = src;
    const isModule = /<script\b[^>]*\btype\s*=\s*["']?module/i.test(page);
    const version = versionOf(page), head = [];
    let html = page, map = {}, classicReady = false;
    const loaded = new Set();

    // The page's own import map is read here and written again at the top, so it always comes before the first module.
    html = html.replace(/<script\b[^>]*\btype\s*=\s*["']?importmap["']?[^>]*>([\s\S]*?)<\/script>/gi, (all, body) => {
      try { map = {...map, ...(JSON.parse(body).imports || {})}; } catch {}
      return all.replace(/[^\n]+/g, "");  // same number of lines: error messages name the right one
    });

    const old = version !== null ? version < 155 : !isModule || /\boutputEncoding\b|\bphysicallyCorrectLights\b|\w+BufferGeometry\(/.test(page.replace(/\bInstancedBufferGeometry\(/g, ""));
    const oldVersion = version ?? 128;
    const core = async () => {
      classicReady = true;
      return `<script src="${embed ? dataUrl(await text(CORE)) : BASE + CORE}"><\/script>` + (old ? script(classicForOldCode(oldVersion)) : "");
    };
    // Classic script tags, in their order in the page.
    const tags = [...html.matchAll(/<script\b([^>]*)\bsrc\s*=\s*(["'])([^"']+)\2([^>]*)>\s*<\/script>/gi)];
    let out = "", at = 0;
    for (const tag of tags) {
      const address = tag[3].trim(), hit = known(address), module = /type\s*=\s*["']?module/i.test(tag[1] + tag[4]);
      out += html.slice(at, tag.index);
      at = tag.index + tag[0].length;
      const lines = tag[0].replace(/[^\n]+/g, "");
      if (!hit || module) out += tag[0];
      else if (hit.file === CORE || hit.file === MODULES) out += await core() + lines;
      else if (have.has(hit.file) && hit.file.startsWith(JSM)) out += script(await classicAddon(hit.file, loaded)) + lines;
      else out += tag[0];
    }
    html = out + html.slice(at);
    const code = [...html.matchAll(/<script\b(?![^>]*\bsrc\s*=)([^>]*)>([\s\S]*?)<\/script>/gi)].filter(m => !/type\s*=\s*["']?(?:module|importmap)/i.test(m[1])).map(m => m[2]).join("\n");
    if (/\bTHREE\s*\.\s*[A-Z]/.test(code)) {
      // The answer forgot a script tag: the library itself, or an add-on such as THREE.OrbitControls.
      const lost = [...new Set([...code.matchAll(/\bnew\s+THREE\s*\.\s*(\w+)/g)].map(m => m[1]))]
        .map(name => [...have].find(file => file.startsWith(JSM) && file.endsWith(`/${name}.js`))).filter(file => file && !loaded.has(file));
      const extra = (await Promise.all(lost.map(file => classicAddon(file, loaded)))).join("");
      if (!classicReady) head.push(await core());
      if (extra) {
        if (head.length) head.push(script(extra));
        else {
          const last = html.lastIndexOf("<script", html.indexOf(code.split("\n").find(line => /\bTHREE\s*\.\s*[A-Z]/.test(line)) || code));
          html = html.slice(0, last) + script(extra) + html.slice(last);
        }
      }
    }

    if (isModule) {
      // Full addresses inside the code become the short names of the import map; in an attribute they become files.
      const prefixes = new Set(["three/addons/", "three/examples/jsm/"]), names = new Set(), imports = {};
      html = await replaceAsync(html, /((?:src|href)\s*=\s*["'])?(https?:\/\/[^\s"'`<>()]+)/gi, async ([all, attribute, address]) => {
        const hit = known(address);
        if (!hit) return all;
        if (hit.folder) return attribute ? all : "three/addons/";
        if (hit.file.startsWith("examples/fonts/")) return have.has(hit.file) ? (attribute || "") + (embed ? dataUrl(await text(hit.file), "application/json") : BASE + hit.file) : all;
        const file = hit.file === CORE ? MODULES : hit.file;
        if (attribute) return have.has(file) ? attribute + (embed ? dataUrl(await text(file)) : BASE + file) : all;
        return file === MODULES ? "three" : "three/addons/" + file.slice(JSM.length);
      });
      for (const [name, address] of Object.entries(map)) {
        const hit = known(String(address));
        if (hit?.folder) prefixes.add(name);
        else if (hit && hit.file.startsWith(JSM)) { imports[name] = hit.file; names.add(hit.file); }
        else if (!hit) imports[name] = address;
        else if (name !== "three") imports[name] = "three";
      }
      for (const prefix of prefixes) {
        const start = prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        for (const m of html.matchAll(new RegExp(`["']${start}([\\w./-]+)["']`, "g"))) {
          const file = JSM + (/\.js$/.test(m[1]) ? m[1] : m[1] + ".js");
          imports[prefix + m[1]] = file;
          names.add(file);
        }
      }
      const real = new Map();
      const add = async file => {
        if (real.has(file)) return;
        real.set(file, have.has(file) ? BASE + file : SITE + file);
        if (!embed || !have.has(file)) return;
        let source = await text(file);
        for (const m of [...source.matchAll(/from\s*(["'])(\.[^"']+)\1/g)]) {
          const other = new URL(m[2], "http://x/" + file).pathname.slice(1);
          await add(other);
          source = source.replaceAll(m[0], `from "tqarena/${other}"`);
          imports["tqarena/" + other] = other;
        }
        real.set(file, dataUrl(source));
      };
      for (const file of names) await add(file);
      const three = embed ? dataUrl(await text(MODULES)) : BASE + MODULES, threeName = old ? dataUrl(modulesForOldCode(oldVersion)) : three;
      const finished = {three: threeName};
      if (old) finished["three-original"] = three;
      for (const [name, value] of Object.entries(imports)) finished[name] = value === "three" ? threeName : real.get(value) || value;
      head.push(`<script type="importmap">${JSON.stringify({imports: finished}).replace(/</g, "\\u003c")}<\/script>`);
    } else {
      html = await replaceAsync(html, /https?:\/\/[^\s"'`<>()]+\/examples\/fonts\/[\w.-]+\.json/g, async ([address]) => {
        const hit = known(address);
        return hit && have.has(hit.file) ? (embed ? dataUrl(await text(hit.file), "application/json") : BASE + hit.file) : address;
      });
    }
    return {html, head: head.join("")};
  }

  // Runs first in every preview. Only tells the page what happens; the page shows it as text.
  function BRIDGE(preview) {
    const said = new Set();  // a scene that fails in every frame says so once
    const say = (level, message, line) => {
      const text = String(message ?? "").slice(0, 600), key = level + text;
      if (!preview || (level !== "drawn" && said.has(key)) || said.size > 60) return;
      said.add(key);
      parent.postMessage({type: "tqa-preview", level, message: text, line: line || 0}, "*");
    };
    const canvases = [], original = HTMLCanvasElement.prototype.getContext;
    // Keeps the drawing after it was shown. Without this a scene that draws once stays empty in WebKit.
    HTMLCanvasElement.prototype.getContext = function (type, options, ...rest) {
      const three = /webgl/i.test(type);
      const context = original.call(this, type, three ? {...options, preserveDrawingBuffer: true} : options, ...rest);
      if (three && context && !canvases.includes(this)) { canvases.push(this); if (canvases.length === 1) watch(); }
      if (three && !context) say("nowebgl", "");
      return context;
    };
    const empty = canvas => {
      const small = document.createElement("canvas");
      small.width = small.height = 32;
      const context = original.call(small, "2d", {willReadFrequently: true});
      try { context.drawImage(canvas, 0, 0, 32, 32); } catch { return true; }
      const data = context.getImageData(0, 0, 32, 32).data;
      for (let i = 4; i < data.length; i++) if (Math.abs(data[i] - data[i % 4]) > 3) return false;
      return true;
    };
    function watch() {
      if (!preview) return;
      let tries = 0;
      const look = () => {
        const nothing = canvases.every(empty);
        say(nothing ? (++tries < 4 ? "waiting" : "empty") : "drawn", "");
        if (nothing && tries < 20) setTimeout(look, 1500);
      };
      setTimeout(look, 700);
    }
    if (!preview) return;
    // A Content-Security-Policy does not cover calls between browsers, which can carry text to another computer.
    for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection", "mozRTCPeerConnection", "WebTransport"]) delete window[name];
    addEventListener("error", event => {
      const node = event.target;
      if (node && node !== window && node.nodeType) say("missing", node.src || node.href || "");
      else say("error", event.message || "Script error.", event.lineno);
    }, true);
    addEventListener("unhandledrejection", event => say("error", event.reason?.message || event.reason));
    document.addEventListener("securitypolicyviolation", event => { if (/^https?:/.test(event.blockedURI)) say("blocked", event.blockedURI); });
    const log = console.error;
    console.error = (...all) => { say("error", all.map(x => x?.message || (typeof x === "object" ? "" : x)).join(" ").trim()); log.apply(console, all); };
    addEventListener("load", () => say("ready", ""));
  }
  function policy(allow) {
    const sites = allow.join(" ");
    return `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' data: blob: ${BASE} ${sites}; `
      + `style-src 'unsafe-inline' data: ${sites}; img-src data: blob: ${sites}; font-src data: ${sites}; media-src data: blob: ${sites}; `
      + `connect-src data: blob: ${BASE} ${sites}; worker-src data: blob:; form-action 'none'; base-uri 'none'">`;
  }
  function asPage(src, title) {
    if (title === "SVG preview")
      return `<!doctype html><html><body style="margin:0;display:grid;place-items:center;min-height:100vh;background:#f3f4f6">${src}\n</body></html>`;
    if (title !== "3D scene" || /^\s*</.test(src)) return src;
    const module = /^\s*(?:import\b|export\b)/m.test(src);  // kept on one line, so that line numbers fit the code
    return `<!doctype html><html><head><meta charset="utf-8"><title>3D scene</title><style>html,body{margin:0;height:100%;overflow:hidden;background:#111}canvas{display:block}</style></head><body><script${module ? ' type="module"' : ""}>${src}\n<\/script></body></html>`;
  }
  async function build(src, title, {embed, preview, allow = []}) {
    const page = asPage(src, title);
    const is3d = label(src, title) === "3D scene";
    const {html, head} = is3d ? await prepare(page, {embed}) : {html: page, head: ""};
    const first = (preview ? policy(allow) : "") + (preview || is3d ? script(`(${BRIDGE})(${preview})`) : "") + head;
    // Straight after the doctype, before anything of the answer can run.
    const start = html.match(/^\s*(?:<!--[\s\S]*?-->\s*)*<!doctype[^>]*>/i)?.[0] || "";
    return start + first + html.slice(start.length);
  }

  return {
    VERSION, label, isScript,
    // For the frame. allow: sites like "https://cdn.example.com" that the user let this preview use.
    // An IPv6 address cannot be written in a Content-Security-Policy, so there the files go into the document.
    preview: (src, title, allow) => build(src, title, {embed: location.hostname.startsWith("["), preview: true, allow}),
    // One file that runs without tqArena and without internet.
    file: (src, title) => title === "SVG preview" ? src : build(src, title, {embed: true, preview: false}),
  };
})();
