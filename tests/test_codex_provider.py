import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from tq_arena import codex_provider
from tq_arena.codex_provider import CodexAdapter, turn_input


def test_local_codex_preserves_conversation_images_and_rejects_tools():
    messages = [{'role': 'system', 'content': 'System instruction'}, {'role': 'user', 'content': [{'type': 'text', 'text': 'Inspect photo'}, {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}]}, {'role': 'assistant', 'content': 'Earlier answer'}]
    value = turn_input(messages)
    assert 'System instruction' in value[0]['text'] and 'Earlier answer' in value[0]['text']
    assert value[1] == {'type': 'image', 'url': 'data:image/png;base64,AAAA'}
    adapter = CodexAdapter()
    with pytest.raises(ValueError, match='MCP'):
        adapter.prepare({}, {'tools': [{'function': {'name': 'web_search'}}]})
    with pytest.raises(ValueError, match='thinking'):
        adapter.prepare({}, {'chat_template_kwargs': {'enable_thinking': False}})


def test_codex_protocol_stream_usage_and_cleanup(monkeypatch):
    calls, closed = [], []
    class RPC:
        async def request(self, method, params):
            calls.append((method, params))
            return {'thread': {'id': 't1'}}
        async def read(self):
            return next(events)
        async def deny(self, message):
            calls.append(('denied', message))
    events = iter([
        {'id': 9, 'method': 'item/commandExecution/requestApproval', 'params': {}},
        {'method': 'item/agentMessage/delta', 'params': {'delta': '42'}},
        {'method': 'thread/tokenUsage/updated', 'params': {'tokenUsage': {'last': {'inputTokens': 20, 'outputTokens': 2}}}},
        {'method': 'turn/completed', 'params': {'turn': {'status': 'completed'}}},
    ])
    @asynccontextmanager
    async def server(executable=None):
        try:
            yield RPC(), '/tmp/isolated'
        finally:
            closed.append(True)
    monkeypatch.setattr(codex_provider, 'app_server', server)
    monkeypatch.setattr(codex_provider, 'chat_config', lambda: {'features.shell_tool': False})
    async def run():
        return [x async for x in CodexAdapter().stream(None, {}, {'model': 'catalog-model', 'messages': [{'role': 'user', 'content': '6*7'}]}, '')]
    chunks = asyncio.run(run())
    assert chunks[0]['choices'][0]['delta']['content'] == '42'
    assert chunks[1]['usage']['completion_tokens'] == 2
    assert chunks[-1] == '[DONE]' and closed
    assert calls[0][1]['ephemeral'] and calls[0][1]['sandbox'] == 'read-only'
    assert any(m == 'denied' for m, _ in calls)


def test_codex_config_disables_existing_integrations_without_auth_copy(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    (tmp_path / 'config.toml').write_text('[mcp_servers.private]\ncommand="secret-path"\n[plugins.private]\nenabled=true\n')
    (tmp_path / 'auth.json').write_text('DO NOT READ')
    config = codex_provider.chat_config()
    assert config['mcp_servers.private.enabled'] is False
    assert config['plugins.private.enabled'] is False
    assert 'secret-path' not in json.dumps(config)
    assert (tmp_path / 'auth.json').read_text() == 'DO NOT READ'
