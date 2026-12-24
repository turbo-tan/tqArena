"""What a member, or somebody else in the network, must not be able to do."""
import json

import httpx
import pytest

from test_team import PASSWORD, accounts, login  # noqa: F401  (accounts is a fixture)


def names(client):
    return sorted(p['name'] for p in client.get('/api/profiles').json()['profiles'])


def test_a_person_of_a_member_does_not_replace_the_owners_profiles(arena, accounts):
    owner, alice, bob, _ = accounts
    assert owner.post('/api/profiles', json={'name': 'Only for the owner', 'engine': 'fixture', 'model': 'fixture-model', 'params': {}, 'tools': []}).status_code == 201
    before = owner.get('/api/profiles').json()

    room = alice.post('/api/rooms', json={}).json()['id']
    added = alice.post(f'/api/rooms/{room}/participants', json={'engine': 'fixture', 'model': 'fixture-model', 'name': 'Ada'})
    assert owner.get('/api/profiles').json() == before
    assert added.status_code == 200, added.text
    changed = alice.patch(f'/api/rooms/{room}/participants/ada', json={'engine': 'fixture', 'model': 'fixture-vision', 'name': 'Ada'})
    assert changed.status_code == 200, changed.text
    promoted = alice.post('/api/rooms/promote', json={'members': [{'engine': 'fixture', 'model': 'fixture-model', 'name': n} for n in ('Ada', 'Bea')]})
    assert promoted.status_code == 200, promoted.text

    assert owner.get('/api/profiles').json() == before
    # the people work in the Room of the member, and nobody else sees them
    assert names(alice) == ['Ada', 'Ada', 'Bea', 'Shared preset'] and names(bob) == ['Shared preset']
    assert alice.post(f'/api/rooms/{room}/participants', json={'engine': 'fixture-other', 'model': 'm', 'name': 'Eve'}).status_code == 404
    assert alice.post(f'/api/rooms/{room}/messages', json={'content': 'Hello'}).status_code == 202
