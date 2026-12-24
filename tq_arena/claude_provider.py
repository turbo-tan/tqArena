"""Fresh text-only Claude CLI conversations using its managed login.

Rules of the connection: the Claude Code program is started as it was installed, the person signs in there and not in
tqArena, tqArena never reads or stores that login, and only the owner of this tqArena uses it (ClaudeAdapter.check)."""
import asyncio
import json
import os
import tempfile

from .team import CURRENT


def chunk(delta):
    return {"choices": [{"delta": delta}]}


def text_messages(messages):
    """The conversation as text. A picture would arrive as a wall of letters, so it is refused."""
    out = []
    for m in messages:
        content = m.get('content') or ''
        if isinstance(content, list):
            if any(p.get('type') != 'text' for p in content):
                raise ValueError('The Claude program connection takes text only; remove the picture')
            content = '\n'.join(p.get('text', '') for p in content)
        out.append({'role': m['role'], 'content': content})
    return out


def own_login():
    """The environment without API keys: a key would be used before the login and billed per token."""
    return {k: v for k, v in os.environ.items() if k not in ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN')}


class ClaudeAdapter:
    # The date of the warning that a person accepts when connecting. A new date asks everybody again.
    WARNING = '2026-12-24'
    MODELS = ('sonnet', 'opus', 'haiku', 'fable')  # names the program itself resolves to its newest version

    @staticmethod
    def executable():
        return os.environ.get('TQ_ARENA_CLAUDE_BIN', 'claude')

    @classmethod
    def check(cls, engine):
        if (engine.get('risk_accepted') or {}).get('warning') != cls.WARNING:
            raise ValueError('Read and accept the warning about your Claude account first: Settings > Connections > Edit. '
                             'Or connect Claude with an API key')
        actor = CURRENT.get()
        if actor and actor.role != 'owner':
            raise ValueError('Claude runs on the personal plan of the owner, so only the owner can use this connection')

    async def models(self, engine):
        self.check(engine)
        try:
            process = await asyncio.create_subprocess_exec(
                self.executable(), 'auth', 'status', env=own_login(), stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except OSError as exc:
            raise ValueError('Claude Code is not installed on the computer with tqArena') from exc
        try:
            out, _ = await asyncio.wait_for(process.communicate(), 15)
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.wait()
            raise ValueError('Claude Code did not answer; try again') from exc
        try:
            signed_in = json.loads(out).get('loggedIn') is True
        except (ValueError, AttributeError):
            signed_in = False
        if not signed_in:
            raise ValueError('Run claude auth login on the computer with tqArena first; it opens your browser to sign in')
        return {'data': [{'id': m, 'capabilities': {'vision': False, 'tools': False}} for m in self.MODELS]}

    def stream(self, engine, body):
        self.check(engine)
        return claude_stream({**body, 'messages': text_messages(body['messages'])}, self.executable(), own_login())


async def claude_stream(body, executable="claude", env=None):
    if any(k in body for k in ('temperature', 'top_p', 'top_k', 'seed', 'chat_template_kwargs', 'thinking_budget')):
        raise ValueError('Claude CLI does not support these sampling/thinking overrides')
    if body.get('tools'):
        raise ValueError('This Claude chat connection does not expose tools')
    prompt = 'Answer the latest user message in this conversation JSON:\n' + json.dumps(body['messages'])
    env = dict(os.environ if env is None else env)
    env.pop('CLAUDECODE', None)
    env['CLAUDE_CODE_SKIP_PROMPT_HISTORY'] = '1'
    env['CLAUDE_CODE_MAX_OUTPUT_TOKENS'] = str(body.get('max_tokens', 2048))
    with tempfile.TemporaryDirectory(prefix='arena-claude-chat-') as cwd:
        process = await asyncio.create_subprocess_exec(
            executable,
            '--print', '--model', body['model'], '--output-format', 'stream-json',
            '--verbose', '--include-partial-messages', '--no-session-persistence',
            '--tools', '', '--disable-slash-commands', '--strict-mcp-config',
            '--mcp-config', '{"mcpServers":{}}', '--setting-sources', '',
            '--settings', '{"disableAllHooks":true,"enabledPlugins":{}}',
            '--system-prompt', 'You are a conversational assistant. Reply with text. Do not use tools.',
            '--max-turns', '1',
            cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=8 * 1024 * 1024,
        )
        try:
            process.stdin.write(prompt.encode())
            await process.stdin.drain()
            process.stdin.close()
            completed = False
            while line := await asyncio.wait_for(process.stdout.readline(), 180):
                value = json.loads(line)
                if value.get('type') == 'stream_event':
                    event = value['event']
                    if event.get('type') == 'content_block_delta':
                        delta = event['delta']
                        if delta['type'] == 'text_delta':
                            yield chunk({'content': delta['text']})
                        elif delta['type'] == 'thinking_delta':
                            yield chunk({'reasoning_content': delta['thinking']})
                elif value.get('type') == 'result':
                    if value.get('is_error'):
                        raise ValueError('Claude request did not complete successfully')
                    usage = value.get('usage', {})
                    yield {'usage': {
                        'prompt_tokens': sum(usage.get(k, 0) for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')),
                        'completion_tokens': usage.get('output_tokens', 0),
                    }, 'choices': [{'delta': {}, 'finish_reason': 'stop'}]}
                    completed = True
            await process.wait()
            if not completed or process.returncode:
                raise ValueError('Claude exited without a completed reply; check its login and model access')
            yield '[DONE]'
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
