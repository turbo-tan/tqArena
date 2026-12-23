"""generate_image: a chat model asks for a picture, Arena gets it from the engine's /v1/images/generations, keeps it as an
attachment and the tool result links it (the UI shows it under the tool card)."""
import json
import socket

import pytest

from tq_arena import image_gen
from test_backend import chat_events


def use_fixture_for_images(arena):
    cfg = arena.get('/api/config').json()
    cfg['image_engine'] = 'fixture'
    assert arena.put('/api/config', cfg).status_code == 200


def test_picture_is_made_kept_and_linked(arena, engine):
    use_fixture_for_images(arena)
    _, events = chat_events(arena, 'TOOL draw a red cube', tools=['generate_image'])
    assert [e['name'] for e in events if e['type'] == 'tool_call'] == ['generate_image']
    result = json.loads(next(e['result'] for e in events if e['type'] == 'tool_result'))
    img, = result['images']
    assert img['size'] == '512x512' and img['url'].endswith('?inline=1')
    sent = next(r for r in engine.requests if r['path'].endswith('/images/generations'))['body']
    assert sent['prompt'] == 'a red cube' and sent['size'] == '512x512' and sent['response_format'] == 'b64_json'
    png = arena.get(img['url'])
    assert png.status_code == 200 and png.content.startswith(b'\x89PNG') and png.headers['content-type'] == 'image/png'


def test_engine_without_image_model_says_so(arena):
    use_fixture_for_images(arena)
    _, events = chat_events(arena, 'TOOL draw NO_IMAGE_MODEL', tools=['generate_image'])
    result = next(e['result'] for e in events if e['type'] == 'tool_result')
    assert '--image-model' in result and 'images' not in json.loads(result)


@pytest.mark.parametrize('args', [{}, {'prompt': ''}, {'prompt': 'x', 'size': '4096x4096'}, {'prompt': 'x', 'n': 2}])
def test_bad_arguments_are_refused(args):
    with pytest.raises(ValueError):
        image_gen.check_args(args)


def test_only_local_tqllm_engines_make_pictures(monkeypatch):
    monkeypatch.delenv('TQ_ARENA_TEST_MODE', raising=False)
    remote = {'engines': [{'id': 'cloud', 'kind': 'openai', 'base_url': 'https://api.example.com/v1'}], 'image_engine': 'cloud'}
    with pytest.raises(ValueError, match='local tqLLM'):
        image_gen.pick_engine(remote)
    local = {'engines': [{'id': 'tq', 'kind': 'tqllm', 'base_url': 'http://192.168.10.20:18990/v1'}]}
    assert image_gen.pick_engine(local)['id'] == 'tq'


def test_picture_server_check_and_setting(arena, engine):
    check = lambda **body: arena.post('/api/tools/images/check', body).json()
    use_fixture_for_images(arena)
    assert check()['ready'] is False and 'no image model' in check()['message']
    assert check(address=engine.url)['ready'] is False
    engine.image_models = True
    assert check()['ready'] is True and check(address=engine.url)['message'] == 'Ready to draw'
    assert 'No server answers at 127.0.0.1:9' in check(address='127.0.0.1:9')['message']
    cfg = arena.get('/api/config').json()
    assert arena.put('/api/config', {**cfg, 'image_server': engine.url}).status_code == 200
    assert arena.get('/api/config').json()['image_server'] == engine.url and check()['ready'] is True


def test_slow_picture_server_says_it_did_not_answer_in_time():
    from tq_arena import agent_tools
    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts the connection and never answers
        host = f"127.0.0.1:{silent.getsockname()[1]}"
        with pytest.raises(ValueError, match=f"picture server at {host} did not answer in time"):
            image_gen._post(f"http://{host}/v1/images/generations", {}, .3)
    # the tool call outlasts the request, so this message is what the chat shows
    assert agent_tools.timeout(image_gen.NAME) > image_gen.TIMEOUT_S


def test_no_picture_server_says_where_to_set_it_up(arena):
    cfg = arena.get('/api/config').json()
    assert arena.put('/api/config', {**cfg, 'image_server': '127.0.0.1:9'}).status_code == 200
    _, events = chat_events(arena, 'TOOL draw a red cube', tools=['generate_image'])
    result = next(e['result'] for e in events if e['type'] == 'tool_result')
    assert 'No picture server answers at 127.0.0.1:9' in result and 'Add-ins, Pictures' in result
    assert 'urlopen' not in result


@pytest.mark.parametrize('address', ['https://api.example.com/v1', 'http://user:pw@127.0.0.1:8087', '8.8.8.8:80', 'ftp://127.0.0.1'])
def test_picture_server_must_be_local(monkeypatch, address):
    monkeypatch.delenv('TQ_ARENA_TEST_MODE', raising=False)
    with pytest.raises(ValueError, match='local tqLLM'):
        image_gen.server_engine(address)
    assert image_gen.server_engine('192.168.10.30:8087')['base_url'] == 'http://192.168.10.30:8087/v1'


@pytest.mark.parametrize('models, want', [
    ([{'id': 'chat'}, {'id': 'qwen-image', 'capabilities': ['image_generation']}], True),
    ([{'id': 'img', 'capabilities': {'image_generation': True}}], True),
    ([{'id': 'chat', 'capabilities': {'vision': True}}, {'id': 'x', 'capabilities': ['chat']}], False),
    ([], False),
])
def test_advertised_shapes(models, want):
    assert image_gen.advertised(models) is want


@pytest.mark.parametrize('text, want', [
    ('Generate an image of a sun with three.js', True), ('use threejs to draw a red cube', True), ('Three JS solar system', True),
    ('draw a logo as SVG', True), ('make a picture in WebGL', True), ('draw it on an HTML canvas', True),
    ('plot a heart with python', True), ('a matplotlib chart of sales', True), ('CSS art of a cat', True),
    ('Draw a red lighthouse at sunset', False), ('draw three jackals', False), ('paint a python in the jungle', False),
    ('an oil painting on canvas of a harbour', False), ('', False),
])
def test_drawing_with_code_is_recognised(text, want):
    assert image_gen.wants_code(text) is want


@pytest.mark.parametrize('text, want', [
    ('Show me a spinning 3D cube.', True), ('Make a 3D scene of a castle I can rotate with the mouse.', True),
    ('Build me an interactive solar system', True), ('Animate a bouncing ball.', True), ('a 3-D model of a chair', True),
    ('a photo of a spinning top', False), ('an image of a rotating galaxy', False), ('draw a cube', False),
    ('paint a scene of a harbour', False),
])
def test_a_request_that_moves_needs_code(text, want):
    assert image_gen.wants_code(text) is want


def test_a_follow_up_to_a_code_drawing_stays_with_the_code():
    scene = 'Here it is:\n```html\n<script type="module">import * as THREE from "three"</script>\n```'
    assert image_gen.wants_code('Now draw the sea with waves too.', scene)
    assert image_gen.wants_code('make it red', '```svg\n<svg></svg>\n```')
    assert not image_gen.wants_code('Now make a photo of a real lighthouse', scene)  # a picture file by name
    assert not image_gen.wants_code('Now draw the sea', 'Here is the picture.')
    assert not image_gen.wants_code('Draw the result', '```python\nprint(3)\n```')
    assert image_gen.wants_code('Now with blue bars', '```python\nimport matplotlib.pyplot as plt\n```')


def test_three_js_never_goes_to_the_picture_server(arena, engine):
    use_fixture_for_images(arena)
    chat_events(arena, 'TOOL generate an image of a sun with three.js', tools=['generate_image'])
    assert not any(r['path'].endswith('/images/generations') for r in engine.requests)
    chats = [r for r in engine.requests if r['path'].endswith('/chat/completions')]
    assert chats and not any(t['function']['name'] == 'generate_image' for r in chats for t in r['body'].get('tools') or [])


def test_follow_up_in_a_three_js_chat_never_goes_to_the_picture_server(arena, engine):
    use_fixture_for_images(arena)
    scene = '```html\n<script type="module">import * as THREE from "three"</script>\n```'
    saved = arena.post('/api/sessions/import', {'version': 1, 'session': {'title': 'scene', 'panes': [{
        'pane_id': 'p', 'pane': 0, 'engine': 'fixture', 'model': 'fixture-model', 'params': {}, 'history': [
            {'id': 'u', 'parent_id': None, 'role': 'user', 'content': 'a lighthouse in three.js'},
            {'id': 'a', 'parent_id': 'u', 'role': 'assistant', 'content': scene, 'status': 'completed'}]}]}}).json()
    pane = saved['panes'][0]
    chat_events(arena, 'TOOL now draw the sea with waves too', tools=['generate_image'], session_id=saved['id'], pane_id=pane['pane_id'])
    assert not any(r['path'].endswith('/images/generations') for r in engine.requests)
    chats = [r for r in engine.requests if r['path'].endswith('/chat/completions')]
    assert chats and any('THREE' in str(m.get('content')) for m in chats[-1]['body']['messages'])
    assert not any(t['function']['name'] == 'generate_image' for r in chats for t in r['body'].get('tools') or [])
