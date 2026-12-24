"""In-process HTTP worker contract; adapters are controlled unit fixtures."""
import asyncio, json, os, sys, copy
from pathlib import Path
os.environ['TQ_ARENA_DATA_DIR'] = str(Path(sys.argv[1]) / 'worker-data')
os.environ['TQ_ARENA_TEST_MODE'] = '1'
from tq_arena import server
import httpx
wire_history=[]
async def stream_once(client, eng, body, t0, state):
    wire_history.append(copy.deepcopy(body['messages']))
    state.update(usage={'prompt_tokens':3,'completion_tokens':2},timings=None,tool_calls=[])
    if body['messages'][-1]['content']=='follow':
        pending=set()
        for msg in body['messages']:
            if msg['role']=='tool':
                assert msg['tool_call_id'] in pending, ('unmatched result', msg)
                pending.remove(msg['tool_call_id'])
            else:
                assert not pending, ('new turn with outstanding tools', pending, msg)
                for call in msg.get('tool_calls',[]): pending.add(call['id'])
        assert not pending
        yield 'data: '+json.dumps({'type':'content','text':'follow accepted','t':1})+'\n\n'
    else:
        state['tool_calls']=[{'id':'call-1','name':'web_search','arguments':'{}'},{'id':'call-2','name':'web_search','arguments':'{}'}]
        yield 'data: '+json.dumps({'type':'content','text':'Looking up two sources','t':1})+'\n\n'
server._stream_once=stream_once
async def main():
    checks=[]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://localhost') as client:
        cfg={'engines':[{'id':'test','name':'Test','base_url':'http://example.invalid/v1'}],'web_search':{'provider':'mock'},'mcp_servers':[]}
        r=await client.put('/api/config',json=cfg); assert r.status_code==200,r.text
        for stop_at in (1,2):
            entered=asyncio.Event(); calls=0
            async def tool(name,args,cfg,allowed):
                nonlocal calls
                calls+=1
                if calls==stop_at:
                    entered.set(); await asyncio.Event().wait()
                return 'first source'
            server._run_tool=tool
            sid=f'scenario-{stop_at}'
            body={'engine_id':'test','session_id':sid,'pane_id':'p','request_id':sid,'messages':[{'role':'user','content':'lookup'}],'params':{},'tools':['web_search']}
            chat=asyncio.create_task(client.post('/api/chat',json=body))
            await asyncio.wait_for(entered.wait(),5)
            active=next((rid for rid,item in server.active_runs.items() if item['session_id']==sid))
            r=await client.post('/api/runs/'+active+'/cancel',json={}); assert r.status_code==200,r.text
            response=await asyncio.wait_for(chat,5); assert response.status_code==200,response.text
            events=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
            done=next(e for e in events if e['type']=='done'); assert done['status']=='stopped',done
            saved=(await client.get('/api/sessions/'+sid)).json()['panes'][0]['history']
            toolmsg=next(m for m in saved if m.get('tool_calls'))
            assert len(toolmsg['tool_calls'])==2 and toolmsg['status']=='stopped',saved
            results=[m for m in saved if m['role']=='tool']; assert len(results)==2,saved
            assert {m['tool_call_id'] for m in results}=={'call-1','call-2'},saved
            body['messages']=[{'role':'user','content':'follow'}]; body['request_id']+='-follow'
            response=await client.post('/api/chat',json=body)
            follow=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
            assert next(e for e in follow if e['type']=='done')['status']=='completed',follow
            assert not [e for e in follow if e['type']=='error'],follow
            assert saved[1]['content']=='Looking up two sources'
            checks.append(f'cancel during tool {stop_at}: two calls/results preserved and strict follow-up accepted')
    assert not server.active_runs
    server.get_store().close()
    print(json.dumps({'passed':len(checks),'checks':checks}))
asyncio.run(main())
