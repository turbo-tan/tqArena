"""Real worker and ASGI routes with controlled adapters; no TCP/browser claims."""
from pathlib import Path

from test_store import run_app_python


def test_multi_tool_cancellation_and_followup_wire_contract(tmp_path):
    source = Path(__file__).with_name('inprocess_worker.py').read_text()
    result = run_app_python(source, tmp_path)
    assert result['passed'] == 2



def test_validation_persistence_and_idempotence_routes(tmp_path):
    source = Path(__file__).with_name('inprocess_contracts.py').read_text()
    result = run_app_python(source, tmp_path)
    assert result['passed'] == 6
