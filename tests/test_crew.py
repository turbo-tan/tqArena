"""/crew: role validation, plan / verdict parsing and the coordinated workflow with scripted speakers."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from tq_arena import crew
from tq_arena.agora import RoomManager, render_thread, settings
from tq_arena.store import DuckDBStore


def run_async(coro):
    # own thread: a browser test earlier in the session can leave a loop running in the main one
    with ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, coro).result()


def test_roles_validate_and_reject_bad_input():
    ok = crew.validate_crew({'roles': {'a': {'kind': 'worker', 'prompt': 'Use Python'}}})
    assert ok['roles']['a']['kind'] == 'worker' and ok['max_rounds'] == 2
    for bad in ({'roles': {'a': {'kind': 'boss'}}}, {'roles': {'A b': {'kind': 'worker'}}}, {'roles': {'a': {'kind': 'worker', 'prompt': 'x' * 5000}}},
                {'max_rounds': 0}, {'nope': 1}):
        with pytest.raises(ValueError):
            crew.validate_crew(bad)


def test_plan_and_verdict_parsing():
    text = 'Plan.\n```json\n[{"id":"T1","title":"Write API","owner":"@w1"},{"title":"Tests","owner":"ghost"},{"title":""}]\n```'
    tasks = crew.parse_plan(text, ['w1', 'w2'])
    assert [t['owner'] for t in tasks] == ['w1', 'w1'] or [t['owner'] for t in tasks] == ['w1', 'w2']
    assert tasks[0]['id'] == 'T1' and len(tasks) == 2
    assert crew.parse_plan('no json', ['w1']) == []
    assert crew.verdict('VERDICT: APPROVE\nfine') == 'approve'
    assert crew.verdict('looks ok') == 'revise'
    assert crew.verdict('VERDICT: REVISE\nT1 broken') == 'revise'


def test_role_prompt_reaches_the_system_message_and_the_step():
    room = {'settings': {'crew': crew.validate_crew({'roles': {'a': {'kind': 'reviewer', 'prompt': 'Be strict about tests'}}})},
            'participants': [{'slug': 'a'}], 'messages': [{'author': 'human', 'kind': 'human', 'content': 'Hi', 'reasoning': ''}]}
    out = render_thread(room, {'slug': 'a', 'role': 'r'}, {'params': {}}, directive='Review now')
    assert 'VERDICT' in out[0]['content'] and 'Be strict about tests' in out[0]['content']
    assert out[-1]['content'].endswith('[team step]: Review now')


class Scripted:
    """a manager whose speakers answer from a script, recording each step"""

    def __init__(self, tmp_path, verdicts):
        self.store = DuckDBStore(tmp_path / 'r.db')
        server = SimpleNamespace(get_store=lambda: self.store, loom=None)
        self.m = RoomManager(server)
        roles = {'orc': 'orchestrator', 'w1': 'worker', 'w2': 'worker', 'rev': 'reviewer'}
        self.rid = self.store.create_room(settings({'crew': {'roles': {k: {'kind': v, 'prompt': ''} for k, v in roles.items()}, 'interview': False}}))['id']
        for slug in roles:
            self.store.put_room_participant(self.rid, dict(slug=slug, profile_id='p', role=roles[slug], card={}, muted=False, pinned=False, budget={'cooldown': 0, 'max_tokens': 100}))
        self.steps, self.verdicts = [], list(verdicts)
        self.m.contexts[self.rid] = ({}, {})

        async def speak(rid, p, synthesize=False, directive=None, given=None):
            self.steps.append((p['slug'], 'synth' if synthesize else directive.split('.')[0][:30]))
            if p['slug'] == 'orc':
                text = '```json\n[{"id":"T1","title":"A","owner":"w1"},{"id":"T2","title":"B","owner":"w2"}]\n```'
            elif p['slug'] == 'rev':
                text = 'VERDICT: ' + self.verdicts.pop(0)
            else:
                text = 'done'
            return self.store.append_room_message(rid, p['slug'], 'model', text)
        self.m.speak = speak


def test_crew_runs_work_review_revise_then_synthesis(tmp_path):
    t = Scripted(tmp_path, ['REVISE', 'APPROVE'])
    run_async(t.m.run_crew(t.rid, 'now build a thing'))
    who = [s[0] for s in t.steps]
    assert who[0] == 'orc' and who.count('w1') == 2 and who.count('w2') == 2 and who.count('rev') == 2 and who[-1] == 'orc'
    assert t.steps[-1][1] == 'synth'
    notes = [m['content'] for m in t.store.room(t.rid)['messages'] if m['kind'] == 'system']
    assert any('Round 2 of 2' in n for n in notes) and any('approved' in n for n in notes)


def test_crew_stops_after_max_rounds_without_approval(tmp_path):
    t = Scripted(tmp_path, ['REVISE', 'REVISE'])
    run_async(t.m.run_crew(t.rid, 'now x'))
    notes = [m['content'] for m in t.store.room(t.rid)['messages'] if m['kind'] == 'system']
    assert any('without approval' in n for n in notes)


def test_interview_then_plan_then_approval(tmp_path):
    t = Scripted(tmp_path, ['APPROVE'])
    room = t.store.room(t.rid)
    t.store.update_room_settings(t.rid, settings(room['settings'] | {'crew': room['settings']['crew'] | {'interview': True}}))
    run_async(t.m.run_crew(t.rid, 'a todo app'))
    assert [s[0] for s in t.steps] == ['orc'] and t.store.room(t.rid)['settings']['crew']['state']['phase'] == 'asking'
    run_async(t.m.run_crew(t.rid, 'python, no database'))
    assert t.store.room(t.rid)['settings']['crew']['state']['phase'] == 'approval'
    assert [s[0] for s in t.steps] == ['orc', 'orc']
    run_async(t.m.run_crew(t.rid, 'go'))
    assert 'w1' in [s[0] for s in t.steps] and t.store.room(t.rid)['settings']['crew']['state'] == {}


def test_command_names():
    from tq_arena.agora import CREW_CMD
    for name in ('crew', 'squad', 'scrum', 'swarm', 'teamwork'):
        assert CREW_CMD.fullmatch(f'/{name} build a thing').group(1) == 'build a thing'
    assert CREW_CMD.fullmatch('/crews x') is None


def test_runner_validation():
    good = {'url': 'http://m:8790', 'repo': '/r', 'base': 'main', 'engine_url': 'http://e/v1', 'model': 'tqllm'}
    assert crew.validate_crew({'runner': good})['runner']['repo'] == '/r'
    for bad in ({'url': 'ftp://x'} | {k: v for k, v in good.items() if k != 'url'}, good | {'extra': 1}, good | {'max_steps': 0}, {'url': 'http://x'}):
        with pytest.raises(ValueError):
            crew.validate_crew({'runner': bad})


def test_remote_workers_post_their_diff_for_the_reviewer(tmp_path, monkeypatch):
    import json
    import subprocess

    import httpx

    from tq_arena import agentd, agora
    repo = tmp_path / 'repo'
    repo.mkdir()
    for c in (['init', '-q', '-b', 'main'], ['config', 'user.email', 't@t'], ['config', 'user.name', 't']):
        subprocess.run(['git', *c], cwd=repo, check=True)
    (repo / 'a.txt').write_text('one\n')
    subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
    subprocess.run(['git', 'commit', '-qm', 'i'], cwd=repo, check=True)
    (tmp_path / 'w').mkdir()
    write = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': '1', 'type': 'function', 'function': {
        'name': 'write_file', 'arguments': json.dumps({'path': 'a.txt', 'content': 'two\n'})}}]}

    async def chat(spec, msgs):
        return {'role': 'assistant', 'content': 'edited'} if any(m['role'] == 'tool' for m in msgs) else write
    app = agentd.make_app(tmp_path / 'w', [repo], 'k' * 20, chat)
    real = httpx.AsyncClient
    monkeypatch.setattr(agora.httpx, 'AsyncClient', lambda **kw: real(transport=httpx.ASGITransport(app=app), base_url='http://m:8790', **kw))
    monkeypatch.setenv('TQ_AGENTD_TOKEN', 'k' * 20)
    t = Scripted(tmp_path, ['APPROVE'])
    runner = {'url': 'http://m:8790', 'repo': str(repo), 'base': 'main', 'engine_url': 'http://e/v1', 'model': 'm', 'max_seconds': 30}
    room = t.store.room(t.rid)
    t.store.update_room_settings(t.rid, settings(room['settings'] | {'crew': room['settings']['crew'] | {'runner': runner}}))
    errs = []
    t.m.emit = lambda rid, ev: errs.append(ev)
    run_async(t.m.run_crew(t.rid, 'edit a file'))
    run_async(t.m.run_crew(t.rid, 'go'))
    assert not [e for e in errs if e['type'] == 'error'], errs
    posts = [m['content'] for m in t.store.room(t.rid)['messages'] if m['author'] in ('w1', 'w2') and 'Remote task' in m['content']]
    assert len(posts) == 2 and all('+two' in p and 'done' in p for p in posts)
    assert [s[0] for s in t.steps].count('w1') == 0 and 'rev' in [s[0] for s in t.steps]


def test_setup_commands_define_roles_limits_and_runner():
    slugs = ['ana', 'bo', 'cy']
    cfg, text = crew.setup({}, slugs, 'role @ana orchestrator Plan in at most 5 tasks')
    assert cfg['roles']['ana'] == {'kind': 'orchestrator', 'prompt': 'Plan in at most 5 tasks'} and '@ana is the orchestrator' in text
    cfg, _ = crew.setup(cfg, slugs, 'role bo worker')
    cfg, _ = crew.setup(cfg, slugs, 'role bo worker')  # a repeat keeps the prompt
    cfg, text = crew.setup(cfg, slugs, 'roles')
    assert '@ana: orchestrator (own prompt)' in text and '@bo: worker' in text
    cfg, _ = crew.setup(cfg, slugs, 'set max_rounds=3 interview=off')
    assert cfg['max_rounds'] == 3 and cfg['interview'] is False
    cfg, _ = crew.setup(cfg, slugs, 'runner http://m:8790 /srv/repo main http://e:8086/v1 tqllm max_steps=20')
    assert cfg['runner']['max_steps'] == 20 and cfg['runner']['model'] == 'tqllm'
    cfg, _ = crew.setup(cfg, slugs, 'runner off')
    assert cfg['runner'] == {}
    cfg, _ = crew.setup(cfg, slugs, 'unrole bo')
    assert 'bo' not in cfg['roles']
    for bad in ('role nobody worker', 'role ana boss', 'set max_rounds=99', 'set interview=maybe', 'set speed=1', 'runner http://x', 'frob'):
        with pytest.raises(ValueError):
            crew.setup(cfg, slugs, bad)
