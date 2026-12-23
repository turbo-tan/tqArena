import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from tq_arena.workspace import Workspace
from tq_arena.workspace_extras import WorkspaceExtras
from tq_arena.store import DuckDBStore


@pytest.fixture
def extras(tmp_path):
    store=DuckDBStore(tmp_path/'extras.db')
    server=SimpleNamespace(get_store=lambda:store,_engine=lambda eid:{'id':eid,'base_url':'https://images.example/v1'},vault=SimpleNamespace(configured=True,unlocked=True),active_runs={},rooms_manager=SimpleNamespace(tasks={}))
    server.workspace=Workspace(server)
    result=WorkspaceExtras(server)
    yield result
    asyncio.run(result.close())
    store.close()


def test_code_is_unavailable_without_explicit_runtime(extras,monkeypatch):
    monkeypatch.delenv('TQ_ARENA_CODE_IMAGE',raising=False)
    assert extras.capabilities()['python'] is False
    with pytest.raises(HTTPException) as e:asyncio.run(extras.execute_python({'code':'print(1)'}))
    assert e.value.status_code==503


def test_schedule_defaults_do_not_call_model_and_validate_budget(extras):
    value={'name':'Morning','engine_id':'test','model':'m','prompt':'Summarise news'}
    item=extras.save_schedule(value)
    assert item['enabled'] is False and item['next_run']>item['updated']
    assert extras.tasks=={}
    for invalid in [{'enabled':'yes'},{'interval_minutes':1},{'max_tokens':True},{'max_tokens':5000}]:
        with pytest.raises(ValueError):extras.save_schedule(value|invalid)
    extras.s.vault.configured=False
    with pytest.raises(HTTPException):extras.save_schedule(value|{'enabled':True})


def test_schedule_success_and_notification(extras):
    class Reply:
        async def chunks(self):yield 'data: '+json.dumps({'type':'content','text':'result'})+'\n\n'
        def __init__(self):self.body_iterator=self.chunks()
    extras.s._chat=AsyncMock(return_value=Reply())
    item=extras.save_schedule({'name':'Check','engine_id':'test','model':'m','prompt':'Daily check'})
    async def run():
        started=extras.trigger(item['id'])
        await asyncio.gather(*extras.tasks.values())
        return started
    started=asyncio.run(run())
    stored=extras.workspace.get('schedules',item['id'])
    assert stored['status']=='completed'
    assert extras.workspace.records('notifications')[0]['session_id']==started['last_session']
    assert extras.s._chat.call_args.args[0]['tools']==[]


def test_stop_does_not_reenable_schedule(extras):
    class Reply:
        async def chunks(self):
            await asyncio.sleep(60)
            yield 'data: [DONE]\n\n'
        def __init__(self):self.body_iterator=self.chunks()
    extras.s._chat=AsyncMock(return_value=Reply())
    item=extras.save_schedule({'name':'Check','engine_id':'test','model':'m','prompt':'Daily check','enabled':True})
    async def run():
        extras.trigger(item['id']);await asyncio.sleep(.02)
        saved=extras.workspace.get('schedules',item['id']);saved['enabled']=False;extras.workspace.put('schedules',item['id'],saved)
        task=extras.tasks[item['id']];task.cancel();await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())
    stored=extras.workspace.get('schedules',item['id'])
    assert stored['status']=='interrupted' and stored['enabled'] is False


@pytest.fixture
def without_code_image(monkeypatch):
    monkeypatch.delenv('TQ_ARENA_CODE_IMAGE', raising=False)


def test_media_and_schedule_http_validation(without_code_image, arena):
    assert arena.get('/api/media/capabilities').status_code==200
    assert arena.post('/api/code/executions',{'code':'print(1)'}).status_code==503
    assert arena.post('/api/schedules',{'name':'Default paused','engine_id':'fixture','model':'fixture-model','prompt':'Check'}).status_code==201
    job=arena.get('/api/schedules').json()['items'][0]
    assert job['enabled'] is False
    assert arena.post('/api/schedules/'+job['id']+'/run',{}).status_code==409
    with httpx.Client(base_url=arena.url) as client:
        auth=client.post('/api/auth/setup',json={'username':'schedule-owner','password':'long-fixture-password'}).json()
        assert httpx.get(arena.url+'/api/schedules').status_code==401
        assert client.post('/api/code/executions',json={'code':'1'}).status_code==403


def test_container_command_is_restricted_and_no_shell(extras,monkeypatch):
    monkeypatch.setenv('TQ_ARENA_CODE_IMAGE','python-fixture:local')
    import tq_arena.workspace_extras as module
    monkeypatch.setattr(module.shutil,'which',lambda cmd:'/usr/bin/'+cmd)
    calls=[]
    class Input:
        def write(self,data):assert data==b'print(42)'
        async def drain(self):pass
        def close(self):pass
    class Output:
        def __init__(self):self.done=False
        async def read(self,n):
            if self.done:return b''
            self.done=True;return b'42\n'
    class Process:
        returncode=0
        def __init__(self):self.stdin=Input();self.stdout=Output()
        async def wait(self):return 0
    async def create(*args,**kwargs):calls.append((args,kwargs));return Process()
    monkeypatch.setattr(module.asyncio,'create_subprocess_exec',create)
    result=asyncio.run(extras.execute_python({'code':'print(42)'}))
    command,options=calls[0]
    assert result['output']=='42\n' and result['isolated'] is True
    assert command[command.index('--network')+1]=='none'
    assert '--read-only' in command and '--pull=never' in command
    assert '--mount' not in command and '-v' not in command and 'shell' not in options
    assert command[-3:]==('python3','-I','-')
    assert calls[-1][0][:3]==('docker','rm','-f')


def test_authenticated_run_now_over_real_http(arena,engine):
    import time
    with httpx.Client(base_url=arena.url) as client:
        auth=client.post('/api/auth/setup',json={'username':'scheduled-run-owner','password':'long-fixture-password'}).json()
        headers={'X-Arena-CSRF':auth['csrf']}
        created=client.post('/api/schedules',json={'name':'Explicit run','engine_id':'fixture','model':'fixture-model','prompt':'Scheduled fixture question','enabled':False},headers=headers)
        assert created.status_code==201,created.text
        ident=created.json()['id']
        assert not engine.requests,'Creating a paused schedule must not generate'
        run=client.post('/api/schedules/'+ident+'/run',json={},headers=headers)
        assert run.status_code==202,run.text
        end=time.monotonic()+15
        while time.monotonic()<end:
            result=client.get('/api/schedules').json()
            if result['notifications']:break
            time.sleep(.05)
        else:raise AssertionError('Schedule did not finish')
        assert result['items'][0]['status']=='completed',result
        saved=client.get('/api/sessions/'+result['notifications'][0]['session_id'])
        assert saved.status_code==200 and saved.json()['panes'][0]['history'][-1]['role']=='assistant'
        assert len(engine.requests)==1
