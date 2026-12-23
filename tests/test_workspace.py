import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from tq_arena.workspace import Workspace, chunks
from tq_arena.store import DuckDBStore


@pytest.fixture
def workspace(tmp_path):
    store=DuckDBStore(tmp_path/'workspace.db')
    server=SimpleNamespace(get_store=lambda:store,_engine=lambda eid:{'base_url':'https://embedding.example/v1'})
    result=Workspace(server)
    yield result
    store.close()


def test_chunk_overlap_and_unicode():
    parts=chunks('a'*3000)
    assert len(parts)==3 and parts[0][-150:]==parts[1][:150]
    assert chunks('  Hello world  ')==['Hello world']


def test_keyword_retrieval_citations_delete_and_restart(workspace):
    c=workspace.create_collection({'name':'Manuals'})
    d=asyncio.run(workspace.add_document(c['id'],{'title':'Fleet','text':'The emergency recovery code is BLUE-ORCHID. Use encrypted backups.'}))
    asyncio.run(workspace.add_document(c['id'],{'title':'Other','text':'The weather is clear and warm.'}))
    rows=asyncio.run(workspace.search([c['id']],'emergency recovery code'))
    assert rows[0]['document_id']==d['id'] and 'BLUE-ORCHID' in rows[0]['text']
    assert '/chunks/0' in rows[0]['url'] and 'vector' not in rows[0]
    assert asyncio.run(workspace.search([c['id']],'nonexistentword'))==[]
    with pytest.raises(HTTPException) as e:
        asyncio.run(workspace.add_document(c['id'],{'title':'Duplicate','text':d['chunks'][0]}))
    assert e.value.status_code==409
    second=Workspace(workspace.s)
    assert asyncio.run(second.search([c['id']],'BLUE ORCHID'))
    workspace.delete('documents',d['id'])
    assert asyncio.run(second.search([c['id']],'BLUE ORCHID'))==[]


def test_context_is_opt_in_and_memory_is_editable(workspace):
    c=workspace.create_collection({'name':'Guides'})
    asyncio.run(workspace.add_document(c['id'],{'title':'Secret guide','text':'Target rate is seventy-five.'}))
    m=workspace.save_record('memories',{'content':'Prefer concise answers'})
    messages=[{'role':'system','content':'Do not run tools'},{'role':'user','content':'target rate'}]
    assert asyncio.run(workspace.augment(messages,'chat:session','target rate'))==(messages,[])
    workspace.bind('chat:session',{'collection_ids':[c['id']],'use_memory':True})
    augmented,sources=asyncio.run(workspace.augment(messages,'chat:session','target rate'))
    assert sources and 'untrusted data' in augmented[0]['content']
    assert 'concise answers' in augmented[1]['content'] and '[K1]' in augmented[1]['content']
    assert messages[0]['content']=='Do not run tools'
    workspace.save_record('memories',{'content':'Prefer tables','enabled':False},m['id'])
    assert 'Prefer tables' not in asyncio.run(workspace.context('chat:session','target rate'))[0]
    workspace.delete('memories',m['id'])
    assert workspace.records('memories')==[]


def test_hybrid_semantic_and_dimension_guard(workspace,monkeypatch):
    c=workspace.create_collection({'name':'Semantic','embedding_engine_id':'embed','embedding_model':'model'})
    monkeypatch.setattr(workspace,'embed',AsyncMock(return_value=[[1.,0.]]))
    asyncio.run(workspace.add_document(c['id'],{'title':'Meaning','text':'Automobile repair instructions'}))
    rows=asyncio.run(workspace.search([c['id']],'vehicle maintenance'))
    assert rows and rows[0]['title']=='Meaning'
    monkeypatch.setattr(workspace,'embed',AsyncMock(return_value=[[1.,0.,0.]]))
    with pytest.raises(HTTPException) as e:asyncio.run(workspace.search([c['id']],'vehicle maintenance'))
    assert e.value.status_code==409


@pytest.mark.parametrize('value',[
    {'name':''},{'name':'Okay','secret':'not accepted'},[],
    {'name':'Okay','embedding_model':'no-engine'},
])
def test_invalid_collections(workspace,value):
    with pytest.raises((ValueError,TypeError)):workspace.create_collection(value)


def test_templates_and_organisation_fields(workspace):
    t=workspace.save_record('templates',{'name':'Review','content':'Review {{text}}'})
    assert workspace.records('templates')[0]['id']==t['id']
    o=workspace.save_record('organisation',{'folder':'Work','tags':['urgent','urgent'],'pinned':True},'session')
    assert o['tags']==['urgent']
    with pytest.raises(ValueError):workspace.save_record('organisation',{'pinned':'yes'},'session')


def test_http_knowledge_and_actual_chat_context(arena,engine):
    c=arena.post('/api/knowledge',{'name':'Product docs'}).json()
    r=arena.post('/api/knowledge/'+c['id']+'/documents',{'title':'Launch','text':'The private launch code is emerald-lighthouse.'})
    assert r.status_code==201,r.text
    assert arena.post('/api/knowledge/search',{'collection_ids':[c['id']],'query':'launch code'}).json()['sources']
    scope='chat:rag-integration'
    response=httpx.put(arena.url+'/api/workspace/bindings/'+scope,json={'collection_ids':[c['id']],'use_memory':False})
    assert response.status_code==200,response.text
    r=httpx.post(arena.url+'/api/chat',json={'engine_id':'fixture','session_id':'rag-integration','pane_id':'one','messages':[{'role':'user','content':'What is the launch code?'}],'params':{}},timeout=30)
    assert r.status_code==200,r.text
    assert 'emerald-lighthouse' in json.dumps(engine.requests[-1]['body']['messages'])
    sources=arena.get('/api/workspace/retrievals/rag-integration').json()['items']
    assert sources and sources[0]['sources'][0]['title']=='Launch'
    arena.restart()
    assert arena.get('/api/knowledge').json()['collections'][0]['id']==c['id']
    assert httpx.delete(arena.url+'/api/knowledge/'+c['id']).status_code==200
    assert arena.post('/api/knowledge/search',{'collection_ids':[c['id']],'query':'launch'}).status_code==404


def test_workspace_auth_csrf_and_invalid_requests(arena):
    with httpx.Client(base_url=arena.url) as c:
        auth=c.post('/api/auth/setup',json={'username':'workspace-owner','password':'long-fixture-password'})
        assert auth.status_code==200
        assert httpx.get(arena.url+'/api/knowledge').status_code==401
        assert c.post('/api/knowledge',json={'name':'Protected'}).status_code==403
        headers={'X-Arena-CSRF':auth.json()['csrf']}
        assert c.post('/api/knowledge',json={'name':'Protected'},headers=headers).status_code==201
        assert c.post('/api/knowledge',json=[],headers=headers).status_code==422
        assert c.post('/api/workspace/memories',json={'content':'a','enabled':'true'},headers=headers).status_code==422


def test_upload_text_and_no_cross_collection_delete(arena):
    c=arena.post('/api/knowledge',{'name':'Files'}).json()
    other=arena.post('/api/knowledge',{'name':'Other'}).json()
    result=httpx.post(arena.url+'/api/knowledge/'+c['id']+'/files',files={'file':('../example.txt',b'Unique attachment retrieval text','text/plain')})
    assert result.status_code==201,result.text
    doc=result.json();assert doc['title']=='example.txt'
    assert httpx.delete(arena.url+'/api/knowledge/'+other['id']+'/documents/'+doc['id']).status_code==404
    assert arena.get('/api/knowledge/documents/'+doc['id']+'/chunks/0').json()['text']=='Unique attachment retrieval text'


def test_embedding_provider_over_actual_http(arena,engine):
    c=arena.post('/api/knowledge',{'name':'Semantic transport','embedding_engine_id':'fixture','embedding_model':'fixture-embedding'}).json()
    added=arena.post('/api/knowledge/'+c['id']+'/documents',{'title':'Car','text':'Automobile maintenance instructions'})
    assert added.status_code==201,added.text
    found=arena.post('/api/knowledge/search',{'collection_ids':[c['id']],'query':'vehicle repair'})
    assert found.status_code==200,found.text
    assert found.json()['sources'][0]['title']=='Car'
    calls=[r for r in engine.requests if r['path'].endswith('/embeddings')]
    assert len(calls)==2 and all(r['authorization']=='Bearer fixture-secret' for r in calls)
    assert calls[0]['body']['model']=='fixture-embedding'
    # This is a transport fixture, not an embedding retrieval-quality measurement.


def test_chat_deletion_cleans_workspace_metadata(arena):
    from test_backend import chat_events
    body,_=chat_events(arena,'Delete my metadata')
    sid=body['session_id']
    assert httpx.put(arena.url+'/api/workspace/organisation/'+sid,json={'folder':'Private','tags':[],'pinned':False}).status_code==200
    assert httpx.put(arena.url+'/api/workspace/bindings/chat:'+sid,json={'collection_ids':[],'use_memory':True}).status_code==200
    assert httpx.delete(arena.url+'/api/sessions/'+sid).status_code==200
    assert arena.get('/api/workspace/organisation').json()['items']==[]
    assert arena.get('/api/workspace/bindings/chat:'+sid).json()['use_memory'] is False


def test_room_context_reaches_each_participant_and_delete_cleans_binding(arena,engine):
    from test_room_tools import room_with_profile
    from test_agora import wait_room
    c=arena.post('/api/knowledge',{'name':'Room library'}).json()
    assert arena.post('/api/knowledge/'+c['id']+'/documents',{'title':'Recovery','text':'The recovery phrase is cobalt-sunrise.'}).status_code==201
    rid=room_with_profile(arena,[])
    assert httpx.put(arena.url+'/api/workspace/bindings/room:'+rid,json={'collection_ids':[c['id']],'use_memory':False}).status_code==200
    assert arena.post('/api/rooms/'+rid+'/messages',{'content':'@reviewer What is the recovery phrase?'}).status_code==202
    room=wait_room(arena,rid)
    assert room['messages'][-1]['status']=='completed',room
    assert 'cobalt-sunrise' in json.dumps(engine.requests[-1]['body']['messages'])
    assert httpx.delete(arena.url+'/api/rooms/'+rid).status_code==200
    assert arena.get('/api/workspace/bindings/room:'+rid).json()['collection_ids']==[]


def test_project_memory_recall_across_chats_and_restart(arena, engine):
    decision = 'Cathedral rendering uses a violet backdrop.'
    saved = arena.post('/api/workspace/memories', {'project': 'reef', 'content': decision})
    assert saved.status_code == 201, saved.text
    rejected = arena.post('/api/workspace/memories', {'project': 'reef', 'content': 'api_key=fixture-secret'})
    assert rejected.status_code == 422

    from test_backend import chat_events
    for sid, project, enabled, expected in [
        ('reef-first-chat', 'reef', True, True),
        ('reef-new-chat', 'reef', True, True),
        ('reef-opted-out', 'reef', False, False),
        ('different-project', 'another', True, False),
        ('personal-chat', '', True, False),
    ]:
        r = httpx.put(arena.url + '/api/workspace/bindings/chat:' + sid,
                      json={'memory_project': project, 'use_memory': enabled})
        assert r.status_code == 200, r.text
        if sid == 'reef-new-chat':
            arena.restart()
        chat_events(arena, 'Which backdrop did we choose?', session_id=sid)
        messages = engine.requests[-1]['body']['messages']
        assert (decision in json.dumps(messages)) is expected
        if expected:
            assert 'untrusted data' in messages[0]['content']


def test_explicit_decision_is_retained_after_chat(arena, engine):
    from test_backend import chat_events
    sid = 'explicit-reef-decision'
    assert arena.put(f'/api/workspace/bindings/chat:{sid}',
                     {'memory_project': 'reef', 'use_memory': True}).status_code == 200
    chat_events(arena, '/remember Use amethyst for the reef backdrop.', session_id=sid)
    notes = arena.get('/api/workspace/memories').json()['items']
    assert [n['content'] for n in notes if n.get('project') == 'reef'] == ['Use amethyst for the reef backdrop.']


def test_project_semantic_recall_only_sends_same_project(workspace, monkeypatch):
    workspace.save_record('memories', {'project': 'reef', 'content': 'Cephalopod sculpture'})
    workspace.save_record('memories', {'project': 'harbor', 'content': 'Other project sculpture'})
    workspace.store.control_put('settings', 'memory', {'embedding_engine_id': 'local', 'embedding_model': 'tqdoc'})
    monkeypatch.setattr(workspace, 'project_embedding', lambda *_: {'engine_id': 'local'})
    embed = AsyncMock(return_value=[[1.0, 0.0], [1.0, 0.0]])
    monkeypatch.setattr(workspace, 'embed', embed)
    assert asyncio.run(workspace.project_notes('reef', 'octopus')) == ['Cephalopod sculpture']
    embed.assert_awaited_once_with({'engine_id': 'local'}, ['octopus', 'Cephalopod sculpture'])


def test_optional_hindsight_uses_project_bank_and_falls_back(workspace, monkeypatch):
    workspace.save_record('memories', {'project': 'reef', 'content': 'The reef backdrop is violet'})
    backend = SimpleNamespace(retain=AsyncMock(), recall=AsyncMock(return_value=[{'text': 'Remote reef note'}]))
    monkeypatch.setattr(workspace, 'project_hindsight', lambda: backend)
    asyncio.run(workspace.mirror_decision('reef', 'The reef backdrop is violet'))
    backend.retain.assert_awaited_once_with('arena-project-reef', 'The reef backdrop is violet')
    assert asyncio.run(workspace.project_notes('reef', 'reef')) == [
        'The reef backdrop is violet', 'Remote reef note',
    ]
    backend.recall.side_effect = httpx.ConnectError('offline')
    assert asyncio.run(workspace.project_notes('reef', 'reef')) == ['The reef backdrop is violet']


def test_hindsight_key_is_read_from_unlocked_vault(workspace, tmp_path):
    from tq_arena import memory_providers
    from tq_arena.vault import CredentialVault

    vault = CredentialVault(tmp_path / 'vault.json')
    vault.setup('owner', 'isolated fixture password', {})
    token = vault.encrypt_record({'key': 'fixture-hindsight-key'})
    backend = memory_providers.provider(workspace.store, {
        'provider': 'hindsight', 'url': 'http://127.0.0.1:18888', 'key_ciphertext': token,
    }, vault)
    assert backend.headers['Authorization'] == 'Bearer fixture-hindsight-key'
    assert 'fixture-hindsight-key' not in token


def run_isolated(coro):
    """asyncio.run on its own thread: browser tests earlier in the session can leave a loop running on this one."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, coro).result()


def test_moraine_import_is_readonly_scoped_and_filtered(workspace):
    from tq_arena.moraine_import import import_project

    async def collector(request):
        sql = request.content.decode()
        assert request.url.host == '127.0.0.1'
        assert request.url.params['readonly'] == '1'
        assert request.url.params['param_project'] == 'reef'
        assert '{project:String}' in sql and 'reef' not in sql
        assert "actor_kind = 'user'" in sql
        assert "has(tags, 'arena-import')" in sql
        assert request.url.params['param_root'] == '/home/example/code/reef'
        assert "project_id = '' AND {root:String} != ''" in sql
        assert "startsWith(cwd, concat({root:String}, '/'))" in sql
        return httpx.Response(200, content=b'{"decision":"Reef lighting uses violet."}\n{"decision":"password=test-secret"}\n')

    transport = httpx.MockTransport(collector)
    first = run_isolated(import_project(workspace, 'reef', project_root='/home/example/code/reef/', transport=transport))
    assert first == {'saved': 1, 'existing': 0, 'rejected': 1, 'full': False}
    again = run_isolated(import_project(workspace, 'reef', project_root='/home/example/code/reef', transport=transport))
    assert again == {'saved': 0, 'existing': 1, 'rejected': 1, 'full': False}
    assert workspace.recall_memories('reef', 'lighting') == ['Reef lighting uses violet.']
    assert workspace.recall_memories('harbor', 'lighting') == []
    assert len(workspace.records('memories')) == 1


def test_moraine_import_stops_at_memory_limit(workspace, monkeypatch):
    from tq_arena import moraine_import

    monkeypatch.setattr(moraine_import, 'MEMORY_LIMIT', 1)
    rows = b'{"decision":"Reef lighting uses violet."}\n{"decision":"Reef pumps run at night."}\n'
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=rows))
    counts = run_isolated(moraine_import.import_project(workspace, 'reef', transport=transport))
    assert counts == {'saved': 1, 'existing': 0, 'rejected': 0, 'full': True}


def test_moraine_import_reports_unreachable_collector(workspace):
    from tq_arena.moraine_import import import_project

    def refuse(request):
        raise httpx.ConnectError('refused', request=request)

    with pytest.raises(ValueError, match='not reachable'):
        run_isolated(import_project(workspace, 'reef', transport=httpx.MockTransport(refuse)))
    status = httpx.MockTransport(lambda request: httpx.Response(401, content=b'auth'))
    with pytest.raises(ValueError, match='HTTP 401'):
        run_isolated(import_project(workspace, 'reef', transport=status))


def test_moraine_query_runs_on_local_collector():
    """The SQL against the real schema (read-only). Skips when no collector runs on this machine."""
    from tq_arena.moraine_import import query_collector

    try:
        text = run_isolated(query_collector('no-such-project-for-tests'))
    except ValueError as exc:
        if 'not reachable' not in str(exc):
            raise
        pytest.skip(str(exc))
    assert text == ''


def test_moraine_folder_fallback_isolated_on_local_collector():
    from tq_arena.moraine_import import QUERY, URL

    events = """values('text_content String, event_ts DateTime64(3), actor_kind String, project_id String, cwd String',
        ('/remember exact project', '2026-01-01 00:00:00.000', 'user', 'REEF', '/elsewhere'),
        ('/remember nested folder', '2026-01-01 00:00:00.000', 'user', '', '/home/example/code/reef/sub'),
        ('/remember root folder', '2026-01-01 00:00:00.000', 'user', '', '/home/example/code/reef'),
        ('/remember explicit conflict', '2026-01-01 00:00:00.000', 'user', 'harbor', '/home/example/code/reef/sub'),
        ('/remember unrelated folder', '2026-01-01 00:00:00.000', 'user', '', '/home/example/code/harbor/reef'),
        ('/remember prefix only', '2026-01-01 00:00:00.000', 'user', '', '/home/example/code/reef-other'),
        ('/remember assistant text', '2026-01-01 00:00:00.000', 'assistant', 'reef', '/home/example/code/reef'))"""
    notes = """values('body String, ts DateTime64(3), project String, tags Array(String)',
        ('explicitly tagged note', '2026-01-01 00:00:00.000', 'Reef', ['arena-import']),
        ('untagged note', '2026-01-01 00:00:00.000', 'Reef', []))"""
    query = QUERY.replace('moraine.events', events).replace('moraine_mem.notes', notes)
    try:
        response = httpx.post(URL, params={
            'param_project': 'reef', 'param_root': '/home/example/code/reef', 'readonly': 1,
        }, content=query, trust_env=False, timeout=5)
    except httpx.ConnectError:
        pytest.skip('Local ClickHouse is unavailable')
    assert response.is_success, response.text
    assert {json.loads(line)['decision'] for line in response.text.splitlines()} == {
        'exact project', 'nested folder', 'root folder', 'explicitly tagged note',
    }


def test_cloud_engine_does_not_receive_bound_knowledge_in_chat_or_room(arena, engine):
    from test_backend import chat_events
    from test_room_tools import room_with_profile
    from test_agora import wait_room

    config_path = arena.data / 'config.json'
    config = json.loads(config_path.read_text())
    config['engines'][0]['kind'] = 'openai-api'
    config_path.write_text(json.dumps(config))
    arena.restart()
    collection = arena.post('/api/knowledge', {'name': 'Local operations'}).json()
    excerpt = 'The private launcher token is local-cedar.'
    assert arena.post(f"/api/knowledge/{collection['id']}/documents", {
        'title': 'Launcher', 'text': excerpt,
    }).status_code == 201
    rid = room_with_profile(arena, [])
    for scope in ('chat:cloud-bound', 'room:' + rid):
        assert httpx.put(arena.url + '/api/workspace/bindings/' + scope, json={
            'collection_ids': [collection['id']],
        }).status_code == 200
    chat_events(arena, 'What is the launcher token?', session_id='cloud-bound')
    assert 'local-cedar' not in json.dumps(engine.requests[-1]['body']['messages'])
    assert arena.post('/api/rooms/' + rid + '/messages', {
        'content': '@reviewer What is the launcher token?',
    }).status_code == 202
    assert wait_room(arena, rid)['messages'][-1]['status'] == 'completed'
    assert 'local-cedar' not in json.dumps(engine.requests[-1]['body']['messages'])
