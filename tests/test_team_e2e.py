import pytest
from team_browser_check import check_team
pytestmark=[pytest.mark.e2e,pytest.mark.critical]


def test_private_account_workflow(page,arena):
    check_team(page,arena.url)
