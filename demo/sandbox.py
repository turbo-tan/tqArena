"""Disposable, loopback-only Arena learning environment; no real model calls."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = Path(__file__).resolve().parent / '03-knowledge' / 'documents'


def api(base, path, value=None):
    request = urllib.request.Request(
        base + path,
        data=None if value is None else json.dumps(value).encode(),
        headers={'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def seed(base, engine_id):
    collection = api(base, '/api/knowledge', {'name': 'Lumen Bikes demo'})
    for path in sorted(DOCUMENTS.glob('*.md')):
        api(base, f'/api/knowledge/{collection["id"]}/documents',
            {'title': path.stem.title(), 'text': path.read_text(encoding='utf-8')})
    api(base, '/api/workspace/templates', {
        'name': 'Decision memo',
        'content': 'Compare {{option_a}} and {{option_b}} for {{goal}}. Give a small trade-off table, list missing evidence and recommend the next reversible step. Do not invent measurements.',
    })
    room = api(base, '/api/rooms', {'settings': {'speakers': 1, 'reply_limit': 0, 'chair': 'designer'}})
    for slug, role in [('designer', 'Propose a simple design'), ('reviewer', 'Review clarity and contrast')]:
        profile = api(base, '/api/profiles', {
            'engine': engine_id, 'model': 'script:' + slug, 'name': 'Demo ' + slug,
            'params': {'max_tokens': 256}, 'tools': [],
        })
        api(base, f'/api/rooms/{room["id"]}/participants', {
            'slug': slug, 'profile_id': profile['id'], 'role': role,
            'card': {'family': 'Scripted fixture'}, 'budget': {'cooldown': 0},
        })
    return collection['id'], room['id']


def verify(base, collection_id, room_id):
    documents = api(base, f'/api/knowledge/{collection_id}/documents')['documents']
    sources = api(base, '/api/knowledge/search', {
        'collection_ids': [collection_id], 'query': 'battery warranty', 'top_k': 2,
    })['sources']
    if len(documents) != 2 or not sources:
        raise RuntimeError('Demo document indexing or retrieval failed')
    citation = api(base, sources[0]['url'])
    if '18 months' not in citation['text']:
        raise RuntimeError('Battery warranty source was not retrieved')
    room = api(base, '/api/rooms/' + room_id)
    if {p['slug'] for p in room['participants']} != {'designer', 'reviewer'}:
        raise RuntimeError('The two-participant Room is incomplete')
    return {'documents': len(documents), 'citation_verified': True, 'room_participants': 2,
            'template_count': len(api(base, '/api/workspace/templates')['items']),
            'synthetic_fixtures_only': True}


def seed_history(base, engine_id):
    folder = ROOT / 'demo/06-history-attachments/files'
    boundary = 'ArenaDemo' + uuid.uuid4().hex
    parts = []
    for name in ('budget.csv', 'event-brief.md'):
        path = folder / name
        parts.extend([
            ('--' + boundary + '\r\nContent-Disposition: form-data; name="files"; filename="' + path.name + '"\r\nContent-Type: text/plain\r\n\r\n').encode(),
            path.read_bytes(), b'\r\n',
        ])
    parts.append(('--' + boundary + '--\r\n').encode())
    request = urllib.request.Request(base + '/api/attachments', data=b''.join(parts),
                                    headers={'Content-Type': 'multipart/form-data; boundary=' + boundary})
    with urllib.request.urlopen(request, timeout=5) as response:
        attached = json.load(response)['attachments']
    sid = 'history-demo-' + uuid.uuid4().hex
    body = {'engine_id': engine_id, 'model': 'script:history', 'session_id': sid,
            'pane_id': 'history-demo', 'pane': 0, 'request_id': uuid.uuid4().hex,
            'attachment_ids': [a['id'] for a in attached], 'tools': [],
            'params': {'max_tokens': 256},
            'messages': [{'role': 'user', 'content': 'Read both attached files. Summarise the event hours, volunteer count and remaining budget.'}]}
    request = urllib.request.Request(base + '/api/chat', data=json.dumps(body).encode(),
                                    headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=20) as response:
        events = [json.loads(line[5:]) for line in response.read().decode().splitlines() if line.startswith('data:')]
    if not any(e.get('type') == 'done' and e.get('status') == 'completed' for e in events):
        raise RuntimeError('The scripted history request did not finish')
    request = urllib.request.Request(base + '/api/sessions/' + sid, method='PATCH',
                                    data=json.dumps({'title': 'History demo: Cedar Community Day'}).encode(),
                                    headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        json.load(response)
    return sid


def verify_history(base, sid):
    session = api(base, '/api/sessions/' + sid)
    messages = session['panes'][0]['history']
    if [m['role'] for m in messages] != ['user', 'assistant']:
        raise RuntimeError('Saved history is incomplete')
    exported = api(base, '/api/sessions/' + sid + '/export')
    restored = api(base, '/api/sessions/import', exported)
    if restored['id'] == sid:
        raise RuntimeError('Import must create a separate conversation')
    attachments = restored['panes'][0]['history'][0]['attachments']
    if len(attachments) != 2:
        raise RuntimeError('Restored attachments are incomplete')
    folder = ROOT / 'demo/06-history-attachments/files'
    for item in attachments:
        with urllib.request.urlopen(base + item['url'], timeout=5) as response:
            if response.read() != (folder / item['name']).read_bytes():
                raise RuntimeError('Export/import changed attachment bytes')
    # Keep one named example in the interactive sandbox, not a confusing duplicate.
    request = urllib.request.Request(base + '/api/sessions/' + restored['id'], method='DELETE')
    with urllib.request.urlopen(request, timeout=5) as response:
        json.load(response)
    if api(base, '/api/sessions/' + sid)['title'] != 'History demo: Cedar Community Day':
        raise RuntimeError('Deleting the imported copy changed the original')
    return {'saved_history_verified': True, 'attachment_count': len(attachments),
            'attachment_export_import_verified': True, 'history_session_id': sid}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=7862, help='Loopback port; 0 chooses a free port')
    parser.add_argument('--check', action='store_true', help='Verify seeded HTTP resources and retrieval, then exit')
    parser.add_argument('--history', action='store_true', help='Seed a saved chat and two attachments using one scripted fixture reply')
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error('port must be 0..65535')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', args.port))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    nonce = uuid.uuid4().hex[:12]
    engines = [{'id': f'demo-{nonce}-{slug}', 'name': f'Scripted {slug.upper()} (fixture)',
                'base_url': 'mock', 'model': 'script:' + slug} for slug in ('a', 'b')]
    with tempfile.TemporaryDirectory(prefix='tq-arena-demo-') as directory:
        data = Path(directory)
        (data / 'config.json').write_text(json.dumps({
            'engines': engines, 'mcp_servers': [], 'web_search': {'provider': 'mock'},
        }), encoding='utf-8')
        env = dict(os.environ, TQ_ARENA_DATA_DIR=str(data), TQ_ARENA_TEST_MODE='1',
                   TQ_ARENA_REQUIRE_AUTH='0', PYTHONPATH=str(ROOT))
        with (data / 'server.log').open('w+', encoding='utf-8') as log:
            process = subprocess.Popen(
                [sys.executable, '-m', 'tq_arena.server', '--host', '127.0.0.1', '--port', str(port)],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            )
            try:
                deadline = time.monotonic() + 20
                while True:
                    if process.poll() is not None:
                        log.seek(0)
                        raise RuntimeError('Sandbox exited during startup:\n' + log.read()[-4000:])
                    try:
                        if api(base, '/api/health') == {'status': 'ok'}:
                            break
                    except (OSError, ValueError):
                        pass
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Sandbox startup timed out')
                    time.sleep(.1)
                config = api(base, '/api/config')
                if {e['id'] for e in config['engines']} != {e['id'] for e in engines}:
                    raise RuntimeError('Port belongs to another instance; no demo data was written')
                collection_id, room_id = seed(base, engines[0]['id'])
                result = verify(base, collection_id, room_id)
                if args.history:
                    sid = seed_history(base, engines[0]['id'])
                    result.update(verify_history(base, sid))
                if args.check:
                    print(json.dumps(dict(result, data_dir=str(data))), flush=True)
                    return
                if args.history:
                    print('History example ready: History demo: Cedar Community Day', file=sys.stderr, flush=True)
                print(f'Learning sandbox: {base}\nSynthetic fixture replies/timings, not model results.\n'
                      f'Temporary data: {data}\nOpen Library for the seeded collection/template; '
                      'open Rooms for designer/reviewer.\nCtrl+C stops the server and removes this data.', flush=True)
                while process.poll() is None:
                    time.sleep(.5)
                raise RuntimeError('Sandbox server stopped unexpectedly')
            finally:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def interrupted(signum, frame):
    raise KeyboardInterrupt


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except KeyboardInterrupt:
        print('Sandbox stopped; temporary data removed.', flush=True)
    except (OSError, RuntimeError, ValueError) as error:
        print(f'Sandbox error: {error}', file=sys.stderr)
        sys.exit(1)
