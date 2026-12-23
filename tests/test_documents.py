"""Documents: parsing, chunking, local-only engines, embeddings shapes, search and categories."""
import asyncio
import uuid
import io
import json
import zipfile

import httpx
import pytest

from tq_arena import documents as d
from tq_arena import mock


def tiny_pdf(pages):
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               ('<< /Type /Pages /Kids [%s] /Count %d >>' % (' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages))), len(pages))).encode(),
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    for i, text in enumerate(pages):
        content = f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'.encode()
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>'.encode())
        objects.append(b'<< /Length %d >>\nstream\n' % len(content) + content + b'\nendstream')
    out, offsets = b'%PDF-1.4\n', []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{i} 0 obj\n'.encode() + obj + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode() + b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    return out + f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()


def blank_pdf():
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def tiny_docx(paragraphs):
    w = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    body = ''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('word/document.xml', f'<w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


# is_local_engine

@pytest.mark.parametrize('engine,local', [
    ({'kind': 'tqllm', 'base_url': 'http://127.0.0.1:8090/v1'}, True),
    ({'kind': 'llama.cpp', 'base_url': 'http://localhost:8080/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://LOCALHOST.:8080/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://[::1]:8080/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://[::ffff:127.0.0.1]:8080/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://10.1.2.3/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://172.16.0.9/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://172.31.255.1/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://192.168.50.4:8080/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://gx10.local:8000/v1'}, True),
    ({'kind': 'openai', 'base_url': 'http://engine.test/v1'}, True),
    ({'kind': 'test', 'base_url': 'mock'}, True),
    ({'kind': 'openai', 'base_url': 'http://172.32.0.1/v1'}, False),
    ({'kind': 'openai', 'base_url': 'http://8.8.8.8/v1'}, False),
    ({'kind': 'openai', 'base_url': 'http://169.254.1.1/v1'}, False),
    ({'kind': 'openai', 'base_url': 'http://[fd00::1]/v1'}, False),
    ({'kind': 'openai', 'base_url': 'https://api.openai.com/v1'}, False),
    ({'kind': 'openai', 'base_url': 'http://gpu-box:8080/v1'}, False),
    ({'kind': 'openai', 'base_url': 'http://evil.local.example.com/v1'}, False),
    ({'kind': 'openai', 'base_url': ''}, False),
    ({'kind': 'anthropic', 'base_url': 'http://127.0.0.1:9000/v1'}, False),
    ({'kind': 'openai-api', 'base_url': 'http://127.0.0.1:9000/v1'}, False),
    ({'kind': 'codex', 'base_url': 'codex'}, False),
])
def test_is_local_engine(engine, local):
    assert d.is_local_engine(engine) is local
    assert (d.local_engine_reason(engine) is None) is local


# Parsing and chunking

def test_extract_text_markdown_html_docx_pdf():
    assert d.extract_pages('a.txt', 'Hello\r\nworld  '.encode()) == ('text', [(None, 'Hello\nworld')])
    assert d.extract_pages('a.md', b'\xef\xbb\xbf# Title\n\n\n\nBody')[1] == [(None, '# Title\n\nBody')]
    kind, pages = d.extract_pages('a.HTML', b'<html><head><title>T</title><style>p{}</style><script>alert(1)</script></head>'
                                  b'<body><p>First &amp; para</p><div>Second<br>line</div></body></html>')
    assert kind == 'html' and pages == [(None, 'T\n\nFirst & para\n\nSecond\nline')]
    assert d.extract_pages('a.docx', tiny_docx(['One', 'Two']))[1] == [(None, 'One\n\nTwo')]
    kind, pages = d.extract_pages('report.pdf', tiny_pdf(['Revenue rose sharply', 'Guidance was cut']))
    assert kind == 'pdf' and [p for p, _ in pages] == [1, 2]
    assert 'Revenue rose sharply' in pages[0][1] and 'Guidance was cut' in pages[1][1]


@pytest.mark.parametrize('name,data,message', [
    ('scan.pdf', None, 'no text layer'),
    ('a.exe', b'MZ', 'Unsupported file type'),
    ('a.txt', b'   \n\n ', 'No text'),
    ('a.txt', b'\xff\xfe\x00', 'not UTF-8'),
    ('a.pdf', b'not a pdf', 'Cannot read the PDF'),
    ('a.docx', b'not a zip', 'Cannot read the DOCX'),
])
def test_extract_rejects(name, data, message):
    with pytest.raises(d.DocumentError, match=message):
        d.extract_pages(name, data if data is not None else blank_pdf())


def test_chunking_is_paragraph_aware_bounded_and_deterministic():
    short = ['Short heading', 'A' * 400, 'B' * 400, 'C' * 700]
    sentence = 'The quarterly report shows steady growth in every region. '
    pages = [(1, '\n\n'.join(short)), (2, sentence * 80), (3, 'x' * 4000)]
    passages = d.chunk_pages(pages)
    assert passages == d.chunk_pages(pages)
    joined = '\n\n'.join(text for _, text in pages)
    for p in passages:
        assert 0 < len(p['text']) <= d.MAX_CHARS
        assert joined[p['start']:p['end']] == p['text']
    assert [p['page'] for p in passages][:2] == [1, 1]
    assert passages[0]['text'].startswith('Short heading\n\nAAAA')
    assert passages[0]['text'].endswith('A\n\n' + 'B' * 400) and passages[1]['text'] == 'C' * 700
    page2 = [p for p in passages if p['page'] == 2]
    assert len(page2) > 1 and all(p['text'].endswith('regions.') or p['text'].endswith('region.') for p in page2)
    assert all(600 <= len(p['text']) <= d.MAX_CHARS for p in page2[:-1])
    page3 = [p for p in passages if p['page'] == 3]
    assert sum(len(p['text']) for p in page3) == 4000 and max(len(p['text']) for p in page3) == d.MAX_CHARS


# Embedding request shapes, windowing and vectors

def test_request_shapes_and_windowing():
    assert d.document_request('m', ['a', 'b']) == {'model': 'm', 'input': [['a', 'b']], 'task': 'document'}
    assert d.query_request('m', 'where?') == {'model': 'm', 'input': ['where?'], 'task': 'query'}
    texts = ['x' * 1400] * 150
    groups = d.windows(texts)
    assert [i for g in groups for i in g] == list(range(150))
    assert len(groups) == 3
    assert all(sum(len(texts[i]) for i in g) <= d.WINDOW_TOKENS * d.CHARS_PER_TOKEN for g in groups)
    assert d.windows(['y'] * 5) == [[0, 1, 2, 3, 4]]


def test_parse_vectors_places_rows_and_validates():
    rows = [{'document': 0, 'chunk': 1, 'index': 0, 'embedding': [0.0, 2.0]},
            {'document': 0, 'chunk': 0, 'index': 1, 'embedding': [3.0, 4.0]}]
    assert d.parse_vectors({'data': rows}, 2, True) == [[0.6, 0.8], [0.0, 1.0]]
    for bad in ({'data': rows[:1]}, {'data': [rows[0], rows[0]]}, {'data': [rows[0], dict(rows[1], embedding=[1.0])]},
                {'data': [rows[0], dict(rows[1], embedding=[0.0, 0.0])]}, {'data': [rows[0], dict(rows[1], document=1)]}, []):
        with pytest.raises(ValueError):
            d.parse_vectors(bad, 2, True)


def test_mock_embeddings_shapes_and_ranking():
    doc = mock.embeddings({'input': [['cat sat on the mat', 'stock market rally'], ['one']], 'task': 'document'})
    assert [(r['document'], r['chunk'], r['index']) for r in doc['data']] == [(0, 0, 0), (0, 1, 1), (1, 0, 2)]
    query = mock.embeddings({'input': ['where did the cat sit on the mat?'], 'task': 'query'})
    assert len(query['data']) == 1 and 'chunk' not in query['data'][0]
    texts = ['The cat sat on the mat all day.', 'Bond yields rose after the central bank meeting.',
             'Quarterly earnings beat expectations.']
    vectors = d.parse_vectors(mock.embeddings({'input': [texts], 'task': 'document'}), 3, True)
    flat = d.unpack(d.pack(vectors))
    q = d.parse_vectors(mock.embeddings({'input': ['cat on the mat'], 'task': 'query'}), 1, False)[0]
    ranked = d.rank(q, flat, len(q), 3, 3)
    assert ranked[0][1] == 0 and ranked[0][0] > ranked[1][0]
    assert sorted(i for _, i in d.rank(flat[0:len(q)], flat, len(q), 3, 3, exclude=0)) == [1, 2]


# Categories

NAMES = ['earnings', 'macro', 'other']


def cats(found):
    return {i: (v['category'], v['confidence']) for i, v in found.items()}


def test_parse_categories_paths():
    assert d.parse_categories('not json at all', [0, 1], NAMES) == ({}, [0, 1])
    found, missing = d.parse_categories('```json\n[{"i":0,"category":"Earnings","confidence":1.5},{"i":1,"class":"weather"}]\n```', [0, 1], NAMES)
    assert cats(found) == {0: ('earnings', 1.0), 1: ('other', None)} and missing == []
    found, missing = d.parse_categories('[{"i":0,"class":"macro","confidence":0.4},{"i":7,"category":"macro"},"x"]', [0, 1], NAMES)
    assert cats(found) == {0: ('macro', 0.4)} and missing == [1]
    found, _ = d.parse_categories('{"items": [{"i": 0, "category": 3}]}', [0], NAMES)
    assert cats(found) == {0: ('other', None)}
    found, missing = d.parse_categories('[{"i":0,"class":"macro","tickers":["SPX"]},{"i":1,"class":"earn', [0, 1], NAMES)
    assert cats(found) == {0: ('macro', None)} and found[0]['fields']['tickers'] == ['SPX'] and missing == [1]


def test_extraction_fields_are_validated():
    reply = json.dumps([{'i': 0, 'class': 'Macro', 'tickers': ['aapl', 'AAPL', '', 'x' * 40, 7], 'sentiment': 'Positive',
                         'macro': 'rates', 'themes': ['AI capex', 'ai CAPEX', 'two\nlines'], 'summary': '  Rates  rose.\n'},
                        {'i': 1, 'class': 'weather', 'tickers': {'a': 1}, 'sentiment': 'angry', 'summary': 5}])
    found, missing = d.parse_categories(reply, [0, 1], NAMES)
    assert missing == []
    assert found[0]['category'] == 'macro' and found[1]['category'] == 'other'
    assert found[0]['fields'] == {'tickers': ['AAPL', 'X' * 24], 'sentiment': 'bullish', 'macro': ['rates'],
                                  'themes': ['AI capex'], 'summary': 'Rates rose.'}
    assert found[1]['fields'] == {'tickers': [], 'sentiment': None, 'macro': [], 'themes': [], 'summary': ''}
    assert 'tickers' in d.CATEGORISE_SYSTEM and 'sentiment' in d.CATEGORISE_SYSTEM and 'class' in d.CATEGORISE_SYSTEM


def test_passage_tags_and_summary():
    p = {'index': 4, 'page': 2, 'text': 'Body', 'category': 'macro',
         'fields': {'tickers': ['SPX'], 'sentiment': 'bearish', 'macro': ['rates'], 'themes': [], 'summary': 'One line'}}
    assert d.passage_tag(p) == '[p.2 #5]' and d.passage_tag(dict(p, page=None), 'd2 ') == '[d2 #5]'
    assert d.passage_block(p) == '[p.2 #5] class: macro; tickers: SPX; sentiment: bearish; macro: rates; summary: One line\nBody'
    s = d.summary([p | {'category_engine': 'q', 'category_model': 'm'}, dict(p, category=None, fields=None)])
    assert s['categories'] == [['macro', 1]] and s['tickers'] == [['SPX', 1]] and s['extracted'] == 1 and s['total'] == 2
    assert s['extraction'] == {'engine': 'q', 'model': 'm'}


def test_categorise_retries_once_then_marks_uncategorised():
    passages = [{'index': i, 'text': f'passage {i}'} for i in range(10)]
    categories = [{'name': n, 'description': ''} for n in NAMES]
    calls = []

    async def ask(messages, count, retry=False):
        sent = [p['i'] for p in json.loads(messages[1]['content'])['passages']]
        calls.append(sent)
        assert retry is (len(calls) % 2 == 0)
        if len(calls) == 1:
            return 'garbage'
        if len(calls) == 2:
            return json.dumps([{'i': i, 'category': 'macro', 'confidence': .5} for i in sent if i != 3])
        if len(calls) == 3:
            return '[]'
        return json.dumps([{'i': i, 'category': 'earnings'} for i in sent])

    async def run():
        return [rows async for rows in d.categorise(passages, categories, ask)]
    batches = asyncio.run(run())
    assert calls == [list(range(8)), list(range(8)), [8, 9], [8, 9]]
    first = {r['index']: r['category'] for r in batches[0]}
    assert first[3] is None and first[0] == 'macro' and len(batches[0]) == 8
    assert [r['category'] for r in batches[1]] == ['earnings', 'earnings']
    assert json.loads(d.categorise_messages(categories, passages[:1])[1]['content'])['categories'][0] == {'name': 'earnings'}


def test_validate_categories():
    assert d.validate_categories(['Earnings', {'name': 'm&a', 'description': ' deals '}]) == [
        {'name': 'earnings', 'description': ''}, {'name': 'm&a', 'description': 'deals'},
        {'name': 'other', 'description': 'Fits none of the other categories'}]
    for bad in ([], ['a', 'A'], [{'name': ''}], [{'name': 'x', 'extra': 1}], 'earnings', [{'name': 'x', 'description': 'a\nb'}]):
        with pytest.raises(ValueError):
            d.validate_categories(bad)


# HTTP routes against the running Arena

def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


def add_engines(arena, *extra, client=None, headers=None):
    config = arena.get('/api/config').json() if client is None else client.get('/api/config').json()
    config['engines'] = [e for e in config['engines'] if e['id'] == 'fixture'] + list(extra)
    put = client.put('/api/config', json=config, headers=headers) if client else arena.put('/api/config', config)
    assert put.status_code == 200, put.text


MOCK_A = {'id': 'embed-a', 'name': 'Mock embedder A', 'kind': 'test', 'base_url': 'mock', 'model': 'mock-embed-a'}
MOCK_B = {'id': 'embed-b', 'name': 'Mock embedder B', 'kind': 'test', 'base_url': 'mock', 'model': 'mock-embed-b'}
MOCK_CHAT = {'id': 'chat', 'name': 'Mock chat', 'kind': 'test', 'base_url': 'mock', 'model': 'mock-tqllm'}
TOPICS = ['Apple reported quarterly earnings and revenue above expectations.',
          'The central bank raised interest rates as inflation stayed high.',
          'A lawsuit against the bank was settled with a large fine.',
          'The chief executive resigned and the board appointed a successor.']
FINANCE = '\n\n'.join(TOPICS)
SEPARATE = '\n\n'.join(' '.join([t] * 8) for t in TOPICS)


def upload(arena, name, data, client=None, headers=None):
    poster = client.post if client else (lambda path, **kw: httpx.post(arena.url + path, timeout=30, **kw))
    return poster('/api/documents', files={'file': (name, data, 'application/octet-stream')}, **({'headers': headers} if headers else {}))


def test_upload_embed_search_similar_categorise_delete(arena):
    add_engines(arena, MOCK_A, MOCK_B, MOCK_CHAT)
    engines = {e['id']: e for e in arena.get('/api/documents/engines').json()['engines']}
    assert engines['embed-a']['embeddings'] is True and engines['embed-a']['local'] is True
    assert engines['fixture']['local'] is True
    doc = upload(arena, 'news.txt', FINANCE.encode())
    assert doc.status_code == 201, doc.text
    doc = doc.json()
    assert len(doc['passages']) == 1 and doc['passages'][0]['start'] == 0
    small = upload(arena, 'news.md', SEPARATE.encode()).json()
    did = small['id']
    assert len(small['passages']) == 4
    files = list((arena.data / 'documents').iterdir())
    assert {f.name for f in files} == {doc['id'] + '.txt', did + '.md'}
    for eid in ('embed-a', 'embed-b'):
        stream = events(httpx.post(arena.url + f'/api/documents/{did}/embed', json={'engine_id': eid}, timeout=60))
        assert [e['type'] for e in stream] == ['start', 'progress', 'done']
        assert stream[-1]['count'] == len(small['passages']) and stream[-1]['dims'] == mock.EMBED_DIMS
    saved = arena.get('/api/documents/' + did).json()
    assert {(e['engine_id'], e['model']) for e in saved['embeddings']} == {('embed-a', 'mock-embed-a'), ('embed-b', 'mock-embed-b')}
    again = events(httpx.post(arena.url + f'/api/documents/{did}/embed', json={'engine_id': 'embed-a'}, timeout=60))
    assert again[-1]['type'] == 'done' and len(arena.get('/api/documents/' + did).json()['embeddings']) == 2
    result = arena.post(f'/api/documents/{did}/search', {'query': 'interest rates and inflation', 'engine_ids': ['embed-a', 'embed-b'], 'top_k': 3}).json()
    assert [r['engine_id'] for r in result['results']] == ['embed-a', 'embed-b']
    for column in result['results']:
        assert column['rows'][0]['text'].startswith('The central bank raised interest rates')
        assert [r['rank'] for r in column['rows']] == [1, 2, 3]
        assert column['rows'][0]['score'] >= column['rows'][1]['score']
    target = next(p['index'] for p in small['passages'] if 'lawsuit' in p['text'])
    similar = arena.post(f'/api/documents/{did}/search', {'index': target, 'engine_ids': ['embed-a'], 'top_k': 2}).json()
    assert target not in [r['index'] for r in similar['results'][0]['rows']]
    assert arena.post(f'/api/documents/{did}/search', {'query': 'x', 'engine_ids': ['chat']}).status_code == 409
    stream = events(httpx.post(arena.url + f'/api/documents/{did}/categorise', json={'engine_id': 'chat'}, timeout=60))
    assert stream[0]['type'] == 'start' and stream[-1]['type'] == 'done', stream
    assert stream[-1]['categorised'] == len(small['passages'])
    labelled = {p['text'].split()[1]: p for p in arena.get('/api/documents/' + did).json()['passages']}
    assert labelled['reported']['category'] == 'earnings'
    assert labelled['central']['category'] in ('macro', 'policy')
    assert labelled['lawsuit']['category'] == 'legal'
    assert labelled['reported']['category_engine'] == 'chat' and labelled['reported']['category_model'] == 'mock-tqllm'
    listing = arena.get('/api/documents').json()['documents']
    assert {x['id'] for x in listing} == {doc['id'], did}
    assert next(x for x in listing if x['id'] == did)['categorised'] == len(small['passages'])
    assert httpx.delete(arena.url + '/api/documents/' + did).status_code == 200
    assert arena.get('/api/documents/' + did).status_code == 404
    assert not (arena.data / 'documents' / (did + '.md')).exists()
    assert arena.get('/api/documents/not-an-id').status_code == 404


def test_embedding_request_shapes_and_windows_on_the_wire(arena, engine):
    add_engines(arena, {'id': 'wire', 'name': 'Recording engine', 'kind': 'openai', 'base_url': engine.url, 'model': 'wire-embed'})
    text = '\n\n'.join(f'Paragraph {i}: ' + 'word ' * 160 for i in range(150))
    did = upload(arena, 'long.txt', text.encode()).json()['id']
    count = len(arena.get('/api/documents/' + did).json()['passages'])
    engine.requests.clear()
    stream = events(httpx.post(arena.url + f'/api/documents/{did}/embed', json={'engine_id': 'wire'}, timeout=60))
    assert stream[-1]['type'] == 'done' and stream[-1]['count'] == count
    sent = [r['body'] for r in engine.requests if r['path'].endswith('/embeddings')]
    assert len(sent) == stream[0]['windows'] > 1
    assert all(b['task'] == 'document' and b['model'] == 'wire-embed' and len(b['input']) == 1 and isinstance(b['input'][0], list) for b in sent)
    assert sum(len(b['input'][0]) for b in sent) == count
    assert all(sum(map(len, b['input'][0])) <= d.WINDOW_TOKENS * d.CHARS_PER_TOKEN for b in sent)
    engine.requests.clear()
    assert arena.post(f'/api/documents/{did}/search', {'query': 'paragraph seven', 'engine_ids': ['wire']}).status_code == 200
    assert [r['body'] for r in engine.requests] == [{'model': 'wire-embed', 'input': ['paragraph seven'], 'task': 'query'}]
    assert engine.requests[0]['authorization'] is None


def test_cloud_engines_are_refused(arena):
    cloud = [{'id': 'claude', 'name': 'Claude', 'kind': 'anthropic', 'base_url': 'https://api.anthropic.com/v1', 'model': 'x'},
             {'id': 'remote', 'name': 'Remote', 'kind': 'openai', 'base_url': 'http://8.8.8.8:8000/v1', 'model': 'x'}]
    add_engines(arena, MOCK_A, *cloud)
    engines = {e['id']: e for e in arena.get('/api/documents/engines').json()['engines']}
    assert engines['claude']['local'] is False and 'cloud' in engines['claude']['reason'] and engines['claude']['embeddings'] is None
    assert engines['remote']['local'] is False and '8.8.8.8' in engines['remote']['reason']
    did = upload(arena, 'a.txt', FINANCE.encode()).json()['id']
    for eid in ('claude', 'remote'):
        for path, payload in (('embed', {'engine_id': eid}), ('categorise', {'engine_id': eid}),
                              ('search', {'query': 'rates', 'engine_ids': ['embed-a', eid]})):
            r = arena.post(f'/api/documents/{did}/{path}', payload)
            assert r.status_code == 400 and 'local engines' in r.json()['detail'], (path, r.text)


def test_upload_limits(arena):
    big = upload(arena, 'big.txt', b'a' * (d.MAX_FILE_BYTES + 1))
    assert big.status_code == 400 and '20 MB' in big.json()['detail']
    many = '\n\n'.join(f'{i:04d} ' + 'z' * 600 for i in range(d.MAX_PASSAGES + 1))
    r = upload(arena, 'many.txt', many.encode())
    assert r.status_code == 400 and '2,000' in r.json()['detail']
    r = upload(arena, 'scan.pdf', blank_pdf())
    assert r.status_code == 400 and 'no text layer' in r.json()['detail']
    r = upload(arena, 'tool.exe', b'MZ')
    assert r.status_code == 400 and 'Unsupported' in r.json()['detail']
    assert arena.get('/api/documents').json()['documents'] == []
    ok = upload(arena, 'report.pdf', tiny_pdf(['Revenue rose', 'Guidance cut']))
    assert ok.status_code == 201 and [p['page'] for p in ok.json()['passages']] == [1, 2]


def test_categories_are_editable_and_survive_config_saves(arena):
    assert [c['name'] for c in arena.get('/api/documents/categories').json()['categories']] == [c['name'] for c in d.DEFAULT_CATEGORIES]
    stale = arena.get('/api/config').json()
    saved = arena.put('/api/documents/categories', {'categories': [{'name': 'Earnings', 'description': 'Results'}, {'name': 'deals'}]})
    assert saved.status_code == 200 and [c['name'] for c in saved.json()['categories']] == ['earnings', 'deals', 'other']
    assert arena.put('/api/config', stale).status_code == 200
    assert [c['name'] for c in arena.get('/api/documents/categories').json()['categories']] == ['earnings', 'deals', 'other']
    assert arena.put('/api/documents/categories', {'categories': ['a', 'A']}).status_code == 422


def test_document_routes_require_auth_in_production_mode(arena):
    with httpx.Client(base_url=arena.url, timeout=30) as c:
        auth = c.post('/api/auth/setup', json={'username': 'documents-owner', 'password': 'long-fixture-password'})
        assert auth.status_code == 200
        headers = {'X-Arena-CSRF': auth.json()['csrf']}
        assert httpx.get(arena.url + '/api/documents').status_code == 401
        assert httpx.post(arena.url + '/api/documents', files={'file': ('a.txt', b'x')}).status_code == 401
        assert upload(arena, 'a.txt', b'hello', client=c).status_code == 403
        add_engines(arena, MOCK_A, client=c, headers=headers)
        r = upload(arena, 'a.txt', FINANCE.encode(), client=c, headers=headers)
        assert r.status_code == 201, r.text
        did = r.json()['id']
        assert httpx.get(arena.url + '/api/documents/' + did).status_code == 401
        assert c.put('/api/documents/categories', json={'categories': ['x']}).status_code == 403
        stream = events(c.post(f'/api/documents/{did}/embed', json={'engine_id': 'embed-a'}, headers=headers))
        assert stream[-1]['type'] == 'done', stream
        assert c.post(f'/api/documents/{did}/search', json={'query': 'rates', 'engine_ids': ['embed-a']}, headers=headers).status_code == 200
        assert c.delete('/api/documents/' + did).status_code == 403
        assert c.delete('/api/documents/' + did, headers=headers).status_code == 200


def test_document_routes_are_owner_only(arena):
    from test_team import PASSWORD, login
    with httpx.Client(base_url=arena.url, timeout=30) as owner, httpx.Client(base_url=arena.url, timeout=30) as member:
        r = owner.post('/api/auth/setup', json={'username': 'owner', 'password': PASSWORD})
        owner.headers['X-Arena-CSRF'] = r.json()['csrf']
        assert owner.post('/api/team/users', json={'username': 'alice', 'password': PASSWORD, 'engine_ids': ['fixture']}).status_code == 201
        did = upload(arena, 'a.txt', FINANCE.encode(), client=owner).json()['id']
        login(member, 'alice')
        assert member.get('/api/documents').status_code == 403
        assert member.get('/api/documents/' + did).status_code == 403
        assert member.post('/api/documents', files={'file': ('a.txt', b'hello')}).status_code == 403
        assert member.post(f'/api/documents/{did}/search', json={'query': 'x', 'engine_ids': ['fixture']}).status_code == 403
        assert member.put('/api/documents/categories', json={'categories': ['x']}).status_code == 403
        assert owner.get('/api/documents/' + did).status_code == 200


# Documents in the chat: roles, attach, process, context per pane, local-only

def sse_events(response):
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith('data:')]


def attach(arena, sid, name, data, after=None):
    r = httpx.post(arena.url + '/api/documents', files={'file': (name, data, 'application/octet-stream')},
                   data={'session_id': sid, 'after': json.dumps(after or {})}, timeout=30)
    assert r.status_code == 201, r.text
    return r.json()


def process(arena, did):
    stream = sse_events(httpx.post(arena.url + f'/api/documents/{did}/process', timeout=60))
    assert stream[0]['type'] == 'start' and stream[-1]['type'] == 'done', stream
    return stream


def ask(arena, sid, prompt, engine_id='fixture', tools=('documents',)):
    body = {'engine_id': engine_id, 'model': 'fixture-model', 'messages': [{'role': 'user', 'content': prompt}],
            'params': {}, 'tools': list(tools), 'session_id': sid, 'pane': 0, 'pane_id': 'pane-' + engine_id,
            'request_id': uuid.uuid4().hex}
    r = httpx.post(arena.url + '/api/chat', json=body, timeout=60)
    assert r.status_code == 200, r.text
    events = sse_events(r)
    assert events[-1]['type'] == 'done', events
    return events


def sent_messages(engine):
    return next(r['body']['messages'] for r in reversed(engine.requests) if r['path'].endswith('/chat/completions')
                and r['body'].get('max_tokens') != 1)


def use_engines(arena):
    add_engines(arena, MOCK_A, MOCK_B, MOCK_CHAT)
    r = arena.put('/api/documents/settings', {'embedding_engine_id': 'embed-a', 'compare_engine_id': 'embed-b',
                                              'extraction_engine_id': 'chat'})
    assert r.status_code == 200, r.text
    return r.json()


def test_labels_use_a_connection_that_answers(arena):
    config = arena.get('/api/config').json()
    config['engines'] = [{'id': 'gone', 'name': 'Gone', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:9/v1', 'model': 'x'}, MOCK_CHAT]
    assert arena.put('/api/config', config).status_code == 200
    assert arena.get('/api/documents/settings').json()['resolved']['extraction_engine_id'] == 'chat'
    # A choice that was made stays, also while that connection is off.
    assert arena.put('/api/documents/settings', {'extraction_engine_id': 'gone'}).json()['resolved']['extraction_engine_id'] == 'gone'


def test_engine_roles_filter_settings(arena, engine):
    add_engines(arena, MOCK_A, MOCK_B, MOCK_CHAT)
    engine.requests.clear()
    assert set(arena.get('/api/documents/roles').json()['roles'].values()) == {'chat'}
    assert engine.requests == []
    engines = {e['id']: e for e in arena.get('/api/documents/engines').json()['engines']}
    assert {k: engines[k]['role'] for k in engines} == {'fixture': 'chat', 'embed-a': 'embedding', 'embed-b': 'embedding', 'chat': 'chat'}
    settings = arena.get('/api/documents/settings').json()
    assert arena.get('/api/documents/roles').json()['roles'] == {'fixture': 'chat', 'embed-a': 'embedding', 'embed-b': 'embedding', 'chat': 'chat'}
    assert settings['resolved'] == {'embedding_engine_id': 'embed-a', 'extraction_engine_id': 'fixture', 'compare_engine_id': None}
    for bad in ({'embedding_engine_id': 'chat'}, {'compare_engine_id': 'fixture'}, {'extraction_engine_id': 'embed-a'}, {'other': 1}):
        assert arena.put('/api/documents/settings', bad).status_code == 422, bad
    saved = use_engines(arena)
    assert saved['resolved'] == {'embedding_engine_id': 'embed-a', 'extraction_engine_id': 'chat', 'compare_engine_id': 'embed-b'}
    assert [c['name'] for c in saved['categories']] == [c['name'] for c in d.DEFAULT_CATEGORIES]


def test_attach_to_chat_binds_processes_and_detaches(arena):
    use_engines(arena)
    sid = 'chat-' + uuid.uuid4().hex
    doc = attach(arena, sid, 'news.md', SEPARATE.encode(), {'pane-a': None})
    assert arena.get('/api/workspace/bindings/chat:' + sid).json()['documents'] == [{'id': doc['id'], 'after': {'pane-a': None}}]
    stream = process(arena, doc['id'])
    phases = [(e['phase'], e['engine']) for e in stream if e['type'] == 'progress']
    assert ('extract', 'chat') in phases and ('embed', 'embed-a') in phases and ('compare', 'embed-b') in phases
    assert stream[-1]['errors'] == []
    again = process(arena, doc['id'])
    assert [e for e in again if e['type'] == 'progress'] and again[-1]['type'] == 'done'
    bound = arena.get('/api/documents/chat/' + sid).json()['documents']
    assert [b['id'] for b in bound] == [doc['id']] and bound[0]['after'] == {'pane-a': None}
    s = bound[0]['summary']
    assert s['extracted'] == 4 and dict(s['categories'])['earnings'] == 1 and s['extraction']['engine'] == 'chat'
    assert {e['engine_id'] for e in bound[0]['embeddings']} == {'embed-a', 'embed-b'}
    passage = arena.get(f"/api/documents/{doc['id']}/passages/0").json()
    assert passage['category'] == 'earnings' and passage['fields']['sentiment'] == 'bullish' and passage['document_name'] == 'news.md'
    assert arena.get('/api/documents/chat/other-' + uuid.uuid4().hex).json()['documents'] == []
    assert httpx.delete(arena.url + f"/api/documents/chat/{sid}/{doc['id']}").json()['documents'] == []
    assert arena.get(f"/api/documents/{doc['id']}").status_code == 200
    second = attach(arena, sid, 'b.md', FINANCE.encode())
    assert httpx.delete(arena.url + '/api/documents/' + second['id']).status_code == 200
    assert arena.get('/api/workspace/bindings/chat:' + sid).json()['documents'] == []


def test_small_document_goes_whole_with_rankings(arena, engine):
    use_engines(arena)
    sid = 'chat-' + uuid.uuid4().hex
    doc = attach(arena, sid, 'news.md', SEPARATE.encode())
    process(arena, doc['id'])
    engine.requests.clear()
    events = ask(arena, sid, 'What happened to interest rates?')
    card = next(e for e in events if e['type'] == 'documents')
    item = card['documents'][0]
    assert card['blocked'] is None and item['mode'] == 'whole' and item['used'] == [0, 1, 2, 3]
    assert [r['engine_id'] for r in item['rankings']] == ['embed-a', 'embed-b']
    assert all(r['rows'][0]['index'] == 1 for r in item['rankings'])
    messages = sent_messages(engine)
    reference = messages[-2]['content']
    assert reference.startswith('Reference documents') and '[#2] class: ' in reference and all(t in reference for t in TOPICS)
    assert 'cite each claim' in messages[0]['content'] and messages[-1]['content'] == 'What happened to interest rates?'
    saved = arena.get('/api/sessions/' + sid).json()['panes'][0]['history']
    assert saved[-2]['documents']['documents'][0]['mode'] == 'whole' and saved[-2]['content'] == 'What happened to interest rates?'
    engine.requests.clear()
    events = ask(arena, sid, 'What happened to interest rates?', tools=())
    assert not any(e['type'] == 'documents' for e in events)
    assert not any('Reference documents' in str(m['content']) for m in sent_messages(engine))


def test_large_document_goes_by_retrieval(arena, engine):
    use_engines(arena)
    sid = 'chat-' + uuid.uuid4().hex
    filler = '\n\n'.join(f'Item {i}: the weather in town {i} was calm and the harbour stayed quiet all week. ' * 6 for i in range(110))
    text = filler + '\n\nThe central bank raised interest rates as inflation stayed high.'
    assert len(text) > d.WHOLE_CHARS
    doc = attach(arena, sid, 'desk.md', text.encode())
    process(arena, doc['id'])
    engine.requests.clear()
    card = next(e for e in ask(arena, sid, 'central bank interest rates inflation') if e['type'] == 'documents')
    item = card['documents'][0]
    target = item['passages'] - 1
    assert item['mode'] == 'retrieval' and len(item['used']) == d.CONTEXT_K and target in item['used']
    reference = sent_messages(engine)[-2]['content']
    assert f'[#{target + 1}]' in reference and 'raised interest rates' in reference and reference.count('\n[#') <= d.CONTEXT_K


def test_cloud_pane_gets_no_document_context(arena, engine):
    use_engines(arena)
    config = arena.get('/api/config').json()
    config['engines'].append({'id': 'cloud', 'name': 'Cloud model', 'kind': 'openai-api', 'base_url': engine.url, 'model': 'x'})
    config['engines'].append({'id': 'remote', 'name': 'Remote box', 'kind': 'openai', 'base_url': 'http://203.0.113.9:9/v1', 'model': 'x'})
    assert arena.put('/api/config', config).status_code == 200
    sid = 'chat-' + uuid.uuid4().hex
    doc = attach(arena, sid, 'news.md', SEPARATE.encode())
    process(arena, doc['id'])
    engine.requests.clear()
    events = ask(arena, sid, 'Summarise the document', engine_id='cloud')
    card = next(e for e in events if e['type'] == 'documents')
    assert card['blocked'].startswith('Document not shared with a cloud engine') and 'rankings' not in card['documents'][0]
    wire = json.dumps([r['body'] for r in engine.requests])
    assert not any(t[:40] in wire for t in TOPICS) and 'Reference documents' not in wire
    saved = arena.get('/api/sessions/' + sid).json()['panes'][0]['history']
    assert saved[-2]['documents']['blocked'] == card['blocked']
    local = next(e for e in ask(arena, sid, 'Summarise the document') if e['type'] == 'documents')
    assert local['blocked'] is None and local['documents'][0]['mode'] == 'whole'
    import asyncio as aio
    from tq_arena.documents import Documents

    class Server:
        workspace = None

    _, info = aio.run(Documents(Server()).augment([{'role': 'user', 'content': 'q'}], 'x', {'id': 'r', 'kind': 'openai', 'base_url': 'http://203.0.113.9/v1'}, 'q', False))
    assert info is None


PASSAGE = ('4 Therefore, since through God’s mercy we have this ministry, we do not lose heart.\n\n'
           '7 But we have this treasure in jars of clay to show that this all-surpassing power is from God and not from us.')


def test_paste_text_becomes_a_document(arena):
    r = arena.post('/api/documents/text', {'title': '2 Corinthians 4', 'text': PASSAGE})
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc['name'] == '2 Corinthians 4.txt' and doc['kind'] == 'text' and len(doc['passages']) >= 1
    assert [x['id'] for x in arena.get('/api/documents').json()['documents']] == [doc['id']]
    r = arena.post('/api/documents/text', {'title': 'empty', 'text': '   '})
    assert r.status_code == 400 and 'Paste some text' in r.json()['detail']
    r = arena.post('/api/documents/text', {'title': '../../etc/passwd', 'text': 'x'})
    assert r.status_code == 201 and '/' not in r.json()['name']
    assert arena.post('/api/documents/text', {'text': 'untitled'}).json()['name'] == 'Pasted text.txt'


def test_general_profile_keeps_its_own_categories(arena):
    first = arena.get('/api/documents/settings').json()
    assert first['profile'] == 'finance' and first['profiles'] == ['finance', 'general']
    finance = [c['name'] for c in first['categories']]
    assert 'earnings' in finance
    general = arena.put('/api/documents/settings', {'profile': 'general'}).json()
    names = [c['name'] for c in general['categories']]
    assert general['profile'] == 'general' and 'encouragement' in names and 'earnings' not in names
    mine = [{'name': 'faith'}, {'name': 'suffering'}, {'name': 'hope'}, {'name': 'other'}]
    assert [c['name'] for c in arena.put('/api/documents/settings', {'categories': mine}).json()['categories']] == ['faith', 'suffering', 'hope', 'other']
    back = arena.put('/api/documents/settings', {'profile': 'finance'}).json()
    assert [c['name'] for c in back['categories']] == finance, 'the finance list is untouched by the general one'
    again = arena.put('/api/documents/settings', {'profile': 'general'}).json()
    assert [c['name'] for c in again['categories']] == ['faith', 'suffering', 'hope', 'other']
    bad = arena.put('/api/documents/settings', {'profile': 'poetry'})
    assert bad.status_code == 422 and 'Unknown profile' in bad.text


def test_general_profile_prompt_and_fields():
    cats = [{'name': 'encouragement'}, {'name': 'other'}]
    batch = [{'index': 0, 'text': PASSAGE}]
    assert d.categorise_messages(cats, batch)[0]['content'] == d.CATEGORISE_SYSTEM
    general = d.categorise_messages(cats, batch, 'general')[0]['content']
    assert general == d.GENERAL_SYSTEM and 'people' in general and 'ticker' not in general.lower()
    reply = json.dumps([{'i': 0, 'class': 'Encouragement', 'confidence': 0.9, 'themes': ['perseverance', 'hope'],
                         'people': ['God', 'Jesus Christ'], 'places': [], 'summary': 'We do not lose heart.'}])
    found, missing = d.parse_categories(reply, [0], ['encouragement', 'other'])
    assert missing == [] and found[0]['category'] == 'encouragement'
    f = found[0]['fields']
    assert f['people'] == ['God', 'Jesus Christ'] and f['themes'] == ['perseverance', 'hope'] and f['tickers'] == []
    s = d.summary([{'category': 'encouragement', 'category_engine': 'e', 'category_model': 'm', 'fields': f}])
    assert s['people'] == [['God', 1], ['Jesus Christ', 1]] and s['places'] == []
