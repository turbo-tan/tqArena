"""/crew: a team of room participants working on one goal, with roles, prompts and a coordinated workflow.

A room defines roles in settings["crew"]["roles"]: participant slug -> {"kind": <preset>, "prompt": <extra text>}. The
preset gives the role's standing prompt; the room's own prompt text is appended. The workflow (RoomManager.run_crew) is:

  interview   the orchestrator asks the human a few questions, then stops (state: asking)
  plan        the orchestrator writes a task list from the answers, then stops for approval (state: approval)
  /crew go   explore -> plan -> work -> review -> (revise rounds) -> audit -> synthesis, up to max_rounds and max_turns
  /crew stop (or the room's stop button) ends it at any point

Pure helpers live here (validation, plan and verdict parsing, role lookup) so they are testable without a model.
"""
import json
import re

SLUG = re.compile(r"[a-z][a-z0-9_-]{0,31}")

PRESETS = {
    "orchestrator": {
        "label": "Orchestrator",
        "prompt": "You coordinate the team. Break the goal into small, independent tasks, assign each to one worker by @slug, "
                  "decide from the reviewer's verdict whether another round is needed, and never do the workers' tasks yourself.",
    },
    "explorer": {
        "label": "Explorer",
        "prompt": "You analyse the goal before work starts: requirements, constraints, risks and open questions. Be brief and "
                  "concrete; do not write the solution.",
    },
    "worker": {
        "label": "Worker",
        "prompt": "You carry out the tasks assigned to you and deliver the result in your reply (code, text or a concrete "
                  "artifact). Do only your own tasks. When you receive review comments, fix exactly those points.",
    },
    "reviewer": {
        "label": "Reviewer",
        "prompt": "You check the workers' deliveries against the goal and the plan. Start your reply with exactly one line, "
                  "VERDICT: APPROVE or VERDICT: REVISE, then list problems per task id. Approve only when nothing blocks the goal.",
    },
    "auditor": {
        "label": "Auditor",
        "prompt": "You do the final end-to-end check of the combined result against the original goal. Start with VERDICT: "
                  "APPROVE or VERDICT: REVISE, then say what you verified and what you could not.",
    },
}

DEFAULT_CREW = {"roles": {}, "max_rounds": 2, "max_turns": 30, "interview": True, "state": {}, "runner": {}}
RUNNER_KEYS = {"url", "repo", "base", "engine_url", "model", "max_steps", "max_seconds"}
MAX_PROMPT = 4000


def validate_crew(value):
    """The settings["crew"] value: roles, limits and the persisted workflow state."""
    if value in (None, {}):
        return dict(DEFAULT_CREW)
    if not isinstance(value, dict) or set(value) - set(DEFAULT_CREW):
        raise ValueError("Unknown crew setting")
    out = DEFAULT_CREW | value
    roles = out["roles"]
    if not isinstance(roles, dict) or len(roles) > 16:
        raise ValueError("roles must map up to 16 participants to a role")
    clean = {}
    for slug, r in roles.items():
        if not isinstance(slug, str) or not SLUG.fullmatch(slug) or not isinstance(r, dict) or set(r) - {"kind", "prompt"}:
            raise ValueError("Invalid crew role")
        if r.get("kind") not in PRESETS:
            raise ValueError("Role kind must be one of " + ", ".join(PRESETS))
        prompt = r.get("prompt", "")
        if not isinstance(prompt, str) or len(prompt) > MAX_PROMPT:
            raise ValueError(f"A role prompt is at most {MAX_PROMPT} characters")
        clean[slug] = {"kind": r["kind"], "prompt": prompt}
    out["roles"] = clean
    for k, lo, hi in (("max_rounds", 1, 6), ("max_turns", 4, 100)):
        if type(out[k]) is not int or not lo <= out[k] <= hi:
            raise ValueError(f"{k} must be {lo}..{hi}")
    if type(out["interview"]) is not bool or not isinstance(out["state"], dict):
        raise ValueError("Invalid crew setting")
    out["runner"] = validate_runner(out["runner"])
    return out


def validate_runner(r):
    """Where workers run: an agentd URL, a repo allowed there, a base ref and the engine the agent talks to ({} = text only)"""
    if r in (None, {}):
        return {}
    if not isinstance(r, dict) or set(r) - RUNNER_KEYS or not {"url", "repo", "base", "engine_url", "model"} <= set(r):
        raise ValueError("runner needs url, repo, base, engine_url and model")
    for k in ("url", "repo", "base", "engine_url", "model"):
        if not isinstance(r[k], str) or not r[k] or len(r[k]) > 300:
            raise ValueError(f"runner {k} must be a short string")
    if not r["url"].startswith(("http://", "https://")) or not r["engine_url"].startswith(("http://", "https://")):
        raise ValueError("runner urls must be http(s)")
    for k, hi in (("max_steps", 100), ("max_seconds", 3600)):
        if k in r and (type(r[k]) is not int or not 1 <= r[k] <= hi):
            raise ValueError(f"runner {k} must be 1..{hi}")
    return dict(r)


def work_prompt(goal, tasks, revision_notes=""):
    """The prompt a remote worker receives (it has no room thread, only this)"""
    return (f"Team goal: {goal}\nYour tasks: {tasks}\nMake the changes in the repository and run its tests where there are any."
            + (f"\nReviewers asked for these changes:\n{revision_notes}" if revision_notes else ""))


def role_text(room, slug):
    """The standing prompt of a participant in this room's crew ('' when it has no role)"""
    r = (room.get("settings", {}).get("crew") or {}).get("roles", {}).get(slug)
    if not r:
        return ""
    return PRESETS[r["kind"]]["prompt"] + (("\n" + r["prompt"]) if r.get("prompt") else "")


def members(room, kind):
    """unmuted participants (slugs) with this role kind, in room order"""
    roles = (room.get("settings", {}).get("crew") or {}).get("roles", {})
    return [p["slug"] for p in room["participants"] if not p["muted"] and roles.get(p["slug"], {}).get("kind") == kind]


def parse_plan(text, workers):
    """tasks from the first ```json block (or bare JSON list) of the orchestrator's reply: [{"id","title","owner"}].
    An unknown owner is reassigned round robin; no usable block gives one task per worker (the whole goal)."""
    m = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", text, re.S) or re.search(r"(\[\s*\{.*\}\s*\])", text, re.S)
    tasks = []
    if m:
        try:
            data = json.loads(m.group(1))
        except ValueError:
            data = []
        for i, t in enumerate(data if isinstance(data, list) else []):
            if not isinstance(t, dict) or not isinstance(t.get("title"), str) or not t["title"].strip():
                continue
            owner = str(t.get("owner", "")).lstrip("@").lower()
            tasks.append({"id": str(t.get("id") or f"T{i + 1}")[:16], "title": t["title"].strip()[:300],
                          "owner": owner if owner in workers else workers[len(tasks) % len(workers)]})
    return tasks[:12]


def verdict(text):
    """'approve' or 'revise' from a reviewer's first VERDICT line; anything unclear counts as revise"""
    m = re.search(r"(?im)^\s*VERDICT:\s*(APPROVE|REVISE)\b", text or "")
    return m.group(1).lower() if m else "revise"


def directive(phase, **kw):
    """The instruction appended for one step of the workflow (the thread carries the rest of the context)"""
    if phase == "interview":
        return ("Ask the human at most five short, concrete questions that you need answered before the team can start on this "
                f"goal. Do not start the work.\nGoal: {kw['goal']}")
    if phase == "explore":
        return f"Analyse this goal in under 200 words: requirements, constraints, risks, open questions.\nGoal: {kw['goal']}"
    if phase == "plan":
        return ("Write the plan: a short paragraph, then one ```json block with a list of at most "
                f"{kw['max_tasks']} tasks, each {{\"id\": \"T1\", \"title\": \"...\", \"owner\": \"<slug>\"}}, owners from: "
                f"{', '.join(kw['workers'])}.\nGoal: {kw['goal']}")
    if phase == "work":
        return (f"Do your tasks now: {kw['tasks']}. Deliver the full result for each task id. "
                + ("Address the review comments above for these tasks." if kw.get("revision") else ""))
    if phase == "review":
        return "Review all deliveries above against the goal and the plan. First line: VERDICT: APPROVE or VERDICT: REVISE."
    if phase == "audit":
        return "Final end-to-end check of the combined result against the original goal. First line: VERDICT: APPROVE or VERDICT: REVISE."
    raise ValueError(phase)


RUNNER_REFUSAL = "Only the owner, signed in or on this computer, can let a team work on another machine"


def reaches_runner(arg, runner):
    """This /crew command names a machine for the workers, or starts a team whose workers have one. That machine gets the
    owner's token (TQ_AGENTD_TOKEN), so its address is not for everybody."""
    words = arg.lower().split() or [""]
    return words[1:] != ["off"] if words[0] == "runner" else bool(runner) and words[0] not in (*SETUP_WORDS, "reset")


SETUP_WORDS = ("roles", "role", "unrole", "set", "runner")


def setup(cfg, slugs, arg):
    """A /crew setup command -> (new crew setting, reply text). Raises ValueError with a message for the user."""
    word, _, rest = arg.partition(" ")
    word, rest = word.lower(), rest.strip()
    cfg = validate_crew(cfg)
    roles = dict(cfg["roles"])
    if word == "roles":
        lines = [f"@{s}: {r['kind']}" + (" (own prompt)" if r["prompt"] else "") for s, r in roles.items()] or ["no roles yet"]
        run = cfg["runner"]
        return cfg, ("Crew roles: " + "; ".join(lines) + f". Kinds: {', '.join(PRESETS)}. Rounds {cfg['max_rounds']}, turns {cfg['max_turns']}, "
                     f"interview {'on' if cfg['interview'] else 'off'}, workers run " + (f"on {run['url']} in {run['repo']}" if run else "as text in this thread")
                     + ". Set with /crew role <@name> <kind> [prompt], /crew unrole <@name>, /crew set max_rounds=3 interview=off, "
                       "/crew runner <agentd url> <repo> <base> <engine url> <model> | off.")
    if word in ("role", "unrole"):
        parts = rest.split(None, 2 if word == "role" else 1)
        slug = parts[0].lstrip("@").lower() if parts else ""
        if slug not in slugs:
            raise ValueError("Name a participant of this room: " + ", ".join("@" + s for s in slugs))
        if word == "unrole":
            roles.pop(slug, None)
            return validate_crew(cfg | {"roles": roles}), f"@{slug} has no crew role now"
        if len(parts) < 2 or parts[1].lower() not in PRESETS:
            raise ValueError("Usage: /crew role <@name> <" + "|".join(PRESETS) + "> [extra prompt]")
        roles[slug] = {"kind": parts[1].lower(), "prompt": parts[2] if len(parts) > 2 else roles.get(slug, {}).get("prompt", "")}
        return validate_crew(cfg | {"roles": roles}), f"@{slug} is the {parts[1].lower()}" + (" with your prompt" if len(parts) > 2 else "")
    if word == "set":
        out = dict(cfg)
        for item in rest.split():
            k, eq, v = item.partition("=")
            if not eq or k not in ("max_rounds", "max_turns", "interview"):
                raise ValueError("Usage: /crew set max_rounds=2 max_turns=30 interview=on|off")
            if k == "interview":
                if v.lower() not in ("on", "off"):
                    raise ValueError("interview is on or off")
                out[k] = v.lower() == "on"
            else:
                if not v.isdigit():
                    raise ValueError(f"{k} is a number")
                out[k] = int(v)
        return validate_crew(out), "Crew settings: " + ", ".join(f"{k} {out[k]}" for k in ("max_rounds", "max_turns", "interview"))
    if word == "runner":
        if rest.lower() == "off":
            return validate_crew(cfg | {"runner": {}}), "Workers answer as text in this thread again"
        parts = rest.split()
        if len(parts) < 5:
            raise ValueError("Usage: /crew runner <agentd url> <repo> <base> <engine url> <model> [max_steps=N] [max_seconds=N], or /crew runner off")
        r = dict(zip(("url", "repo", "base", "engine_url", "model"), parts[:5]))
        for item in parts[5:]:
            k, eq, v = item.partition("=")
            if not eq or not v.isdigit():
                raise ValueError("Options are max_steps=N and max_seconds=N")
            r[k] = int(v)
        return validate_crew(cfg | {"runner": r}), f"Workers now run on {r['url']} in {r['repo']} ({r['base']}), engine {r['engine_url']} model {r['model']}"
    raise ValueError("Unknown crew setup command")
