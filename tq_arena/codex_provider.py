"""Local Codex app-server connection using its own managed authentication."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import tempfile
import tomllib

from .redact import scrub_subprocess_env


class CodexRPC:
    def __init__(self, process):
        self.process = process
        self.seq = 0

    async def send(self, value):
        self.process.stdin.write((json.dumps(value) + '\n').encode())
        await self.process.stdin.drain()

    async def read(self):
        line = await asyncio.wait_for(self.process.stdout.readline(), 600)
        if not line:
            raise RuntimeError('Codex app-server disconnected; check the local Codex installation and login')
        return json.loads(line)

    async def request(self, method, params):
        self.seq += 1
        seq = self.seq
        await self.send({'id': seq, 'method': method, 'params': params})
        while True:
            message = await self.read()
            if message.get('id') == seq and 'method' not in message:
                if message.get('error'):
                    raise RuntimeError('Codex request failed: ' + str(message['error'].get('message', 'Unknown error')))
                return message.get('result', {})
            if 'id' in message and 'method' in message:
                await self.deny(message)

    async def deny(self, message):
        if message['method'].endswith('/requestApproval'):
            await self.send({'id': message['id'], 'result': {'decision': 'decline'}})
        else:
            await self.send({'id': message['id'], 'error': {'code': -32601, 'message': 'This chat connection does not expose agent tools'}})


@asynccontextmanager
async def app_server(executable=None):
    executable = executable or os.environ.get('TQ_ARENA_CODEX_BIN', 'codex')
    with tempfile.TemporaryDirectory(prefix='tqarena-codex-') as cwd:
        try:
            process = await asyncio.create_subprocess_exec(
                executable, 'app-server', '--listen', 'stdio://',
                cwd=cwd, env=scrub_subprocess_env(), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                limit=8 * 1024 * 1024,
            )
        except FileNotFoundError as exc:
            raise ValueError('Install Codex and sign in on the tqArena computer first') from exc
        try:
            rpc = CodexRPC(process)
            await rpc.request('initialize', {'clientInfo': {'name': 'tqarena', 'version': '0.1.0'}, 'capabilities': {'experimentalApi': True}})
            await rpc.send({'method': 'initialized', 'params': {}})
            yield rpc, cwd
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()


def chat_config():
    # Disable configured integrations without reading or copying any auth file.
    home = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex')))
    try:
        config = tomllib.loads((home / 'config.toml').read_text())
    except FileNotFoundError:
        config = {}
    overrides = {'web_search': 'disabled'}
    for flag in ('shell_tool', 'code_mode', 'code_mode_host', 'apps', 'multi_agent', 'browser_use', 'computer_use', 'view_image', 'image_generation', 'skill_search', 'skill_mcp_dependency_install'):
        overrides['features.' + flag] = False
    for name in config.get('mcp_servers', {}):
        overrides['mcp_servers.' + name + '.enabled'] = False
    for name in config.get('plugins', {}):
        overrides['plugins.' + name + '.enabled'] = False
    return overrides


def turn_input(messages):
    transcript, images = [], []
    for message in messages:
        content = message.get('content') or ''
        if isinstance(content, list):
            text = '\n'.join(p.get('text', '') for p in content if p.get('type') == 'text')
            images.extend({'type': 'image', 'url': p['image_url']['url']} for p in content if p.get('type') == 'image_url')
        else:
            text = content
        transcript.append({'role': message['role'], 'content': text})
    return [{'type': 'text', 'text': 'Continue this conversation and answer the latest user message. Conversation JSON:\n' + json.dumps(transcript)}, *images]


class CodexAdapter:
    def headers(self, engine):
        return {}

    def prepare(self, engine, body):
        if body.get('tools'):
            raise ValueError('The local Codex connection supports chat and images; use an API provider for Arena MCP tools')
        if body.get('chat_template_kwargs') or body.get('thinking_budget') is not None:
            raise ValueError('The Codex connection does not support a thinking on/off override')
        return body

    async def models(self, client, engine):
        async with app_server(engine.get("executable")) as (rpc, _):
            account = await rpc.request('account/read', {'refreshToken': False})
            if not account.get('account'):
                hint = ' (tqArena does not pass a shell OPENAI_API_KEY; sign in with codex login --with-api-key or OAuth)' if os.environ.get('OPENAI_API_KEY') else ''
                raise ValueError('Sign in with codex login on the tqArena computer first' + hint)
            models, cursor = [], None
            for _ in range(20):
                result = await rpc.request('model/list', {'limit': 100, 'cursor': cursor})
                models.extend({'id': m['model'] if 'model' in m else m['id'], 'capabilities': {'vision': 'image' in m.get('inputModalities', []), 'tools': False, 'reasoning': True, 'reasoning_effort': True}} for m in result.get('data', []))
                cursor = result.get('nextCursor')
                if not cursor:
                    break
            return {'data': models}

    async def stream(self, client, engine, body, url):
        self.prepare(engine, body)
        async with app_server(engine.get("executable")) as (rpc, cwd):
            thread = await rpc.request('thread/start', {
                'model': body['model'], 'ephemeral': True, 'cwd': cwd,
                'approvalPolicy': 'never', 'sandbox': 'read-only',
                'baseInstructions': 'You are a conversational assistant. Answer using text only. Do not read files, execute commands, or use agent tools.',
                'config': chat_config(), 'dynamicTools': [], 'environments': [],
            })
            params = {'threadId': thread['thread']['id'], 'input': turn_input(body['messages'])}
            if body.get('reasoning_effort') not in (None, 'auto'):
                params['effort'] = body['reasoning_effort']
            await rpc.request('turn/start', params)
            while True:
                message = await rpc.read()
                method, p = message.get('method'), message.get('params', {})
                if 'id' in message and method:
                    await rpc.deny(message)
                elif method == 'item/agentMessage/delta':
                    yield {'choices': [{'delta': {'content': p['delta']}}]}
                elif method in ('item/reasoning/summaryTextDelta', 'item/reasoning/textDelta'):
                    yield {'choices': [{'delta': {'reasoning_content': p['delta']}}]}
                elif method == 'thread/tokenUsage/updated':
                    usage = p['tokenUsage']['last']
                    yield {'usage': {'prompt_tokens': usage['inputTokens'], 'completion_tokens': usage['outputTokens']}}
                elif method == 'turn/completed':
                    turn = p['turn']
                    if turn.get('status') != 'completed':
                        raise RuntimeError('Codex turn did not complete: ' + str(turn.get('error') or turn.get('status')))
                    yield {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}
                    yield '[DONE]'
                    break
                elif method == 'error' and not p.get('willRetry'):
                    raise RuntimeError('Codex inference failed: ' + str(p.get('message', 'Unknown error')))
