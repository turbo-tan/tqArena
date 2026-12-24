import importlib.util
import json
import re
import subprocess

import pytest

from conftest import ROOT


def load(monkeypatch, path):
    monkeypatch.setenv('MACHINE_INFO_FILE', str(path))
    spec = importlib.util.spec_from_file_location('machine_info_under_test', ROOT / 'tools/machine_info_mcp.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fleet_comes_from_a_file_outside_the_repo(monkeypatch, tmp_path):
    empty = load(monkeypatch, tmp_path / 'missing.json')
    assert empty.MACHINES == {} and 'No machines listed' in empty.list_machines()
    f = tmp_path / 'fleet.json'
    f.write_text(json.dumps({'gpu-box': {'host': '192.0.2.20', 'role': 'GPU server'}, 'desk': {'host': '192.0.2.10', 'role': 'this host', 'local': True}}))
    mod = load(monkeypatch, f)
    assert mod.MACHINES == {'gpu-box': ('192.0.2.20', 'GPU server'), 'desk': ('192.0.2.10', 'this host')} and mod.LOCAL == {'192.0.2.10'}
    assert 'gpu-box: 192.0.2.20 - GPU server' in mod.list_machines()


def test_no_tracked_text_names_a_private_place():
    """The repository is public: no home folder, private repository or machine of the people who write it."""
    listed = subprocess.run(['git', '-C', str(ROOT), 'grep', '-nIE', r'/home/[a-z]+/|/Users/[a-z]+/|tan[l]lm|tan[_]llama|"18[8]"|nano[N]emo', '--',
                             '.', ':!static/vendor', ':!tests/vendor', ':!uv.lock'], capture_output=True, text=True)
    if listed.returncode > 1:
        pytest.skip('not a git checkout')
    neutral = re.compile(r'/(?:home|Users)/(?:me|example)/')
    assert not [line for line in listed.stdout.splitlines() if not neutral.search(line)]
