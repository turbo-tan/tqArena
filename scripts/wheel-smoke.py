"""Build/install the wheel in a disposable environment and serve its bundled UI."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import urllib.request
import zipfile

parser = argparse.ArgumentParser()
parser.add_argument('--uv', default='uv')
args = parser.parse_args()
root = Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory(prefix='arena-wheel-') as directory:
    temp = Path(directory)
    subprocess.run([args.uv, 'build', '--wheel', '--out-dir', str(temp/'dist')], cwd=root, check=True)
    wheel = next((temp/'dist').glob('*.whl'))
    with zipfile.ZipFile(wheel) as archive:
        assert 'tq_arena/static/index.html' in archive.namelist()
        assert not any(name.startswith('tq_arena/benchmarks/') for name in archive.namelist())
        assert 'tq_arena/provider_bridge.py' in archive.namelist()
        assert 'tq_arena/provider.py' in archive.namelist()
        assert 'tq_arena/connectors.py' in archive.namelist()
        assert 'tq_arena/plugins/opencode/tq-arena.ts' in archive.namelist()
        assert not any(name.startswith(('tests/', 'data/', 'bin/')) for name in archive.namelist())
    subprocess.run([args.uv, 'venv', '--python', '3.12', str(temp/'venv')], check=True)
    python = temp/'venv/bin/python'
    constraints = temp/'constraints.txt'
    subprocess.run([args.uv, 'export', '--locked', '--no-dev', '--no-emit-project', '--no-hashes', '--output-file', str(constraints)], cwd=root, check=True, stdout=subprocess.DEVNULL)
    subprocess.run([args.uv, 'pip', 'install', '--python', str(python), '--constraint', str(constraints), str(wheel)], check=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port = sock.getsockname()[1]
    env = dict(os.environ, TQ_ARENA_DATA_DIR=str(temp/'data'))
    env.pop('PYTHONPATH',None);env.pop('TQ_ARENA_TEST_MODE',None)
    process = subprocess.Popen([str(python),'-m','tq_arena.server','--port',str(port)],cwd=temp,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            try:
                html=urllib.request.urlopen(f'http://127.0.0.1:{port}/',timeout=.5).read().decode()
                assert 'roomView' in html and 'arenaAuthReady' in html
                break
            except OSError:time.sleep(.1)
        else:raise RuntimeError('Installed wheel failed to serve its UI')
        print(json.dumps({'installed_wheel_ui':True,'packaged_bridge':True,'wheel':wheel.name}))
    finally:
        process.terminate()
        try:process.wait(timeout=8)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
