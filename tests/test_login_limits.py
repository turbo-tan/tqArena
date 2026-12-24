"""Guessing passwords is slow, and nobody can close the sign-in for the others (tq_arena/login_limits.py)."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tq_arena.auth import install_auth
from tq_arena.store import DuckDBStore

PASSWORDS = {'owner': 'the password of the owner', 'member': 'the password of a member'}


class Vault:
    """The real one takes a third of a second for each password; here only the counting is of interest."""
    configured = unlocked = True

    def envelope(self):
        return {'username': 'owner'}

    def login(self, name, password):
        if name not in PASSWORDS or PASSWORDS[name] != password:
            raise ValueError('Invalid username or password')
        return 'token', 'csrf'

    def session(self, token):
        return {'csrf': 'csrf'} if token else None

    def set_service_unlock(self, _):
        pass


@pytest.fixture
def sign_in(tmp_path):
    store, vault, app = DuckDBStore(tmp_path / 'a.db'), Vault(), FastAPI()

    async def member(name, password):
        return vault.login(name, password)

    async def sync(_):
        pass
    server = SimpleNamespace(vault=vault, mfa_manager=SimpleNamespace(verify=lambda *_: None))
    install_auth(app, vault, {}, SimpleNamespace(sync=sync), dict, lambda: False, team_manager=SimpleNamespace(raw=lambda: store, login=member, s=server))

    def send(name, password, address='127.0.0.1', browser=None):
        """One try; a browser keeps its cookies in a dict of the test."""
        with TestClient(app, client=(address, 5000), cookies=browser) as client:
            reply = client.post('/api/auth/login', json={'username': name, 'password': password})
            if browser is not None:
                browser.update({c: v for c, v in client.cookies.items() if c != 'arena_session'})
        return reply.status_code
    yield send
    store.close()


def test_guesses_at_a_shared_address_do_not_keep_a_known_browser_out(sign_in):
    """Behind a proxy or a published Docker port everybody has the same address."""
    owner = {}
    assert sign_in('owner', PASSWORDS['owner'], browser=owner) == 200
    answers = [sign_in('owner', 'a guess') for _ in range(8)] + [sign_in(f'name{i}', 'a guess') for i in range(30)]
    assert answers[:5] == [401] * 5 and answers[5:8] == [429] * 3 and answers[-1] == 429  # guessing is still stopped
    assert sign_in('owner', PASSWORDS['owner'], browser=owner) == 200


def test_many_addresses_do_not_close_the_sign_in(sign_in):
    for i in range(1100):
        sign_in(f'name{i}', 'a guess', address=f'198.51.{i // 250}.{i % 250}')
    assert sign_in('owner', PASSWORDS['owner'], address='192.0.2.9') == 200


def test_a_known_browser_has_limited_tries_for_its_own_name_only(sign_in):
    browser = {}
    assert sign_in('member', PASSWORDS['member'], browser=browser) == 200
    assert [sign_in('member', 'a guess', browser=browser) for _ in range(6)] == [401] * 5 + [429]
    assert [sign_in('owner', 'a guess', browser=browser) for _ in range(6)] == [401] * 5 + [429]
    forged = {'arena_known': 'f' * 32 + '.' + '0' * 64}
    assert sign_in('owner', PASSWORDS['owner'], browser=forged) == 429


def test_the_wait_ends_after_a_minute(sign_in):
    assert [sign_in('owner', 'a guess') for _ in range(6)][-1] == 429
    from tq_arena.login_limits import LoginLimits
    now = [0.0]
    limits = LoginLimits(clock=lambda: now[0])
    tries = limits.keys('192.0.2.1', 'Owner')
    for _ in range(5):
        assert not limits.blocked(tries)
        limits.failed(tries)
    assert limits.blocked(tries) and limits.blocked(limits.keys('192.0.2.1', 'owner')) and not limits.blocked(limits.keys('192.0.2.2', 'owner'))
    now[0] = 61
    assert not limits.blocked(tries) and limits.failures == {}
