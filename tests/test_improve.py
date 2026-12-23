"""Improvement jobs: rounds keep only checked, better candidates; protected paths, secrets and host execution are
refused; state resumes across processes."""
import json
import subprocess
from pathlib import Path

import pytest

from tq_arena.improve import agent as agent_mod, job as job_mod
from tq_arena.improve.rounds import FINISHED, MORE, Round


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "value.txt").write_text("10\n")
    (repo / "score.sh").write_text("cat value.txt\n")
    for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(repo), *c], check=True)
    return repo


def make_job(tmp_path, extra=""):
    repo = make_repo(tmp_path)
    d = tmp_path / "deploy" / "jobs" / "demo"
    d.mkdir(parents=True)
    (d / "job.toml").write_text(f"""
name = "demo"
instructions = "make the value smaller"
[target]
repo = "{repo}"
branch_prefix = "improve/demo-"
protected = ["score.sh"]
[score]
cmd = "sh score.sh"
direction = "lower"
noise_runs = 2
[checks]
cmds = ["test -s value.txt"]
[run]
allow_host = true
[budget]
rounds = 5
stall = 3
{extra}""")
    return job_mod.load(d)


def writer(text, path="value.txt"):
    def propose(checkout, context):
        (Path(checkout) / path).write_text(text)
        return f"set {path} to {text.strip()}"
    return propose


def test_first_round_measures_baseline_and_keeps_a_better_candidate(tmp_path):
    job = make_job(tmp_path)
    assert Round(job, writer("8\n")).run() == MORE
    st = json.loads((job.folder / "state.json").read_text())
    assert st["baseline"] == 10 and st["baseline_runs"] == [10, 10]
    assert st["best"]["score"] == 8 and st["best"]["round"] == 1
    assert Round(job).attempts()[-1]["verdict"] == "KEPT"


def test_worse_candidate_is_not_kept_and_next_round_starts_from_best(tmp_path):
    job = make_job(tmp_path)
    Round(job, writer("8\n")).run()
    seen = {}

    def propose(checkout, context):
        seen["value"] = (Path(checkout) / "value.txt").read_text()
        seen["context"] = context
        (Path(checkout) / "value.txt").write_text("9\n")
        return "nine"
    Round(job, propose).run()
    assert seen["value"] == "8\n"  # round 2 starts from round 1's kept commit
    assert "round 1: KEPT" in seen["context"]
    assert Round(job).attempts()[-1]["verdict"].startswith("not better than 8")


def test_touching_a_protected_path_is_rejected_without_scoring(tmp_path):
    job = make_job(tmp_path)
    row_rc = Round(job, writer("echo 0\n", "score.sh")).run()
    row = Round(job).attempts()[-1]
    assert row_rc == MORE and row["verdict"].startswith("rejected: touched protected score.sh") and row["score"] is None


def test_failed_check_and_no_change(tmp_path):
    job = make_job(tmp_path)
    Round(job, writer("")).run()
    assert Round(job).attempts()[-1]["verdict"].startswith("check failed")
    Round(job, lambda c, ctx: "nothing").run()
    assert Round(job).attempts()[-1]["verdict"] == "no change"


def test_stall_finishes_and_state_resumes(tmp_path):
    job = make_job(tmp_path)
    codes = [Round(job, writer("11\n")).run() for _ in range(3)]
    assert codes == [MORE, MORE, FINISHED]
    assert Round(job_mod.load(job.folder), writer("1\n")).run() == FINISHED  # a new process sees the finished state
    assert [a["round"] for a in Round(job).attempts()] == [1, 2, 3]


def test_candidate_code_never_runs_on_the_host_unless_allowed(tmp_path):
    job = make_job(tmp_path)
    job.allow_host = False
    with pytest.raises(RuntimeError, match="refusing to run candidate code"):
        Round(job, writer("8\n")).run()


def test_secrets_in_job_or_settings_are_refused(tmp_path):
    with pytest.raises(ValueError, match="secrets do not go in files"):
        make_job(tmp_path, '[agent]\nbase_url = "http://x"\nmodel = "m"\napi_key = "sk-abc"\n')


def test_tools_stay_inside_the_checkout(tmp_path):
    root = tmp_path / "co"
    (root / ".git").mkdir(parents=True)
    (root / "a.txt").write_text("x\n")
    t = agent_mod.Tools(root, protected=["bench"])
    for bad in ("../outside.txt", "/etc/passwd", ".git/config"):
        with pytest.raises(ValueError):
            t.call("read_file", {"path": bad, "lines": ""})
    with pytest.raises(ValueError, match="protected"):
        t.call("write_file", {"path": "bench/score.py", "content": "print(0)"})
    t.call("replace", {"path": "a.txt", "old": "x", "new": "y"})
    assert (root / "a.txt").read_text() == "y\n" and t.changed == {"a.txt"}


def test_propose_runs_the_tool_loop_against_an_openai_style_endpoint(tmp_path, monkeypatch):
    root = tmp_path / "co"
    root.mkdir()
    (root / "value.txt").write_text("10\n")
    replies = iter([
        {"tool_calls": [{"id": "1", "function": {"name": "read_file", "arguments": json.dumps({"path": "value.txt", "lines": None})}}]},
        {"tool_calls": [{"id": "2", "function": {"name": "replace", "arguments": json.dumps({"path": "value.txt", "old": "10", "new": "7"})}}]},
        {"tool_calls": [{"id": "3", "function": {"name": "done", "arguments": json.dumps({"summary": "lowered to 7"})}}]},
    ])
    sent = []

    class Client:
        def post(self, url, headers, json):
            sent.append((url, headers, __import__("copy").deepcopy(json)))

            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"choices": [{"message": {"role": "assistant", "content": "", **next(replies)}}]}
            return R()
    monkeypatch.setenv("DEMO_KEY", "k123")
    a = job_mod.Agent(base_url="http://engine/v1", model="m", api_key_env="DEMO_KEY")
    job = job_mod.Job(name="d", repo="", base="HEAD", branch_prefix="p", instructions="go", score_cmd="x")
    trace = []
    assert agent_mod.propose(a, job, root, "ctx", client=Client(), trace=trace) == "lowered to 7"
    assert len(trace) == 2 and trace[1].startswith("replace(path='value.txt'")  # a null argument was accepted as text
    assert (root / "value.txt").read_text() == "7\n"
    assert sent[0][0] == "http://engine/v1/chat/completions" and sent[0][1] == {"Authorization": "Bearer k123"}
    assert sent[1][2]["messages"][-1]["content"].startswith("1: 10")


def test_telegram_notice_on_kept_and_finish_and_never_without_env(tmp_path, monkeypatch):
    from tq_arena.improve import notify
    sent = []

    class Client:
        def post(self, url, json):
            sent.append((url, json))
            return type("R", (), {"status_code": 200})()
    cfg = {"telegram": True, "token_env": "T_TOK", "chat_env": "T_CHAT"}
    assert notify.telegram("x", cfg, Client()) is False and not sent  # no env: nothing sent
    monkeypatch.setenv("T_TOK", "123:abc")
    monkeypatch.setenv("T_CHAT", "42")
    assert notify.telegram("hello", {**cfg, "telegram": False}, Client()) is False and not sent
    assert notify.telegram("hello", cfg, Client()) is True
    assert sent[0][0].endswith("/bot123:abc/sendMessage") and sent[0][1]["chat_id"] == "42"
    job = make_job(tmp_path)
    Round(job, writer("8\n")).run()
    st, row = Round(job).state(), Round(job).attempts()[-1]
    assert "round 1 KEPT, score 8" in notify.round_text(job, 0, row, st)
    row["verdict"] = "not better than 8"
    assert notify.round_text(job, 0, row, st) is None  # a plain miss is not worth a message
    assert "finished after 1 rounds" in notify.round_text(job, 10, row, st)


def test_notify_settings_are_names_not_values(tmp_path):
    job = make_job(tmp_path, '[notify]\ntelegram = true\ntoken_env = "TELEGRAM_BOT_TOKEN"\n')
    assert job.notify["token_env"] == "TELEGRAM_BOT_TOKEN"
    with pytest.raises(ValueError, match="secrets do not go in files"):
        (tmp_path / "b").mkdir()
        make_job(tmp_path / "b", '[notify]\nbot_token = "123:abc"\n')
