"""Fresh text-only Claude CLI conversations using its managed login."""
import asyncio
import json
import os
import tempfile


def chunk(delta):
    return {"choices": [{"delta": delta}]}


async def claude_stream(body, executable="claude"):
    if any(k in body for k in ('temperature', 'top_p', 'top_k', 'seed', 'chat_template_kwargs', 'thinking_budget')):
        raise ValueError('Claude CLI does not support these sampling/thinking overrides')
    if body.get('tools'):
        raise ValueError('This Claude chat connection does not expose tools')
    prompt = 'Answer the latest user message in this conversation JSON:\n' + json.dumps(body['messages'])
    env = dict(os.environ)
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
