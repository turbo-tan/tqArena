"""Loopback provider bridge with external credentials and bounded fresh chats."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .claude_provider import claude_stream
from .codex_provider import CodexAdapter
from .credentials import resolve, validate_ref


def read_config(path):
    value = json.loads(Path(path).expanduser().read_text())
    if not isinstance(value, dict) or set(value) - {'providers', 'auth', 'timeout_seconds'}:
        raise ValueError('Invalid bridge configuration')
    providers = value.get('providers')
    if not isinstance(providers, dict) or not 1 <= len(providers) <= 16:
        raise ValueError('Configure 1..16 providers')
    validate_ref(value.get('auth'))
    timeout = value.get('timeout_seconds', 180)
    if type(timeout) is not int or not 5 <= timeout <= 600:
        raise ValueError('Bridge timeout must be 5..600 seconds')
    for name, provider in providers.items():
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}', name) or not isinstance(provider, dict):
            raise ValueError('Invalid bridge provider')
        if set(provider) - {'kind', 'models', 'base_url', 'api_key_ref', 'executable', 'drop_params'}:
            raise ValueError('Unknown provider setting')
        if provider.get('kind') not in ('claude-cli', 'codex', 'openai'):
            raise ValueError('Unsupported bridge protocol')
        models = provider.get('models')
        if not isinstance(models, list) or not 1 <= len(models) <= 100 or any(not isinstance(m, str) or not m or len(m) > 300 for m in models):
            raise ValueError('Provider needs explicit model IDs')
        if 'executable' in provider and (not isinstance(provider['executable'], str) or not provider['executable']):
            raise ValueError('Executable must be a path or command name')
        if 'api_key_ref' in provider:
            validate_ref(provider['api_key_ref'])
        if provider['kind'] == 'openai':
            url = urlsplit(provider.get('base_url', ''))
            safe_transport = url.scheme == 'https' or (url.scheme == 'http' and url.hostname in ('127.0.0.1', '::1', 'localhost'))
            if not safe_transport or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError('Upstream provider must use HTTPS or loopback HTTP without URL credentials')
        drops = provider.get('drop_params', [])
        if not isinstance(drops, list) or any(k not in ('top_k', 'thinking_budget', 'chat_template_kwargs', 'reasoning_effort', 'temperature', 'top_p', 'seed') for k in drops):
            raise ValueError('Invalid parameter override list')
    return value


async def openai_stream(body, provider):
    headers = {'Authorization': 'Bearer ' + resolve(provider['api_key_ref'])} if provider.get('api_key_ref') else {}
    body = dict(body)
    for key in provider.get('drop_params', []):
        body.pop(key, None)
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=15)) as client:
        async with client.stream('POST', provider['base_url'].rstrip('/') + '/chat/completions', json=body, headers=headers) as response:
            if response.status_code != 200:
                raise ValueError('Upstream provider returned HTTP ' + str(response.status_code))
            pending = []
            async for line in response.aiter_lines():
                if line.startswith('data:'):
                    pending.append(line[5:].strip())
                elif not line and pending:
                    data = '\n'.join(pending)
                    pending.clear()
                    if data == '[DONE]':
                        yield data
                        return
                    event = json.loads(data)
                    if event.get('error'):
                        raise ValueError('Upstream provider reported a stream error')
                    yield event
            if pending == ['[DONE]']:
                yield '[DONE]'
                return
            raise ValueError('Upstream stream ended before completion')


def create_app(config):
    locks = {name: asyncio.Lock() for name in config['providers']}
    pending = {name: 0 for name in config['providers']}
    active = set()

    @asynccontextmanager
    async def lifespan(app):
        if len(resolve(config['auth'])) < 32:
            raise ValueError('Bridge authentication token must contain at least 32 characters')
        yield
        for task in list(active):
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)

    app = FastAPI(lifespan=lifespan)

    @app.middleware('http')
    async def authenticate(request, call_next):
        if request.url.path != '/health':
            supplied = request.headers.get('authorization', '').encode()
            if not hmac.compare_digest(supplied, ('Bearer ' + resolve(config['auth'])).encode()):
                return JSONResponse({'detail': 'Authentication required'}, status_code=401)
        return await call_next(request)

    @app.get('/health')
    async def health():
        return {'status': 'ok'}

    @app.get('/{name}/v1/models')
    async def models(name: str):
        if name not in config['providers']:
            raise HTTPException(404, 'Unknown provider')
        return {'data': [{'id': model} for model in config['providers'][name]['models']]}

    @app.post('/{name}/v1/chat/completions')
    async def chat(name: str, request: Request):
        provider = config['providers'].get(name)
        if provider is None:
            raise HTTPException(404, 'Unknown provider')
        raw = bytearray()
        async for data in request.stream():
            raw.extend(data)
            if len(raw) > 1048576:
                raise HTTPException(413, 'Conversation is too large for the bridge')
        try:
            body = json.loads(raw)
            if not isinstance(body, dict) or body.get('stream') is not True or body.get('model') not in provider['models']:
                raise ValueError('Choose an advertised model and streaming mode')
            messages = body.get('messages')
            if not isinstance(messages, list) or not messages or len(messages) > 2000 or any(not isinstance(m, dict) or m.get('role') not in ('system', 'user', 'assistant') or not isinstance(m.get('content'), str) for m in messages):
                raise ValueError('Expected a text conversation')
            if body.get('tools'):
                raise ValueError('These fresh chat connections do not expose tools')
            if type(body.get('max_tokens', 2048)) is not int or not 1 <= body.get('max_tokens', 2048) <= 16000:
                raise ValueError('Invalid output budget')
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if pending[name] >= 8:
            raise HTTPException(429, 'Provider is busy; retry later')
        pending[name] += 1

        async def generate():
            task = asyncio.current_task()
            active.add(task)
            try:
                async with asyncio.timeout(config.get('timeout_seconds', 180)), locks[name]:
                    if provider['kind'] == 'codex':
                        stream = CodexAdapter().stream(None, provider, body, '')
                    elif provider['kind'] == 'claude-cli':
                        stream = claude_stream(body, provider.get('executable', 'claude'))
                    else:
                        stream = openai_stream(body, provider)
                    size = 0
                    try:
                        async for value in stream:
                            if isinstance(value, dict):
                                for choice in value.get('choices', []):
                                    size += len(json.dumps(choice.get('delta', {})))
                                if size > 1048576:
                                    raise ValueError('Provider output exceeded the bridge size limit')
                            yield 'data: ' + (value if isinstance(value, str) else json.dumps(value)) + '\n\n'
                    finally:
                        await stream.aclose()
            except Exception as exc:
                message = str(exc) if isinstance(exc, ValueError) else 'Provider request failed (' + type(exc).__name__ + ')'
                yield 'data: ' + json.dumps({'error': {'message': message}}) + '\n\n'
            finally:
                active.discard(task)

        class BridgeResponse(StreamingResponse):
            async def __call__(self, scope, receive, send):
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    pending[name] -= 1
                    await self.body_iterator.aclose()

        return BridgeResponse(generate(), media_type='text/event-stream', headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=os.environ.get('TQ_ARENA_BRIDGE_CONFIG'))
    parser.add_argument('--port', type=int, default=17863)
    args = parser.parse_args()
    if not args.config:
        parser.error('Set --config to an owner-controlled bridge configuration file')
    app = create_app(read_config(args.config))
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=args.port, timeout_graceful_shutdown=10)


if __name__ == '__main__':
    main()
