"""An agent finishes its own code task only with a commit that is really in the project folder."""
import subprocess

import pytest

from test_loom import agent, ok, project_commit, task_room, verb
from tq_arena import task_commit


def in_review(arena, commit, **card):
    rid, key = task_room(arena, owner='maple', **card), agent(arena, 'maple')['key']
    ok(verb(arena, key, 'update_task', task_id=rid, plan='p', status='planned'))
    ok(verb(arena, key, 'update_task', task_id=rid, status='building', commit=commit))
    ok(verb(arena, key, 'report_gate', task_id=rid, passed=True, summary='ok'))
    ok(verb(arena, key, 'send_task_for_review', task_id=rid))
    return rid, key


@pytest.mark.parametrize('wrong', ['done, trust me', 'HEAD', '--help', 'c0ffee1', '0' * 40])
def test_an_invented_commit_does_not_finish_a_task(arena, monkeypatch, wrong):
    commit = project_commit(arena, monkeypatch, 'Shop')
    rid, key = in_review(arena, wrong, project='shop')
    for name, more in (('complete_task', {'result': 'done'}), ('update_task', {'status': 'done'})):
        refused = verb(arena, key, name, task_id=rid, **more)
        assert refused.status_code == 409 and 'There is no commit' in refused.text and str(arena.data.parent) not in refused.text
    assert arena.get(f'/api/rooms/{rid}/task').json()['state'] == 'review'
    ok(verb(arena, key, 'update_task', task_id=rid, commit=commit))
    assert ok(verb(arena, key, 'complete_task', task_id=rid, result='done'))['state'] == 'done'


@pytest.mark.parametrize('card', [{}, {'project': 'Elsewhere'}, {'project': '../Shop'}])
def test_a_commit_that_cannot_be_looked_up_waits_for_the_owner(arena, monkeypatch, card):
    rid, key = in_review(arena, project_commit(arena, monkeypatch, 'Shop'), **card)
    refused = verb(arena, key, 'complete_task', task_id=rid, result='done')
    assert refused.status_code == 409 and 'no project folder' in refused.text and 'somebody else approves' in refused.text
    assert arena.put(f'/api/rooms/{rid}/task', {'state': 'done'}).json()['state'] == 'done'


def test_the_folder_of_the_coding_session_counts(tmp_path, monkeypatch):
    monkeypatch.setenv('TQ_ARENA_WORKSPACES', str(tmp_path))
    repo = tmp_path / 'any name'
    repo.mkdir()
    for command in (['init', '-q'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x']):
        subprocess.run(['git', *command], cwd=repo, check=True)
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    tree = subprocess.run(['git', 'rev-parse', 'HEAD^{tree}'], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    session = {'project': str(repo)}
    assert task_commit.problem({'commit': commit}, session) == ''
    assert 'There is no commit' in task_commit.problem({'commit': tree}, session)
    assert 'no project folder' in task_commit.problem({'commit': commit}, {'project': '/nowhere/else'})
    monkeypatch.setenv('TQ_ARENA_WORKSPACES', str(tmp_path / 'other'))
    assert 'no project folder' in task_commit.problem({'commit': commit}, session)  # outside the allowed folders
