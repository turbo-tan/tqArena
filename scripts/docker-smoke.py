"""Verify protected non-root startup, encrypted config and room/profile persistence."""
import argparse
import http.cookiejar
import json
import subprocess
import time
import urllib.error
import urllib.request
import uuid

parser = argparse.ArgumentParser()
parser.add_argument('--image', default='tqarena:local')
parser.add_argument('--platform')
parser.add_argument('--port', type=int, default=17864)
args = parser.parse_args()
name = 'arena-smoke-' + uuid.uuid4().hex[:10]
volume = name + '-data'
url = f'http://127.0.0.1:{args.port}'
password = uuid.uuid4().hex
csrf = ''
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def docker(*cmd):
    return subprocess.check_output(['docker', *cmd], text=True).strip()


def api(path, body=None, timeout=10):
    request = urllib.request.Request(url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json', 'X-Arena-CSRF': csrf})
    return json.load(opener.open(request, timeout=timeout))


def start(bootstrap=False):
    command = ['run', *(['--platform', args.platform] if args.platform else []), '-d', '--name', name, '-p', f'127.0.0.1:{args.port}:7860', '-v', volume + ':/data']
    if bootstrap:
        command.extend(['-e', 'TQ_ARENA_REQUIRE_AUTH=0'])
    docker(*command, args.image, *(['--allow-unauthenticated'] if bootstrap else []))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            assert api('/api/health') == {'status': 'ok'}
            return
        except (OSError, AssertionError):
            time.sleep(.2)
    raise RuntimeError(docker('logs', name))


try:
    docker('volume', 'create', volume)
    start(bootstrap=True)
    assert docker('exec', name, 'id', '-u') == '10001'
    # without a password only the container itself may set one: a request through the published port comes from the network
    owner = {'username': 'owner', 'password': password}
    try:
        api('/api/auth/setup', owner)
        raise AssertionError('The network must not set the first password')
    except urllib.error.HTTPError as exc:
        assert exc.code == 403
    docker('exec', '-e', 'OWNER=' + json.dumps(owner), name, 'python', '-c',
           "import os, urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:7860/api/auth/setup', data=os.environ['OWNER'].encode(), headers={'Content-Type': 'application/json'}))")
    csrf = api('/api/auth/login', owner)['csrf']
    assert api('/api/provider/config')['enabled'] is False
    assert api('/api/provider/keys') == {'keys': []}
    plugin = opener.open(url + '/api/provider/opencode-plugin', timeout=10).read().decode()
    assert 'TqArenaPlugin' in plugin
    try:
        api('/v1/models')
        raise AssertionError('Provider must require a bearer key')
    except urllib.error.HTTPError as exc:
        assert exc.code == 401
    cfg = api('/api/config')
    engine = cfg['engines'][0]['id']
    profile = api('/api/profiles', {'engine': engine, 'model': 'smoke-model', 'name': 'Smoke',
                                  'params': {'temperature': .2}, 'tools': ['web_search'], 'default': True})
    before = api('/api/profiles')
    room = api('/api/rooms', {})
    api('/api/rooms/' + room['id'] + '/participants', {'slug': 'reviewer', 'profile_id': profile['id']})
    encrypted = json.loads(docker('exec', name, 'cat', '/data/config.json'))
    assert encrypted['_arena_vault'] == 1 and password not in json.dumps(encrypted)
    docker('rm', '-f', name)
    start()
    try:
        api('/api/config')
        raise AssertionError('Restart must require login')
    except urllib.error.HTTPError as error:
        assert error.code == 401
    csrf = api('/api/auth/login', {'username': 'owner', 'password': password})['csrf']
    assert api('/api/profiles') == before
    # an HTTPS proxy in front of the published port: Arena sees plain http from the Docker gateway
    proxied = urllib.request.Request(url + '/api/auth/login', data=json.dumps({'username': 'owner', 'password': password}).encode(),
                                     headers={'Content-Type': 'application/json', 'Host': 'arena.example', 'Origin': 'https://arena.example'})
    with urllib.request.urlopen(proxied, timeout=10) as response:
        assert '; Secure' in response.headers['Set-Cookie']
    # a notebook runs in the image, without cache-directory warnings in its output
    notebook = api('/api/notebooks')['notebooks'][0]['id']
    cell = next(c['id'] for c in api('/api/notebooks/' + notebook)['cells'] if c['kind'] == 'code')
    result = api(f'/api/notebooks/{notebook}/cells/{cell}/run', {}, timeout=120)['cell']
    assert result['status'] == 'ok' and 'Permission denied' not in json.dumps(result['outputs']), result['outputs']
    assert api('/api/config') == cfg
    assert api('/api/rooms/' + room['id'])['participants'][0]['slug'] == 'reviewer'
    assert 'profiles' in opener.open(url).read().decode()
    print(json.dumps({'health': 'passed', 'non_root': True, 'profile_persistence': True,
                      'room_persistence': True, 'encrypted_config': True, 'restart_requires_login': True,
                      'image': args.image}))
finally:
    subprocess.run(['docker', 'rm', '-f', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(['docker', 'volume', 'rm', volume], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
