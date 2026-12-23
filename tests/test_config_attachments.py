import base64
import json

import httpx
import pytest

from test_backend import chat_events


@pytest.mark.parametrize('suffix,status', [('', 200), ('/bad-models', 502), ('/error-models', 502)])
def test_engine_test_never_saves_and_http_errors_are_not_healthy(arena, engine, suffix, status):
    before = (arena.data / 'config.json').read_bytes()
    response = arena.post('/api/engines/test', {'engine': {'id': 'unsaved', 'name': 'Unsaved engine', 'base_url': engine.url + suffix, 'model': 'fixture-model', 'api_key': 'unsaved-key'}})
    assert response.status_code == status
    assert (arena.data / 'config.json').read_bytes() == before
    if status == 200:
        assert response.json()['ok'] is True


def test_api_never_exposes_credentials_and_overrides_capabilities(arena):
    config = arena.get('/api/config').json()
    assert 'fixture-secret' not in json.dumps(config)
    caps = arena.get('/api/engines/fixture/capabilities').json()
    assert caps['vision'] is True
    assert caps['source'] == 'configured'
    response = httpx.put(arena.url + '/api/config', json=config)
    assert response.status_code == 200
    assert json.loads((arena.data / 'config.json').read_text())['engines'][0]['api_key'] == 'fixture-secret'


def test_web_search_test_calls_actual_http_provider_without_saving(arena, engine):
    before = (arena.data / 'config.json').read_bytes()
    response = arena.post('/api/tools/web-search/test', {'query': 'Arena fixture', 'config': {'provider': 'searxng', 'url': engine.url.removesuffix('/v1')}})
    assert response.status_code == 200, response.text
    assert response.json()['ok'] is True
    assert 'Actual HTTP fixture result' in response.text
    assert (arena.data / 'config.json').read_bytes() == before


def test_explicit_unsupported_thinking_is_rejected(arena, engine):
    config = arena.get('/api/config').json()
    config['engines'][0].pop('capabilities', None)
    httpx.put(arena.url + '/api/config', json=config).raise_for_status()
    response = arena.post('/api/chat', {'engine_id': 'fixture', 'messages': [{'role': 'user', 'content': 'No support'}], 'params': {'thinking': True}})
    assert response.status_code == 422
    assert not engine.requests


@pytest.mark.parametrize('pane', [
    {'params': {'temperature': '\" onfocus=alert(1) data-x=\"'}, 'history': []},
    {'history': [{'role': 'assistant', 'content': None, 'tool_calls': {}}]},
    {'history': [{'role': 'user', 'content': 'bad file', 'attachments': [{'id': None}]}]},
])
def test_invalid_import_wire_shapes_are_rejected(arena, pane):
    response = arena.post('/api/sessions/import', {'version': 1, 'session': {'title': 'malformed', 'panes': [pane]}})
    assert response.status_code == 422, response.text
    assert arena.get('/api/sessions').json() == []


def test_text_attachment_is_in_model_input_and_export_does_not_reveal_credentials(arena, engine):
    uploaded = httpx.post(arena.url + '/api/attachments', files={'files': ('../readme.md', b'# Attached source\nUnique attached text', 'text/plain')})
    assert uploaded.status_code == 200, uploaded.text
    info = uploaded.json()['attachments'][0]
    assert info['name'] == 'readme.md'
    body, _ = chat_events(arena, 'Read attachment', attachments=[info['id']])
    assert 'Unique attached text' in json.dumps(engine.requests[-1]['body']['messages'])
    assert arena.get(info['url']).content == b'# Attached source\nUnique attached text'
    assert 'fixture-secret' not in arena.get('/api/sessions/' + body['session_id'] + '/export').text
    exported = arena.get('/api/sessions/' + body['session_id'] + '/export').json()
    imported = arena.post('/api/sessions/import', exported)
    assert imported.status_code == 200, imported.text
    restored = imported.json()
    new_attachment = restored['panes'][0]['history'][0]['attachments'][0]
    new_id = new_attachment['id'] if isinstance(new_attachment, dict) else new_attachment
    assert arena.get('/api/attachments/' + new_id).content == b'# Attached source\nUnique attached text'
    assert new_id != info['id']


def pdf_document(text):
    stream = (f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET' if text else '').encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>', b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream']
    data = bytearray(b'%PDF-1.4\n'); offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data)); data.extend(str(i).encode() + b' 0 obj\n' + obj + b'\nendobj\n')
    xref = len(data); data.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets[1:]:
        data.extend(f'{offset:010d} 00000 n \n'.encode())
    data.extend(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(data)


def test_pdf_text_is_extracted_and_blank_pdf_explains_ocr(arena, engine):
    uploaded = httpx.post(arena.url + '/api/attachments', files={'files': ('text.pdf', pdf_document('Unique PDF source'), 'application/pdf')})
    assert uploaded.status_code == 200, uploaded.text
    info = uploaded.json()['attachments'][0]
    assert 'Unique PDF source' in info['text']
    chat_events(arena, 'Read PDF', attachments=[info['id']])
    assert 'Unique PDF source' in json.dumps(engine.requests[-1]['body']['messages'])
    blank = httpx.post(arena.url + '/api/attachments', files={'files': ('blank.pdf', pdf_document(''), 'application/pdf')})
    assert blank.status_code == 422
    assert 'no extractable text' in blank.text and 'OCR' in blank.text


@pytest.mark.parametrize('name,data,mime,status', [
    ('binary.bin', b'\x00\xff', 'application/octet-stream', 415),
    ('video.mp4', b'video', 'video/mp4', 415),
    ('bad.png', b'not an image', 'image/png', 422),
    ('bad.pdf', b'not a PDF', 'application/pdf', 422),
])
def test_invalid_attachments_are_rejected_without_partial_upload(arena, name, data, mime, status):
    response = httpx.post(arena.url + '/api/attachments', files=[('files', ('valid.txt', b'valid', 'text/plain')), ('files', (name, data, mime))])
    assert response.status_code == status
    assert not (arena.data / 'attachments').exists()


def test_attachment_total_size_limit(arena):
    response = httpx.post(arena.url + '/api/attachments', files=[('files', ('a.txt', b'a' * (11 * 1024 * 1024), 'text/plain')), ('files', ('b.txt', b'b' * (10 * 1024 * 1024), 'text/plain'))], timeout=20)
    assert response.status_code == 413
    assert not (arena.data / 'attachments').exists()


def test_valid_png_is_sent_as_image_and_capability_is_enforced(arena, engine):
    data = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC')
    response = httpx.post(arena.url + '/api/attachments', files={'files': ('pixel.png', data, 'image/png')})
    assert response.status_code == 200, response.text
    attachment = response.json()['attachments'][0]
    chat_events(arena, 'Describe image', attachments=[attachment['id']])
    assert any(p.get('type') == 'image_url' for p in engine.requests[-1]['body']['messages'][-1]['content'])
    config = arena.get('/api/config').json()
    config['engines'][0]['capabilities']['vision'] = False
    httpx.put(arena.url + '/api/config', json=config).raise_for_status()
    response = arena.post('/api/chat', {'engine_id': 'fixture', 'messages': [{'role': 'user', 'content': 'No image support'}], 'params': {}, 'attachment_ids': [attachment['id']]})
    assert response.status_code == 422


@pytest.mark.parametrize('payload', [[], {'session': []}, {'session': {'panes': [[]]}}, {'session': {'panes': [{'history': [[]]}]}}])
def test_malformed_import_containers_are_rejected_as_validation_errors(arena, payload):
    response = arena.post('/api/sessions/import', payload)
    assert response.status_code == 422
    assert not arena.get('/api/sessions').json()
