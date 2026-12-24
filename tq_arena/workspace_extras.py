"""Isolated Python and opt-in scheduled prompts."""
import asyncio
import json
import os
import re
import shutil
import time
import uuid

from fastapi import APIRouter, HTTPException, Request

from .workspace import ValidatedRoute, identifiers, text
from .local_owner import host_routes


class WorkspaceExtras:
    def __init__(self, server):
        self.s=server
        self.tasks={}
        self.loop_task=None
        self.lock=asyncio.Lock()

    @property
    def workspace(self):return self.s.workspace

    def capabilities(self):
        image=os.environ.get('TQ_ARENA_CODE_IMAGE','')
        valid=bool(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._/:@-]{0,250}',image))
        return {'python':bool(shutil.which('docker')) and valid, 'python_image':image if valid else ''}

    async def execute_python(self,value):
        if not isinstance(value,dict) or set(value)!={'code'}:raise ValueError('Python requires a code string')
        code=text(value['code'],'Python code',20000)
        if not self.capabilities()['python']:raise HTTPException(503,'Isolated Python is unavailable; configure a trusted local Docker image')
        name='tqa-code-'+uuid.uuid4().hex
        command=['docker','run','--name',name,'--rm','--pull=never','--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','32','--memory','256m','--cpus','1','--user','65534:65534','--tmpfs','/tmp:rw,noexec,nosuid,size=16m','-i',self.capabilities()['python_image'],'python3','-I','-']
        async with self.lock:
            proc=await asyncio.create_subprocess_exec(*command,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
            try:
                proc.stdin.write(code.encode());await proc.stdin.drain();proc.stdin.close()
                output=bytearray()
                async def consume():
                    while True:
                        part=await proc.stdout.read(4096)
                        if not part:break
                        output.extend(part)
                        if len(output)>65536:raise ValueError('Python output exceeded 64 KiB')
                    await proc.wait()
                try:await asyncio.wait_for(consume(),20)
                except asyncio.TimeoutError as exc:raise HTTPException(408,'Python exceeded its 20-second limit') from exc
                return {'output':output.decode('utf-8',errors='replace'),'exit_code':proc.returncode,'isolated':True}
            finally:
                if proc.returncode is None:proc.kill();await proc.wait()
                cleanup=await asyncio.create_subprocess_exec('docker','rm','-f',name,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
                try:await asyncio.wait_for(cleanup.wait(),5)
                except asyncio.TimeoutError:cleanup.kill();await cleanup.wait()

    def save_schedule(self,value,ident=None):
        if not isinstance(value,dict) or set(value)-{'name','engine_id','model','prompt','interval_minutes','max_tokens','enabled','collection_ids'}:raise ValueError('Invalid schedule fields')
        old=self.workspace.get('schedules',ident) if ident else {}
        if old.get('status')=='running':raise HTTPException(409,'Stop this schedule before editing it')
        item={'id':ident or uuid.uuid4().hex,'name':text(value.get('name'),'Schedule name',100),'engine_id':value.get('engine_id'),'model':text(value.get('model'),'Model',300),'prompt':text(value.get('prompt'),'Scheduled prompt',12000),'interval_minutes':value.get('interval_minutes',60),'max_tokens':value.get('max_tokens',512),'enabled':value.get('enabled',False),'collection_ids':identifiers(value.get('collection_ids',[]))}
        self.s._engine(item['engine_id'])
        for cid in item['collection_ids']:self.workspace.collection(cid)
        if type(item['enabled']) is not bool or type(item['interval_minutes']) is not int or not 5<=item['interval_minutes']<=10080:raise ValueError('Schedules require a boolean and an interval of 5..10080 minutes')
        if type(item['max_tokens']) is not int or not 1<=item['max_tokens']<=4096:raise ValueError('Output budget must be 1..4096 tokens')
        if item['enabled'] and not self.s.vault.configured:raise HTTPException(409,'Initialize the encrypted vault before enabling scheduled requests')
        if not ident and len(self.workspace.records('schedules'))>=100:raise ValueError('Schedule limit reached')
        item.update(status='idle',updated=time.time(),next_run=time.time()+item['interval_minutes']*60,last_session=old.get('last_session'))
        return self.workspace.put('schedules',item['id'],item)

    def trigger(self,ident):
        if not self.s.vault.configured or not self.s.vault.unlocked:raise HTTPException(409,'Unlock the vault before running a schedule')
        item=self.workspace.get('schedules',ident)
        if self.tasks or self.s.active_runs or self.s.rooms_manager.tasks:raise HTTPException(409,'Wait for active replies or schedules to finish')
        item.update(status='running',next_run=time.time()+item['interval_minutes']*60,last_session='schedule-'+uuid.uuid4().hex)
        self.workspace.put('schedules',ident,item)
        task=asyncio.create_task(self.run_schedule(item))
        self.tasks[ident]=task
        task.add_done_callback(lambda _:self.tasks.pop(ident,None))
        return item

    async def run_schedule(self,item):
        status,error='completed',None
        try:
            self.workspace.bind('chat:'+item['last_session'],{'collection_ids':item['collection_ids'],'use_memory':False})
            response=await self.s._chat({'engine_id':item['engine_id'],'model':item['model'],'session_id':item['last_session'],'pane_id':'schedule','messages':[{'role':'user','content':item['prompt']}],'params':{'max_tokens':item['max_tokens'],'max_tool_rounds':0},'tools':[]})
            async def consume():
                async for raw in response.body_iterator:
                    decoded=raw.decode() if isinstance(raw,bytes) else raw
                    for line in decoded.splitlines():
                        if line.startswith('data: ') and line!='data: [DONE]':
                            event=json.loads(line[6:])
                            if event.get('type')=='error':raise ValueError('Engine rejected the scheduled request')
            try:await asyncio.wait_for(consume(),120)
            finally:await response.body_iterator.aclose()
        except asyncio.CancelledError:status='interrupted';raise
        except Exception:status='failed';error='Request failed; inspect the saved conversation and engine connection'
        finally:
            saved=self.workspace.get('schedules',item['id'])
            saved.update(status=status,error=error,updated=time.time(),last_session=item['last_session'])
            self.workspace.put('schedules',item['id'],saved)
            result={'id':uuid.uuid4().hex,'schedule_id':item['id'],'name':item['name'],'session_id':item['last_session'],'status':status,'error':error,'created':time.time()}
            self.workspace.put('notifications',result['id'],result)
            for stale in self.workspace.records('notifications')[100:]:self.workspace.delete('notifications',stale['id'])

    async def loop(self):
        for item in self.workspace.records('schedules'):
            if item['status']=='running':
                item.update(status='interrupted',enabled=False)
                self.workspace.put('schedules',item['id'],item)
        while True:
            await asyncio.sleep(2)
            if not self.s.vault.configured or not self.s.vault.unlocked:continue
            for item in self.workspace.records('schedules'):
                if item['enabled'] and item['next_run']<=time.time() and not self.tasks and not self.s.active_runs and not self.s.rooms_manager.tasks:
                    try:self.trigger(item['id'])
                    except HTTPException:pass

    async def close(self):
        if self.loop_task:self.loop_task.cancel()
        tasks=list(self.tasks.values())+([self.loop_task] if self.loop_task else [])
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)


def install(server):
    extras=WorkspaceExtras(server)
    router,host=APIRouter(route_class=ValidatedRoute),host_routes(server)

    @router.get('/api/media/capabilities')
    async def capabilities():
        result=extras.capabilities()
        if server.team_manager.current_user():result['python']=False;result['python_image']=''
        return result

    @router.post('/api/code/executions', dependencies=host)
    async def python(req:Request):return await extras.execute_python(await req.json())

    @router.get('/api/schedules')
    async def schedules():return {'items':extras.workspace.records('schedules'),'notifications':extras.workspace.records('notifications')[:20]}

    @router.post('/api/schedules',status_code=201, dependencies=host)
    async def create(req:Request):return extras.save_schedule(await req.json())

    @router.put('/api/schedules/{ident}', dependencies=host)
    async def update(ident:str,req:Request):return extras.save_schedule(await req.json(),ident)

    @router.post('/api/schedules/{ident}/run',status_code=202, dependencies=host)
    async def run(ident:str):return extras.trigger(ident)

    @router.post('/api/schedules/{ident}/stop', dependencies=host)
    async def stop(ident:str):
        item=extras.workspace.get('schedules',ident)
        item['enabled']=False
        extras.workspace.put('schedules',ident,item)
        task=extras.tasks.get(ident)
        if task:task.cancel();await asyncio.gather(task,return_exceptions=True)
        return {'ok':True}

    @router.delete('/api/schedules/{ident}', dependencies=host)
    async def delete(ident:str):
        if ident in extras.tasks:raise HTTPException(409,'Stop the schedule before deleting it')
        extras.workspace.delete('schedules',ident)
        return {'ok':True}

    server.app.include_router(router)
    return extras
