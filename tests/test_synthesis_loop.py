"""Adaptive Blind Synthesis Loop: unit rules, blind isolation, consensus gate, and RoomManager orchestration."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace

import httpx
import pytest

from tq_arena import synthesis
from tq_arena.agora import RoomManager, render_thread, settings
from tq_arena.store import DuckDBStore
from test_agora import configured_room, wait_room


def test_synthesis_settings_validation():
    default = synthesis.validate_synthesis({})
    assert default == {'enabled': False, 'drafts': 3, 'adaptive_r2': True, 'anonymize': True, 'critic': 'auto'}
    custom = synthesis.validate_synthesis({'enabled': True, 'drafts': 4, 'adaptive_r2': False, 'anonymize': False, 'critic': 'alpha'})
    assert custom['enabled'] is True and custom['drafts'] == 4 and custom['critic'] == 'alpha'
    for bad in ({'drafts': 1}, {'drafts': 7}, {'enabled': 'yes'}, {'critic': 'Bad Name'}, {'unknown': 1}):
        with pytest.raises(ValueError):
            synthesis.validate_synthesis(bad)


def test_select_solvers_single_vs_multi_participant():
    cfg = synthesis.validate_synthesis({'drafts': 3})
    one_room = {'participants': [{'slug': 'qwen', 'role': '', 'muted': False}]}
    single = synthesis.select_solvers(one_room, cfg)
    assert len(single) == 3
    assert [s['slug'] for s in single] == ['qwen', 'qwen', 'qwen']
    assert len({s['lens'] for s in single}) == 3
    assert len({s['seed'] for s in single}) == 3

    multi_room = {'participants': [
        {'slug': 'alpha', 'role': 'analyst', 'muted': False},
        {'slug': 'beta', 'role': '', 'muted': False},
        {'slug': 'gamma', 'role': 'skeptic', 'muted': True},
    ]}
    multi = synthesis.select_solvers(multi_room, cfg)
    assert [s['slug'] for s in multi] == ['alpha', 'beta']
    assert multi[0]['lens'] == 'analyst'
    assert multi[1]['lens'] == synthesis.DEFAULT_LENSES[1][0]


def test_verdict_consensus_and_blind_anonymization():
    assert synthesis.extract_verdict('Reasoning...\nVerdict: **Option B.**') == 'option b'
    assert synthesis.extract_verdict('Verdict: $924.56 (+1.93%)') == '$924.56 (+1.93%)'
    assert synthesis.extract_consensus('### Unified Synthesis\nDone.\nConsensus: UNANIMOUS') == 'unanimous'
    assert synthesis.extract_consensus('Consensus: CONTESTED') == 'contested'

    agree_drafts = [
        {'slug': 'alpha', 'lens': 'First Principles', 'content': 'Draft A\nVerdict: 42', 'verdict': '42'},
        {'slug': 'beta', 'lens': 'Skeptic', 'content': 'Draft B\nVerdict: 42', 'verdict': '42'},
    ]
    assert synthesis.detect_consensus(agree_drafts, 'Consensus: UNANIMOUS') is True
    assert synthesis.detect_consensus(agree_drafts, 'Consensus: CONTESTED') is False

    split_drafts = [
        {'slug': 'alpha', 'lens': 'L1', 'content': 'Verdict: 42', 'verdict': '42'},
        {'slug': 'beta', 'lens': 'L2', 'content': 'Verdict: 43', 'verdict': '43'},
    ]
    assert synthesis.detect_consensus(split_drafts, 'Consensus: UNANIMOUS') is False

    blind_text, mapping = synthesis.anonymize_candidates(agree_drafts, anonymize=True, seed=7)
    assert '@alpha' not in blind_text and '@beta' not in blind_text
    assert '=== Candidate 1 ===' in blind_text and '=== Candidate 2 ===' in blind_text
    assert {m['slug'] for m in mapping} == {'alpha', 'beta'}


def test_blind_draft_messages_exclude_sibling_drafts():
    room = {'participants': [{'slug': 'a'}, {'slug': 'b'}], 'messages': [
        {'seq': 1, 'author': 'human', 'kind': 'human', 'content': 'Earlier question', 'status': 'completed'},
        {'seq': 2, 'author': 'a', 'kind': 'synth_draft', 'content': 'SECRET_SIBLING_DRAFT', 'status': 'completed'},
        {'seq': 3, 'author': 'a', 'kind': 'merge', 'content': 'Prior final synthesis', 'status': 'completed'},
        {'seq': 4, 'author': 'human', 'kind': 'human', 'content': 'New hard question', 'status': 'completed'},
        {'seq': 5, 'author': 'b', 'kind': 'synth_draft', 'content': 'CURRENT_SIBLING_LEAK', 'status': 'completed'},
    ]}
    prompt_msg = room['messages'][3]
    solver = {'slug': 'a', 'lens': 'First Principles', 'instruction': 'Derive cleanly.', 'seed': 101}
    msgs = synthesis.build_draft_messages(room, prompt_msg, solver, {'params': {}})
    dumped = json.dumps(msgs)
    assert 'SECRET_SIBLING_DRAFT' not in dumped
    assert 'CURRENT_SIBLING_LEAK' not in dumped
    assert 'Prior final synthesis' in dumped
    assert msgs[-1]['content'] == 'New hard question'

    thread = render_thread(room, {'slug': 'a', 'role': 'critic'}, {'params': {}})
    assert 'SECRET_SIBLING_DRAFT' not in json.dumps(thread)


class ScriptedSynthesisRoom:
    def __init__(self, tmp_path, *, slugs=('alpha', 'beta', 'gamma'), draft_replies=None, chair_r1='', critic_reply='Audit note', chair_r2='Final verified answer', synth_cfg=None):
        self.store = DuckDBStore(tmp_path / 'synth.db')
        self.server = SimpleNamespace(get_store=lambda: self.store, loom=None)
        self.m = RoomManager(self.server)
        self.rid = self.store.create_room(settings({'chair': slugs[0], 'synthesis': synth_cfg or {'enabled': True, 'drafts': 3, 'adaptive_r2': True, 'anonymize': True}}))['id']
        for slug in slugs:
            self.store.put_room_participant(self.rid, dict(slug=slug, profile_id='p', role='', card={}, muted=False, pinned=False, budget={'cooldown': 0, 'max_tokens': 500}))
        self.m.contexts[self.rid] = ({'p': {'id': 'p', 'engine': 'e', 'model': 'm', 'params': {}}}, {'e': {'id': 'e', 'base_url': 'mock'}})
        self.calls = []
        self.draft_replies = list(draft_replies or [])
        self.chair_r1 = chair_r1
        self.critic_reply = critic_reply
        self.chair_r2 = chair_r2

        async def fake_speak(rid, p, synthesize=False, directive=None, *, messages_override=None, param_overrides=None, kind_override=None, skip_anti_echo=False, allow_tools=True, given=None):
            self.calls.append({'slug': p['slug'], 'kind': kind_override, 'messages': messages_override, 'params': param_overrides})
            if kind_override == 'synth_draft':
                text = self.draft_replies.pop(0)
            elif kind_override == 'synth_r1':
                text = self.chair_r1
            elif kind_override == 'synth_critic':
                text = self.critic_reply
            else:
                text = self.chair_r2
            msg = self.store.append_room_message(rid, p['slug'], kind_override or 'model', text)
            msg['metrics'] = {'completion_tokens': 50}
            return msg

        self.m.speak = fake_speak


def _run_coro(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def test_synthesis_loop_unanimous_skips_round_two_and_keeps_candidates_blind(tmp_path):
    t = ScriptedSynthesisRoom(
        tmp_path,
        draft_replies=['Draft 1\nVerdict: Buy', 'Draft 2\nVerdict: Buy', 'Draft 3\nVerdict: Buy'],
        chair_r1='### Table of Disagreements\n| Candidate | Claim |\n|---|---|\n| Candidate 1 | Buy |\n### Unified Synthesis\nBuy.\nConsensus: UNANIMOUS',
    )
    prompt_msg = t.store.append_room_message(t.rid, 'human', 'human', 'Should we buy?')
    _run_coro(t.m.run_synthesis_loop(t.rid, prompt_msg, 'Should we buy?'))

    kinds = [c['kind'] for c in t.calls]
    assert kinds == ['synth_draft', 'synth_draft', 'synth_draft', 'synth_r1']
    chair_payload = json.dumps(t.calls[3]['messages'])
    assert '@alpha' not in chair_payload and '@beta' not in chair_payload and '@gamma' not in chair_payload
    assert '=== Candidate 1 ===' in chair_payload

    decisions = t.store.room_decisions(t.rid)
    assert len(decisions) == 1 and decisions[0]['stage'] == 'synthesis_loop'
    summary = decisions[0]['body']
    assert summary['unanimous'] is True and summary['ran_r2'] is False and summary['saved_r2'] is True
    assert len(summary['candidates']) == 3
    summary_msgs = [m for m in t.store.room(t.rid)['messages'] if m['kind'] == 'synth_summary']
    assert len(summary_msgs) == 1 and json.loads(summary_msgs[0]['content'])['saved_r2'] is True
    t.store.close()


def test_synthesis_loop_contested_triggers_critic_and_final_chair(tmp_path):
    t = ScriptedSynthesisRoom(
        tmp_path,
        draft_replies=['Draft 1\nVerdict: Buy', 'Draft 2\nVerdict: Sell', 'Draft 3\nVerdict: Buy'],
        chair_r1='### Table of Disagreements\nDisagree.\nConsensus: CONTESTED',
        critic_reply='Candidate 2 flagged a real sign error.',
        chair_r2='### Final Synthesis\nRepaired answer: Sell.',
    )
    prompt_msg = t.store.append_room_message(t.rid, 'human', 'human', 'Buy or sell?')
    _run_coro(t.m.run_synthesis_loop(t.rid, prompt_msg, 'Buy or sell?'))

    kinds = [c['kind'] for c in t.calls]
    assert kinds == ['synth_draft', 'synth_draft', 'synth_draft', 'synth_r1', 'synth_critic', 'merge']
    # Auto critic should pick a participant distinct from chair (@alpha -> @beta)
    assert t.calls[4]['slug'] == 'beta'
    summary = t.store.room_decisions(t.rid)[0]['body']
    assert summary['unanimous'] is False and summary['ran_r2'] is True and summary['saved_r2'] is False
    assert summary['critic'] == 'beta'
    t.store.close()


def test_synthesis_loop_http_slash_loop_command(arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    bad = arena.post(f'/api/rooms/{rid}/messages', {'content': '/loop'})
    assert bad.status_code == 422

    res = arena.post(f'/api/rooms/{rid}/messages', {'content': '/loop Compare 2+2 vs 2*2'})
    assert res.status_code == 202, res.text
    snap = wait_room(arena, rid)
    kinds = [m['kind'] for m in snap['messages']]
    assert kinds.count('synth_draft') == 2
    assert 'synth_r1' in kinds
    assert 'synth_summary' in kinds
    summary = json.loads(next(m['content'] for m in snap['messages'] if m['kind'] == 'synth_summary'))
    assert summary['draft_count'] == 2
    assert {c['slug'] for c in summary['candidates']} == {'alpha', 'beta'}
