"""generate_image tool: asks a local tqserve for a picture through its OpenAI-style images endpoint
(POST <engine base_url>/images/generations, b64_json PNGs). Only local tqLLM engines are used (agent_tools.allowed_engine),
so pictures are made on our own engine, never a hosted service."""
import asyncio
import base64
import io
import json
import re
import urllib.error
import urllib.request

NAME = "generate_image"
SIZES = ("1024x1024", "768x768", "512x512", "1024x768", "768x1024")
TIMEOUT_S = 180  # first call may load the image model; a 4-step 1024x1024 image is seconds after that
MAX_PNG = 20 * 1024 * 1024
SCHEMA = {"type": "function", "function": {
    "name": NAME,
    "description": "Generate a picture from a text description and show it to the user. Describe the subject, "
                   "style, colours and composition in the prompt. The picture is shown in the chat automatically. "
                   "Only for a finished picture file (a photo, painting or illustration). Never use it when the user wants "
                   "the drawing made with code (three.js, WebGL, canvas, SVG, HTML/CSS, p5.js, Python plots, diagrams or "
                   "charts), or wants to change such code: write the code in the answer instead.",
    "parameters": {"type": "object", "properties": {
        "prompt": {"type": "string", "description": "What to draw, in detail"},
        "size": {"type": "string", "enum": list(SIZES), "description": "width x height, default 1024x1024"},
    }, "required": ["prompt"], "additionalProperties": False}}}

# The user names a way to draw with code: the answer is that code, so the picture tool is not offered for this message.
CODE_DRAWING = re.compile(
    r"\bthree\s?\.?\s?js\b|\bweb\s?(gl|gpu)\b|\bsvg\b|\bcss\b|\bhtml5?\b|\bp5(\.?js)?\b|\bd3(\.?js)?\b|\bbabylon\s?\.?js\b"
    r"|\bpixi\s?\.?js\b|\bjavascript\b|\b(html|js|2d|javascript)\s+canvas\b|\bcanvas\s+(api|element|tag|2d)\b|\bglsl\b|\bshaders?\b"
    r"|\bmatplotlib\b|\bplotly\b|\bseaborn\b|\bmermaid\b|\bgraphviz\b|\btikz\b|\b(in|with|using)\s+python\b|\bascii\s+art\b", re.I)


# Things a picture file can not do: move, react to the mouse, be turned around. Only code can.
MOVING = re.compile(
    r"\b3\s?-?\s?d\s+(scene|world|game|model|animation|simulation|viewer|solar system)\b|\binteractive\b|\banimat(e|ed|es|ing|ion|ions)\b"
    r"|\b(spin|spins|spinning|rotate|rotates|rotating|rotatable|orbiting|bouncing)\b|\bplayable\b|\bsimulat(e|ion|or)\b"
    r"|\bwith (the|my|a) mouse\b", re.I)
PICTURE_FILE = re.compile(r"\b(picture|image|photo|photograph|painting|illustration|wallpaper|portrait|poster|sketch|png|jpe?g)s?\b", re.I)
CODE_ANSWER = re.compile(r"```[ \t]*(html|svg|xml|javascript|js|jsx|tsx|typescript|ts|glsl|python|py)\b.*?"
                         r"(three|<canvas|webgl|<svg|requestanimationframe|p5\.|d3\.|matplotlib|plotly|pygame|turtle)",
                         re.I | re.S)


def wants_code(text, previous=""):
    """True when a message asks for a drawing made with code (three.js, SVG, a Python plot), not for a picture file.

    `previous` is the answer the message replies to: "now add waves" after a three.js scene changes that scene. Naming
    a picture file ("a photo of a spinning top") asks for the picture unless a way to draw with code is named too.
    """
    text = text or ""
    if CODE_DRAWING.search(text):
        return True
    return not PICTURE_FILE.search(text) and bool(MOVING.search(text) or CODE_ANSWER.search(previous or ""))


def check_args(args):
    if not isinstance(args, dict) or set(args) - {"prompt", "size"}:
        raise ValueError("generate_image takes prompt and an optional size")
    prompt, size = args.get("prompt"), args.get("size") or SIZES[0]
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
        raise ValueError("prompt must be 1 to 2000 characters")
    if size not in SIZES:
        raise ValueError("size must be one of " + ", ".join(SIZES))
    return prompt.strip(), size


SETUP_HINT = "Set it up under Add-ins, Pictures."


def advertised(models):
    """True when an engine's /v1/models list has a model with the image_generation capability (list or dict form)."""
    for m in models or ():
        caps = m.get("capabilities") if isinstance(m, dict) else None
        if (isinstance(caps, list) and "image_generation" in caps) or (isinstance(caps, dict) and caps.get("image_generation")):
            return True
    return False


def server_engine(address):
    """The picture server set under Add-ins, Pictures, as an engine. Raises ValueError for a bad address."""
    if not isinstance(address, str) or not address.strip() or len(address) > 500:
        raise ValueError("Enter the address of the picture server, for example 127.0.0.1:8087")
    url = address.strip().rstrip("/")
    url = url if "://" in url else "http://" + url
    if not url.endswith("/v1"):
        url += "/v1"
    from . import agent_tools

    eng = {"id": "image-server", "name": "Picture server", "kind": "tqllm", "base_url": url, "model": ""}
    if not agent_tools.allowed_engine(eng, ""):
        raise ValueError("Pictures are made only on a local tqLLM engine: use an address on this computer or your network")
    return eng


def pick_engine(cfg):
    """The picture server from the settings, else the engine named by config "image_engine", else the first local
    tqLLM engine."""
    if cfg.get("image_server"):
        return server_engine(cfg["image_server"])
    engines = cfg.get("engines", [])
    want = cfg.get("image_engine")
    eng = next((e for e in engines if e.get("id") == want), None) if want else \
        next((e for e in engines if e.get("kind") == "tqllm" or e.get("base_url") == "mock"), None)
    if eng is None:
        raise ValueError("No picture server is set. " + SETUP_HINT)
    from . import agent_tools  # imported here: agent_tools lists this tool's schema

    if not agent_tools.allowed_engine(eng, eng.get("model") or ""):
        raise ValueError("Pictures are made only on a local tqLLM engine")
    return eng


def _test_png(prompt, size):
    from PIL import Image, ImageDraw

    w, h = (int(x) for x in size.split("x"))
    img = Image.new("RGB", (w // 8, h // 8), (14, 165, 233))
    ImageDraw.Draw(img).text((4, 4), prompt[:20], fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def _place(url):
    return url.split("://", 1)[-1].split("/", 1)[0]


def _post(url, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        if e.code == 404:
            raise ValueError("The server at " + _place(url) + " has no image model (start tqserve with --image-model). " + SETUP_HINT) from None
        raise ValueError(f"Image engine error {e.code}: {detail}") from None
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        if isinstance(getattr(e, "reason", e), TimeoutError):
            raise ValueError("The picture server at " + _place(url) + " did not answer in time") from None
        raise ValueError("No picture server answers at " + _place(url) + ". " + SETUP_HINT) from None


async def generate(args, cfg):
    """PNG bytes for one picture, plus the prompt and size used."""
    prompt, size = check_args(args)
    eng = pick_engine(cfg)
    return await asyncio.to_thread(fetch_png, eng, prompt, size), prompt, size


def fetch_png(eng, prompt, size):
    """Blocking call to an engine already vetted by pick_engine (the notebook kernel uses this directly)."""
    if eng.get("base_url") == "mock":  # test fixture: a small labelled PNG, no engine
        return _test_png(prompt, size)
    url = eng["base_url"].rstrip("/") + "/images/generations"
    body = {"prompt": prompt, "size": size, "n": 1, "response_format": "b64_json"}
    if eng.get("model"):
        body["model"] = eng["model"]
    res = _post(url, body, TIMEOUT_S)
    try:
        png = base64.b64decode(res["data"][0]["b64_json"], validate=True)
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError("Image engine returned no picture") from None
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > MAX_PNG:
        raise ValueError("Image engine returned something that is not a PNG under 20 MiB")
    return png


def result_json(aid, prompt, size):
    """Tool result: the model is told the picture is already shown; the UI reads "images"."""
    return json.dumps({"images": [{"url": f"/api/attachments/{aid}?inline=1", "id": aid, "size": size}],
                       "prompt": prompt, "note": "The picture is already shown to the user; do not repeat the link."})
