"""Owner-managed local accounts with private data stores and restricted engines."""
import asyncio
import base64
import copy
from contextvars import ContextVar
import hashlib
import hmac
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import secrets
import time
import uuid

from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import APIRouter, HTTPException, Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Match

from .access import Principal
from .local_owner import host_routes
from .store import DuckDBStore
from .vault import VaultUnavailable
from .workspace import ValidatedRoute

# Pages of the owner. Another account that opens one gets words and a way back instead of raw JSON.
OWNER_PAGES=('/loom','/notebook','/ops/calendar','/ops/slots')
CURRENT=ContextVar('arena_principal',default=None)


def password_hash(password,salt):
    if not isinstance(password,str) or not 12<=len(password)<=1024:raise ValueError('Password must be 12..1024 characters')
    return Scrypt(salt=salt,length=32,n=131072,r=8,p=1).derive(password.encode())


class TeamManager:
    def __init__(self,server):
        self.s=server
        self.stores={}
        self.password_slots=asyncio.Semaphore(2)

    async def derive_password(self,password,salt):
        if self.password_slots.locked():raise HTTPException(429,'Password verification is busy')
        async with self.password_slots:return await asyncio.to_thread(password_hash,password,salt)

    def raw(self):return self.s.get_raw_store()

    def user(self,ident):
        value=self.raw().control_get('team_users',ident)
        if not value or value.get('disabled'):raise HTTPException(403,'Account is unavailable')
        return value

    def current_user(self,require_active=False):
        actor=CURRENT.get()
        if not actor or actor.role=='owner':return None
        user=self.raw().control_get('team_users',actor.user_id)
        if not user or (require_active and user.get('disabled')):raise HTTPException(403,'Account is unavailable')
        return user

    def data_dir(self):
        user=self.current_user()
        if not user:return self.s.DATA
        if not re.fullmatch('[a-f0-9]{32}',user['id']):raise HTTPException(403,'Invalid account storage identity')
        folder=self.s.DATA/'users'/user['id']
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        return folder

    def store(self,root):
        user=self.current_user()
        if not user:return root
        return self.open_store(user['id'],self.data_dir()/'arena.duckdb')

    def open_store(self,ident,path):
        if ident not in self.stores:
            self.stores[ident]=DuckDBStore(path)
            path.chmod(0o600)
        return self.stores[ident]

    def all_stores(self):
        """The owner's store and that of every account that has one, switched off or not."""
        yield self.raw()
        for user in self.raw().control_list('team_users',1000):
            path=self.s.DATA/'users'/user['id']/'arena.duckdb'
            if path.is_file():yield self.open_store(user['id'],path)

    def filter_config(self,config):
        user=self.current_user(True)
        if not user:return config
        value=copy.deepcopy({k:config.get(k,[]) if k!='web_search' else config.get(k,{}) for k in ('engines','mcp_servers','web_search')})
        if 'web_search' not in user['tool_ids']:value['web_search']={'provider':'duckduckgo'}
        value['tools_off']=config.get('tools_off',[])
        value['engines']=[e for e in value.get('engines',[]) if e['id'] in user['engine_ids']]
        value['mcp_servers']=[m for m in value.get('mcp_servers',[]) if 'mcp:'+m['id'] in user['tool_ids']]
        return value

    def filter_profiles(self,profiles):
        user=self.current_user(True)
        if not user:return profiles
        result=[]
        for profile in profiles:
            if profile['id'] in user['profile_ids'] and profile['engine'] in user['engine_ids']:
                profile=copy.deepcopy(profile)
                profile['tools']=[t for t in profile.get('tools',[]) if t in user['tool_ids']]
                result.append(profile)
        return result+[p for p in self.own_profiles() if p['engine'] in user['engine_ids']]

    def own_profiles(self):
        path=self.data_dir()/'model_profiles.json'
        return json.loads(path.read_text()) if path.exists() else []

    def add_profile(self,profile):
        """A profile that a Room made for a person. load_profiles() shows an account only its part of the owner's list, so
        that part must never be written back as the list: an account keeps its own ones in its own folder."""
        path=self.data_dir()/'model_profiles.json' if self.current_user() else self.s.PROFILES
        rows=json.loads(path.read_text()) if path.exists() else []
        self.s._atomic_json(path,rows+[profile])

    def require_tools(self,tools):
        user=self.current_user(True)
        if user and (not isinstance(tools,list) or any(t not in user['tool_ids'] for t in tools)):
            raise HTTPException(403,'This account is not allowed to use those tools')

    @staticmethod
    def public(user):return {k:v for k,v in user.items() if k not in ('salt','password_hash')}

    async def create(self,value):
        if not isinstance(value,dict) or set(value)-{'username','password','role','engine_ids','profile_ids','tool_ids','max_tokens'}:raise ValueError('Invalid account fields')
        username=value.get('username')
        if not isinstance(username,str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{2,79}',username):raise ValueError('Use a 3..80 character account name')
        username=username.casefold()
        if username==self.s.vault.envelope().get('username','').casefold():raise ValueError('This name is reserved for the owner')
        users=self.raw().control_list('team_users',1000)
        if any(u['username']==username for u in users):raise HTTPException(409,'Account name already exists')
        if len(users)>=100:raise ValueError('Account limit reached')
        maximum=value.get('max_tokens',2048)
        if type(maximum) is not int or not 1<=maximum<=4096:raise ValueError('Account output limit must be 1..4096 tokens')
        role=value.get('role','member')
        if role not in ('member','viewer'):raise ValueError('Choose member or viewer')
        engine_ids=value.get('engine_ids',[]);profile_ids=value.get('profile_ids',[]);tool_ids=value.get('tool_ids',[])
        cfg=self.s.load_config();profiles=self.s.load_profiles()
        options={'engine_ids':{e['id'] for e in cfg['engines']},'profile_ids':{p['id'] for p in profiles},'tool_ids':{'web_search'}|{'mcp:'+m['id'] for m in cfg.get('mcp_servers',[])}}
        for key,values in (('engine_ids',engine_ids),('profile_ids',profile_ids),('tool_ids',tool_ids)):
            if not isinstance(values,list) or len(values)>100 or any(not isinstance(v,str) or v not in options[key] for v in values):raise ValueError('Choose known '+key)
        salt=secrets.token_bytes(16)
        hashed=await self.derive_password(value.get('password'),salt)
        user={'id':uuid.uuid4().hex,'username':username,'role':role,'engine_ids':list(dict.fromkeys(engine_ids)),
              'profile_ids':list(dict.fromkeys(profile_ids)),'tool_ids':list(dict.fromkeys(tool_ids)),
              'salt':base64.b64encode(salt).decode(),'password_hash':base64.b64encode(hashed).decode(),'disabled':False,'max_tokens':maximum,'created':time.time()}
        # A name is reserved atomically after the expensive KDF, preventing races.
        if not self.raw().control_put_if_absent('team_names',username,{'id':user['id']}):raise HTTPException(409,'Account name already exists')
        try:self.raw().control_put('team_users',user['id'],user)
        except Exception:
            self.raw().control_delete('team_names',username)
            raise
        self.s.vault.set_service_unlock(True)
        return self.public(user)

    async def login(self,username,password):
        if not isinstance(username,str) or not isinstance(password,str):raise ValueError('Invalid username or password')
        entry=self.raw().control_get('team_names',username.casefold())
        user=self.raw().control_get('team_users',entry['id']) if entry else None
        salt=base64.b64decode(user['salt']) if user else b'\0'*16
        try:hashed=await self.derive_password(password,salt)
        except ValueError as exc:raise ValueError('Invalid username or password') from exc
        if not user or user['disabled'] or not hmac.compare_digest(hashed,base64.b64decode(user['password_hash'])):raise ValueError('Invalid username or password')
        self.s.vault.session(None)
        if not self.s.vault.unlocked:raise HTTPException(503,'The owner must unlock model credentials after startup')
        try:return self.s.vault.issue_team_session(user['id'])
        except PermissionError as exc:raise HTTPException(503,'The owner must unlock model credentials') from exc

    async def disable(self,ident):
        user=self.user(ident);user['disabled']=True
        self.raw().control_put('team_users',ident,user)
        self.s.vault.revoke_user_sessions(ident)
        if not any(not u['disabled'] for u in self.raw().control_list('team_users',1000)):
            self.s.vault.set_service_unlock(False)
        tasks=[]
        for run in list(self.s.active_runs.values()):
            if run.get('team_user')==ident:
                run['task'].cancel();tasks.append(run['task'])
        manager=self.s.rooms_manager
        for rid,owner in list(getattr(manager,'team_owners',{}).items()):
            if owner==ident and rid in manager.tasks:
                manager.tasks[rid].cancel();tasks.append(manager.tasks[rid])
        await asyncio.gather(*tasks,return_exceptions=True)
        return self.public(user)

    def close(self):
        for store in self.stores.values():store.close()
        self.stores.clear()


class TeamContext:
    def __init__(self,app,server):self.app=app;self.s=server

    def permitted(self,path,method,user):
        # The page and its files hold no data; vault_access serves the same files to signed-out visitors.
        if method=='GET' and path in ('/','/static','/static/ui/{name}','/static/vendor/{name}','/static/vendor/three/{path:path}','/api/health','/api/auth/status'):return True
        if (path,method) in (('/api/auth/login','POST'),('/api/auth/session','DELETE'),('/api/auth/mfa/status','GET'),('/api/auth/mfa/setup','POST'),('/api/auth/mfa/confirm','POST'),('/api/auth/mfa/disable','POST'),('/api/auth/password','POST')):return True
        read=method in ('GET','HEAD','OPTIONS','WEBSOCKET')
        if not read and user['role']=='viewer':return False
        routes = {
            '/api/knowledge': {'GET','POST'},
            '/api/knowledge/search': {'POST'},
            '/api/knowledge/{cid}': {'DELETE'},
            '/api/knowledge/{cid}/documents': {'GET','POST'},
            '/api/knowledge/{cid}/files': {'POST'},
            '/api/knowledge/{cid}/documents/{did}': {'DELETE'},
            '/api/knowledge/documents/{did}/chunks/{ordinal}': {'GET'},
            '/api/workspace/bindings/{scope}': {'GET','PUT'},
            '/api/workspace/retrievals/{sid}': {'GET'},
            '/api/workspace/{kind}': {'GET','POST'},
            '/api/workspace/{kind}/{ident}': {'PUT','DELETE'},
            '/api/sessions': {'GET'},
            '/api/sessions/import': {'POST'},
            '/api/sessions/{sid}': {'GET','PATCH','DELETE'},
            '/api/sessions/{sid}/export': {'GET'},
            '/api/sessions/{sid}/settings': {'GET','PUT'},
            '/api/sessions/{sid}/fork': {'POST'},
            '/api/sessions/{sid}/panes/{pid}/reset': {'POST'},
            '/api/sessions/{sid}/panes/{pid}/head': {'POST'},
            '/api/sessions/{sid}/panes/{pid}/artifacts': {'POST'},
            '/api/conversations': {'GET'},
            '/api/rooms': {'GET','POST'},
            '/api/rooms/promote': {'POST'},
            '/api/rooms/{rid}': {'GET','PATCH','DELETE'},
            '/api/rooms/{rid}/settings': {'PATCH'},
            '/api/rooms/{rid}/tools': {'GET','PATCH'},
            '/api/rooms/{rid}/participants': {'POST'},
            '/api/rooms/{rid}/participants/{slug}': {'PATCH','DELETE'},
            '/api/rooms/{rid}/messages': {'POST'},
            '/api/rooms/{rid}/synthesize': {'POST'},
            '/api/rooms/{rid}/stop': {'POST'},
            '/api/rooms/{rid}/clear': {'POST'},
            '/api/rooms/{rid}/decisions': {'GET'},
            '/api/rooms/{rid}/ws': {'WEBSOCKET'},
            '/api/attachments': {'POST'},
            '/api/attachments/{aid}': {'GET'},
            '/api/attachments/{aid}/metadata': {'GET'},
            '/api/runs': {'GET'},
            '/api/runs/{rid}': {'GET'},
            '/api/runs/{rid}/cancel': {'POST'},
            '/api/compare/sets': {'GET','POST'},
            '/api/compare/sets/{ident}': {'DELETE'},
            '/api/compare/votes': {'GET','POST'},
            '/api/compare/waiting': {'GET'},
            '/api/compare/waiting/{sid}': {'DELETE'},
            '/api/compare/votes/{ident}': {'GET'},
        }
        if method in routes.get(path,set()):return True
        if path in ('/api/chat','/api/chat/ws','/api/sessions/{sid}/team'):return user['role']=='member'
        if path in ('/api/config','/api/profiles','/api/tools','/api/media/capabilities'):return read
        if path in ('/api/engines/{eid}/models','/api/engines/{eid}/capabilities'):return read
        return False

    async def __call__(self,scope,receive,send):
        if scope['type'] not in ('http','websocket'):
            await self.app(scope,receive,send);return
        cookie=SimpleCookie()
        try:cookie.load(dict(scope.get('headers',[])).get(b'cookie',b'').decode())
        except Exception:pass
        token=cookie['arena_session'].value if 'arena_session' in cookie else ''
        try:session=self.s.vault.session(token) if self.s.vault.configured else None
        except VaultUnavailable:session=None  # vault_access refuses the request
        actor=None
        if session:
            if session.get('team_user'):
                try:user=self.s.team_manager.user(session['team_user'])
                except HTTPException:
                    if scope['type']=='websocket':await send({'type':'websocket.close','code':4401})
                    else:await JSONResponse({'detail':'Account is unavailable'},status_code=401)(scope,receive,send)
                    return
                actor=Principal(user['id'],user['role'])
                method='WEBSOCKET' if scope['type']=='websocket' else scope['method']
                def resolve(routes):
                    for route in routes:
                        match,child=route.matches(scope)
                        if match!=Match.FULL:continue
                        template=getattr(route,'path',None)
                        if template is not None:return template,child.get('path_params',{})
                        original=getattr(route,'original_router',None)
                        if original is not None:return resolve(original.routes)
                        return None,{}
                    return None,{}
                template,parameters=resolve(self.s.app.routes)
                known_workspace_kind=parameters.get('kind') in ('memories','templates','organisation')
                if template in ('/api/workspace/{kind}','/api/workspace/{kind}/{ident}') and not known_workspace_kind:template=None
                if not self.permitted(template or '',method,user):
                    if scope['type']=='websocket':await send({'type':'websocket.close','code':4403})
                    elif method=='GET' and scope['path'].rstrip('/') in OWNER_PAGES:await FileResponse(self.s.STATIC/'denied.html',status_code=403,headers={'Cache-Control':'no-store'})(scope,receive,send)
                    else:await JSONResponse({'detail':'Owner permission required'},status_code=403)(scope,receive,send)
                    return
            else:actor=Principal('owner','owner')
        marker=CURRENT.set(actor)
        try:await self.app(scope,receive,send)
        finally:CURRENT.reset(marker)


def install(server):
    manager=server.team_manager
    router,host=APIRouter(route_class=ValidatedRoute),host_routes(server)
    def owner():
        actor=CURRENT.get()
        if not server.vault.configured or not actor or actor.role!='owner':raise HTTPException(403,'Sign in as the owner')

    @router.get('/api/team/users')
    async def users():
        owner()
        return {'users':[manager.public(u) for u in manager.raw().control_list('team_users',1000)]}

    @router.post('/api/team/users',status_code=201, dependencies=host)
    async def create(req:Request):owner();return await manager.create(await req.json())

    @router.post('/api/team/users/{ident}/disable', dependencies=host)
    async def disable(ident:str):owner();return await manager.disable(ident)

    @router.delete('/api/auth/session')
    async def logout(req:Request):
        token=req.cookies.get('arena_session','')
        server.vault.revoke_session(token)
        response=JSONResponse({'ok':True});response.delete_cookie('arena_session');return response

    server.app.include_router(router)
    server.app.add_middleware(TeamContext,server=server)
