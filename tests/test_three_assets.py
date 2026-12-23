"""three.js ships with tqArena unchanged: what is served, how, and to whom. No browser here; tests/test_scene_e2e.py runs scenes."""
import hashlib
import json
from pathlib import Path
import re

import httpx

THREE = Path(__file__).resolve().parents[1] / 'static/vendor/three'
MANIFEST = json.loads((THREE / 'manifest.json').read_text())


def test_every_file_is_the_published_one():
    on_disk = {p.relative_to(THREE).as_posix() for p in THREE.rglob('*') if p.is_file()} - {'manifest.json'}
    assert on_disk == set(MANIFEST['files']) and MANIFEST['version'] == '0.160.1'
    for name, digest in MANIFEST['files'].items():
        assert hashlib.sha256((THREE / name).read_bytes()).hexdigest() == digest, name
    assert 'The MIT License' in (THREE / 'LICENSE').read_text()
    assert 'MAGENTA' in (THREE / 'examples/fonts/LICENSE').read_text()


def test_addons_find_the_files_they_import():
    for name in MANIFEST['files']:
        if name.endswith('.js'):
            for other in re.findall(r"""^(?:import|\} from)[^;]*?['"]([^'"]+)['"]""", (THREE / name).read_text(), re.M):
                assert other == 'three' or ((THREE / name).parent / other).resolve().relative_to(THREE).as_posix() in MANIFEST['files'], (name, other)


def test_no_folder_that_git_or_the_wheel_leaves_out():
    assert not [name for name in MANIFEST['files'] if {'build', 'dist', 'data', 'bin'} & set(name.split('/')[:-1])]


def test_served_with_type_and_open_to_the_sandbox(arena):
    with httpx.Client(base_url=arena.url) as client:
        for name in MANIFEST['files']:
            reply = client.get('/static/vendor/three/' + name)
            assert reply.status_code == 200, name
            kind = {'.js': 'application/javascript', '.json': 'application/json'}.get(Path(name).suffix, 'text/plain')
            assert reply.headers['content-type'].startswith(kind), name
            assert reply.headers['access-control-allow-origin'] == '*' and reply.headers['x-content-type-options'] == 'nosniff'
        for name in ('missing.js', '', '..%2fmarked.min.js', '%2e%2e%2fmarked.min.js', '..%2f..%2findex.html',
                     'examples%2f..%2fLICENSE', '/etc/passwd', 'examples/jsm/'):
            assert client.get('/static/vendor/three/' + name).status_code == 404, name


def test_only_this_route_is_open_to_other_origins(arena):
    with httpx.Client(base_url=arena.url, headers={'Origin': 'null'}) as client:
        for path in ('/', '/static/ui/ui.js', '/static/vendor/marked.min.js', '/api/config', '/api/health', '/api/sessions'):
            assert 'access-control-allow-origin' not in client.get(path).headers, path
        assert client.request('OPTIONS', '/api/config', headers={'Access-Control-Request-Method': 'PUT'}).headers.get('access-control-allow-origin') is None
