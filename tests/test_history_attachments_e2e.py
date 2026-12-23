import pytest
from history_attachment_browser_check import check_history_attachments

pytestmark=[pytest.mark.e2e,pytest.mark.critical]


def test_history_and_attachment_round_trip(page,arena,tmp_path):
    check_history_attachments(page,arena.url,tmp_path)
