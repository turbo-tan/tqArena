"""Storage invariants, run in the installed application's Python interpreter."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_app_python(source, tmp_path):
    python = os.environ.get('ARENA_TEST_PYTHON', str(ROOT / '.venv/bin/python'))
    if not Path(python).exists():
        python = sys.executable
    result = subprocess.run([python, '-c', source, str(tmp_path)], cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_branch_heads_reset_and_fork_are_durable(tmp_path):
    result = run_app_python('''
import json,sys
from pathlib import Path
from tq_arena.store import DuckDBStore
p=Path(sys.argv[1])/'test.duckdb'; s=DuckDBStore(p)
u=s.begin_turn(session_id='s',pane_id='stable',pane=0,engine='fixture',model='m',params={},user='Original')
a=s.append_message('s','stable',u,dict(role='assistant',content='Original reply',status='completed'))
u2=s.begin_turn(session_id='s',pane_id='stable',pane=3,engine='fixture',model='m',params={},user='Edited',parent_message_id=None,explicit_parent=True)
s.append_message('s','stable',u2,dict(role='assistant',content='Edited reply',status='completed'))
before=s.session('s'); s.set_head('s','stable',a); original=s.history('s','stable')
fork=s.fork('s','stable',a); s.reset_pane('s','stable'); s.close()
s=DuckDBStore(p); after=s.session('s'); print(json.dumps(dict(before=before,original=original,fork=fork,after=after))); s.close()
''', tmp_path)
    assert result['before']['panes'][0]['pane'] == 3
    assert [m['content'] for m in result['original']] == ['Original', 'Original reply']
    assert len(result['before']['panes'][0]['branches']) == 4
    assert result['after']['panes'][0]['history'] == []
    assert [m['content'] for m in result['fork']['panes'][0]['history']] == ['Original', 'Original reply']


def test_legacy_migration_is_idempotent_and_preserves_reasoning(tmp_path):
    result = run_app_python('''
import json,sys,duckdb
from pathlib import Path
from tq_arena.store import DuckDBStore,SCHEMA
p=Path(sys.argv[1])/'legacy.duckdb'; d=duckdb.connect(str(p))
for statement in SCHEMA[:4]: d.execute(statement)
d.execute("INSERT INTO sessions VALUES ('s','Old title',1,2)")
d.execute("INSERT INTO panes VALUES ('s',0,'old','old-model','{}')")
d.execute("INSERT INTO messages VALUES ('s',0,0,'user','Before upgrade',NULL,1)")
d.execute("INSERT INTO messages VALUES ('s',0,1,'assistant','Preserved answer','Preserved thought',2)")
d.close(); s=DuckDBStore(p); first=s.session('s'); s.close(); s=DuckDBStore(p); second=s.session('s'); print(json.dumps([first,second])); s.close()
''', tmp_path)
    assert result[0] == result[1]
    assert result[1]['panes'][0]['history'][1]['reasoning'] == 'Preserved thought'
    assert len(result[1]['panes'][0]['branches']) == 2


def test_export_import_remaps_ids_without_losing_branches(tmp_path):
    result = run_app_python('''
import json,sys
from pathlib import Path
from tq_arena.store import DuckDBStore
s=DuckDBStore(Path(sys.argv[1])/'roundtrip.duckdb')
u=s.begin_turn(session_id='original',pane_id='p',pane=0,engine='fixture',model='m',params={},user='Find sources')
a=s.append_message('original','p',u,dict(role='assistant',content=None,tool_calls=[{'id':'call','type':'function','function':{'name':'web_search','arguments':'{}'}}],status='completed'))
t=s.append_message('original','p',a,dict(role='tool',content='source',tool_call_id='call'))
s.append_message('original','p',t,dict(role='assistant',content='Answer',reasoning='Thought',status='completed'))
original=s.session('original'); restored=s.import_session({'version':1,'session':original}); print(json.dumps([original,restored])); s.close()
''', tmp_path)
    original, restored = result
    assert original['id'] != restored['id']
    left, right = original['panes'][0]['history'], restored['panes'][0]['history']
    assert [m['role'] for m in right] == ['user', 'assistant', 'tool', 'assistant']
    assert [m['content'] for m in left] == [m['content'] for m in right]
    assert right[-1]['reasoning'] == 'Thought'
    assert right[1]['tool_calls'][0]['id'] == 'call'
    assert set(m['id'] for m in left).isdisjoint(m['id'] for m in right)


def test_invalid_import_rolls_back_session(tmp_path):
    result = run_app_python('''
import json,sys
from pathlib import Path
from tq_arena.store import DuckDBStore
s=DuckDBStore(Path(sys.argv[1])/'invalid.duckdb')
try: s.import_session({'version':1,'session':{'title':'invalid','panes':[{'branches':[{'id':'one','role':'assistant','content':'bad','parent_id':'missing'}]}]}})
except ValueError: pass
else: raise AssertionError('Invalid parent accepted')
print(json.dumps(s.sessions())); s.close()
''', tmp_path)
    assert result == []


def test_import_rejects_cycles_in_inactive_branches(tmp_path):
    result = run_app_python('''
import json,sys
from pathlib import Path
from tq_arena.store import DuckDBStore
s=DuckDBStore(Path(sys.argv[1])/'cycle.duckdb')
messages=[{'id':'a','parent_id':'b','role':'user','content':'cycle A'},{'id':'b','parent_id':'a','role':'assistant','content':'cycle B'},{'id':'good','parent_id':None,'role':'user','content':'active safe'}]
try: s.import_session({'version':1,'session':{'title':'invalid inactive cycle','panes':[{'branches':messages,'head_id':'good'}]}})
except ValueError: pass
else: raise AssertionError('Inactive branch cycle was accepted')
print(json.dumps(s.sessions()));s.close()
''', tmp_path)
    assert result == []


@pytest.mark.parametrize('parts,content,reasoning', [
    (['A<th', 'ink>hidden</thi', 'nk>B'], 'AB', 'hidden'),
    (['Literal <thi'], 'Literal <thi', ''),
    (['<think>unclosed'], '', 'unclosed'),
    (['a<think>x</think>b<think>y</think>c'], 'abc', 'xy'),
])
def test_think_splitter_fragmented_tags_and_flush(tmp_path, parts, content, reasoning):
    result = run_app_python('''
import json
from tq_arena.server import ThinkSplitter
s=ThinkSplitter(); parts=''' + repr(parts) + '''; out=[]
for part in parts: out.extend(s.feed(part))
out.extend(s.flush()); print(json.dumps({kind:''.join(text for k,text in out if k==kind) for kind in ('content','reasoning')}))
''', tmp_path)
    assert result == {'content': content, 'reasoning': reasoning}


@pytest.mark.parametrize('finished_calls', [0, 1])
def test_interrupted_multi_tool_history_remains_replayable(tmp_path, finished_calls):
    source = '''
import json,sys
from pathlib import Path
from tq_arena.store import DuckDBStore
from tq_arena.server import _complete_pending_tools,_wire_message
s=DuckDBStore(Path(sys.argv[1])/'tools.duckdb')
u=s.begin_turn(session_id='s',pane_id='p',pane=0,engine='fixture',model='m',params={},user='Search')
calls=[dict(id='a',type='function',function=dict(name='search',arguments='{}')),dict(id='b',type='function',function=dict(name='search',arguments='{}'))]
a=s.append_message('s','p',u,dict(role='assistant',content=None,tool_calls=calls,status='completed')); head=a
finished=FINISHED
for call in calls[:finished]: head=s.append_message('s','p',head,dict(role='tool',tool_call_id=call['id'],content='Search result'))
head=_complete_pending_tools(s,'s','p',head,calls[finished:],'stopped')
s.update_message(a,dict(status='stopped'))
s.begin_turn(session_id='s',pane_id='p',pane=0,engine='fixture',model='m',params={},user='Follow up')
wire=[_wire_message(m) for m in s.history('s','p')]
print(json.dumps(dict(wire=wire,history=s.history('s','p')))); s.close()
'''.replace('FINISHED', str(finished_calls))
    result = run_app_python(source, tmp_path)
    pending = set()
    for message in result['wire']:
        if message['role'] == 'tool':
            assert message['tool_call_id'] in pending
            pending.remove(message['tool_call_id'])
        else:
            assert not pending, 'Every declared tool must have a result before the next turn'
            pending.update(call['id'] for call in message.get('tool_calls', []))
    assert not pending
    assert result['history'][1]['tool_calls'][0]['id'] == 'a'
    assert result['history'][1]['status'] == 'stopped'


def test_deleting_session_also_deletes_associated_runs(tmp_path):
    result = run_app_python('''
import json,sys
from pathlib import Path
from tq_arena.store import DuckDBStore
s=DuckDBStore(Path(sys.argv[1])/'delete.duckdb')
s.begin_turn(session_id='s',pane_id='p',pane=0,engine='fixture',model='m',params={},user='Private prompt')
s.reserve_run('req','run','s','p'); s.update_run('run','completed',{'content':'Private output'})
s.record_run(dict(id='run',ts=1,session_id='s',prompt='Private prompt',content='Private output'))
s.delete_session('s')
print(json.dumps(dict(sessions=s.sessions(),runs=s.runs(),request=s.run_by_request('req'))));s.close()
''', tmp_path)
    assert result == {'sessions': [], 'runs': [], 'request': None}


def test_failed_attachment_write_removes_partial_files(tmp_path):
    result = run_app_python('''
import json,sys
from pathlib import Path
from tq_arena import server
server.DATA=Path(sys.argv[1]); info=server._prepare_attachment('note.txt','text/plain',b'Hello')
def fail(*args): raise OSError('Simulated disk write failure')
server._atomic_json=fail
try: server._save_attachments([(info,b'Hello')])
except OSError: pass
print(json.dumps(list(str(p.name) for p in (server.DATA/'attachments').iterdir())))
''', tmp_path)
    assert result == []
