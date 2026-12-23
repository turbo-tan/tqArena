"""Read-only host diagnostics for a local inference server (stdio MCP).

Safety model: every tool runs a fixed argv (no shell, no model-supplied commands, paths or URLs), with a timeout and
an output cap. The server URL, pid file and log file come from this program's own arguments, which only the Arena
owner sets in Tool settings; the URL must be loopback. Process listings show the executable name only, never full
command lines or environments, and log lines are redacted for key/token/password values. Nothing writes, signals
or starts a process.

    python plugins/mcp/host_diag.py --url http://127.0.0.1:8090 --pid-file ~/tqllm-bench/serve/tqserve.pid \
        --log ~/tqllm-bench/serve/tqserve.log
"""
import argparse, json, os, platform, re, subprocess, urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from mcp.server.mcpserver import MCPServer

CAP = 20000
SECRET = re.compile(r'(?i)((?:api[_-]?key|token|secret|password|authorization)\s*[=:]\s*)\S+')

ap = argparse.ArgumentParser()
ap.add_argument('--url', default='http://127.0.0.1:8090')
ap.add_argument('--pid-file', default='')
ap.add_argument('--log', default='')
opts = ap.parse_args()
if urlsplit(opts.url).hostname not in ('127.0.0.1', 'localhost', '::1'):
    raise SystemExit('host_diag: --url must be a loopback address')
PID_FILE = Path(opts.pid_file).expanduser() if opts.pid_file else None
LOG = Path(opts.log).expanduser() if opts.log else None
MAC = platform.system() == 'Darwin'

server = MCPServer('Host diagnostics (read only)', log_level='ERROR')


def _run(argv, timeout=5):
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        text = out.stdout if out.returncode == 0 else f'(exit {out.returncode}) {out.stderr.strip()}'
    except (OSError, subprocess.TimeoutExpired) as exc:
        text = f'({type(exc).__name__})'
    return text[:CAP]


def _get(path):
    try:
        with urllib.request.urlopen(opts.url.rstrip('/') + path, timeout=3) as r:
            return r.read(CAP).decode('utf-8', 'replace')
    except Exception as exc:
        return f'(unreachable: {type(exc).__name__})'


def _pid():
    try:
        pid = int(PID_FILE.read_text().strip()) if PID_FILE else 0
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, AttributeError):
        return 0


@server.tool()
def server_status() -> str:
    """Health, served models and the server process's memory (RSS, and macOS physical footprint incl. GPU buffers)."""
    pid = _pid()
    parts = {'health': _get('/health'), 'models': _get('/v1/models'), 'pid': pid or 'not running (no live pid file)'}
    if pid:
        parts['process'] = _run(['ps', '-o', 'pid=,rss=,vsz=,pcpu=,etime=,comm=', '-p', str(pid)]).strip()
        parts['process_columns'] = 'pid rss_kb vsz_kb cpu% elapsed exe'
        if MAC:
            parts['footprint'] = _run(['footprint', '-p', str(pid)], timeout=15)[-4000:]
    return json.dumps(parts, indent=1)


@server.tool()
def system_memory() -> str:
    """Total, free and swap memory and memory pressure of this machine."""
    if MAC:
        return '\n'.join([_run(['sysctl', 'hw.memsize', 'vm.swapusage']), _run(['vm_stat']),
                          _run(['memory_pressure', '-Q'])])
    return _run(['cat', '/proc/meminfo'])[:3000] + _run(['free', '-m'])


@server.tool()
def gpu_status() -> str:
    """GPU utilisation and GPU memory in use (macOS IOAccelerator statistics; nvidia-smi on Linux if present)."""
    if not MAC:
        return _run(['nvidia-smi', '--query-gpu=name,utilization.gpu,memory.used,memory.total', '--format=csv'])
    text = _run(['ioreg', '-r', '-d', '1', '-w', '0', '-c', 'IOAccelerator'])
    keep = re.findall(r'"(Device Utilization %|Renderer Utilization %|Tiler Utilization %|In use system memory|'
                      r'Alloc system memory|In use system memory \(driver\))"=(\d+)', text)
    return json.dumps({k: int(v) for k, v in keep}, indent=1) if keep else text[:3000]


@server.tool()
def top_processes(limit: int = 10, sort_by: str = 'memory') -> str:
    """Largest processes by memory or cpu: pid, rss_kb, cpu%, executable name (no command lines). limit 1-25."""
    limit = max(1, min(int(limit), 25))
    key = {'memory': 1, 'cpu': 2}.get(sort_by)
    if key is None:
        raise ValueError('sort_by must be memory or cpu')
    rows = []
    for line in _run(['ps', '-axo', 'pid=,rss=,pcpu=,comm=']).splitlines():
        f = line.split(None, 3)
        if len(f) == 4:
            rows.append((int(f[0]), int(f[1]), float(f[2]), os.path.basename(f[3])))
    rows.sort(key=lambda r: r[key], reverse=True)
    return 'pid rss_kb cpu% exe\n' + '\n'.join(f'{a} {b} {c} {d}' for a, b, c, d in rows[:limit])


@server.tool()
def server_log_tail(lines: int = 100) -> str:
    """The last lines (1-300) of the configured server log, with key/token/password values redacted."""
    if not LOG or not LOG.is_file():
        return '(no log configured)'
    lines = max(1, min(int(lines), 300))
    with LOG.open('rb') as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 256 * 1024))
        tail = f.read().decode('utf-8', 'replace').splitlines()[-lines:]
    return SECRET.sub(r'\1[redacted]', '\n'.join(tail))[-CAP:]


@server.tool()
def disk_usage() -> str:
    """Free space of the home volume."""
    return _run(['df', '-h', str(Path.home())])


if __name__ == '__main__':
    server.run()
