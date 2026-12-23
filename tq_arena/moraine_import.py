"""Owner-initiated import of explicit decisions from local Moraine."""

import json
from pathlib import PurePosixPath

import httpx

# Always use the local collector, and bind the project as data.
URL = "http://127.0.0.1:8123"
# A configured root is used only for sessions without a recorded project.
QUERY = """
SELECT decision
FROM (
  SELECT substring(text_content, 11) AS decision, event_ts AS stamp
  FROM moraine.events
  WHERE actor_kind = 'user' AND startsWith(text_content, '/remember ') AND length(text_content) <= 2010
    AND (lower(project_id) = {project:String}
         OR (project_id = '' AND {root:String} != ''
             AND (cwd = {root:String} OR startsWith(cwd, concat({root:String}, '/')))))
  UNION ALL
  SELECT body AS decision, ts AS stamp
  FROM moraine_mem.notes
  WHERE lower(project) = {project:String} AND has(tags, 'arena-import') AND length(body) <= 2000
)
ORDER BY stamp DESC
LIMIT 50
FORMAT JSONEachRow
"""
MEMORY_LIMIT = 200


def normalize_root(value):
    if not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
        raise ValueError("Enter an absolute Moraine project folder")
    if not value.strip():
        return ""
    path = PurePosixPath("/" + value.strip().lstrip("/"))
    if not value.strip().startswith("/") or path == PurePosixPath("/") or ".." in path.parts:
        raise ValueError("Enter an absolute Moraine project folder")
    return str(path)


async def query_collector(project, transport=None, *, project_root=""):
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False, transport=transport) as client:
            response = await client.post(URL, params={
                "param_project": project, "param_root": normalize_root(project_root),
                "readonly": "1", "max_execution_time": "4",
            }, content=QUERY)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ValueError(f"Moraine collector refused the import (HTTP {exc.response.status_code})") from exc
    except httpx.HTTPError as exc:
        raise ValueError(f"Moraine collector at {URL} is not reachable") from exc
    return response.text


async def import_project(workspace, project, *, project_root="", transport=None):
    from .workspace import project_slug

    project = project_slug(project)
    if not project:
        raise ValueError("Choose a project before importing from Moraine")
    counts = {"saved": 0, "existing": 0, "rejected": 0, "full": False}
    for line in (await query_collector(project, transport, project_root=project_root)).splitlines():
        try:
            decision = json.loads(line)["decision"].strip()
            if workspace.has_decision(project, decision):
                counts["existing"] += 1
                continue
            if len(workspace.records("memories")) >= MEMORY_LIMIT:
                counts["full"] = True
                break
            workspace.retain_decision(project, decision)
            counts["saved"] += 1
        except (ValueError, AttributeError, TypeError, KeyError):
            counts["rejected"] += 1
    return counts
