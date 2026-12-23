import pytest
from concurrent.futures import ThreadPoolExecutor
from tq_arena.access import Principal,ResourcePolicy,KINDS
from tq_arena.store import DuckDBStore


@pytest.fixture
def policy(tmp_path):
    store=DuckDBStore(tmp_path/'policy.db')
    yield ResourcePolicy(store)
    store.close()


def test_user_resource_matrix_and_viewer_limits(policy):
    alice=Principal('alice','member');bob=Principal('bob','member');viewer=Principal('viewer','viewer');admin=Principal('admin','admin');owner=Principal('owner','owner')
    for kind in KINDS-{'engine'}:
        policy.claim(alice,kind,'private')
        assert policy.allows(alice,kind,'private','write')
        for other in (None,bob,viewer,admin):assert not policy.allows(other,kind,'private','read')
        assert policy.allows(owner,kind,'private','read')
        policy.grant(alice,kind,'private','bob',['read'])
        assert policy.allows(bob,kind,'private','read') and not policy.allows(bob,kind,'private','write')
        policy.grant(alice,kind,'private','viewer',['read','write','manage'])
        assert policy.allows(viewer,kind,'private','read') and not policy.allows(viewer,kind,'private','write')
        with pytest.raises(PermissionError):policy.grant(bob,kind,'private','bob',['manage'])
        policy.revoke(alice,kind,'private','bob')
        assert not policy.allows(bob,kind,'private','read')


def test_unknown_actions_and_forged_principal_rejected(policy):
    with pytest.raises(ValueError):policy.allows(None,'unknown','id','read')
    with pytest.raises(ValueError):policy.allows(None,'chat','id','sudo')
    with pytest.raises(TypeError):policy.allows({'role':'owner'},'chat','id','read')
    with pytest.raises(ValueError):Principal('a','superuser')
    with pytest.raises(PermissionError):policy.claim(Principal('alice','member'),'engine','connection')


def test_atomic_claim_cannot_be_overwritten(policy):
    def attempt(name):
        try:policy.claim(Principal(name,'member'),'chat','race');return True
        except PermissionError:return False
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,['alice','bob']))
    assert sum(results)==1
    assert policy.store.control_get('access_owners','chat:race')['owner_id'] in ('alice','bob')
