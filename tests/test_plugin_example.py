"""The documented plugin runs over the actual stdio MCP transport."""
from test_store import ROOT, run_app_python


def test_documented_text_tools_plugin_connects_calls_and_closes(tmp_path):
    script = str(ROOT / 'plugins/mcp/text_tools.py')
    result = run_app_python('''
import asyncio,json,sys
from tq_arena.tools import MCPPool
async def main():
 p=MCPPool()
 try:
  await p.sync([{'id':'text','transport':'stdio','command':sys.executable,'args':[''' + repr(script) + ''']}])
  assert p.status()['text']['ok'],p.status()
  count=await p.call('text__word_count',{'text':'hello Arena'})
  empty=await p.call('text__word_count',{'text':'  '})
  error=await p.call('text__word_count',{'text':'x'*100001})
 finally: await p.close_all()
 print(json.dumps({'count':count,'empty':empty,'error':error,'closed':p.status()}))
asyncio.run(main())
''', tmp_path)
    assert result['count'] == '2'
    assert result['empty'] == '0'
    assert 'Error executing tool word_count' in result['error']
    assert result['closed'] == {}
