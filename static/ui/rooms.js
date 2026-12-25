// The Room place: thread, message bar, settings panel. People are added and changed with people.js, model profiles with profiles.js.
"use strict";
(() => {
  const el = id => document.getElementById(id);
  let roomId = localStorage.getItem('tqa.room.id') || '', socket, current, enabled = false, generation = 0;
  const live = new Map(), sendingRooms = new Set();
  let renderedRoomId='', followRoom=true, settingsDirty=false, crewDirty=false, settingsSaving=false, roomDraftAttachments=[], uploadingRoomAttachments=false;
  const draftKey=id=>'tqa.room.draft.'+id;
  const attachmentDraftKey=id=>'tqa.room.attachments.'+id;
  function saveDraft(id,value){try{if(value)localStorage.setItem(draftKey(id),value);else localStorage.removeItem(draftKey(id));}catch{status('Draft could not be saved in this browser');}}
  function setDraft(value){el('roomPrompt').value=value;ui.fit(el('roomPrompt'));saveDraft(roomId,value);}
  const smallScreen = matchMedia('(max-width: 800px)');  // the long hint is cut off there
  function roomPlaceholder() {
    el('roomPrompt').placeholder = current?.settings?.synthesis?.enabled ? 'Ask a question. The models draft separately, then improve one answer.' : smallScreen.matches ? 'Message the room' : 'Message the room, or @name to ask one person';
  }
  smallScreen.addEventListener('change', roomPlaceholder);
  const STEPS=['system','synth_draft','synth_r1','synth_critic'];
  const gapBelow=()=>{const t=el('roomThread');return t.scrollHeight-t.clientHeight-t.scrollTop;};
  const view=arenaThread.attach(el('roomThread'),{moved:()=>{followRoom=gapBelow()<48;latest();}});
  el('roomSetupToggle').before(arenaThread.button());
  function jump(hidden){el('roomJump').hidden=hidden;if(!hidden)arenaThread.count(el('roomJump'),view.below());}
  function latest(){const thread=el('roomThread');if(followRoom){thread.scrollTop=thread.scrollHeight;lastTop=thread.scrollTop;}jump(followRoom||thread.scrollHeight<=thread.clientHeight+48);}
  // Only new text moves the thread to its end. A finger moves it a few pixels at a time: any move up stops the following.
  let lastTop=0;
  // The browser reports a move a moment later. New text or a loaded picture can come first: then the place says that the person moved up.
  function noticeMove(){if(followRoom&&el('roomThread').scrollTop<lastTop&&gapBelow()>=2)followRoom=false;}
  el('roomThread').addEventListener('scroll',()=>{const t=el('roomThread'),gap=t.scrollHeight-t.clientHeight-t.scrollTop;followRoom=gap<2||t.scrollTop>=lastTop&&(followRoom||gap<48);lastTop=t.scrollTop;jump(followRoom||gap<=48);});
  el('roomJump').onclick=()=>{followRoom=true;latest();};
  // Opening the settings or a growing message bar makes the thread smaller; the newest message stays in view.
  new ResizeObserver(()=>{if(el('roomThread').clientHeight){noticeMove();latest();}}).observe(el('roomThread'));
  el('roomThread').addEventListener('load',()=>{noticeMove();latest();},true);
  // The name as it was typed: the profile that was made for the person keeps it. Otherwise the @name with a capital letter.
  function shownName(slug){
    const made=modelProfiles.find(x=>x.id===current?.participants.find(p=>p.slug===slug)?.profile_id)?.name;
    return made&&people.slugOf(made)===slug?made:slug.charAt(0).toUpperCase()+slug.slice(1);
  }
  el('roomPrompt').addEventListener('input',()=>{ui.fit(el('roomPrompt'));saveDraft(roomId,el('roomPrompt').value);updateActions();});
  for(const id of ['roomSpeakers','roomLimit','roomChair'])el(id).addEventListener('input',()=>{settingsDirty=true;el('roomSettingsHint').textContent='Unsaved settings';});
  let compact=localStorage.getItem('tqa.room.compact')==='true';
  function syncRoomMenu(){
    el('roomMenuDelete').disabled=el('roomDelete').disabled;
    el('roomMenuCompact').setAttribute('aria-checked',String(compact));
  }
  window.syncRoomMenu=syncRoomMenu;
  const palette=[1,2,3,4,5,6].map(n=>'var(--person-'+n+')');
  const agentColor=slug=>{const names=[...(current?.participants||[]).map(p=>p.slug),...(current?.agents||[])];const i=names.indexOf(slug);return i<0?'var(--mute)':palette[i%palette.length];};
  const collapseKey=m=>roomId+':'+(m.run_id||m.id);
  function roomTab(t){document.querySelectorAll('[data-room-tab]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.roomTab===t)));document.querySelectorAll('[data-room-pane]').forEach(p=>p.hidden=p.dataset.roomPane!==t);}
  function roomSheet(open,tab){el('roomSetup').hidden=!open;el('roomSheetBackdrop').hidden=!open;el('roomSetupToggle').setAttribute('aria-expanded',String(!!open));if(open&&tab)roomTab(tab);}
  function segSync(){document.querySelectorAll('[data-seg-target]').forEach(b=>b.setAttribute('aria-pressed',String(el(b.dataset.segTarget).value===b.dataset.segValue)));}
  function roomSummaryText(r){if(!r.participants.length&&r.agents?.length)return roomAgents.summary(r);const n=r.participants.length,sp=r.settings.speakers,fu=r.settings.reply_limit,ch=r.settings.chair,sl=r.settings.synthesis?.enabled;return n+(n===1?' model':' models')+(sl?' · draft and improve':' · '+sp+(sp==1?' answers':' answer')+' each message · '+(fu==0?'no replies between models':'up to '+fu+(fu==1?' reply':' replies')+' between models'))+(ch&&ch!=='auto'?' · '+ch+' summarises':'');}
  function participantEditButton(participant) {
    return ui.iconButton('edit', 'Edit @' + participant.slug, () => people.person(participant.slug), {disabled: window.arenaAccount?.role === 'viewer'});
  }
  function renderPeople(r) {
    const list = el('roomPeople');
    list.replaceChildren(...r.participants.map(p => {
      const item = node('li', '');
      item.style.setProperty('--agent-color', agentColor(p.slug));
      const avatar = node('span', (p.slug[0] || '?').toUpperCase());
      avatar.className = 'dot';
      const who = node('span', '');
      who.className = 'who';
      const profile = modelProfiles.find(profile => profile.id === p.profile_id);
      const label = [...new Set([profile?.name, profile?.model || p.card.family || p.card.model])].filter(name => name && name.toLowerCase() !== p.slug).join(' · ') || 'Model';
      const toolsTag = profile?.tools?.length ? ' · ' + profile.tools.map(profiles.toolName).join(', ') : '';
      who.append(node('span', '@' + p.slug + (people.shownRole(p.role) ? ' · ' + people.shownRole(p.role) : '')),
        node('small', label + toolsTag + (p.muted ? ' · paused' : '')));
      item.append(avatar, who);
      if (r.settings.chair === p.slug) {
        const tag = node('span', 'Lead, writes the summary');
        tag.className = 'tag';
        item.append(tag);
      }
      item.append(participantEditButton(p));
      return item;
    }));
    if (!r.participants.length && !r.agents?.length) list.replaceChildren(node('li', 'No one yet.'));
    roomAgents.people(r, list, render);
  }
  function applyCompact(){el('roomView').classList.toggle('compact',compact);el('roomCompact').setAttribute('aria-pressed',String(compact));syncRoomMenu();}
  const status = text => {el('roomStatus').textContent = text;};
  function updateActions(){const running=Boolean(current?.running),sending=Boolean(roomId&&sendingRooms.has(roomId)),busy=running||sending||uploadingRoomAttachments||settingsSaving;el('roomSend').disabled=!current||busy||(!el('roomPrompt').value.trim()&&!roomDraftAttachments.length);el('roomAttachFiles').disabled=!current||busy;el('roomAttachLink').disabled=!current||busy;el('roomLinkAdd').disabled=busy;el('roomStop').disabled=!current||!running;el('roomStop').hidden=!running;el('roomSend').hidden=running;el('roomMerge').disabled=!current||running||sending||settingsSaving||!current.participants.some(p=>!p.muted);const hasContent=Boolean(current?.messages?.length||current?.settings?.crew?.state?.phase);el('roomMenuClear').disabled=!current||running||sending||settingsSaving||!hasContent;const rulesDisabled=!current||running||sending||settingsSaving;for(const control of document.querySelectorAll('[data-seg-target], #roomChair, #roomSave, #roomLoopToggle, [data-room-pane="rules"] input, [data-room-pane="rules"] select, [data-room-pane="crew"] input, [data-room-pane="crew"] select, [data-room-pane="crew"] button'))control.disabled=rulesDisabled;el('roomSynthTop').disabled=el('roomMerge').disabled;el('roomPlus').disabled=!current;const qa=el('roomQuickAdd');if(qa)qa.disabled=!current||running||sending||settingsSaving;for(const b of document.querySelectorAll('#roomCrewBar button'))b.disabled=!current||running||sending||settingsSaving;}
  const request = async (path, method='GET', body) => {
    const r = await fetch(path, {method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
    const data = await r.json().catch(() => null), why = data?.detail;  // a proxy or a crash answers with a page, not with JSON
    if(!r.ok || data === null) throw Error(typeof why === 'string' ? why : 'tqArena could not do that (error ' + r.status + '). Try again in a moment.'); return data;
  };
  const run = fn => async () => {try {await fn();} catch(e) {status(e.message);}};
  const node = (tag, text) => {const n=document.createElement(tag);n.textContent=text;return n;};
  function readRoomAttachments(id){try{const drafts=JSON.parse(localStorage.getItem(attachmentDraftKey(id))||'[]');return Array.isArray(drafts)?drafts.filter(a=>a&&typeof a.id==='string'):[];}catch{return [];}}
  function saveRoomAttachments(id=roomId,attachments=roomDraftAttachments){try{localStorage.setItem(attachmentDraftKey(id),JSON.stringify(attachments.map(({id,name,mime,size,url,source_url,source_title})=>({id,name,mime,size,url,source_url,source_title}))))}catch{status('Attachment draft could not be saved in this browser');}}
  function appendRoomAttachments(id,added){const drafts=id===roomId&&id===renderedRoomId?roomDraftAttachments:readRoomAttachments(id),combined=[...drafts,...added];if(combined.length>20)throw Error('Choose up to 20 attachments');if(combined.reduce((n,a)=>n+(a.size||0),0)>20*1024*1024)throw Error('Attachments exceed the 20 MiB limit');saveRoomAttachments(id,combined);if(id===roomId&&id===renderedRoomId){roomDraftAttachments=combined;renderRoomAttachments();}}
  // A member that could not answer: plain words, then what the owner can do about it (retry, edit, mute, details).
  function roomErrorBlock(m){
    const slug=m.author,member=(current?.participants||[]).find(x=>x.slug===slug),box=node('div','');
    box.className='room-error';box.setAttribute('role','alert');
    box.append(node('span','@'+slug+' could not answer. '+engineProblem(m.error,{engine:modelProfiles.find(x=>x.id===member?.profile_id)?.engine,model:member?.card?.model||''}).text));
    const actions=node('div','');actions.className='room-error-actions';
    const button=(label,fn)=>{const b=node('button',label);b.type='button';b.onclick=run(fn);actions.append(b);return b;};
    button('Try again',async()=>{await request('/api/rooms/'+roomId+'/messages','POST',{content:'@'+slug+' please answer again.'});await refresh();});
    if(member){
      button('Choose another model',()=>people.person(slug));
      if(!member.muted)button('Pause @'+slug,async()=>{await request('/api/rooms/'+roomId+'/participants','POST',{slug:member.slug,profile_id:member.profile_id,role:member.role,card:member.card,budget:member.budget,pinned:member.pinned,muted:true});await refresh();});
    }
    const more=node('details','');more.append(node('summary','Details'),node('code',m.error||'Reply failed'));
    box.append(actions,more);return box;
  }
  function renderRoomAttachments(){const root=el('roomAttachments');root.replaceChildren();for(const a of roomDraftAttachments){const chip=node('div','');chip.className='attachment';const label=node(a.source_url?'a':'span',a.source_title||a.name);label.title=a.name||a.source_url||'';if(a.source_url){label.href=a.source_url;label.target='_blank';label.rel='noopener noreferrer';}chip.append(label);const remove=ui.iconButton('close','Remove '+(a.name||a.source_url||'attachment'),()=>{roomDraftAttachments=roomDraftAttachments.filter(x=>x.id!==a.id);renderRoomAttachments();saveRoomAttachments();updateActions();});chip.append(remove);root.append(chip);}updateActions();}
  async function addRoomFiles(files){if(!files.length)return;const id=roomId;files=await prepareImageFiles(files);const bytes=roomDraftAttachments.reduce((n,a)=>n+(a.size||0),0)+files.reduce((n,f)=>n+f.size,0);if(roomDraftAttachments.length+files.length>20)throw Error('Choose up to 20 attachments');if(bytes>20*1024*1024)throw Error('Attachments exceed the 20 MiB limit');const form=new FormData();files.forEach(f=>form.append('files',f));uploadingRoomAttachments=true;updateActions();status('Uploading attachments...');try{const result=await api('/api/attachments',{method:'POST',body:form});appendRoomAttachments(id,result.attachments||[]);if(roomId===id)status('Attachments ready');}finally{uploadingRoomAttachments=false;updateActions();}}
  async function addRoomLink(){const id=roomId,input=el('roomLinkUrl'),url=input.value.trim();if(!url){status('Paste a web link first');input.focus();return;}if(roomDraftAttachments.length>=20)throw Error('Choose up to 20 attachments');uploadingRoomAttachments=true;updateActions();status('Reading link...');try{const result=await request('/api/attachments/link','POST',{url});appendRoomAttachments(id,result.attachments||[]);if(roomId===id){if(input.value.trim()===url){input.value='';el('roomLinkEntry').hidden=true;}status('Link attached');}}finally{uploadingRoomAttachments=false;updateActions();}}
  function renderSynthSummary(body, raw) {
    let data = null;
    try { data = JSON.parse(raw || '{}'); } catch { data = null; }
    if (!data || !Array.isArray(data.candidates)) {
      body.textContent = raw || 'The answer is ready.';
      return 'The answer is ready.';
    }
    const head = node('div', ''); head.className = 'synth-summary-head';
    const pill = node('span', data.saved_r2
      ? `All ${data.draft_count} drafts agreed`
      : (data.ran_r2 ? 'The drafts differed, so a critic checked them' : 'Done'));
    pill.className = 'synth-pill ' + (data.saved_r2 ? 'unanimous' : (data.ran_r2 ? 'contested' : ''));
    head.append(pill);

    const bits = [`${data.draft_count} separate ${data.draft_count === 1 ? 'draft' : 'drafts'}`];
    if (Number.isFinite(data.total_wall_s)) bits.push(`${data.total_wall_s} s` + (Number.isFinite(data.draft_wall_s) ? ` (drafts ${data.draft_wall_s} s)` : ''));
    if (data.total_tokens) bits.push(`${data.total_tokens.toLocaleString()} tokens`);
    if (data.chair) bits.push('Summary by ' + data.chair);
    if (data.critic) bits.push('Critic: ' + data.critic);
    const meta = node('div', bits.join(' · ')); meta.className = 'synth-metrics';
    if (Number.isFinite(data.eff_tps)) { const speed = node('span', ` · ${data.eff_tps} tokens/s`); speed.className = 'expert-only'; meta.append(speed); }

    const btn = node('button', 'Show who wrote what');
    btn.type = 'button'; btn.className = 'synth-reveal'; btn.setAttribute('aria-expanded', 'false');
    const table = document.createElement('table'); table.className = 'synth-reveal-table';
    const frame = node('div', ''); frame.className = 'synth-reveal-frame'; frame.hidden = true; frame.append(table);  // scrolls inside the message
    const thead = document.createElement('thead');
    const htr = document.createElement('tr');
    for (const col of ['Draft', 'Person', 'Point of view', 'Result', 'Size and time']) htr.append(node('th', col));
    thead.append(htr); table.append(thead);
    const tbody = document.createElement('tbody');
    for (const c of data.candidates) {
      const tr = document.createElement('tr');
      tr.append(
        node('td', c.label || ''),
        node('td', '@' + (c.slug || '')),
        node('td', c.lens || ''),
        node('td', c.verdict || '-'),
        node('td', [c.completion_tokens ? `${c.completion_tokens} tok` : '', Number.isFinite(c.wall_s) ? `${c.wall_s}s` : ''].filter(Boolean).join(' · ') || '-'),
      );
      tbody.append(tr);
    }
    table.append(tbody);
    btn.onclick = () => {
      const show = frame.hidden;
      frame.hidden = !show;
      btn.setAttribute('aria-expanded', String(show));
      btn.textContent = show ? 'Hide who wrote what' : 'Show who wrote what';
    };
    body.replaceChildren(head, meta, btn, frame);
    return pill.textContent + ' · ' + bits.join(' · ');
  }
  function article(m) {
    const a = document.createElement('article'); a.className='room-message';a.dataset.kind=m.kind;a.dataset.messageId=m.id;a.dataset.author=m.author;a.dataset.collapseKey=collapseKey(m);a.style.setProperty('--agent-color',agentColor(m.author));
    const body=node('div','');body.className='room-body'+(m.kind==='human'||m.kind==='synth_summary'?'':' md');
    a.roomSignature=JSON.stringify(m);a.roomContent=m.content||'';
    if(m.kind==='human')body.textContent=a.roomContent;
    else if(m.kind==='synth_summary')renderSynthSummary(body,a.roomContent);
    else {
      renderMd(body,a.roomContent,null,{...m,askAuthor:text=>{setDraft('@'+m.author+' '+text);return run(()=>sendRoom(true))();}},m.status!=='running');
      if(m.status==='completed')renderRoomSvg(body);
      if(m.status!=='running'){
        for(const code of body.querySelectorAll('pre > code.language-diff')){
          const pre=code.parentElement;
          if(!pre||pre.closest('details.room-diff'))continue;
          const lines=(code.textContent||'').split('\n').length;
          const details=document.createElement('details');
          details.className='room-diff';
          details.append(node('summary',`View diff (${lines} ${lines===1?'line':'lines'})`));
          pre.replaceWith(details);
          details.append(pre);
        }
      }
    }
    const header=node('div','');header.className='room-message-header';
    const authorLabel=m.kind==='synth_summary'?'Draft and improve':m.kind==='human'?'You':m.kind==='system'?'Room':shownName(m.author);
    header.append(node('b',authorLabel));
    const badgeMap={synth_draft:['Separate draft','draft'],synth_r1:['First version','chair'],synth_critic:['Critic','critic'],merge:['Summary','final']};
    if(badgeMap[m.kind]){const b=node('span',badgeMap[m.kind][0]);b.className='synth-badge '+badgeMap[m.kind][1];header.append(b);}
    const copy=ui.iconButton('copy','Copy message',()=>action(async()=>{await copyText(a.roomContent);notice('Message copied.');}),{class:'room-copy'});
    copy.hidden=m.status==='running'||!a.roomContent.trim()||m.kind==='synth_summary';
    if(m.created)header.append(arenaThread.stamp(m,arenaThread.time(m.created),'/?room='+roomId));
    header.append(copy);
    a.append(header,body);for(const attachment of m.attachments||[]){const link=node('a',attachment.source_title||attachment.name||'Attachment');link.href=attachment.source_url||attachment.url||('/api/attachments/'+encodeURIComponent(attachment.id));link.target='_blank';link.rel='noopener noreferrer';link.className='attachment-download';link.title=attachment.source_url||attachment.name||'';body.append(link);}
    if ((m.error || m.status === 'failed') && m.author && m.kind !== 'human') a.append(roomErrorBlock(m));
    else if (m.status === 'interrupted' || m.error) {
      const note = node('small', m.error || 'Interrupted');
      if (m.error) note.className = 'room-error';
      a.append(note);
    }
    if(m.metrics&&!document.body.classList.contains('easy')){const v=m.metrics,parts=[];if(Number.isFinite(v.decode_tps))parts.push(v.decode_tps.toFixed(1)+' tok/s');if(Number.isFinite(v.ttft_ms))parts.push(Math.round(v.ttft_ms)+' ms');if(Number.isFinite(v.completion_tokens))parts.push(v.completion_tokens+' tokens');if(parts.length)a.append(node('small',(v.fixture?'Fixture / ':'')+parts.join(' / ')));}
    for(const call of m.metrics?.tool_calls||[])toolBlock(a,call);
    if(m.reasoning) {const d=document.createElement('details'),r=node('div',m.reasoning);r.className='room-reasoning';d.append(node('summary','Thinking'),r);a.append(d);}
    return a;
  }
  const CREW_KINDS=[['','No crew task'],['orchestrator','Plans the work'],['explorer','Looks things up'],['worker','Does the work'],['reviewer','Reviews'],['auditor','Final check']];
  function renderCrewPane(r,force){
    const crew=r.settings?.crew||{}, roles=crew.roles||{}, runner=crew.runner||{};
    const box=el('roomCrewRoles');
    if(force||!crewDirty||box.dataset.slugs!==r.participants.map(p=>p.slug).join(',')){
      box.dataset.slugs=r.participants.map(p=>p.slug).join(',');
      box.replaceChildren(...r.participants.map(p=>{
        const row=node('div','');row.className='crew-role-row';row.dataset.slug=p.slug;
        const head=node('strong','@'+p.slug+(p.role?' · '+p.role:''));
        const sel=document.createElement('select');sel.setAttribute('aria-label','Crew task for @'+p.slug);
        CREW_KINDS.forEach(([v,lbl])=>sel.append(new Option(lbl,v)));
        sel.value=roles[p.slug]?.kind||'';
        const pr=document.createElement('input');pr.placeholder='Extra instructions (optional)';pr.maxLength=4000;
        pr.setAttribute('aria-label','Crew instructions for @'+p.slug);
        pr.value=roles[p.slug]?.prompt||'';pr.hidden=!sel.value;
        sel.onchange=()=>{crewDirty=true;pr.hidden=!sel.value;};
        pr.oninput=()=>{crewDirty=true;};
        row.append(head,sel,pr);return row;
      }));
      if(!r.participants.length)box.replaceChildren(node('p','Add people first.'));
    }
    if(force||!crewDirty){
      el('roomCrewRounds').value=String(crew.max_rounds??2);
      el('roomCrewTurns').value=String(crew.max_turns??30);
      el('roomCrewInterview').checked=crew.interview!==false;
      el('roomCrewRunnerUrl').value=runner.url||'';
      el('roomCrewRunnerRepo').value=runner.repo||'';
      el('roomCrewRunnerBase').value=runner.base||'';
      el('roomCrewRunnerEngine').value=runner.engine_url||'';
      el('roomCrewRunnerModel').value=runner.model||'';
      el('roomCrewRunnerSteps').value=runner.max_steps!=null?String(runner.max_steps):'';
      el('roomCrewRunnerSeconds').value=runner.max_seconds!=null?String(runner.max_seconds):'';
      if(runner.url)el('roomCrewRunnerDetails').open=true;
    }
  }
  function renderCrewBar(r){
    const bar=el('roomCrewBar'), crew=r.settings?.crew||{}, state=crew.state||{}, phase=state.phase||'';
    const hasRoles=Object.keys(crew.roles||{}).length>0;
    if(!phase&&!(r.running&&hasRoles)){bar.hidden=true;bar.replaceChildren();return;}
    bar.hidden=false;
    const text=node('div','');text.className='crew-bar-text';
    const acts=node('div','');acts.className='crew-bar-actions';
    const sendCrew=async(cmd)=>{
      if(!roomId||sendingRooms.has(roomId))return;
      sendingRooms.add(roomId);updateActions();
      try{await request('/api/rooms/'+roomId+'/messages','POST',{content:cmd});}
      finally{sendingRooms.delete(roomId);await refresh();}
    };
    if(phase==='approval'){
      const tasks=Array.isArray(state.tasks)?state.tasks:[];
      text.append(node('strong',`Crew plan ready (${tasks.length} ${tasks.length===1?'task':'tasks'})`));
      if(tasks.length){
        const pills=node('div','');pills.className='crew-bar-tasks';
        tasks.slice(0,6).forEach(t=>{const s=node('span',`${t.id||'T'} -> @${t.owner||'?'}: ${(t.title||'').slice(0,48)}`);s.className='crew-task-pill';pills.append(s);});
        text.append(pills);
      }
      const go=node('button','Approve & Run');go.type='button';go.className='pri';go.onclick=run(()=>sendCrew('/crew go'));
      const rst=node('button','Reset');rst.type='button';rst.onclick=run(()=>sendCrew('/crew reset'));
      acts.append(go,rst);
    }else if(phase==='asking'){
      text.append(node('strong','Crew · Answering clarifying questions'),node('span',state.goal||'Reply in the thread to draft the plan.'));
      const rst=node('button','Reset');rst.type='button';rst.onclick=run(()=>sendCrew('/crew reset'));
      acts.append(rst);
    }else{
      text.append(node('strong','Crew running'),node('span','Explore -> Plan -> Work & Review -> Audit -> Synthesis'));
    }
    bar.replaceChildren(text,acts);
  }
  function render(r) {
    noticeMove();
    const thread=el('roomThread'), oldTop=thread.scrollTop, switched=renderedRoomId!==r.id;
    if(switched){renderedRoomId=r.id;followRoom=true;settingsDirty=false;crewDirty=false;el('roomSettingsHint').textContent='';el('roomPrompt').value=localStorage.getItem(draftKey(r.id))||'';ui.fit(el('roomPrompt'));roomDraftAttachments=readRoomAttachments(r.id);renderRoomAttachments();}
    current=r;
    const existing=new Map([...thread.children].map(a=>[a.dataset.messageId,a]));
    const articles=r.messages.map(m=>{const a=existing.get(m.id);return !switched&&m.status!=='running'&&a?.roomSignature===JSON.stringify(m)?a:article(m);});
    if(switched)view.begin(arenaSwitcher.readTo(r.id));
    view.draw(r.messages.map((m,i)=>({id:m.id,seq:m.seq,at:m.created,node:articles[i],name:m.kind==='human'?'You':m.kind==='system'?'Room':shownName(m.author),
      colour:m.kind==='human'?'var(--text)':agentColor(m.author),text:m.kind==='synth_summary'?'The answer is ready.':m.content||(m.error?'could not answer':''),
      mine:m.kind==='human',step:STEPS.includes(m.kind),live:m.status==='running'})));
    arenaSwitcher.seen(r.id,Math.max(0,...r.messages.filter(m=>m.content).map(m=>m.seq)));
    live.clear();r.messages.forEach((m,i)=>{if(m.status==='running'&&m.run_id)live.set(m.run_id,articles[i]);});
    const members=el('roomMembers'), existingMembers=new Map([...members.children].map(n=>[n.dataset.slug,n]));
    const wanted=new Set(r.participants.map(p=>p.slug));
    for(const child of [...members.children])if(!wanted.has(child.dataset.slug))child.remove();
    const failing=new Set();for(const m of r.messages||[])if(m.author&&m.kind!=='human'){if(m.status==='failed')failing.add(m.author);else if(m.status==='completed')failing.delete(m.author);}
    r.participants.forEach((p,i)=>{const n=existingMembers.get(p.slug)||node('span','');n.classList.toggle('failing',failing.has(p.slug));n.title=failing.has(p.slug)?'@'+p.slug+' could not answer last time':'';n.dataset.slug=p.slug;n.textContent='@'+p.slug+' / '+(p.card.family||p.role||'model')+(p.muted?' (paused)':'');n.style.setProperty('--agent-color',agentColor(p.slug));if(members.children[i]!==n)members.insertBefore(n,members.children[i]||null);});
    applyCompact();
    const pendingChair=el('roomChair').value;el('roomChair').replaceChildren(new Option('The first person','auto'),...r.participants.map(p=>new Option('@'+p.slug,p.slug)));if(settingsDirty&&!switched&&[...el('roomChair').options].some(o=>o.value===pendingChair))el('roomChair').value=pendingChair;
    const pendingCritic=el('roomSynthCritic').value;el('roomSynthCritic').replaceChildren(new Option('Chosen for you','auto'),...r.participants.map(p=>new Option('@'+p.slug,p.slug)));if(settingsDirty&&!switched&&[...el('roomSynthCritic').options].some(o=>o.value===pendingCritic))el('roomSynthCritic').value=pendingCritic;
    const syn=r.settings.synthesis||{};
    if(!settingsDirty||switched){el('roomChair').value=r.settings.chair;el('roomSpeakers').value=r.settings.speakers;el('roomLimit').value=r.settings.reply_limit;el('roomSynthEnabled').checked=Boolean(syn.enabled);el('roomSynthDrafts').value=String(syn.drafts||3);el('roomSynthAdaptive').checked=syn.adaptive_r2!==false;el('roomSynthAnonymize').checked=syn.anonymize!==false;el('roomSynthCritic').value=syn.critic||'auto';}
    el('roomLoopToggle').setAttribute('aria-checked',String(Boolean(syn.enabled)));
    roomPlaceholder();
    segSync();el('roomSummary').textContent=roomSummaryText(r);renderPeople(r);renderCrewPane(r,switched);renderCrewBar(r);renderRoomStart(r);roomAgents.watch(r);roomTools.draw(r);
    el('roomDelete').disabled=r.running;status(r.running?'Working...':'Ready');updateActions();
    if(!followRoom)thread.scrollTop=oldTop;latest();
    // Something new since the last visit: start there, not at the end.
    const fresh=switched&&thread.querySelector('.tv-new'),above=fresh?fresh.getBoundingClientRect().top-thread.getBoundingClientRect().top:0;
    if(above<0){thread.scrollTop+=above-12;followRoom=false;latest();}
syncRoomMenu();
    arenaShell.sync();
    if(switched){window.placePreview?.();arenaShell.refresh();}
  }
  async function refresh() {const id=roomId;if(id){const r=await request('/api/rooms/'+id);if(roomId===id)render(r);}}
  const decisionText=d=>{const names=d.selected||[d.chair].filter(Boolean);return names.map(n=>'@'+n).join(', ')+': '+(d.reason||'the rules of the room');};
  async function why() {const id=roomId;if(id){const d=await request('/api/rooms/'+id+'/decisions');if(roomId===id)el('roomWhy').textContent=d.decisions.slice(-20).map(x=>decisionText(x.body)).join('\n');}}
  async function connect() {
    const token=++generation;if(socket)socket.close();
    if(!roomId){current=null;roomTools.draw(null);renderedRoomId='';roomDraftAttachments=[];renderRoomAttachments();el('roomThread').replaceChildren(ui.empty('In a Room, several models and agents share one discussion with you.',ui.el('button',{class:'pri',icon:'plus',onclick:()=>el('roomNew').click()},'New room')));el('roomMembers').replaceChildren();el('roomPrompt').value='';roomSheet(false);for(const id of ['roomSend','roomMerge','roomStop','roomSave','roomDelete','roomAttachFiles','roomAttachLink'])el(id).disabled=true;status('');syncRoomMenu();arenaShell.sync();return;}
    arenaShell.roomAddress(roomId);await refresh();await why();
    if(token!==generation||!enabled)return;
    socket=new WebSocket((location.protocol==='https:'?'wss:':'ws:')+'//'+location.host+'/api/rooms/'+roomId+'/ws');
    socket.onmessage=event=>{
      if(token!==generation)return;const e=JSON.parse(event.data);
      if(e.type==='room_deleted'){++generation;socket.close();localStorage.removeItem(draftKey(roomId));roomId='';lists().then(()=>{localStorage.setItem('tqa.room.id',roomId);arenaShell.refresh();return connect();}).catch(x=>status(x.message));return;}
      if(e.type==='snapshot'){render(e.room);return;}
      if(e.type==='tools'){roomTools.arrived(roomId,e.tools);return;}
      if(e.type==='speaker_start'){if(current)current.running=true;updateActions();status(e.participant+' is writing...');return;}
      if(['content','reasoning','tool_call','tool_result'].includes(e.type)){
        const saved=current?.messages.find(m=>m.run_id===e.run_id);if(saved&&saved.status!=='running')return;
        let a=live.get(e.run_id)||[...el('roomThread').children].find(n=>n.dataset.collapseKey===roomId+':'+e.run_id);if(!a){a=article({id:e.run_id,kind:e.kind||'model',author:e.participant,content:''});el('roomThread').append(a);}live.set(e.run_id,a);
        if(e.type==='content'){a.roomContent+=e.text;renderMd(a.children[1],a.roomContent,null,null,false);}
        else if(e.type==='reasoning'){let d=[...a.children].find(n=>n.querySelector('.room-reasoning'));if(!d){d=document.createElement('details');const r=node('div','');r.className='room-reasoning';d.append(node('summary','Thinking'),r);a.append(d);}d.children[1].textContent+=e.text;}
        else{const old=[...a.querySelectorAll(':scope > .toolc')].find(n=>n.dataset.toolId===e.id);if(old)old.remove();toolBlock(a,e);status(e.participant+(e.type==='tool_call'?' is using ':' used ')+profiles.callName(e.name));}
        latest();return;
      }
      if(e.type==='route')el('roomWhy').textContent+='\n'+decisionText(e.decisions);
      if(e.type==='error'||e.error)status(e.message||e.error);
      if(e.type==='idle'||e.type==='resync'||e.type==='message'&&e.message.kind==='agent'){refresh().catch(x=>status(x.message));why().catch(()=>{});}
    };
    socket.onclose=()=>{if(enabled&&token===generation)setTimeout(()=>{if(enabled&&token===generation)connect().catch(x=>status(x.message));},1000);};
  }
  let joinable = false;  // there is a connected agent that could join
  // The first missing step for an empty room: somebody who can answer.
  function roomSetupStep(r) {
    if (r.participants.length || r.agents?.length || r.messages.length) return null;
    const add = ['Add person', () => people.person()], connect = ['Connect a model', () => {
      arenaShell.go('settings', {section: 'connections'});
      openConnect();
    }];
    if (cfg.engines.some(e => engineStatus[e.id]?.ok !== false)) return ['No one is in this room yet.', add];
    // Connected agents need no model.
    if (joinable) return ['No one is in this room yet. Your connected agents can join without a model.', add, connect];
    return ['No model is connected yet. The people of a Room run on your models.', connect];
  }
  document.addEventListener('tqa-engine-status', () => {
    if (current) renderRoomStart(current);
  });
  const secondStart = ui.el('button', {hidden: true});
  el('roomStartAction').after(secondStart);
  // Only a change is written: Safari drops the click when the text of a button is replaced between the press and the release.
  function words(node, text) { if (node.textContent !== text) node.textContent = text; }
  function renderRoomStart(r) {
    const step = roomSetupStep(r);
    el('roomStart').hidden = !step;
    el('roomThread').classList.toggle('needs-setup', !!step);
    if (!step) return;
    const [text, first, second] = step;
    words(el('roomStartText'), text);
    for (const [button, way] of [[el('roomStartAction'), first], [secondStart, second]]) {
      button.hidden = !way;
      if (way) { words(button, way[0]); button.onclick = way[1]; }
    }
  }
  async function lists() {
    const [{conversations}] = await Promise.all([request('/api/conversations'), profiles.refresh()]);
    const rooms = conversations.filter(item => item.kind !== 'dm');
    joinable = window.arenaAccount?.role !== 'viewer' && conversations.some(item => item.kind === 'dm');
    el('roomList').replaceChildren(...rooms.map(room => new Option(arenaShell.roomTitle(room), room.id)));
    if (!conversations.some(room => room.id && room.id === roomId)) roomId = rooms.find(room => room.kind === 'room')?.id || '';
    el('roomList').value = roomId;
  }
  const newRoom=()=>people.start(current?.participants.length>1?'room':'new');
  async function enter(){enabled=true;await window.arenaAuthReady;await lists();if(!enabled)return;await connect();arenaShell.refresh();}
  function leave(){enabled=false;++generation;if(socket)socket.close();}
  arenaShell.register('room',{show:({room},isNew)=>{if(room){roomId=room;localStorage.setItem('tqa.room.id',room);}if(isNew||room)run(enter)();},hide:leave});
  el('roomMenuSettings').onclick=()=>roomSheet(true);
  el('roomMenuDelete').onclick=()=>action(()=>window.deleteArenaRoom(roomId));
  el('roomMenuCompact').onclick=()=>{compact=!compact;localStorage.setItem('tqa.room.compact',String(compact));applyCompact();};
  el('roomNew').onclick=newRoom;
  el('roomQuickAdd').onclick=el('roomPeopleAdd').onclick=()=>people.person();
  el('roomAttachFiles').onclick=()=>el('roomFileInput').click();
  const knowledgeButton=ui.el('button',{role:'menuitem',icon:'library'},'Choose from the Library');
  el('roomAttachLink').after(knowledgeButton);
  knowledgeButton.onclick=()=>{if(roomId)window.arenaPickKnowledge('room:'+roomId);else status('Create a room first');};
  el('roomFileInput').onchange=async e=>{try{await addRoomFiles([...e.target.files]);}catch(x){status(x.message);}finally{e.target.value='';}};
  el('roomAttachLink').onclick=()=>{el('roomLinkEntry').hidden=!el('roomLinkEntry').hidden;if(!el('roomLinkEntry').hidden)el('roomLinkUrl').focus();};
  el('roomLinkAdd').onclick=run(addRoomLink);
  el('roomLinkCancel').onclick=()=>{el('roomLinkEntry').hidden=true;el('roomLinkUrl').value='';};
  el('roomLinkUrl').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();el('roomLinkAdd').click();}};
  window.deleteArenaRoom=async id=>{
    if(!id||!await ui.confirm({title:'Delete room?',text:'The room, its messages and its run history are deleted. This cannot be undone.',action:'Delete room'}))return;
    await request('/api/rooms/'+encodeURIComponent(id),'DELETE');
    localStorage.removeItem(draftKey(id));
    if(roomId===id){++generation;if(socket)socket.close();roomId='';await lists();localStorage.setItem('tqa.room.id',roomId);roomSheet(false);if(enabled)await connect();}
    await arenaShell.refresh();
  };
  el('roomDelete').onclick=run(()=>window.deleteArenaRoom(roomId));
  el('roomList').onchange=run(()=>window.openArenaRoom(el('roomList').value));
  el('roomSetupToggle').onclick=()=>roomSheet(el('roomSetup').hidden);
  el('roomSheetClose').onclick=()=>roomSheet(false);el('roomSheetBackdrop').onclick=()=>roomSheet(false);
  el('roomSetup').addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();roomSheet(false);el('roomSetupToggle').focus();}});
  document.querySelectorAll('[data-room-tab]').forEach(b=>b.onclick=()=>roomTab(b.dataset.roomTab));
  // Rules apply as they are chosen (no Save button): a segmented choice sets its number input and saves
  document.querySelectorAll('[data-seg-target]').forEach(b=>b.onclick=()=>{el(b.dataset.segTarget).value=b.dataset.segValue;settingsDirty=true;segSync();el('roomSave').click();});
  el('roomChair').onchange=()=>el('roomSave').click();
  for(const id of ['roomSynthEnabled','roomSynthDrafts','roomSynthCritic','roomSynthAdaptive','roomSynthAnonymize'])el(id).onchange=()=>el('roomSave').click();
  el('roomLoopToggle').onclick=()=>{el('roomSynthEnabled').checked=!el('roomSynthEnabled').checked;el('roomSave').click();};
  el('roomCompact').onclick=()=>{compact=!compact;localStorage.setItem('tqa.room.compact',String(compact));applyCompact();};
  const setupMsg=(text,ok)=>{el('roomSetupMsg').textContent=text;el('roomSetupMsg').classList.toggle('ok',Boolean(ok));};
  const setupRun=fn=>async()=>{setupMsg('');try{await fn();}catch(e){setupMsg(e.message);}};
  el('roomSave').onclick=run(async()=>{const id=roomId;settingsSaving=true;settingsDirty=true;updateActions();el('roomSettingsHint').textContent='Saving settings...';try{await request('/api/rooms/'+id+'/settings','PATCH',{speakers:Number(el('roomSpeakers').value),reply_limit:Number(el('roomLimit').value),chair:el('roomChair').value,synthesis:{enabled:el('roomSynthEnabled').checked,drafts:Number(el('roomSynthDrafts').value)||3,adaptive_r2:el('roomSynthAdaptive').checked,anonymize:el('roomSynthAnonymize').checked,critic:el('roomSynthCritic').value||'auto'}});if(roomId===id){settingsDirty=false;await refresh();if(roomId===id)el('roomSettingsHint').textContent='Settings saved';}}catch(e){if(roomId===id)el('roomSettingsHint').textContent='Unsaved settings';throw e;}finally{settingsSaving=false;updateActions();}});
  for(const id of ['roomCrewRounds','roomCrewTurns','roomCrewInterview','roomCrewRunnerUrl','roomCrewRunnerRepo','roomCrewRunnerBase','roomCrewRunnerEngine','roomCrewRunnerModel','roomCrewRunnerSteps','roomCrewRunnerSeconds'])el(id).addEventListener('input',()=>{crewDirty=true;});
  el('roomCrewClearRunner').onclick=()=>{for(const id of ['roomCrewRunnerUrl','roomCrewRunnerRepo','roomCrewRunnerBase','roomCrewRunnerEngine','roomCrewRunnerModel','roomCrewRunnerSteps','roomCrewRunnerSeconds'])el(id).value='';crewDirty=true;};
  el('roomCrewSave').onclick=setupRun(async()=>{
    const id=roomId;if(!id)return;
    const roles={};
    for(const row of el('roomCrewRoles').querySelectorAll('.crew-role-row')){
      const kind=row.querySelector('select').value;
      if(kind)roles[row.dataset.slug]={kind,prompt:row.querySelector('input').value};
    }
    const runnerVals={url:el('roomCrewRunnerUrl').value.trim(),repo:el('roomCrewRunnerRepo').value.trim(),base:el('roomCrewRunnerBase').value.trim(),engine_url:el('roomCrewRunnerEngine').value.trim(),model:el('roomCrewRunnerModel').value.trim()};
    const half=[['roomCrewRunnerUrl',runnerVals.url,'the address of agentd'],['roomCrewRunnerRepo',runnerVals.repo,'the project folder'],['roomCrewRunnerBase',runnerVals.base,'the branch to start from'],['roomCrewRunnerEngine',runnerVals.engine_url,'the address of the model server'],['roomCrewRunnerModel',runnerVals.model,'the model']].find(([,value])=>!value);
    const anyRunner=Object.values(runnerVals).some(Boolean)||el('roomCrewRunnerSteps').value.trim()||el('roomCrewRunnerSeconds').value.trim();
    const runner=anyRunner?{...runnerVals,...(el('roomCrewRunnerSteps').value.trim()?{max_steps:Number(el('roomCrewRunnerSteps').value)}:{}),...(el('roomCrewRunnerSeconds').value.trim()?{max_seconds:Number(el('roomCrewRunnerSeconds').value)}:{})}:{};
    if(anyRunner&&half){el('roomCrewRunnerDetails').open=true;el(half[0]).focus();throw Error('Fill in '+half[2]+' as well, or empty these fields.');}
    settingsSaving=true;updateActions();
    try{
      await request('/api/rooms/'+id+'/settings','PATCH',{crew:{roles,max_rounds:Number(el('roomCrewRounds').value),max_turns:Number(el('roomCrewTurns').value),interview:el('roomCrewInterview').checked,state:current?.settings?.crew?.state||{},runner}});
      if(roomId===id){crewDirty=false;await refresh();setupMsg('Crew settings saved.',true);}
    }finally{settingsSaving=false;updateActions();}
  });
  // Who can answer this message: those it names, or everybody who is not paused.
  function peopleFor(text){
    const all=(current?.participants||[]).filter(p=>!p.muted),named=all.filter(p=>new RegExp('(^|[^\\w.-])@'+p.slug+'(?![\\w-])','i').test(text));
    return (named.length?named:all).map(p=>({slug:p.slug,name:shownName(p.slug),named:named.length>0,profile:modelProfiles.find(x=>x.id===p.profile_id)})).map(p=>({...p,tools:[...(p.profile?.tools||[]),...(current.tools||[])]}));
  }
  window.askArenaRoom=text=>{setDraft(text);return run(()=>sendRoom(true))();};
  async function sendRoom(plain=false){
    const id=roomId, content=el('roomPrompt').value, attachments=roomDraftAttachments.slice();if(sendingRooms.has(id))return;
    const trimmed=content.trim();
    if(trimmed==='/stop'){setDraft('');el('roomStop').click();return;}
    if(trimmed==='/rules'){setDraft('');roomSheet(true,'rules');return;}
    if(trimmed==='/clear'){setDraft('');el('roomMenuClear').click();return;}
    if(trimmed==='/new'){setDraft('');newRoom();return;}
    if(!plain&&await pictures.check(trimmed,{box:el('roomComposer'),people:peopleFor(trimmed),
      send:words=>{setDraft(words);return run(()=>sendRoom(true))();}})==='stop')return;
    sendingRooms.add(id);updateActions();
    try{await request('/api/rooms/'+id+'/messages','POST',{content,attachment_ids:attachments.map(a=>a.id)});
      if(roomId===id){roomSheet(false);}
      if(roomId===id&&el('roomPrompt').value===content)setDraft('');
      else if(roomId!==id&&localStorage.getItem(draftKey(id))===content)saveDraft(id,'');
      if(roomId===id&&attachments.length===roomDraftAttachments.length&&attachments.every((a,i)=>a.id===roomDraftAttachments[i].id)){roomDraftAttachments=[];localStorage.removeItem(attachmentDraftKey(id));renderRoomAttachments();}
    }finally{sendingRooms.delete(id);if(roomId===id)await refresh();}
  }
  el('roomSend').onclick=run(()=>sendRoom());
  el('roomMerge').onclick=run(async()=>{await request('/api/rooms/'+roomId+'/synthesize','POST',{});await refresh();});
  ui.menu(el('roomPlus'),el('roomPlusMenu'),{onOpen:roomTools.open});
  el('roomSynthTop').onclick=()=>el('roomMerge').click();
  el('roomMenuClear').onclick=run(async()=>{
    const id=roomId;if(!id||!await ui.confirm({title:'Clear all messages?',text:'The people and the rules of this room stay. The messages cannot be brought back.',action:'Clear messages'}))return;
    const snap=await request('/api/rooms/'+encodeURIComponent(id)+'/clear','POST');
    if(roomId===id){followRoom=true;render(snap);status('Messages cleared');el('roomPrompt').focus();}
  });
  el('roomStop').onclick=run(async()=>{await request('/api/rooms/'+roomId+'/stop','POST',{});await refresh();});
  // @name and /command suggestions while typing in the room composer
  const ROOM_COMMANDS=[['/synthesize','The lead sums up the discussion'],['/stop','Stop the answers'],['/rules','Open the room rules']];
  const EXTRA_COMMANDS=[['/new','Start a new room'],['/clear','Clear messages in this room'],['/loop ','Separate drafts, then one improved answer']];
  const CREW_COMMANDS=[['/crew','Give the crew a goal'],['/crew go','Approve the plan and start'],['/crew roles','Show who does what'],['/crew reset','Throw away the crew plan']];
  let suggestItems=[],suggestIndex=0,suggestToken=null;
  function suggestQuery(){const box=el('roomPrompt'),before=box.value.slice(0,box.selectionStart);let m=before.match(/(^|\s)@([a-z0-9_-]*)$/i);if(m)return{kind:'@',text:m[2],start:before.length-m[2].length-1};m=before.match(/^\/([a-z]*(?:\s+[a-z]*)?)$/i);if(m)return{kind:'/',text:m[1],start:0};return null;}
  function renderSuggest(){const list=el('roomSuggest'),q=suggestQuery();suggestToken=q;
    if(!q){list.hidden=true;suggestItems=[];el('roomPrompt').removeAttribute('aria-activedescendant');return;}
    const needle=q.text.toLowerCase();
    const hasCrew=Object.keys(current?.settings?.crew?.roles||{}).length>0;
    const slashPool=[...ROOM_COMMANDS,...(needle.startsWith('n')||needle.startsWith('c')||needle.startsWith('l')?EXTRA_COMMANDS:[]),...(needle.startsWith('c')||hasCrew?CREW_COMMANDS:[])];
    suggestItems=q.kind==='@'?(current?.participants||[]).filter(p=>p.slug.startsWith(needle)).map(p=>({insert:'@'+p.slug+' ',label:'@'+p.slug,hint:(p.role||'')+(p.muted?' (paused)':''),color:agentColor(p.slug)})).concat(roomAgents.suggest(current,needle))
      :slashPool.filter(([c])=>c.slice(1).startsWith(needle)).map(([c,h])=>({insert:c,label:c,hint:h}));
    if(!suggestItems.length){list.hidden=true;return;}
    suggestIndex=Math.min(suggestIndex,suggestItems.length-1);
    list.replaceChildren(...suggestItems.map((item,i)=>{const li=node('li','');li.id='roomSuggest'+i;li.setAttribute('role','option');li.setAttribute('aria-selected',String(i===suggestIndex));const b=node('b',item.label);if(item.color)b.style.color=item.color;li.append(b,node('span',item.hint));li.onmousedown=e=>{e.preventDefault();suggestIndex=i;acceptSuggest();};return li;}));
    list.hidden=false;el('roomPrompt').setAttribute('aria-activedescendant','roomSuggest'+suggestIndex);}
  function acceptSuggest(){const item=suggestItems[suggestIndex],q=suggestToken,box=el('roomPrompt');if(!item||!q)return;const end=box.selectionStart;box.value=box.value.slice(0,q.start)+item.insert+box.value.slice(end);const pos=q.start+item.insert.length;box.setSelectionRange(pos,pos);box.dispatchEvent(new Event('input'));el('roomSuggest').hidden=true;suggestItems=[];}
  function suggestKey(e){if(el('roomSuggest').hidden||!suggestItems.length)return false;
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();suggestIndex=(suggestIndex+(e.key==='ArrowDown'?1:suggestItems.length-1))%suggestItems.length;renderSuggest();return true;}
    if((e.key==='Enter'&&!e.shiftKey)||e.key==='Tab'){e.preventDefault();acceptSuggest();return true;}
    if(e.key==='Escape'){e.preventDefault();el('roomSuggest').hidden=true;suggestItems=[];return true;}return false;}
  el('roomPrompt').addEventListener('input',()=>{suggestIndex=0;renderSuggest();});
  el('roomPrompt').addEventListener('click',renderSuggest);
  el('roomPrompt').addEventListener('blur',()=>setTimeout(()=>{el('roomSuggest').hidden=true;},150));
  el('roomPrompt').onkeydown=e=>{if(e.isComposing||e.keyCode===229)return;if(suggestKey(e))return;if(ui.sends(e,enterToSend)){e.preventDefault();el('roomSend').click();}if(e.key==='Escape')el('roomStop').click();};
  window.currentArenaRoom=()=>current;
  window.showArenaRoom=room=>{if(room?.id===roomId)render(room);};
  window.refreshArenaRoom=refresh;
  window.openArenaRoom=async id=>{
    const same=enabled&&roomId===id;
    roomId=id;localStorage.setItem('tqa.room.id',id);
    if(!enabled){enabled=true;arenaShell.go('room',{room:id});enabled=true;}else arenaShell.roomAddress(id,true);
    if(!same){await window.arenaAuthReady;await lists();await connect();}
    arenaShell.sync();
    await arenaShell.refresh();
  };
})();
