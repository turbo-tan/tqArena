import importlib.util
import json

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
    f.write_text(json.dumps({'77': {'host': '10.0.0.77', 'role': '3090 box'}, '1': {'host': '10.0.0.1', 'role': 'this host', 'local': True}}))
    mod = load(monkeypatch, f)
    assert mod.MACHINES == {'77': ('10.0.0.77', '3090 box'), '1': ('10.0.0.1', 'this host')} and mod.LOCAL == {'10.0.0.1'}
    assert '77: 10.0.0.77 - 3090 box' in mod.list_machines()
