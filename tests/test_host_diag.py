"""The read-only host diagnostics plugin over the actual stdio MCP transport."""
from test_store import ROOT, run_app_python


def test_host_diag_tools_are_read_only_bounded_and_redacted(tmp_path):
    script = str(ROOT / 'plugins/mcp/host_diag.py')
    log = tmp_path / 'server.log'
    log.write_text('start\napi_key=abc123 loaded\nTOKEN: xyz\nready\n')
    result = run_app_python('''
import asyncio,json,sys
from tq_arena.tools import MCPPool
script,log=''' + repr(script) + ',' + repr(str(log)) + '''
async def main():
 p=MCPPool()
 try:
  await p.sync([{'id':'diag','transport':'stdio','command':sys.executable,'args':[script,'--url','http://127.0.0.1:9','--log',log]},
                {'id':'remote','transport':'stdio','command':sys.executable,'args':[script,'--url','http://10.0.0.1:8090']}])
  st=p.status()
  out={'diag_ok':st['diag']['ok'],'remote_ok':st.get('remote',{}).get('ok')}
  out['status']=json.loads(await p.call('diag__server_status',{}))
  out['top']=await p.call('diag__top_processes',{'limit':1000})
  out['bad_sort']=await p.call('diag__top_processes',{'sort_by':'rm -rf'})
  out['log']=await p.call('diag__server_log_tail',{'lines':10})
  out['mem']=await p.call('diag__system_memory',{})
 finally: await p.close_all()
 print(json.dumps(out))
asyncio.run(main())
''', tmp_path)
    assert result['diag_ok'] is True
    assert result['remote_ok'] is not True
    assert result['status']['pid'].startswith('not running')
    assert 'unreachable' in result['status']['health']
    assert len(result['top'].splitlines()) <= 26
    assert 'Error executing tool top_processes' in result['bad_sort']
    assert 'abc123' not in result['log'] and 'xyz' not in result['log'] and 'ready' in result['log']
    assert result['mem'].strip()
