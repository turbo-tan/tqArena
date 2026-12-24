// Who is signed in: the sign-in dialog, the token that every change carries, and the button that locks tqArena. A request that
// needs a sign-in opens the dialog and goes on by itself afterwards, so nothing that somebody typed is lost.
"use strict";
(() => {
  const send = window.fetch.bind(window);
  let csrf = '';
  function request(input, options) {
    const url = new URL(input instanceof Request ? input.url : String(input), location.href);
    const headers = new Headers(options.headers || (input instanceof Request ? input.headers : {}));
    const method = options.method || (input instanceof Request ? input.method : 'GET');
    if (url.origin === location.origin && url.pathname.startsWith('/api/') && !['GET','HEAD','OPTIONS'].includes(method.toUpperCase()) && csrf) headers.set('X-Arena-CSRF', csrf);
    return send(input, {...options, headers});
  }
  window.fetch = async (input, options = {}) => {
    const again = input instanceof Request ? input.clone() : input, reply = await request(input, options);
    const url = new URL(reply.url || location.href), ours = url.origin === location.origin && url.pathname.startsWith('/api/');
    // --no-login, on another computer: offered for what somebody does, not for what the page reads by itself
    const reads = /^(GET|HEAD)$/i.test(options.method || (input instanceof Request ? input.method : 'GET'));
    const offered = reply.status === 403 && !reads && reply.headers.has('X-Arena-Sign-In');
    if (!ours || !offered && reply.status !== 401 || !await signInAgain(offered)) return reply;
    return request(again, options);
  };
  let asking = null;
  function signInAgain(offered) {  // one dialog for all requests that wait
    return asking ??= (async () => {
      await window.arenaAuthReady;
      const focus = document.activeElement, before = window.arenaAccount, state = await authState();
      if (state.authenticated && !offered) { csrf = state.csrf; return true; }  // signed in again in another tab
      if (!state.configured || !await login(state, {cancellable: offered, why: offered ? 'Sign in as the owner to change settings or run things from this computer.' : 'Your sign-in has ended. What you typed is still here.'})) return false;
      const now = await authState();
      if ((now.user_id || 'owner') !== (before.user_id || 'owner')) { location.reload(); return new Promise(() => {}); }  // another person
      window.arenaAccount = now;
      focus?.focus();
      return true;
    })().finally(() => { asking = null; });
  }
  async function authState() {
    const r = await send('/api/auth/status');
    if (r.ok) return r.json();
    // The server says what is wrong, for example a damaged configuration (503). Nothing else can work then.
    const detail = (await r.json().catch(() => ({}))).detail || 'tqArena could not check the sign-in. Reload the page.';
    const page = ui.el('main', {class: 'blocked'}, ui.el('h1', {}, 'tqArena cannot start'), ui.el('p', {}, String(detail)),
      ui.el('button', {class: 'pri', icon: 'retry', onclick: () => location.reload()}, 'Try again'));
    document.body.replaceChildren(page);
    throw Error(detail);
  }
  function login(state, {cancellable = false, why = 'Your chats and keys are locked until you sign in.'} = {}) {
    return new Promise(resolve => {
      const dialog = document.createElement('dialog');
      dialog.className = 'small';
      dialog.setAttribute('aria-label', state.configured ? 'Sign in to tqArena' : 'Set a password');
      dialog.innerHTML = '<form class="stack"><h2></h2><p class="help"></p><label class="field"><span>Username</span><input name="username" autocomplete="username" required minlength="3" maxlength="80"></label><label class="field"><span>Password</span><input name="password" type="password" required maxlength="1024"></label><label class="field"><span>Code from your app (only with two-step sign-in)</span><input name="code" autocomplete="one-time-code" maxlength="64"></label><div role="status" class="field-error"></div><div class="dialog-actions"><button type="submit" class="pri"></button></div></form>';
      const form = dialog.querySelector('form'), button = form.querySelector('button'), status = form.querySelector('[role=status]');
      form.querySelector('h2').textContent = state.configured ? 'Sign in to tqArena' : 'Set a password';
      form.querySelector('p').textContent = state.configured ? why : 'The password keeps your API keys safe. Use at least 12 characters. You need it after every restart, and nobody can recover it for you.';
      form.elements.username.value = state.username || (cancellable && !state.configured ? 'owner' : '');
      form.elements.password.autocomplete = state.configured ? 'current-password' : 'new-password';
      form.elements.password.minLength = state.configured ? 1 : 12;
      form.elements.code.closest('label').hidden=!state.configured;
      button.textContent = state.configured ? 'Sign in' : 'Set password';
      const cancel = () => {form.elements.password.value = ''; dialog.remove(); resolve(false);};
      dialog.addEventListener('cancel', e => {e.preventDefault(); if(cancellable)cancel();});
      // A browser may close it all the same after Escape twice; behind it nothing works without the sign-in.
      dialog.addEventListener('close', () => { if (dialog.isConnected && !cancellable) dialog.showModal(); else if (dialog.isConnected) cancel(); });
      const seen = ui.el('input', {type: 'checkbox', name: 'show', onchange: () => { form.elements.password.type = seen.checked ? 'text' : 'password'; }});
      form.elements.password.closest('label').after(ui.el('label', {class: 'check'}, seen, 'Show what I type'));
      if(cancellable){button.before(ui.el('button',{onclick:cancel},'Cancel'));}
      form.onsubmit = async e => {
        e.preventDefault(); button.disabled = true; status.textContent = '';
        try {
          const r = await send('/api/auth/' + (state.configured ? 'login' : 'setup'), {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:form.elements.username.value,password:form.elements.password.value,code:form.elements.code.value})});
          const data = await r.json(); if (!r.ok) throw Error(data.detail || 'Sign-in failed');
          csrf = data.csrf; form.elements.password.value = ''; dialog.remove(); resolve(true);
        } catch (e) {status.textContent = e.message;} finally {button.disabled = false;}
      };
      document.body.append(dialog); dialog.showModal();
    });
  }
  window.arenaAuthReady = authState().then(async state => {
    if(state.configured&&!state.authenticated){await login(state);state=await authState();}
    if(state.authenticated)csrf=state.csrf;
    const id=state.user_id||'owner',previous=localStorage.getItem('tqa.account');
    if((previous&&previous!==id)||(!previous&&id!=='owner')){
      Object.keys(localStorage).filter(k=>k.startsWith('tqa.')).forEach(k=>localStorage.removeItem(k));
      localStorage.setItem('tqa.account',id);location.reload();return new Promise(()=>{});
    }
    localStorage.setItem('tqa.account',id);window.arenaAccount=state;document.body.dataset.arenaRole=state.role||'owner';
  });
  window.arenaEnsureCredentials = async () => {
    await window.arenaAuthReady;
    let state = await authState();
    if(state.credentials_require_vault === false || (state.configured && state.authenticated)) return true;
    const previousFocus = document.activeElement;
    if(!await login(state, {cancellable: true})){previousFocus?.focus(); return false;}
    state = await authState();
    csrf = state.csrf;
    window.arenaAccount = state;
    document.body.dataset.arenaRole = state.role || 'owner';
    previousFocus?.focus();
    return true;
  };
  const vault = ui.el('button', {id: 'vaultControl', icon: 'lock'}, 'Set a password');
  vault.onclick = async () => {
    const state = await authState();
    if (!state.authenticated) {
      if (await login(state, {cancellable: !state.configured})) location.reload();
      return;
    }
    const owner = state.role === 'owner';
    const r = await window.fetch(owner ? '/api/auth/lock' : '/api/auth/session', {method: owner ? 'POST' : 'DELETE'});
    if (r.ok) location.reload();
    else ui.notice((await r.json()).detail, true);
  };
  document.getElementById('privacyActions').append(vault);
  // Other accounts have "Sign out", which does the same and also empties this browser.
  window.arenaAuthReady.then(() => { if (window.arenaAccount.authenticated) vault.textContent = 'Lock tqArena'; vault.hidden = (window.arenaAccount.role || 'owner') !== 'owner'; });
})();
