import pytest

from tq_arena.agent_tools import allowed_engine


@pytest.mark.parametrize("kind,url,model,accepted", [
    ("tqllm", "http://localhost:8086/v1", "loaded", True),
    ("tqllm", "http://192.168.10.20:8086/v1", "loaded", True),
    ("openai", "http://10.1.2.3:18900/v1", "auto-local", True),
    ("openai", "http://10.1.2.3:18900/v1", "paid-model", False),
    ("openai", "http://10.1.2.4:18900/v1", "auto-local", False),
    ("tqllm", "https://api.openai.com/v1", "auto", False),
    ("anthropic", "http://127.0.0.1:8086/v1", "auto", False),
])
def test_worker_endpoint_policy(monkeypatch, kind, url, model, accepted):
    monkeypatch.delenv("TQ_ARENA_TEST_MODE", raising=False)
    monkeypatch.setenv("TQ_ARENA_ROUTER", "http://10.1.2.3:18900/v1")
    assert allowed_engine({"kind": kind, "base_url": url}, model) is accepted
