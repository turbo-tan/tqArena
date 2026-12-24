"""The start options that need no running server, and one real start over https."""
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request

import pytest

from tq_arena.startup import tls_options
from test_engine import free_port


def refuse(message):
    raise SystemExit(message)


def test_https_needs_both_files(tmp_path):
    here = tmp_path / 'a.pem'
    here.write_text('x')
    assert tls_options(None, None, refuse) == {}
    with pytest.raises(SystemExit, match='belong together'):
        tls_options(str(here), None, refuse)
    with pytest.raises(SystemExit, match='No such file'):
        tls_options(str(here), str(tmp_path / 'missing.pem'), refuse)
    assert tls_options(str(here), str(here), refuse) == {'ssl_certfile': str(here), 'ssl_keyfile': str(here)}


@pytest.mark.skipif(not shutil.which('openssl'), reason='needs openssl for a certificate')
def test_arena_serves_https_itself(tmp_path):
    cert, key, port = tmp_path / 'c.pem', tmp_path / 'k.pem', free_port()
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=127.0.0.1',
                    '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', key, '-out', cert], check=True, capture_output=True)
    server = subprocess.Popen([sys.executable, '-m', 'tq_arena.server', '--port', str(port), '--tls-cert', cert, '--tls-key', key],
                              env={**os.environ, 'TQ_ARENA_DATA_DIR': str(tmp_path / 'data')},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        trust = ssl.create_default_context(cafile=str(cert))
        for _ in range(150):
            try:
                with urllib.request.urlopen(f'https://127.0.0.1:{port}/api/health', context=trust, timeout=2) as answer:
                    assert answer.status == 200
                    return
            except OSError:
                assert server.poll() is None
                time.sleep(.2)
        pytest.fail('no answer over https')
    finally:
        server.terminate()
        server.wait(20)


def test_the_command_finds_the_server_on_any_port(tmp_path):
    import socket

    from tq_arena.startup import remember, running
    assert running(tmp_path) is None
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        remember(tmp_path, "0.0.0.0", port)
        assert running(tmp_path) == f"http://127.0.0.1:{port}"
        remember(tmp_path, "127.0.0.1", port, tls=True)
        assert running(tmp_path) == f"https://127.0.0.1:{port}"
    assert running(tmp_path) is None  # it has ended


def test_the_command_has_its_name_and_the_first_one():
    from importlib.metadata import entry_points
    names = {e.name for e in entry_points(group="console_scripts") if e.value == "tq_arena.server:main"}
    assert names == {"tqarena", "tq-arena"}
