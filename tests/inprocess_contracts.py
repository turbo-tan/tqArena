"""In-process routes with controlled adapters; not browser or real-engine gates."""
import asyncio, json, os, sys, time
from pathlib import Path
os.environ['TQ_ARENA_DATA_DIR'] = str(Path(sys.argv[1]) / 'contract-data')
os.environ['TQ_ARENA_TEST_MODE'] = '1'
from tq_arena import server
from tq_arena.store import DuckDBStore
import httpx
async def models(eng):
    return {'data': [{'id': 'generic'}]}
server._models = models
async def stream_once(client, eng, body, t0, state):
    state.update(usage={'prompt_tokens': 4, 'completion_tokens': 2}, timings={'prompt_n':4,'prompt_ms':20,'predicted_n':2,'predicted_ms':10}, tool_calls=[])
    state['first']=time.perf_counter()-t0
    state['events']=1
    yield 'data: '+json.dumps({'type':'content','text':'real transport contract','t':1})+'\n\n'
server._stream_once = stream_once
async def main():
    checks=[]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://localhost') as client:
        cfg={'engines':[{'id':'generic','name':'Generic','base_url':'http://example.invalid/v1','model':'generic'}],'web_search':{},'mcp_servers':[]}
        r=await client.put('/api/config',json=cfg); assert r.status_code==200,r.text
        body={'engine_id':'generic','session_id':'s','pane_id':'p','messages':[{'role':'user','content':'hello'}],'params':{'thinking':False}}
        r=await client.post('/api/chat',json=body); assert r.status_code==422,r.text
        checks.append('generic thinking rejected')
        body['params']={'reasoning_effort':'high'}
        r=await client.post('/api/chat',json=body); assert r.status_code==422,r.text
        checks.append('generic effort rejected')
        for malformed in [[], {'version':1,'session':[]}, {'version':1,'session':{'panes':[[]]}}]:
            r=await client.post('/api/sessions/import',json=malformed); assert r.status_code==422,r.text
        checks.append('malformed import shapes rejected')
        payload={'version':1,'session':{'panes':[{'branches':[{'id':'x','role':'assistant','content':'x','tool_calls':[{'id':'c','function':{'name':{'html':'unsafe'},'arguments':'{}'}}]}]}]}}
        r=await client.post('/api/sessions/import',json=payload); assert r.status_code==422,r.text
        checks.append('malformed tool call rejected')
        body['params']={}; body['request_id']='req-one'
        r=await client.post('/api/chat',json=body); assert r.status_code==200,r.text
        events=[json.loads(line[6:]) for line in r.text.splitlines() if line.startswith('data: ')]
        done=next(e for e in events if e['type']=='done'); assert done['status']=='completed',events
        saved=(await client.get('/api/sessions/s')).json(); assert saved['panes'][0]['history'][-1]['content']=='real transport contract'
        assert done['metrics']['provenance']['decode_tps']=='engine_timing',done
        rerun=await client.post('/api/chat',json=body); assert rerun.status_code==200,rerun.text
        saved=(await client.get('/api/sessions/s')).json(); assert len(saved['panes'][0]['history'])==2
        checks.append('saved completion and duplicate request idempotence')
        r=await client.delete('/api/sessions/s'); assert r.status_code==200
        assert (await client.get('/api/runs')).json()==[]
        checks.append('delete removes run content')
    server.get_store().close()
    print(json.dumps({'checks':checks,'passed':len(checks)}))
asyncio.run(main())
