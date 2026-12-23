"""Mock OpenAI-compatible streaming engine for UI development.

Emits the same SSE chunk shapes as llama.cpp server: reasoning_content deltas,
content deltas, tool_calls, a final usage chunk and a llama.cpp style timings block.
"""
import asyncio
import hashlib
import json
import math
import random
import re
import time

from .documents import CATEGORISE_SYSTEM
from .notebook import EXPLAIN_SYSTEM, NOTEBOOK_SYSTEM

EMBED_DIMS = 256

SAMPLE_HTML = """```html
<!doctype html>
<html><head><meta charset="utf-8"><title>Mock garden</title>
<style>body{margin:0;background:#0b1020;overflow:hidden}canvas{display:block}</style></head>
<body><canvas id="c"></canvas><script>
const c=document.getElementById('c'),x=c.getContext('2d');
function r(){c.width=innerWidth;c.height=innerHeight}r();onresize=r;
const P=[...Array(120)].map(()=>({x:Math.random(),y:Math.random(),s:Math.random()*3+1,h:Math.random()*360}));
(function f(t){x.fillStyle='rgba(11,16,32,.2)';x.fillRect(0,0,c.width,c.height);
for(const p of P){p.y-=.0015*p.s;if(p.y<0)p.y=1;x.fillStyle=`hsl(${(p.h+t/20)%360} 80% 65%)`;
x.beginPath();x.arc(p.x*c.width+Math.sin(t/900+p.h)*20,p.y*c.height,p.s,0,7);x.fill()}
requestAnimationFrame(f)})(0);
</script></body></html>
```"""

REASONING = ("The user wants {topic}. Let me think about the structure first: a short "
             "explanation, then a self-contained example. I should keep it compact and make "
             "sure the code runs without external dependencies. ")

ANSWER = ("Here is a mock response from **{name}** for: *{prompt}*\n\n"
          "- Engine profile: TTFT ~{ttft} ms, decode ~{tps} tok/s\n"
          "- This text is streamed word by word to exercise the metrics bar.\n\n"
          "{extra}\n\nDone.")

PROFILES = {
    "mock-tqllm": (180, 92.0, 2400.0),
    "mock-llamacpp": (260, 74.0, 1800.0),
    "mock-vllm": (140, 79.0, 3000.0),
}


def _tokens(text):
    out, buf = [], ""
    for ch in text:
        buf += ch
        if ch in " \n" or len(buf) > 6:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def _chunk(model, delta=None, finish=None, **extra):
    c = {"id": "mock", "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
         "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}] if delta is not None or finish else []}
    c.update(extra)
    return "data: " + json.dumps(c) + "\n\n"


def scripted_reply(model, messages):
    script = model.removeprefix("script:")
    last = str(messages[-1].get("content", "")) if messages else ""
    if script.startswith("tag-"):
        return "@" + script[4:] + " please add your perspective."
    if script.startswith("agree-"):
        return "I agree with @" + script[6:] + "."
    if script == "commands":
        return "@all /synthesize /mute alpha /pin alpha"
    if script == "echo":
        return "The same point."
    if script == "bid":
        return "YES" if "NEW_POINT" in last else "NO"
    if "Synthesize the discussion" in last:
        return "Synthesis: participants contributed their perspectives. Disagreements: none established."
    return "NEW_POINT_" + script + ": " + last[-80:]


def _words(text):
    return re.findall(r"[a-z0-9]+", str(text).lower())


def embed_text(text):
    """Deterministic hashed bag of words: texts that share words score higher."""
    vector = [0.0] * EMBED_DIMS
    for word in _words(text):
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "little") % EMBED_DIMS] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in vector))
    if not norm:
        vector[0], norm = 1.0, 1.0
    return [x / norm for x in vector]


def embeddings(body: dict):
    """tqserve /v1/embeddings shapes: a list of texts, or a list of documents that are lists of chunks."""
    inputs = body.get("input")
    if isinstance(inputs, str):
        inputs = [inputs]
    if not isinstance(inputs, list) or not inputs:
        raise ValueError("input must be a non-empty list")
    data = []
    for d, item in enumerate(inputs):
        if isinstance(item, list):
            if not item or any(not isinstance(t, str) for t in item):
                raise ValueError("a document must be a non-empty list of text chunks")
            for c, text in enumerate(item):
                data.append({"object": "embedding", "index": len(data), "document": d, "chunk": c, "embedding": embed_text(text)})
        elif isinstance(item, str):
            data.append({"object": "embedding", "index": len(data), "embedding": embed_text(item)})
        else:
            raise ValueError("input items must be text or lists of text")
    tokens = len(_words(json.dumps(inputs)))
    return {"object": "list", "model": body.get("model") or "mock-embed", "data": data,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}


MOCK_MACRO = ("rates", "inflation", "jobs", "gdp", "fomc", "yields")
MOCK_UP = ("beat", "rose", "rally", "above", "raised", "gain")
MOCK_DOWN = ("fell", "cut", "fine", "lawsuit", "resigned", "miss")


def categorise_reply(content):
    """Extraction fixture: the category sharing the most words with each passage, plus tqDoc label fields."""
    request = json.loads(content)
    categories = request["categories"]
    stems = lambda text: {w.rstrip("s") for w in _words(text) if len(w) > 3 and w not in ("against", "with", "without", "from", "into", "none")}
    out = []
    for passage in request["passages"]:
        words = stems(passage["text"])
        best, score = "other", 0
        for c in categories:
            overlap = len(words & stems(c["name"] + " " + c.get("description", "")))
            if overlap > score:
                best, score = c["name"], overlap
        lower = set(_words(passage["text"]))
        up, down = lower & set(MOCK_UP), lower & set(MOCK_DOWN)
        out.append({"i": passage["i"], "class": best, "confidence": 0.9 if score else 0.3,
                    "tickers": sorted(set(re.findall(r"\b[A-Z]{2,5}\b", passage["text"])))[:5],
                    "sentiment": "mixed" if up and down else "bullish" if up else "bearish" if down else "neutral",
                    "macro": [m for m in MOCK_MACRO if m in lower], "themes": [best],
                    "summary": passage["text"][:80]})
    return json.dumps(out)


def document_citation(messages):
    """The first passage tag of the documents Arena sent, so fixture answers cite like a real model."""
    for m in messages:
        text = m.get("content") if isinstance(m.get("content"), str) else ""
        if m.get("role") == "user" and text.startswith("Reference documents"):
            found = re.search(r"\[(?:d\d+ )?(?:p\.\d+ )?#\d+\]", text)
            if found:
                return found.group(0)
    return None


def notebook_reply(messages):
    """Fixture code for a notebook cell: uses the first DataFrame the context names; prose when asked to explain."""
    if str(messages[0].get("content", "")).startswith(EXPLAIN_SYSTEM):
        return "This cell builds a table from the data defined above and shows it."
    found = re.search(r"^- (\w+): DataFrame", "\n".join(str(m.get("content", "")) for m in messages), re.M)
    last = str(messages[-1].get("content", "")).lower()
    if not found:
        code = "import pandas as pd\ndf = pd.DataFrame({'x': [1, 2, 3]})\ndf"
    elif any(k in last.split("request:")[-1] for k in ("chart", "plot", "bar")):
        code = f"import matplotlib.pyplot as plt\n{found.group(1)}.plot(kind='bar')\nplt.show()"
    else:
        code = f"{found.group(1)}.describe()"
    return f"Here is the code for this cell:\n\n```python\n{code}\n```\n\nIt uses the variables already in the kernel."


async def stream(body: dict):
    model = body.get("model") or "mock-tqllm"
    messages = body.get("messages") or []
    if messages and str(messages[0].get("content", "")).startswith((NOTEBOOK_SYSTEM, EXPLAIN_SYSTEM)):
        for token in _tokens(notebook_reply(messages)):
            yield _chunk(model, {"content": token})
        yield _chunk(model, finish="stop")
        yield "data: [DONE]\n\n"
        return
    if messages and str(messages[0].get("content", "")).startswith(CATEGORISE_SYSTEM):
        for token in _tokens(categorise_reply(messages[-1]["content"])):
            yield _chunk(model, {"content": token})
        yield _chunk(model, finish="stop")
        yield "data: [DONE]\n\n"
        return
    if model in ("script:setup", "script:setup-on"):  # the second one asks to start the program
        names = {t["function"]["name"] for t in body.get("tools", [])}
        if {"arena_setup_inspect", "arena_setup_propose"} <= names:
            messages = body.get("messages", [])
            last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
            results = [m.get("name") or m.get("tool_call_id", "").removeprefix("setup-") for m in messages[last_user:] if m.get("role") == "tool"]
            if "arena_setup_inspect" not in results:
                name, args = "arena_setup_inspect", {}
            elif "arena_setup_propose" not in results:
                name, args = "arena_setup_propose", {"reason": "Fixture: register a disabled plugin for human review", "changes": [{"kind": "mcp", "value": {"id": "setup-example", "transport": "stdio", "command": "python3", "args": ["example.py"], "enabled": model == "script:setup-on"}}]}
            else:
                yield _chunk(model, {"content": "The plugin registration is proposed, not installed. Review it before applying."})
                yield _chunk(model, finish="stop")
                yield "data: [DONE]\n\n"
                return
            yield _chunk(model, {"tool_calls": [{"index": 0, "id": "setup-" + name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]})
            yield _chunk(model, finish="tool_calls")
            yield "data: [DONE]\n\n"
            return
    if model.startswith("script:"):
        text = scripted_reply(model, body.get("messages", []))
        for token in _tokens(text):
            await asyncio.sleep(.01 if model != "script:slow" else .2)
            yield _chunk(model, {"content": token})
        yield _chunk(model, finish="stop")
        yield _chunk(model, usage={"prompt_tokens": 10, "completion_tokens": len(_tokens(text))})
        yield "data: [DONE]\n\n"
        return
    ttft_ms, tps, prefill_tps = PROFILES.get(model, (200, 60.0, 2000.0))
    tps *= random.uniform(0.93, 1.07)
    messages = body.get("messages", [])
    last = messages[-1] if messages else {"role": "user", "content": ""}
    prompt = last.get("content") or ""
    if isinstance(prompt, list):
        prompt = " ".join(p.get("text", "") for p in prompt if isinstance(p, dict))
    prompt_tokens = sum(len(str(m.get("content") or "")) // 4 + 4 for m in messages)

    tools = [t["function"]["name"] for t in body.get("tools") or [] if t.get("type") == "function"]
    already_called = any(m.get("role") == "tool" for m in messages)
    want_image = "generate_image" in tools and not already_called and any(k in prompt.lower() for k in ("draw", "picture", "image of"))
    want_tool = tools and not already_called and (want_image or any(k in prompt.lower() for k in ("search", "look up", "latest", "news", "tool")))

    await asyncio.sleep(ttft_ms / 1000)
    t_first = time.perf_counter()
    n = 0
    reasoning = body.get("reasoning", True) is not False and body.get("chat_template_kwargs", {}).get("enable_thinking", True)

    if reasoning:
        for tok in _tokens(REASONING.format(topic=prompt[:60] or "something")):
            yield _chunk(model, {"reasoning_content": tok})
            n += 1
            await asyncio.sleep(1 / tps)

    if want_tool:
        name = "generate_image" if want_image else next((t for t in tools if "search" in t), tools[0])
        schema = next(t["function"].get("parameters") or {} for t in body["tools"] if t["function"]["name"] == name)
        args = json.dumps({k: prompt[:120] for k in schema.get("required", [])
                           if (schema.get("properties", {}).get(k) or {}).get("type") == "string"})
        yield _chunk(model, {"tool_calls": [{"index": 0, "id": f"call_{random.randint(1000, 9999)}", "type": "function",
                                             "function": {"name": name, "arguments": args}}]})
        n += 12
        yield _chunk(model, finish="tool_calls")
    else:
        extra = SAMPLE_HTML if any(k in prompt.lower() for k in ("html", "garden", "three", "page", "canvas")) else \
            "```python\ndef fib(n):\n    a, b = 0, 1\n    for _ in range(n):\n        a, b = b, a + b\n    return a\n```"
        cite = document_citation(messages)
        if cite:
            extra = f"From the attached document {cite}: the passage answers the question.\n\n" + extra
        if already_called:
            tool_msg = next(m for m in reversed(messages) if m.get("role") == "tool")
            extra = "Based on the tool result:\n\n> " + str(tool_msg.get("content"))[:300].replace("\n", " ") + "\n\n" + extra
        for tok in _tokens(ANSWER.format(name=model, prompt=prompt[:80], ttft=ttft_ms, tps=round(tps), extra=extra)):
            yield _chunk(model, {"content": tok})
            n += 1
            await asyncio.sleep(1 / tps)
        yield _chunk(model, finish="stop")

    decode_ms = (time.perf_counter() - t_first) * 1000
    yield _chunk(model, usage={"prompt_tokens": prompt_tokens, "completion_tokens": n, "total_tokens": prompt_tokens + n},
                 timings={"prompt_n": prompt_tokens, "prompt_ms": prompt_tokens / prefill_tps * 1000,
                          "prompt_per_second": prefill_tps, "predicted_n": n, "predicted_ms": decode_ms,
                          "predicted_per_second": n / max(decode_ms / 1000, 1e-6)})
    yield "data: [DONE]\n\n"
