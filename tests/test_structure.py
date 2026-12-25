"""Keeps the parts of tqArena apart (AGENTS.md, "Module boundaries"), so that no file becomes the place for everything.

The two big files are older than this rule. Their limits only go down: when a part moves out, lower the number here.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
CODE, PAGES = ROOT / "tq_arena", ROOT / "static"
LIMITS = {"tq_arena/server.py": 2349, "static/index.html": 4377, "static/loom.html": 1078}
ROUTES_IN_SERVER = 46
MODULE, SCRIPT, PAGE = 1320, 600, 600


def too_long(files, usual):
    sizes = {str(f.relative_to(ROOT)): len(f.read_text().splitlines()) for f in files}
    return {name: size for name, size in sizes.items() if size > LIMITS.get(name, usual)}


def test_no_file_grows_past_its_limit():
    assert not {**too_long(CODE.glob("*.py"), MODULE), **too_long((PAGES / "ui").glob("*.js"), SCRIPT), **too_long(PAGES.glob("*.html"), PAGE)}, \
        "Move a part into its own module or script in static/ui"


def test_a_new_feature_brings_its_own_routes():
    routes = re.findall(r"^@app\.(?:get|post|put|patch|delete|websocket)\(", (CODE / "server.py").read_text(), re.M)
    assert len(routes) <= ROUTES_IN_SERVER, "Give the feature a module with install(server) and an APIRouter"


def test_features_do_not_import_the_server():
    """The server installs the features. A feature that imports the server could not be tested or replaced alone."""
    wrong = []
    for file in CODE.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module in ("server", "tq_arena.server") or not node.module and any(a.name == "server" for a in node.names)):
                wrong.append(file.name)
    assert set(wrong) <= {"__main__.py"}


def test_every_shared_script_is_used_by_a_page():
    pages = "".join(p.read_text() for p in PAGES.glob("*.html"))
    assert [f.name for f in (PAGES / "ui").glob("*.js") if f"/static/ui/{f.name}" not in pages] == []
