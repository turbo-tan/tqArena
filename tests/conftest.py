"""Real HTTP fixture engines and isolated Arena/browser lifecycles."""
import json
import os
from pathlib import Path
import re
import random
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[1]


# A page like a model writes it: three.js from a download site, more than twelve lines, one mistake (BAD()).
SCENE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Cube</title>
<style>body { margin: 0 }</style>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
</head>
<body>
<script>
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(60, innerWidth / innerHeight, .1, 100);
camera.position.z = 3;
const renderer = new THREE.WebGLRenderer();
renderer.setSize(innerWidth, innerHeight);
document.body.appendChild(renderer.domElement);
const cube = new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshNormalMaterial());
scene.add(cube);
(function draw() { requestAnimationFrame(draw); cube.rotation.y += .05; renderer.render(scene, camera); })();
BAD()
</script>
</body>
</html>"""


def free_port():
    # Below the range from which the system hands out ports: two test runs side by side, or an outgoing connection,
    # could otherwise get the port between this check and the start of the server.
    for port in random.SystemRandom().sample(range(20000, 32000), 100):
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                continue
            return port
    raise RuntimeError('No free port')


class EngineHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def json_response(self, value, status=200):
        payload = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == '/api/monitor/v1/snapshot':
            if self.headers.get('Authorization') != 'Bearer fixture-secret':
                return self.json_response({'error': 'unauthorized'}, 401)
            return self.json_response({'hardware': {
                'device_name': 'Fixture GPU', 'sample_age_ms': 45,
                'gpu_total_bytes': 17179869184, 'gpu_used_bytes': 4294967296,
                'ram_total_bytes': 34359738368, 'gpu_celsius': 41,
                'private_field': 'must not be returned',
            }, 'requests': [{'private_field': 'must not be returned'}]})
        if self.path == '/linked-page':
            payload = b'<!doctype html><html><head><title>Fixture research note</title><script>discard this</script></head><body><nav>discard navigation</nav><h1>Useful context</h1><p>Evidence from the attached public page.</p></body></html>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers(); self.wfile.write(payload)
            return
        if self.path == '/linked-redirect':
            self.send_response(302)
            self.send_header('Location', '/linked-page')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path.startswith('/search'):
            query = parse_qs(urlsplit(self.path).query).get('q', [''])[0]
            if 'slow first' in query:
                time.sleep(.7)
            elif 'slow second' in query:
                time.sleep(1.4)
            return self.json_response({'results': [{'title': 'Actual HTTP fixture result', 'url': 'https://example.com/source', 'content': 'Controlled search fixture'}]})
        if self.path == '/scene-module.js':
            payload = b'document.querySelector("#artifact-title").textContent="External module loaded";'
            self.send_response(200)
            self.send_header('Content-Type', 'application/javascript')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers(); self.wfile.write(payload)
            return
        if 'bad-models' in self.path:
            return self.json_response({'error': 'fixture unauthorized'}, 401)
        if 'error-models' in self.path:
            return self.json_response({'error': 'not a successful model list'})
        if 'empty-models' in self.path:
            return self.json_response({'data': []})
        if self.path.endswith('/models') and self.server.offline:  # a model server that is still starting
            return self.json_response({'error': 'loading'}, 503)
        if self.path.startswith('/slow-list/'):
            time.sleep(.5)
        if self.path.startswith('/text-only/') and self.path.endswith('/models'):  # says itself that it takes no tools
            return self.json_response({'data': [{'id': 'fixture-model', 'capabilities': {'tools': False}}]})
        if self.path.endswith('/models'):
            with self.server.lock:
                self.server.model_requests.append({'authorization': self.headers.get('Authorization'), 'anthropic_version': self.headers.get('anthropic-version')})
            models = [{'id': 'fixture-model'}, {'id': 'fixture-vision'}]
            if self.server.image_models:  # like tqserve --image-model: the image model is its own entry
                models.append({'id': 'fixture-image', 'capabilities': ['image_generation']})
            return self.json_response({'data': models})
        return self.json_response({'context_length': 32768})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        with self.server.lock:
            self.server.requests.append({'body': body, 'authorization': self.headers.get('Authorization'), 'path': self.path})
        if self.path.endswith('/embeddings') and body.get('task') == 'document':
            rows = [{'index': 0, 'document': d, 'chunk': c, 'embedding': [1.0, float(c)]} for d, doc in enumerate(body['input']) for c, _ in enumerate(doc)]
            return self.json_response({'data': [dict(r, index=i) for i, r in enumerate(rows)]})
        if self.path.endswith('/embeddings'):
            return self.json_response({'data':[{'index':i,'embedding':[1.0,0.0]} for i,_ in enumerate(body.get('input',[]))]})
        if self.path.endswith('/images/generations'):  # a 2x2 PNG; NO_IMAGE_MODEL in the prompt: no image model loaded
            if 'NO_IMAGE_MODEL' in body.get('prompt', ''):
                return self.json_response({'error': 'no image model'}, 404)
            png = 'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGM8ISfHwMDAxMDAwMDAAAANBAEIfXHKZgAAAABJRU5ErkJggg=='
            return self.json_response({'created': 0, 'data': [{'b64_json': png}]})
        messages = body.get('messages', [])
        user = next((m.get('content', '') for m in reversed(messages) if m.get('role') == 'user'), '')
        if isinstance(user, list):
            user = ' '.join(x.get('text', '') for x in user if x.get('type') == 'text')
        if self.path.startswith('/no-tools/') and body.get('tools'):  # finds out only when a question brings some
            return self.json_response({'error': {'message': 'fixture-model does not support tools'}}, 400)
        if 'HTTP_ERROR' in user or self.path.startswith('/bad-lead/'):
            return self.json_response({'error': 'fixture engine rejected request'}, 503)
        if 'STRICT_FLAGS' in user and any(k in body for k in ('chat_template_kwargs', 'reasoning_effort', 'thinking_budget')):
            return self.json_response({'error': 'Unsupported reasoning parameter'}, 400)
        if 'STRICT_WIRE' in user:
            pending = set()
            for message in messages:
                if message.get('role') == 'tool':
                    if message.get('tool_call_id') not in pending:
                        return self.json_response({'error': 'Tool result has no matching call'}, 400)
                    pending.remove(message['tool_call_id'])
                else:
                    if pending:
                        return self.json_response({'error': 'Assistant tool calls have unmatched results'}, 400)
                    pending.update(c['id'] for c in message.get('tool_calls', []))
            if pending:
                return self.json_response({'error': 'Unresolved tools at end of request'}, 400)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        try:
            if body.get('model') == 'moderator-valid' and body.get('response_format'):
                schema = body['response_format']['json_schema']['schema']['properties']
                selected = [x for x in schema['participant_id']['enum'] if x is not None][-1]
                value = {'action': schema['action']['enum'][0], 'participant_id': selected, 'reason_code': 'ready'}
                self.emit({'choices': [{'delta': {'content': json.dumps(value)}, 'finish_reason': 'stop'}]})
                self.emit({'usage': {'prompt_tokens': 10, 'completion_tokens': 10}, 'choices': []})
                return self.done()
            if 'SSE_ERROR' in user:
                self.emit({'error': {'message': 'Controlled streamed engine error'}})
                return self.done()
            again = 'TOOL_AGAIN' in user and body.get('tools')  # a model that searches for as long as it may
            if again or 'TOOL' in user and not ('CLIENT_READ_TOOL' in user and not body.get('tools')) and ('No tools are available' not in str(messages[0].get('content',''))) and not any(m.get('role') == 'tool' for m in messages[max((i for i, m in enumerate(messages) if m.get('role') == 'user'), default=0):]):
                name = next((x['function']['name'] for x in body.get('tools', []) if x['function']['name'] == ('generate_image' if 'Draw a picture' in user else 'web_search')), (body.get('tools') or [{'function':{'name':'web_search'}}])[0]['function']['name'])
                arguments = {'query': 'slow first' if 'MULTI_TOOL' in user else 'Arena test', 'max_results': 1}
                if name == 'todo':
                    arguments = {}
                elif name == 'memory':
                    arguments = {'query': 'checkpoint'}
                elif name == 'generate_image':
                    arguments = {'prompt': 'a red cube NO_IMAGE_MODEL' if 'NO_IMAGE_MODEL' in user else 'a red cube', 'size': '512x512'}
                elif name == 'web_extract':
                    arguments = {'url': f'http://127.0.0.1:{self.server.server_port}/linked-page'}
                if 'CLIENT_READ_TOOL' in user:
                    name = next(t['function']['name'] for t in body['tools'] if t['function']['name'] == 'read')
                    fn = next(t['function'] for t in body['tools'] if t['function']['name'] == name)
                    field = 'filePath' if 'filePath' in fn['parameters'].get('properties', {}) else 'path'
                    arguments = {field: re.search(r'CLIENT_READ_TOOL (\S+)', user).group(1).rstrip(chr(34))}
                if name == 'arena_probe':
                    arguments = {'text': 'ok'}
                if 'MCP_TOOL' in user:
                    name = next(t['function']['name'] for t in body['tools'] if t['function']['name'].endswith('__echo'))
                    arguments = {'text': 'from UI'}
                calls = [{'index': 0, 'id': 'call-fixture', 'function': {'name': name, 'arguments': json.dumps(arguments)}}]
                if 'MULTI_TOOL' in user:
                    calls.append({'index': 1, 'id': 'call-second', 'function': {'name': name, 'arguments': '{"query":"slow second","max_results":1}'}})
                if again and 'SAME_IDS' not in user:  # tqserve starts at call_0 again in every step of an answer
                    calls[0]['id'] += f"-{sum(m.get('role') == 'tool' for m in messages)}"
                self.emit({'choices': [{'delta': {'tool_calls': calls}, 'finish_reason': 'tool_calls'}]})
                self.emit({'usage': {'prompt_tokens': 10, 'completion_tokens': 2}, 'choices': []})
                return self.done()
            if user.startswith('The preview of your'):  # the "Ask the model to fix it" message
                text = 'Fixed.\n\n```html\n' + SCENE.replace('BAD()', '') + '\n```'
            elif 'SCENE' in user:
                text = 'Here it is.\n\n```html\n' + (SCENE if 'BROKEN' in user else SCENE.replace('BAD()', '')) + '\n```\nEnjoy.'
            elif 'SVG' in user:
                color = 'red' if 'red' in user.lower() else 'blue'
                text = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect id="square" width="100" height="100" fill="{color}"/></svg>'
            elif 'HTML' in user:
                text = '<!DOCTYPE html><html><head><title>Fixture artifact</title></head><body><h1 id="artifact-title">Fixture garden</h1><button id="grow">Grow</button><script>window.artifactReady=true;document.getElementById("grow").onclick=()=>document.getElementById("artifact-title").textContent="Grown"</script></body></html>'
                if 'MODULE' in user:
                    text = text.replace('</body>', f'<script type="module" src="http://127.0.0.1:{self.server.server_port}/scene-module.js"></script></body>')
                if 'BROKEN' in user:
                    text = text.replace('</body>', '<script>throw new Error("Controlled artifact failure")</script></body>')
            elif 'LONG' in user:
                text = '\n'.join(f'Line {i}: A reproducible fixture response.' for i in range(180))
            elif 'UTF8' in user:
                text = 'Unicode: snowman \u2603 and Chinese \u4f60\u597d.'
            elif 'CITE_KNOWLEDGE' in user:
                material = '\n'.join(str(message.get('content', '')) for message in messages)
                match = re.search(r'\[K1\]\(/api/knowledge/documents/[0-9a-f]+/chunks/\d+\)', material)
                text = 'See ' + match[0] + '.' if match else 'No retrieved passages.'
            else:
                text = 'Fixture response to: ' + user
            if 'FENCED' in user:
                text = '```' + ('svg' if 'SVG' in user else 'html') + '\n' + text + '\n```'
            if 'REASON' in user:
                self.emit({'choices': [{'delta': {'reasoning_content': 'Fixture reasoning first. '}}]})
            if 'INLINE' in user:
                for part in ['<th', 'ink>Private thought', '</thi', 'nk>']:
                    self.emit({'choices': [{'delta': {'content': part}}]})
            if 'HELD' in user:  # started, and unfinished until the test sets engine.release
                self.emit({'choices': [{'delta': {'content': 'Held. '}}]})
                self.server.release.wait(30)
            slow = 'SLOW' in user
            size = 12 if slow else 37
            for i in range(0, len(text), size):
                self.emit({'choices': [{'delta': {'content': text[i:i+size]}}]}, fragmented='UTF8' in user)
                if slow:
                    time.sleep(.12)
            if 'NO_USAGE' not in user:
                final = {'choices': [{'delta': {}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 40, 'completion_tokens': 24}}
                if 'USAGE_ONLY' not in user:
                    final['timings'] = {'prompt_n': 40, 'prompt_ms': 100, 'predicted_n': 24, 'predicted_ms': 200}
                self.emit(final)
            if 'INCOMPLETE_THINK' in user:
                self.emit({'choices': [{'delta': {'content': '<thi'}}]})
            self.done()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def emit(self, value, fragmented=False):
        payload = ('data: ' + json.dumps(value, ensure_ascii=False) + '\n\n').encode()
        if fragmented:
            for i in range(0, len(payload), 3):
                self.wfile.write(payload[i:i+3]); self.wfile.flush()
        else:
            self.wfile.write(payload); self.wfile.flush()

    def done(self):
        self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()


@pytest.fixture
def engine():
    server = ThreadingHTTPServer(('127.0.0.1', 0), EngineHandler)
    server.release = threading.Event()
    server.requests = []
    server.model_requests = []
    server.image_models = False
    server.offline = False
    server.lock = threading.Lock()
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    server.url = f'http://127.0.0.1:{server.server_port}/v1'
    yield server
    server.shutdown(); server.server_close(); worker.join(timeout=3)


class Arena:
    def __init__(self, root, data, engine, test_mode=True):
        self.root, self.data, self.engine = root, data, engine
        self.test_mode = test_mode
        self.port = free_port()
        self.url = f'http://127.0.0.1:{self.port}'
        self.log_path = data / 'arena.log'
        self.process = None

    def start(self):
        self.log = self.log_path.open('ab')
        python = os.environ.get('ARENA_TEST_PYTHON', str(ROOT / '.venv/bin/python'))
        if not Path(python).exists():
            python = sys.executable
        env = {**os.environ, 'TQ_ARENA_DATA_DIR': str(self.data), 'TQ_ARENA_TEST_MODE': '1' if self.test_mode else '0', 'TQ_ARENA_TEST_LINK_LOCAL': '1', 'PYTHONPATH': str(self.root)}
        self.process = subprocess.Popen([python, '-m', 'tq_arena.server', '--port', str(self.port)], cwd=self.root, env=env, stdout=self.log, stderr=self.log)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(self.log_path.read_text())
            try:
                if httpx.get(self.url + '/api/health', timeout=.3).status_code == 200:
                    return self
            except httpx.HTTPError:
                pass
            time.sleep(.05)
        raise RuntimeError('Arena did not start: ' + self.log_path.read_text())

    def stop(self):
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill(); self.process.wait(timeout=3)
            self.log.close(); self.process = None

    def restart(self):
        self.stop(); self.start()

    def get(self, path):
        return httpx.get(self.url + path, timeout=15)

    def post(self, path, data):
        return httpx.post(self.url + path, json=data, timeout=20)

    def put(self, path, data):
        return httpx.put(self.url + path, json=data, timeout=20)


@pytest.fixture
def arena(tmp_path, engine):
    root = Path(os.environ.get('ARENA_TEST_ROOT', ROOT))
    data = tmp_path / 'data'; data.mkdir()
    config = {'engines': [{'id': 'fixture', 'name': 'Controlled HTTP fixture (not a model)', 'kind': 'openai', 'base_url': engine.url, 'model': 'fixture-model', 'api_key': 'fixture-secret', 'capabilities': {'vision': True, 'reasoning': True, 'thinking': True, 'reasoning_effort': True}}], 'mcp_servers': [], 'web_search': {'provider': 'mock'}, 'ui': {'panes': [{'engine': 'fixture', 'model': 'fixture-model', 'params': {'temperature': .6, 'max_tokens': 2048, 'thinking': True}}], 'tools': []}}
    (data / 'config.json').write_text(json.dumps(config))
    app = Arena(root, data, engine)
    try:
        app.start(); yield app
    finally:
        app.stop()


@pytest.fixture(scope='session')
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        name = os.environ.get('ARENA_BROWSER', 'chromium')
        browser = getattr(pw, name).launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(browser, arena, request, tmp_path):
    context = browser.new_context(viewport={'width': 1280, 'height': 900}, accept_downloads=True)
    context.tracing.start(screenshots=True, snapshots=True, sources=True)
    def assets(route):
        filename = route.request.url.split('/')[-1]
        path = ROOT / 'tests/vendor' / filename
        if path.exists():
            route.fulfill(path=path, content_type='text/css' if filename.endswith('.css') else 'application/javascript')
        else:
            route.abort()
    context.route('https://cdnjs.cloudflare.com/**', assets)
    # existing tests drive every control: they start in Advanced unless a test switches the mode itself
    context.add_init_script("try { sessionStorage.getItem('tqa.test.fresh') || localStorage.getItem('tqa.mode') || localStorage.setItem('tqa.mode', 'advanced') } catch (e) {}")
    page = context.new_page()
    page.set_default_timeout(int(os.environ.get('ARENA_TEST_TIMEOUT_MS', 30000)))  # shorter while adapting tests
    page.goto(arena.url)
    page.locator('.pane').first.wait_for()
    yield page
    output = Path(os.environ.get('ARENA_TEST_ARTIFACTS', ROOT / 'test-results'))
    output.mkdir(parents=True, exist_ok=True)
    name = request.node.name.replace('/', '_')
    failed = getattr(request.node, 'rep_call', None) and request.node.rep_call.failed
    if failed:
        page.screenshot(path=str(output / (name + '.png')), full_page=True)
        context.tracing.stop(path=str(output / (name + '.zip')))
    else:
        context.tracing.stop()
    context.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    setattr(item, 'rep_' + outcome.get_result().when, outcome.get_result())


def show_sidebar(page):
    """On a phone the sidebar covers the page and closes after each choice; elsewhere it is simply there."""
    page.wait_for_function('document.readyState === "complete" && !!document.body.dataset.place')  # after a link the page is still starting
    page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')  # a changed window size has settled
    if not page.locator('#chatSidebar').is_visible():
        page.locator('#sidebarToggle').click()


def choose_model(scope, model, index=0):
    """Pick a model in the shared model field once the connection has listed it. Works for a dialog or a person row."""
    field = scope.get_by_role('combobox', name='Model', exact=True).nth(index)
    option = field.locator('option').filter(has_text=re.compile('^' + re.escape(model) + '$'))
    expect(option.first).to_be_attached()
    field.select_option(value=option.first.get_attribute('value'))
    return field


def add_person(page):
    """The Room's "Add person": a button at the top, on a phone in the Room menu."""
    if page.viewport_size['width'] > 800:
        page.locator('#roomQuickAdd').click()
    else:
        page.locator('#moreMenuToggle').click()
        page.locator('#roomMenuPerson').click()


def go(page, place, section=None):
    """Open a place like a person does: its link in the sidebar. On a phone the sidebar opens first."""
    show_sidebar(page)
    page.locator(f'#chatSidebar [data-place="{place}"]').click()
    if section:
        page.locator(f'#settingsTabs [data-settings-tab="{section}"]').click()


def open_listed(page, item):
    """Open a saved chat or a room from the sidebar by its id."""
    show_sidebar(page)
    page.locator(f'#sidebarChats [data-id="{item}"] .side-open').click()


def left_early(error, base):
    """WebKit reports a request to our own server that is cut off by leaving the page as "access control checks".
    A request to the same address can not fail for that reason, so nothing real is hidden."""
    return base.split(':', 1)[1] in '/' + str(error) and str(error).endswith('due to access control checks.')


def compare_action(page, selector):
    """Windows, previews side by side and Smart Compare live in the Compare menu."""
    if page.locator('#compareToggle').is_visible():
        page.locator('#compareToggle').click()
    else:  # phones reach it through the chat menu
        menu_action(page, '#moreCompare')
    page.locator('#compareMenu').locator(selector).click()


def menu_action(page, selector):
    """Actions of the open chat or room (rename, export, show thinking, delete) live in its menu."""
    page.locator('#moreMenuToggle').click()
    page.locator('#moreMenu').locator(selector).click()
