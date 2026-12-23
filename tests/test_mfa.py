from contextlib import contextmanager
import base64
import json
import time
import httpx
import pytest
from tq_arena.mfa import totp

PASSWORD='fixture-security-password-long'


@contextmanager
def setup_owner(arena):
    with httpx.Client(base_url=arena.url,timeout=30) as c:
        r=c.post('/api/auth/setup',json={'username':'owner','password':PASSWORD})
        assert r.status_code==200,r.text
        c.headers['X-Arena-CSRF']=r.json()['csrf']
        yield c


def enable(client):
    begin=client.post('/api/auth/mfa/setup',json={'password':PASSWORD})
    assert begin.status_code==200,begin.text
    secret=begin.json()['secret']
    code=totp(secret,int(time.time()//30))
    response=client.post('/api/auth/mfa/confirm',json={'code':code})
    assert response.status_code==200,response.text
    return secret,code,response.json()['recovery_codes']


def test_rfc6238_sha1_vectors():
    secret=base64.b32encode(b'12345678901234567890').decode()
    for stamp,expected in [(59,'287082'),(1111111109,'081804'),(1111111111,'050471'),(1234567890,'005924'),(2000000000,'279037'),(20000000000,'353130')]:
        assert totp(secret,stamp//30)==expected


def test_owner_mfa_replay_recovery_and_no_unlock_on_failure(arena):
    with setup_owner(arena) as owner:
        user=owner.post('/api/team/users',json={'username':'member','password':PASSWORD,'engine_ids':['fixture']})
        assert user.status_code==201,user.text
        secret,used,codes=enable(owner)
        assert len(codes)==10 and owner.get('/api/auth/mfa/status').json()['enabled']
        # Lock really clears the runtime service key and every session.
        assert owner.post('/api/auth/lock').status_code==200
        for code in (None,used):
            r=owner.post('/api/auth/login',json={'username':'owner','password':PASSWORD,'code':code})
            assert r.status_code==401,r.text
        with httpx.Client(base_url=arena.url) as member:
            r=member.post('/api/auth/login',json={'username':'member','password':PASSWORD})
            assert r.status_code==503,'Failed MFA must not unlock credentials for members'
        good=owner.post('/api/auth/login',json={'username':'owner','password':PASSWORD,'code':codes[0]})
        assert good.status_code==200,good.text
        owner.headers['X-Arena-CSRF']=good.json()['csrf']
        assert owner.get('/api/auth/mfa/status').json()['recovery_remaining']==9
        assert owner.delete('/api/auth/session').status_code==200
        reused=owner.post('/api/auth/login',json={'username':'owner','password':PASSWORD,'code':codes[0]})
        assert reused.status_code==401
        good=owner.post('/api/auth/login',json={'username':'owner','password':PASSWORD,'code':codes[1]})
        assert good.status_code==200,good.text
        owner.headers['X-Arena-CSRF']=good.json()['csrf']
        disabled=owner.post('/api/auth/mfa/disable',json={'password':PASSWORD,'code':codes[2]})
        assert disabled.status_code==200,disabled.text
        assert owner.get('/api/auth/mfa/status').json()['enabled'] is False
        # The cleartext seed is never stored in the vault envelope or database files.
        assert secret not in (arena.data/'config.json').read_text()
        assert secret.encode() not in (arena.data/'arena.duckdb').read_bytes()


def test_enrollment_password_proof_and_csrf_required(arena):
    with setup_owner(arena) as owner:
        assert owner.post('/api/auth/mfa/setup',json={'password':'wrong-password-long'}).status_code==422
        r=owner.post('/api/auth/mfa/setup',json={'password':PASSWORD})
        assert r.status_code==200
        assert owner.post('/api/auth/mfa/confirm',json={'code':'not-a-code'}).status_code==422
        assert owner.get('/api/auth/mfa/status').json()['enabled'] is False
        assert httpx.post(arena.url+'/api/auth/mfa/setup',json={'password':PASSWORD}).status_code==401


def test_member_mfa_has_separate_identity(arena):
    with setup_owner(arena) as owner:
        assert owner.post('/api/team/users',json={'username':'member','password':PASSWORD,'engine_ids':['fixture']}).status_code==201
        with httpx.Client(base_url=arena.url,timeout=30) as member:
            auth=member.post('/api/auth/login',json={'username':'member','password':PASSWORD})
            member.headers['X-Arena-CSRF']=auth.json()['csrf']
            secret,_,codes=enable(member)
            assert owner.get('/api/auth/mfa/status').json()['enabled'] is False
            assert member.delete('/api/auth/session').status_code==200
            assert member.post('/api/auth/login',json={'username':'member','password':PASSWORD}).status_code==401
            good=member.post('/api/auth/login',json={'username':'member','password':PASSWORD,'code':codes[0]})
            assert good.status_code==200,good.text
            assert owner.get('/api/auth/mfa/status').json()['enabled'] is False


def test_security_attempt_budget_expires_and_is_identity_scoped():
    from tq_arena.mfa import MfaManager
    from fastapi import HTTPException
    manager=MfaManager(None)
    clock=[1000.0]
    manager.clock=lambda:clock[0]
    for _ in range(5):
        with pytest.raises(ValueError):
            with manager.attempt('alice','factor'):raise ValueError('wrong')
    with pytest.raises(HTTPException) as error:
        with manager.attempt('alice','factor'):pass
    assert error.value.status_code==429
    with manager.attempt('bob','factor'):pass
    with manager.attempt('alice','password'):pass
    clock[0]+=300
    with manager.attempt('alice','factor'):pass


def test_member_password_change_revokes_other_sessions(arena):
    new_password='new-fixture-password-long'
    with setup_owner(arena) as owner:
        assert owner.post('/api/team/users',json={'username':'member','password':PASSWORD,'engine_ids':['fixture']}).status_code==201
        with httpx.Client(base_url=arena.url,timeout=30) as member, httpx.Client(base_url=arena.url,timeout=30) as other:
            auth=member.post('/api/auth/login',json={'username':'member','password':PASSWORD})
            member.headers['X-Arena-CSRF']=auth.json()['csrf']
            assert other.post('/api/auth/login',json={'username':'member','password':PASSWORD}).status_code==200
            bad=member.post('/api/auth/password',json={'old_password':'incorrect-password','new_password':new_password,'code':None})
            assert bad.status_code==422,bad.text
            changed=member.post('/api/auth/password',json={'old_password':PASSWORD,'new_password':new_password,'code':None})
            assert changed.status_code==200,changed.text
            assert member.get('/api/sessions').status_code==200
            assert other.get('/api/sessions').status_code==401
            assert other.post('/api/auth/login',json={'username':'member','password':PASSWORD}).status_code==401
            assert other.post('/api/auth/login',json={'username':'member','password':new_password}).status_code==200
            assert owner.get('/api/team/users').status_code==200


def test_password_change_cannot_overwrite_concurrent_account_disable():
    from types import SimpleNamespace
    from fastapi import FastAPI,HTTPException
    from fastapi.testclient import TestClient
    from tq_arena.mfa import install
    user={'id':'alice','disabled':False,'salt':'original','password_hash':'original'}
    writes=[]
    def read_user(identity):
        if user['disabled']:raise HTTPException(403,'Account is unavailable')
        return dict(user)
    async def derive(password,salt):
        # The owner disables this account while its new-password KDF is running.
        user['disabled']=True
        return b'x'*32
    async def prove(identity,password):pass
    manager=SimpleNamespace(identity=lambda:'alice',prove_password=prove,verify=lambda *args:None,
                            raw=lambda:SimpleNamespace(control_put=lambda *args:writes.append(args)))
    server=SimpleNamespace(app=FastAPI(),mfa_manager=manager,
                           team_manager=SimpleNamespace(user=read_user,derive_password=derive))
    install(server)
    with TestClient(server.app) as client:
        response=client.post('/api/auth/password',json={'old_password':PASSWORD,'new_password':'different-long-password','code':None})
    assert response.status_code==403,response.text
    assert user['disabled'] and not writes
