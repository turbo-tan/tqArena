"""Fail-closed resource policy foundation; not yet an account/login feature."""
from dataclasses import dataclass
import re
import time

KINDS=frozenset({'chat','room','knowledge','attachment','profile','engine','prompt','memory','task'})
ACTIONS=frozenset({'read','use','write','manage'})
ROLES=frozenset({'owner','admin','member','viewer'})


def ident(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',value):
        raise ValueError('Invalid resource or account identity')
    return value


@dataclass(frozen=True)
class Principal:
    # Construct only from a verified server session, never from a request body.
    user_id:str
    role:str

    def __post_init__(self):
        ident(self.user_id)
        if self.role not in ROLES:raise ValueError('Unknown account role')


class ResourcePolicy:
    def __init__(self,store):self.store=store

    def key(self,kind,rid):
        if kind not in KINDS:raise ValueError('Unknown resource kind')
        return kind+':'+ident(rid)

    def allows(self,actor,kind,rid,action):
        key=self.key(kind,rid)
        if action not in ACTIONS:raise ValueError('Unknown resource action')
        if actor is None:return False
        if not isinstance(actor,Principal):raise TypeError('Verified principal required')
        if actor.role=='owner':return True
        if actor.role=='viewer' and action in {'write','manage'}:return False
        record=self.store.control_get('access_owners',key)
        if not record:return False
        if record['owner_id']==actor.user_id:return True
        grant=self.store.control_get('access_grants',key+':'+actor.user_id)
        return bool(grant and action in grant['actions'])

    def require(self,actor,kind,rid,action):
        if not self.allows(actor,kind,rid,action):raise PermissionError('Resource access denied')

    def claim(self,actor,kind,rid):
        key=self.key(kind,rid)
        if not isinstance(actor,Principal) or actor.role=='viewer':raise PermissionError('Resource creation denied')
        if kind=='engine' and actor.role not in {'owner','admin'}:raise PermissionError('Model connections require an administrator')
        self.store.control_put_if_absent('access_owners',key,{'id':key,'owner_id':actor.user_id,'created':time.time()})
        record=self.store.control_get('access_owners',key)
        if record['owner_id']!=actor.user_id:raise PermissionError('Resource already has an owner')
        return record

    def grant(self,actor,kind,rid,user_id,actions):
        key=self.key(kind,rid);user_id=ident(user_id)
        self.require(actor,kind,rid,'manage')
        if not isinstance(actions,list) or not actions or set(actions)-ACTIONS:raise ValueError('Choose known resource actions')
        if self.store.control_get('access_owners',key) is None:raise ValueError('Resource ownership must exist before sharing')
        grant={'id':key+':'+user_id,'user_id':user_id,'actions':sorted(set(actions)),'updated':time.time()}
        self.store.control_put('access_grants',grant['id'],grant)
        return grant

    def revoke(self,actor,kind,rid,user_id):
        self.require(actor,kind,rid,'manage')
        self.store.control_delete('access_grants',self.key(kind,rid)+':'+ident(user_id))
