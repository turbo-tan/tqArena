import asyncio
import copy
import json
import time
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from tq_arena import server
from tq_arena.setup_assistant import SetupAssistant, TOOLS, public
from tq_arena.store import DuckDBStore
from tq_arena.vault import CredentialVault


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'TEST_MODE', True)
    vault = CredentialVault(tmp_path/'config.json')
    monkeypatch.setattr(server, 'vault', vault)
    monkeypatch.setattr(server, 'PROFILES', tmp_path/'profiles.json')
    vault.save({'engines':[{'id':'test','name':'Test','base_url':'http://localhost:9999/v1','api_key':'do-not-leak'}], 'mcp_servers':[{'id':'old','transport':'stdio','command':'python','args':['secret-argument'],'enabled':False,'env':{'SECRET':'do-not-leak'}}], 'web_search':{'provider':'duckduckgo'}})
    store = DuckDBStore(tmp_path/'state.db')
    monkeypatch.setattr(server, 'get_store', lambda:store)
    monkeypatch.setattr(server, 'active_runs', {})
    monkeypatch.setattr(server.rooms_manager, 'tasks', {})
    monkeypatch.setattr(server.provider_manager, 'active', {})
    monkeypatch.setattr(server.pool, 'sync', AsyncMock())
    store.control_put('setup_sessions', 'session', {'id':'session','expires':time.time()+3600})
    assistant = SetupAssistant(server)
    yield assistant
    store.close()


def propose(setup, changes):
    return json.loads(asyncio.run(setup.call('session','arena_setup_propose',{'reason':'Requested settings','changes':changes})))


def test_inspect_and_diff_do_not_leak_credentials_or_existing_args(setup):
    snapshot=asyncio.run(setup.call('session','arena_setup_inspect',{}))
    assert 'do-not-leak' not in snapshot and 'secret-argument' not in snapshot
    before=copy.deepcopy(server.load_config())
    result=propose(setup,[{'kind':'engine','value':{'id':'test','name':'Updated'}}])
    assert 'do-not-leak' not in json.dumps(result)
    assert server.load_config()==before
    server.pool.sync.assert_not_called()
    assert public({'url':'https://user:pass@example.com/mcp?token=secret'})['url']=='https://example.com/mcp'
    assert {t['function']['name'] for t in TOOLS}=={'arena_setup_inspect','arena_setup_propose'}


@pytest.mark.parametrize('change',[
    {'kind':'engine','value':{'id':'test','api_key':'bad'}},
    {'kind':'mcp','value':{'id':'x','transport':'stdio','command':'python','env':{'X':'bad'}}},
    {'kind':'engine','value':{'id':'test','base_url':'https://user:pass@example.com/v1'}},
    {'kind':'engine','value':{'id':'test','base_url':'https://example.com/v1?api_key=secret'}},
    {'kind':'delete','value':{'id':'test'}},
    {'kind':'mcp','value':{'id':'x','command':'python','args':'not-a-list'}},
])
def test_invalid_and_secret_fields_are_rejected(setup, change):
    with pytest.raises(ValueError):propose(setup,[change])
    assert not server.get_store().control_get('setup_proposals','session')
    server.pool.sync.assert_not_called()


def test_human_apply_preserves_secrets_and_requires_fresh_proposal(setup):
    first=propose(setup,[{'kind':'engine','value':{'id':'test','name':'Updated'}}])
    second=propose(setup,[{'kind':'engine','value':{'id':'test','name':'Final'}}])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(setup.apply('session',{'proposal_id':first['proposal_id']}))
    assert exc.value.status_code==409
    result=asyncio.run(setup.apply('session',{'proposal_id':second['proposal_id']}))
    assert result['status']=='applied'
    assert server.load_config()['engines'][0]['api_key']=='do-not-leak'
    assert server.load_config()['engines'][0]['name']=='Final'
    with pytest.raises(HTTPException):asyncio.run(setup.apply('session',{'proposal_id':second['proposal_id']}))


def test_stale_revision_and_active_replies_block_apply(setup):
    result=propose(setup,[{'kind':'engine','value':{'id':'test','name':'Updated'}}])
    server.active_runs['busy']={}
    with pytest.raises(HTTPException) as exc:asyncio.run(setup.apply('session',{'proposal_id':result['proposal_id']}))
    assert exc.value.status_code==409
    server.active_runs.clear()
    cfg=server.load_config();cfg['engines'][0]['name']='Concurrent edit';server.save_config(cfg)
    with pytest.raises(HTTPException) as exc:asyncio.run(setup.apply('session',{'proposal_id':result['proposal_id']}))
    assert 'fresh proposal' in exc.value.detail


def test_stdio_approval_and_disabled_registration(setup):
    result=propose(setup,[{'kind':'mcp','value':{'id':'x','command':'python3','args':['example.py'],'enabled':True}}])
    with pytest.raises(HTTPException) as exc:asyncio.run(setup.apply('session',{'proposal_id':result['proposal_id']}))
    assert exc.value.status_code==422
    server.pool.sync.assert_not_called()
    assert not any(x['id']=='x' for x in server.load_config()['mcp_servers'])
    asyncio.run(setup.apply('session',{'proposal_id':result['proposal_id'],'confirm_stdio':True}))
    assert any(x['id']=='x' and x['enabled'] for x in server.load_config()['mcp_servers'])


def test_profile_and_capability_validation(setup):
    result=propose(setup,[{'kind':'engine','value':{'id':'test','capabilities':{'vision':True,'context_limit':8192}}}, {'kind':'profile','value':{'name':'Careful','engine':'test','model':'m','params':{'reasoning_effort':'medium','temperature':0.2},'default':True}}])
    asyncio.run(setup.apply('session',{'proposal_id':result['proposal_id']}))
    assert server.load_profiles()[0]['params']['reasoning_effort']=='medium'
    assert server.load_config()['engines'][0]['capabilities']['vision']
    with pytest.raises(ValueError):propose(setup,[{'kind':'profile','value':{'name':'Bad','engine':'test','params':{'temperature':999}}}])


def test_expired_and_cross_session_proposals_are_rejected(setup):
    result=propose(setup,[{'kind':'engine','value':{'id':'test','name':'Updated'}}])
    server.get_store().control_put('setup_sessions','other',{'expires':time.time()+100})
    with pytest.raises(HTTPException):asyncio.run(setup.apply('other',{'proposal_id':result['proposal_id']}))
    server.get_store().control_put('setup_sessions','session',{'expires':0})
    with pytest.raises(HTTPException) as exc:asyncio.run(setup.call('session','arena_setup_inspect',{}))
    assert exc.value.status_code==410


def test_real_http_tool_loop_and_review_apply(arena):
    import httpx
    config=arena.get('/api/config').json()
    config['engines'].append({'id':'setup-fixture','name':'Setup fixture','base_url':'mock','model':'script:setup'})
    assert httpx.put(arena.url+'/api/config',json=config).status_code==200
    session=arena.post('/api/setup/sessions',{'engine_id':'setup-fixture','model':'script:setup'}).json()
    import httpx
    response=httpx.post(arena.url+'/api/chat',json={'engine_id':'setup-fixture','model':'script:setup','session_id':session['id'],'pane_id':'setup','messages':[{'role':'user','content':'Add a disabled example plugin'}],'params':{},'tools':['web_search']},timeout=30)
    assert response.status_code==200,response.text
    events=[json.loads(l[6:]) for l in response.text.splitlines() if l.startswith('data: ') and l!='data: [DONE]']
    names=[e['name'] for e in events if e['type']=='tool_call']
    assert names==['arena_setup_inspect','arena_setup_propose'],events
    assert not any(e['type']=='error' for e in events)
    assert 'fixture-secret' not in response.text
    assert not arena.get('/api/config').json()['mcp_servers']
    pending=arena.get('/api/setup/sessions/'+session['id']).json()['proposal']
    result=arena.post('/api/setup/sessions/'+session['id']+'/apply',{'proposal_id':pending['id']})
    assert result.status_code==200,result.text
    assert arena.get('/api/config').json()['mcp_servers'][0]['enabled'] is False
    assert arena.post('/api/setup/sessions/'+session['id']+'/apply',{'proposal_id':pending['id']}).status_code==409
    arena.restart()
    assert arena.get('/api/setup/sessions/'+session['id']).json()['proposal']['status']=='applied'
    assert httpx.delete(arena.url+'/api/sessions/'+session['id']).status_code==200
    assert arena.get('/api/setup/sessions/'+session['id']).status_code==404


def test_existing_plugin_arguments_are_hidden_from_model(setup):
    result=propose(setup,[{'kind':'mcp','value':{'id':'old','enabled':True}}])
    assert 'secret-argument' not in json.dumps(result)
    pending=server.get_store().control_get('setup_proposals','session')
    assert 'secret-argument' not in json.dumps(pending)
    assert setup.review('session')['proposal']['commands'][0]['args']==['secret-argument']


def test_apply_rolls_back_config_if_profile_write_fails(setup, monkeypatch):
    before=server.load_config()
    result=propose(setup,[{'kind':'engine','value':{'id':'test','name':'Never saved'}}])
    atomic=server._atomic_json
    calls=[]
    def fail_once(path,value):
        calls.append(path)
        if len(calls)==1:raise OSError('simulated disk failure')
        return atomic(path,value)
    monkeypatch.setattr(server,'_atomic_json',fail_once)
    with pytest.raises(OSError):asyncio.run(setup.apply('session',{'proposal_id':result['proposal_id']}))
    assert server.load_config()==before
    server.pool.sync.assert_not_called()
    assert server.get_store().control_get('setup_proposals','session')['status']=='proposed'


def test_setup_api_inherits_vault_auth_and_csrf(arena):
    import httpx
    with httpx.Client(base_url=arena.url) as client:
        auth=client.post('/api/auth/setup',json={'username':'setup-owner','password':'test-password-long-enough'})
        assert auth.status_code==200,auth.text
        assert httpx.post(arena.url+'/api/setup/sessions',json={'engine_id':'fixture'}).status_code==401
        assert client.post('/api/setup/sessions',json={'engine_id':'fixture'}).status_code==403
        created=client.post('/api/setup/sessions',json={'engine_id':'fixture'},headers={'X-Arena-CSRF':auth.json()['csrf']})
        assert created.status_code==201,created.text


@pytest.mark.parametrize('changes', [
    [{'kind':'engine','value':{'id':'test','base_url':'https://other.example/v1'}}],
    [{'kind':'mcp','value':{'id':'old','command':'other-program'}}],
    [{'kind':'mcp','value':{'id':'old','args':['--send-env']}}],
])
def test_setup_rejects_secret_transfer_to_changed_connections(setup, changes):
    with pytest.raises(ValueError, match='manually'):
        propose(setup, changes)
    assert server.get_store().control_get('setup_proposals','session') is None


def test_search_and_key_ref_destinations_are_protected(setup):
    cfg=server.load_config()
    cfg['engines'][0].pop('api_key')
    cfg['engines'][0]['api_key_ref']={'type':'env','name':'FIXTURE_KEY'}
    cfg['web_search']={'provider':'tavily','url':'https://original.example','api_key':'fake-search-key'}
    cfg['mcp_servers'].append({'id':'http','transport':'http','url':'https://original.example/mcp','headers':{'Authorization':'fake-header'},'enabled':False})
    server.vault.save(cfg)
    for change in [
        {'kind':'engine','value':{'id':'test','base_url':'https://other.example/v1'}},
        {'kind':'search','value':{'url':'https://other.example'}},
        {'kind':'mcp','value':{'id':'http','url':'https://other.example/mcp'}},
    ]:
        with pytest.raises(ValueError, match='manually'):
            propose(setup,[change])


def test_review_does_not_expose_stale_command_arguments(setup):
    propose(setup,[{'kind':'mcp','value':{'id':'old','enabled':True}}])
    cfg=server.load_config();cfg['mcp_servers'][0]['args']=['replacement-secret'];server.vault.save(cfg)
    assert setup.review('session')['proposal']['commands']==[]
