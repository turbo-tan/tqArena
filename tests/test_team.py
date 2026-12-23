import json
import time
from concurrent.futures import ThreadPoolExecutor
import httpx
import pytest

PASSWORD='fixture-member-password-long'


def login(client,name,password=PASSWORD):
    r=client.post('/api/auth/login',json={'username':name,'password':password})
    assert r.status_code==200,r.text
    client.headers['X-Arena-CSRF']=r.json()['csrf']
    return client.get('/api/auth/status').json()


@pytest.fixture
def accounts(arena):
    with httpx.Client(base_url=arena.url,timeout=30) as owner:
        r=owner.post('/api/auth/setup',json={'username':'owner','password':PASSWORD})
        assert r.status_code==200,r.text
        owner.headers['X-Arena-CSRF']=r.json()['csrf']
        profile=owner.post('/api/profiles',json={'name':'Shared preset','engine':'fixture','model':'fixture-model','params':{},'tools':[]}).json()
        users={}
        for name in ('alice','bob'):
            r=owner.post('/api/team/users',json={'username':name,'password':PASSWORD,'engine_ids':['fixture'],'profile_ids':[profile['id']],'max_tokens':64})
            assert r.status_code==201,r.text
            users[name]=r.json()
            assert 'password_hash' not in r.text and PASSWORD not in r.text
        with httpx.Client(base_url=arena.url,timeout=30) as alice,httpx.Client(base_url=arena.url,timeout=30) as bob:
            assert login(alice,'alice')['user_id']==users['alice']['id']
            assert login(bob,'bob')['role']=='member'
            yield owner,alice,bob,users


def chat(client,text,sid='same-id'):
    response=client.post('/api/chat',json={'engine_id':'fixture','model':'fixture-model','session_id':sid,'pane_id':'one','messages':[{'role':'user','content':text}],'params':{},'tools':[]})
    assert response.status_code==200,response.text
    assert '"type": "error"' not in response.text,response.text
    return response


def test_accounts_have_private_history_memory_documents_and_files(arena,accounts,engine):
    owner,alice,bob,users=accounts
    chat(alice,'Alice private question')
    assert bob.get('/api/sessions/same-id').status_code==404
    assert owner.get('/api/sessions/same-id').status_code==404
    chat(bob,'Bob different question')
    assert 'Alice private question' in alice.get('/api/sessions/same-id').text
    assert 'Alice private question' not in bob.get('/api/sessions/same-id').text
    assert all(r['body']['max_tokens']==64 for r in engine.requests)
    assert alice.post('/api/workspace/memories',json={'content':'Alice private memory'}).status_code==201
    assert bob.get('/api/workspace/memories').json()['items']==[]
    collection=alice.post('/api/knowledge',json={'name':'Private collection'}).json()
    document=alice.post('/api/knowledge/'+collection['id']+'/documents',json={'title':'Private','text':'Alice confidential evidence.'}).json()
    assert bob.get('/api/knowledge/'+collection['id']+'/documents').status_code==404
    assert bob.get('/api/knowledge/documents/'+document['id']+'/chunks/0').status_code==404
    assert bob.get('/api/knowledge').json()['collections']==[]
    uploaded=alice.post('/api/attachments',files={'files':('../private.txt',b'Alice attachment secret','text/plain')})
    assert uploaded.status_code==200,uploaded.text
    file=uploaded.json()['attachments'][0]
    assert alice.get(file['url']).status_code==200
    assert bob.get(file['url']).status_code==404 and owner.get(file['url']).status_code==404
    assert alice.get('/api/workspace/organisation').json()['items']==[]
    assert alice.get('/api/profiles').json()['profiles'][0]['name']=='Shared preset'


def test_member_cannot_gain_owner_tools_or_admin_authority(arena,accounts):
    owner,alice,bob,users=accounts
    for path in ('/api/team/users','/api/provider/config','/api/schedules'):
        assert alice.get(path).status_code==403,path
    for path,body in [('/api/engines/test',{'id':'fixture','base_url':'https://attacker.invalid/v1'}),('/api/setup/sessions',{'engine_id':'fixture'}),('/api/code/executions',{'code':'print(1)'}),('/api/auth/lock',{})]:
        assert alice.post(path,json=body).status_code==403,path
    assert alice.put('/api/config',json={'engines':[]}).status_code==403
    body={'engine_id':'fixture','messages':[{'role':'user','content':'Use tools'}],'params':{},'tools':['web_search']}
    assert alice.post('/api/chat',json=body).status_code==403
    body['tools']=[];body['params']={'max_tokens':65}
    assert alice.post('/api/chat',json=body).status_code==422
    assert alice.get('/api/engines/unknown/models').status_code==404
    config=alice.get('/api/config')
    assert config.status_code==200 and 'fixture-secret' not in config.text
    assert alice.post('/api/team/users/'+users['bob']['id']+'/disable',json={}).status_code==403
    assert owner.post('/api/team/users/'+users['alice']['id']+'/disable',json={}).status_code==200
    assert alice.get('/api/sessions').status_code==401
    assert bob.get('/api/sessions').status_code==200


def test_foreign_room_sockets_and_stop_are_denied(arena,accounts):
    from websockets.sync.client import connect
    from websockets.exceptions import InvalidStatus
    owner,alice,bob,users=accounts
    room=alice.post('/api/rooms',json={}).json()
    assert bob.get('/api/rooms/'+room['id']).status_code==404
    assert bob.post('/api/rooms/'+room['id']+'/stop',json={}).status_code==404
    url=arena.url.replace('http:','ws:')+'/api/rooms/'+room['id']+'/ws'
    with pytest.raises(InvalidStatus):
        with connect(url,origin=arena.url,additional_headers={'Cookie':'arena_session='+bob.cookies['arena_session']}):pass
    with connect(url,origin=arena.url,additional_headers={'Cookie':'arena_session='+alice.cookies['arena_session']}) as ws:
        assert json.loads(ws.recv())['type']=='snapshot'


def test_member_cannot_cancel_another_users_active_generation(arena,accounts,engine):
    owner,alice,bob,users=accounts
    from queue import Queue
    starts=Queue()
    def live():
        with alice.stream('POST','/api/chat',json={'engine_id':'fixture','model':'fixture-model','session_id':'alice-active','pane_id':'one','messages':[{'role':'user','content':'HELD Alice live request'}],'params':{},'tools':[]}) as response:
            assert response.status_code==200
            lines=[]
            for line in response.iter_lines():
                lines.append(line)
                if line.startswith('data: ') and line!='data: [DONE]':
                    event=json.loads(line[6:])
                    if event.get('type')=='start':starts.put(event['run_id'])
            return lines
    with ThreadPoolExecutor(max_workers=1) as pool:
        running=pool.submit(live)
        ident=starts.get(timeout=10)
        assert bob.post('/api/runs/'+ident+'/cancel',json={}).status_code==404
        assert alice.get('/api/runs/'+ident).json()['status']=='running'
        engine.release.set()
        running.result(timeout=20)
        assert alice.get('/api/runs/'+ident).json()['status']=='completed'


def test_restart_requires_owner_unlock_before_member_sign_in(arena,accounts):
    owner,alice,bob,users=accounts
    chat(alice,'Persisted private turn')
    arena.restart()
    assert alice.post('/api/auth/login',json={'username':'alice','password':PASSWORD}).status_code==503
    login(owner,'owner')
    login(alice,'alice')
    assert 'Persisted private turn' in alice.get('/api/sessions/same-id').text
    assert alice.delete('/api/auth/session').status_code==200
    assert alice.get('/api/sessions').status_code==401


def test_members_get_the_files_of_the_page(arena,accounts):
    _,alice,_,_=accounts
    for name in ('/static/ui/ui.js','/static/ui/theme.css','/static/vendor/purify.min.js'):
        assert alice.get(name).status_code==200,name


def test_viewer_and_unknown_routes_fail_closed(arena,accounts):
    owner,alice,bob,users=accounts
    r=owner.post('/api/team/users',json={'username':'viewer','password':PASSWORD,'role':'viewer','engine_ids':['fixture']})
    assert r.status_code==201,r.text
    with httpx.Client(base_url=arena.url) as viewer:
        login(viewer,'viewer')
        assert viewer.get('/api/sessions').status_code==200
        assert viewer.post('/api/knowledge',json={'name':'Forbidden'}).status_code==403
        assert viewer.post('/api/chat',json={'engine_id':'fixture','messages':[{'role':'user','content':'Hi'}]}).status_code==403
        assert viewer.delete('/api/auth/session').status_code==200
    from tq_arena.team import TeamContext
    manager=TeamContext(None,None)
    assert not manager.permitted('/api/sessions/new-admin-route','GET',{'role':'member'})
    assert not manager.permitted('/api/workspace/new-admin-route','POST',{'role':'member'})
