"""Local TOTP enrollment and one-use recovery codes; secrets stay encrypted."""
import asyncio
import base64
from collections import deque
from contextlib import contextmanager
import hashlib
import hmac
import re
import secrets
import struct
import threading
import time
from urllib.parse import quote, urlencode

from fastapi import APIRouter, HTTPException, Request

from .team import CURRENT,password_hash
from .workspace import ValidatedRoute


def totp(secret,counter):
    digest=hmac.new(base64.b32decode(secret,casefold=True),struct.pack('>Q',counter),hashlib.sha1).digest()
    offset=digest[-1]&15
    return f'{(int.from_bytes(digest[offset:offset+4],"big")&0x7fffffff)%1000000:06d}'


class MfaManager:
    def __init__(self,server):
        self.s=server
        self.lock=threading.RLock()
        self.slots=asyncio.Semaphore(2)
        self.now=time.time
        self.failures={}
        self.clock=time.monotonic

    @contextmanager
    def attempt(self,identity,kind):
        key=(identity,kind)
        with self.lock:
            now=self.clock()
            failures=self.failures.setdefault(key,deque())
            while failures and failures[0][0]<=now-300:failures.popleft()
            if len(failures)>=5:raise HTTPException(429,'Too many security attempts; try again later')
            # Reserve before verification so concurrent attempts cannot bypass the limit.
            marker=object()
            failures.append((now,marker))
        try:
            yield
        except Exception:
            raise
        else:
            with self.lock:
                failures= self.failures.get(key,deque())
                self.failures[key]=deque(item for item in failures if item[1] is not marker)

    def raw(self):return self.s.get_raw_store()

    def identity(self):
        actor=CURRENT.get()
        if actor is None:raise HTTPException(401,'Sign in first')
        return actor.user_id

    def required(self,identity):return self.raw().control_get('mfa_active',identity) is not None

    def decrypt(self,token):
        try:return self.s.vault.decrypt_record(token)
        except PermissionError as exc:raise HTTPException(503,'Unlock the credential vault') from exc

    async def prove_password(self,identity,password):
        if self.slots.locked():raise HTTPException(429,'Security verification is busy')
        async with self.slots:
            with self.attempt(identity,'password'):
                if identity=='owner':
                    await asyncio.to_thread(self.s.vault.check_owner_password,password)
                else:
                    user=self.s.team_manager.user(identity)
                    derived=await asyncio.to_thread(password_hash,password,base64.b64decode(user['salt']))
                    if not hmac.compare_digest(derived,base64.b64decode(user['password_hash'])):raise ValueError('Invalid password')

    async def setup(self,password):
        identity=self.identity()
        await self.prove_password(identity,password)
        with self.lock:
            if self.required(identity):raise HTTPException(409,'Disable the existing second factor before replacing it')
            secret=base64.b32encode(secrets.token_bytes(20)).decode()
            token=self.s.vault.encrypt_record({'secret':secret})
            self.raw().control_put('mfa_pending',identity,{'token':token,'expires':self.now()+600})
            name=self.s.vault.envelope()['username'] if identity=='owner' else self.s.team_manager.user(identity)['username']
            uri='otpauth://totp/'+quote('Arena:'+name,safe='')+'?'+urlencode({'secret':secret,'issuer':'Arena','algorithm':'SHA1','digits':6,'period':30})
            return {'secret':secret,'uri':uri,'expires_in':600}

    def counter(self,secret,code,last=-1):
        if not isinstance(code,str) or not re.fullmatch('[0-9]{6}',code):raise ValueError('Invalid verification code')
        current=int(self.now()//30)
        for counter in (current,current-1,current+1):
            if counter>=0 and counter>last and hmac.compare_digest(totp(secret,counter),code):return counter
        raise ValueError('Invalid or already-used verification code')

    def confirm(self,code,keep_token):
        identity=self.identity()
        with self.lock,self.attempt(identity,'factor'):
            if self.required(identity):raise HTTPException(409,'Second factor is already enabled')
            pending=self.raw().control_get('mfa_pending',identity)
            if not pending or pending['expires']<self.now():raise ValueError('Enrollment expired; start again')
            secret=self.decrypt(pending['token'])['secret']
            counter=self.counter(secret,code)
            codes=[secrets.token_hex(16).upper() for _ in range(10)]
            item={'token':pending['token'],'last_counter':counter,'recovery':[hashlib.sha256(c.encode()).hexdigest() for c in codes]}
            self.raw().control_put('mfa_active',identity,item)
            self.raw().control_delete('mfa_pending',identity)
            self.s.vault.revoke_identity_sessions(identity,keep_token)
            return {'enabled':True,'recovery_codes':['-'.join(c[i:i+4] for i in range(0,len(c),4)) for c in codes]}

    def verify(self,identity,code):
        with self.lock:
            record=self.raw().control_get('mfa_active',identity)
            if record is None:return
            with self.attempt(identity,'factor'):
                if not isinstance(code,str):raise ValueError('Verification code required')
                normalized=code.strip().replace('-','').upper()
                if re.fullmatch('[0-9A-F]{32}',normalized):
                    digest=hashlib.sha256(normalized.encode()).hexdigest()
                    match=next((i for i,value in enumerate(record['recovery']) if hmac.compare_digest(digest,value)),None)
                    if match is None:raise ValueError('Invalid or already-used recovery code')
                    record['recovery'].pop(match)
                else:
                    secret=self.decrypt(record['token'])['secret']
                    record['last_counter']=self.counter(secret,code,record['last_counter'])
                self.raw().control_put('mfa_active',identity,record)

    def status(self):
        record=self.raw().control_get('mfa_active',self.identity())
        return {'enabled':record is not None,'recovery_remaining':len(record['recovery']) if record else 0}


def install(server):
    manager=server.mfa_manager
    router=APIRouter(route_class=ValidatedRoute)
    async def fields(req,keys):
        value=await req.json()
        if not isinstance(value,dict) or set(value)!=keys:raise ValueError('Invalid security fields')
        return value

    @router.get('/api/auth/mfa/status')
    async def status():return manager.status()

    @router.post('/api/auth/mfa/setup')
    async def setup(req:Request):return await manager.setup((await fields(req,{'password'}))['password'])

    @router.post('/api/auth/mfa/confirm')
    async def confirm(req:Request):return manager.confirm((await fields(req,{'code'}))['code'],req.cookies.get('arena_session',''))

    @router.post('/api/auth/mfa/disable')
    async def disable(req:Request):
        value=await fields(req,{'password','code'})
        identity=manager.identity()
        await manager.prove_password(identity,value['password'])
        with manager.lock:
            manager.verify(identity,value['code'])
            manager.raw().control_delete('mfa_active',identity)
            manager.raw().control_delete('mfa_pending',identity)
            server.vault.revoke_identity_sessions(identity,req.cookies.get('arena_session',''))
        return {'enabled':False}

    @router.post('/api/auth/password')
    async def password(req:Request):
        value=await fields(req,{'old_password','new_password','code'})
        identity=manager.identity()
        if identity=='owner':raise HTTPException(409,'Owner password rotation requires vault re-encryption')
        await manager.prove_password(identity,value['old_password'])
        manager.verify(identity,value['code'])
        salt=secrets.token_bytes(16)
        derived=await server.team_manager.derive_password(value['new_password'],salt)
        # Recheck after the KDF yields: a concurrent disable must not be overwritten.
        user=server.team_manager.user(identity)
        user.update(salt=base64.b64encode(salt).decode(),password_hash=base64.b64encode(derived).decode())
        manager.raw().control_put('team_users',identity,user)
        server.vault.revoke_user_sessions(identity)
        token,csrf=server.vault.issue_team_session(identity)
        from .auth import session_response
        return session_response(req,token,csrf)

    server.app.include_router(router)
