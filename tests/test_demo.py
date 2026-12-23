"""Exercise the documented disposable demo over actual HTTP, preserving user data."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("history", [False, True])
def test_learning_sandbox_seeds_sources_and_never_uses_existing_data(tmp_path, history):
    existing = tmp_path / 'existing-arena'
    existing.mkdir()
    sentinel = existing / 'config.json'
    original = '{"never_touch":"owner-data"}'
    sentinel.write_text(original)
    result = subprocess.run(
        [sys.executable, str(ROOT / 'demo/sandbox.py'), '--port', '0', '--check', *(['--history'] if history else [])],
        cwd=ROOT, env=dict(os.environ, TQ_ARENA_DATA_DIR=str(existing), TQ_ARENA_REQUIRE_AUTH='1'),
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report['documents'] == 2 and report['citation_verified']
    assert report['room_participants'] == 2 and report['template_count'] == 1
    assert report['synthetic_fixtures_only'] is True
    if history:
        assert report['saved_history_verified'] is True
        assert report['attachment_count'] == 2
        assert report['attachment_export_import_verified'] is True
    assert not Path(report['data_dir']).exists()
    assert sentinel.read_text() == original
    assert list(existing.iterdir()) == [sentinel]
