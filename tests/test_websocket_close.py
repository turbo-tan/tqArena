"""The browser leaves while an event is on its way: the server writes no error, and the next visitor is served."""
import asyncio
import socket
import threading
import time
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi import WebSocketDisconnect
from starlette.websockets import WebSocket

from conftest import free_port
from tq_arena.auth import WebSocketAccess, until_closed


def left(message):
    raise RuntimeError(f"Unexpected ASGI message '{message['type']}', after sending 'websocket.close'.")


def test_a_send_after_the_end_is_a_disconnect():
    sent = []

    async def go(end):
        async def send(message):
            sent.append(message['type'])
            if end and message['type'] != 'websocket.accept':
                left(message)

        async def receive():
            return {'type': 'websocket.connect'}
        ws = WebSocket({'type': 'websocket'}, receive, until_closed(send))
        await ws.accept()
        if not end:
            await ws.close()
            return await until_closed(send)({'type': 'websocket.close'})
        with pytest.raises(WebSocketDisconnect):
            await ws.send_json({'type': 'message'})
    asyncio.run(go(True))
    asyncio.run(go(False))
    assert sent == ['websocket.accept', 'websocket.send', 'websocket.accept', 'websocket.close', 'websocket.close']


def test_another_error_is_not_hidden():
    async def send(message):
        raise RuntimeError('Something else')
    with pytest.raises(RuntimeError):
        asyncio.run(until_closed(send)({'type': 'websocket.send'}))


def test_a_phone_that_went_to_sleep_leaves_no_error():
    """The real server closes a socket that does not answer its ping, while the route is still sending."""
    seen = []

    async def app(scope, receive, send):
        ws = WebSocket(scope, receive, send)
        await ws.accept()
        try:
            while True:
                await ws.send_json({'type': 'message'})
                await asyncio.sleep(0)
        except Exception as exc:
            seen.append(type(exc))

    port = free_port()
    guarded = WebSocketAccess(app, SimpleNamespace(configured=False, session=lambda token: None))
    server = uvicorn.Server(uvicorn.Config(guarded, port=port, lifespan='off', log_level='error', ws='websockets-sansio', ws_ping_interval=.2, ws_ping_timeout=.2))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(.02)
    ask = (f'GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
           'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n').encode()
    with socket.create_connection(('127.0.0.1', port), timeout=5) as sock:
        sock.sendall(ask)
        end = time.time() + 10
        while not seen and time.time() < end:
            sock.recv(65536)
    server.should_exit = True
    thread.join()
    assert seen == [WebSocketDisconnect]
