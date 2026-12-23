"""Notebook image + PDF flow: image() in a cell draws on the local image engine (fixture), pdf() and Export PDF write
a PDF with the text and the picture, files are served from the notebook's folder only, the cell chat knows both."""
import base64
import io
import json
import random

import httpx
import pypdf

from tq_arena import notebook as nbm
from tq_arena import notebook_helpers, notebook_pdf
from test_notebook import HOSTED, add_engines


def png_bytes(w=40, h=30, noise=False):
    from PIL import Image

    img = Image.new('RGB', (w, h), (200, 30, 30))
    if noise:
        rng = random.Random(1)
        img = Image.frombytes('RGB', (w, h), bytes(rng.getrandbits(8) for _ in range(w * h * 3)))
    out = io.BytesIO()
    img.save(out, 'PNG')
    return out.getvalue()


def read_pdf(data):
    assert data.startswith(b'%PDF-')
    reader = pypdf.PdfReader(io.BytesIO(data))
    text = '\n'.join(p.extract_text() for p in reader.pages)
    images = sum(len(p.images) for p in reader.pages)
    return reader, text, images


# Renderer (no server)

def test_pdf_renders_markdown_unicode_outputs_and_pictures():
    nb = {'name': 'Q4', 'cells': [
        {'kind': 'markdown', 'source': '# Caf\u00e9 report \u2014 Q4\n\n- **bold** point \u2022 one\n- *second*'},
        {'kind': 'code', 'source': 'print(1)', 'outputs': [
            {'output_type': 'stream', 'name': 'stdout', 'text': 'printed line\n'},
            {'output_type': 'display_data', 'data': {'image/png': base64.b64encode(png_bytes()).decode()}},
            {'output_type': 'execute_result', 'data': {'text/plain': '   a\n0  1', 'text/html': '<table></table>'}},
            {'output_type': 'display_data', 'data': {'text/plain': '<Figure size 640x480>', 'application/vnd.plotly.v1+json': {}}},
            {'output_type': 'error', 'ename': 'KeyError', 'evalue': "'x'", 'traceback': []}]}]}
    blocks = notebook_pdf.notebook_blocks(nb)
    assert [b['kind'] for b in blocks] == ['markdown', 'text', 'image', 'text', 'note', 'note']
    assert 'code' not in {b['kind'] for b in blocks}
    assert notebook_pdf.notebook_blocks(nb, include_code=True)[1] == {'kind': 'code', 'text': 'print(1)'}
    _, text, images = read_pdf(notebook_pdf.render(blocks, title='Q4 \u2014 summary'))
    for want in ('Q4 \u2014 summary', 'Caf\u00e9 report \u2014 Q4', 'bold point', 'printed line', 'KeyError'):
        assert want in text, (want, text)
    assert images == 1


def test_large_picture_is_shown_as_a_smaller_preview_and_kept_whole():
    big = png_bytes(1024, 1024, noise=True)
    assert len(base64.b64encode(big)) > nbm.IMAGE_CAP  # a real model picture this size would be dropped as is
    shown = notebook_helpers._preview(big)
    assert set(shown) == {'image/jpeg'} and len(shown['image/jpeg']) <= nbm.IMAGE_CAP
    small = png_bytes()
    assert notebook_helpers._preview(small) == {'image/png': base64.b64encode(small).decode()}


def test_system_prompt_describes_the_helpers():
    assert 'image(prompt, size=' in nbm.NOTEBOOK_SYSTEM and 'pdf(*items' in nbm.NOTEBOOK_SYSTEM


# Through the running Arena and a real kernel

def use_fixture_for_images(c):
    cfg = c.get('/api/config').json()
    cfg['image_engine'] = 'fixture'
    assert c.put('/api/config', json=cfg).status_code == 200


def run_cell(c, nid, source):
    cid = c.post(f'/api/notebooks/{nid}/cells', json={'kind': 'code', 'source': source}).json()['id']
    return c.post(f'/api/notebooks/{nid}/cells/{cid}/run').json()['cell']


def test_image_and_pdf_in_cells_then_export_pdf(arena, engine):
    with httpx.Client(base_url=arena.url, timeout=180) as c:
        use_fixture_for_images(c)
        nb = c.post('/api/notebooks', json={'name': 'Cube report'}).json()
        nid = nb['id']
        c.post(f'/api/notebooks/{nid}/cells', json={'kind': 'markdown', 'source': '# Cubes \u2014 notes\n\nRed cubes are **great**.'})

        cell = run_cell(c, nid, "cover = image('a red cube on a table', size='512x512')\ncover")
        assert cell['status'] == 'ok', cell['outputs']
        shown = next(o for o in cell['outputs'] if o['output_type'] == 'display_data')
        assert base64.b64decode(shown['data']['image/png']).startswith(b'\x89PNG')
        assert any('<image image-a-red-cube-on-a.png 512x512>' in o.get('data', {}).get('text/plain', '') for o in cell['outputs'])
        sent = [r['body'] for r in engine.requests if r['path'].endswith('/images/generations')]
        assert sent[-1]['prompt'] == 'a red cube on a table' and sent[-1]['size'] == '512x512'
        assert (arena.data / 'notebooks' / nid / 'image-a-red-cube-on-a.png').read_bytes().startswith(b'\x89PNG')
        # the helpers are not listed as user variables; the picture is
        names = {v['name'] for v in c.get(f'/api/notebooks/{nid}/kernel').json()['variables']}
        assert 'cover' in names and not {'image', 'pdf'} & names

        cell = run_cell(c, nid, "pdf(cover, '## Summary\\n\\n- one \u2022 cube\\n- two', title='Cube report', filename='cubes.pdf')")
        assert cell['status'] == 'ok', cell['outputs']
        link = next(o for o in cell['outputs'] if 'text/html' in o.get('data', {}))['data']['text/html']
        assert f'/api/notebooks/{nid}/files/cubes.pdf' in link
        listed = c.get(f'/api/notebooks/{nid}/files').json()['files']
        assert {'cubes.pdf', 'image-a-red-cube-on-a.png'} <= {f['name'] for f in listed}
        got = c.get(f'/api/notebooks/{nid}/files/cubes.pdf')
        assert got.status_code == 200 and got.headers['content-type'] == 'application/pdf'
        assert got.headers['content-disposition'].startswith('attachment') and got.headers['x-content-type-options'] == 'nosniff'
        reader, text, images = read_pdf(got.content)
        assert len(reader.pages) == 1 and images == 1
        assert 'Cube report' in text and 'Summary' in text and 'one \u2022 cube' in text

        exported = c.post(f'/api/notebooks/{nid}/pdf', json={})
        assert exported.status_code == 201, exported.text
        info = exported.json()
        assert info['name'] == 'Cube_report.pdf' and info['url'] == f'/api/notebooks/{nid}/files/Cube_report.pdf'
        _, text, images = read_pdf(c.get(info['url']).content)
        assert 'Cubes \u2014 notes' in text and 'Red cubes are great.' in text
        assert 'image(' not in text  # code is left out by default
        assert images >= 1  # the picture shown by the image() cell

        with_code = c.post(f'/api/notebooks/{nid}/pdf', json={'include_code': True}).json()
        assert "image('a red cube on a table'" in read_pdf(c.get(with_code['url']).content)[1]

        # only plain names inside the notebook's folder
        (arena.data / 'notebooks' / nid / '.hidden').write_text('x')
        for bad in ('..%2Farena.duckdb', '.hidden', '%2E%2E', 'missing.pdf', '%2Fetc%2Fpasswd'):
            assert c.get(f'/api/notebooks/{nid}/files/{bad}').status_code == 404, bad
        assert c.get('/api/notebooks/nope/files').status_code == 404
        assert c.get(f'/api/notebooks/{nid}/files', headers={'Host': 'evil.example'}).status_code == 403


def test_image_refuses_hosted_engines_and_reports_a_missing_image_model(arena):
    with httpx.Client(base_url=arena.url, timeout=120) as c:
        add_engines(c, HOSTED)
        cfg = c.get('/api/config').json()
        cfg['image_engine'] = 'hosted'
        assert c.put('/api/config', json=cfg).status_code == 200
        nid = c.post('/api/notebooks', json={'name': 'Refused'}).json()['id']
        cell = run_cell(c, nid, "image('a cat')")
        assert cell['status'] == 'error' and 'local tqLLM' in cell['outputs'][-1]['evalue']
        assert run_cell(c, nid, 'print(2 + 2)')['outputs'][0]['text'] == '4\n'  # other cells still run

        use_fixture_for_images(c)
        cell = run_cell(c, nid, "image('NO_IMAGE_MODEL here')")
        assert cell['status'] == 'error' and '--image-model' in cell['outputs'][-1]['evalue']
        assert not [p for p in (arena.data / 'notebooks' / nid).iterdir() if p.suffix == '.png']


def test_cell_chat_is_told_about_image_and_pdf(arena, engine):
    with httpx.Client(base_url=arena.url, timeout=120) as c:
        nb = c.post('/api/notebooks', json={'name': 'Ask'}).json()
        r = c.post(f"/api/notebooks/{nb['id']}/cells/{nb['cells'][0]['id']}/ask",
                   json={'text': 'make a one-page report on cubes with a cover picture, as a PDF', 'engine_id': 'fixture'})
        assert r.status_code in (200, 502), r.text
        body = next(r['body'] for r in reversed(engine.requests) if r['path'].endswith('/chat/completions'))
        system = body['messages'][0]['content']
        assert body['messages'][0]['role'] == 'system' and 'image(prompt' in system and 'pdf(*items' in system
        assert 'cover picture, as a PDF' in json.dumps(body['messages'][-1])
        assert r.status_code == 200
        for include in [False, True]:
            url = c.post(f"/api/notebooks/{nb['id']}/pdf", json={"include_models": include}).json()['url']
            _, text, _ = read_pdf(c.get(url).content)
            assert ("Models consulted in cell chats" in text) == include


def test_sales_report_offline(arena):
    with httpx.Client(base_url=arena.url, timeout=100) as c:
        path = '/api/notebooks/sales-report'
        for bad in ('region,units,price', 'region,units,price\nEast,2,NaN', 'x' * 90001):
            assert c.post(path, json={'csv': bad}).status_code == 422
        csv = 'region,units,price\nNorth,4,12.50\nSouth,6,10\nNorth,2,8'
        nb = c.post(path, json={'csv': csv}).json()
        base = '/api/notebooks/' + nb['id']
        for cell in nb['cells']:
            if cell['kind'] != 'code':
                continue
            result = c.post(base + '/cells/' + cell['id'] + '/run').json()['cell']
            assert result['status'] == 'ok', result['outputs']
        pdf = c.post(base + '/pdf', json={}).json()
        _, text, images = read_pdf(c.get(pdf['url']).content)
        assert '126.00' in text and 'North 66.00' in text and images == 1
