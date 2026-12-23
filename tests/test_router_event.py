import asyncio

import httpx

from tq_arena import server

SSE = b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'


def chunks(headers):
    async def collect():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, content=SSE))
        async with httpx.AsyncClient(transport=transport) as client:
            eng = {'id': 'router', 'base_url': 'http://router.test/v1'}
            return [c async for c in server._engine_chunks(client, eng, {'stream': True})]
    return asyncio.run(collect())


def test_fleet_router_headers_become_a_router_chunk_first():
    got = chunks({'X-Router-Model': 'qwen-27b', 'X-Router-Expert': 'code'})
    assert got[0] == {'_router': {'model': 'qwen-27b', 'expert': 'code'}}
    assert got[-1] == '[DONE]'


def test_plain_engine_has_no_router_chunk():
    assert not any('_router' in c for c in chunks({}) if isinstance(c, dict))
