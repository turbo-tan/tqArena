/** Opt-in outbound attachment; OpenCode owns every tool approval and execution. */
import type { Plugin } from '@opencode-ai/plugin';
import { createHash } from 'node:crypto';
import { hostname } from 'node:os';

export const TqArenaPlugin: Plugin = async ({ client, directory, serverUrl }) => {
  const base = process.env.TQ_ARENA_URL;
  const key = process.env.TQ_ARENA_CONNECTOR_KEY;
  if (!base || !key) return {};
  const url = new URL(base);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error('Invalid Arena URL');
  if (url.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) throw new Error('Use HTTPS or an SSH tunnel to Arena');
  const instance = createHash('sha256').update(serverUrl.toString() + '\n' + directory).digest('hex');
  url.pathname = '/api/connectors/ws'; url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  let socket: WebSocket | undefined, syncing = false, reconnect: ReturnType<typeof setTimeout> | undefined;
  const statuses: Record<string, string> = {};
  const permissions = new Set<string>();
  const delivered = new Set<string>();
  const shareChanges = process.env.TQ_ARENA_SHARE_DIFFS === '1';
  const send = (value: unknown) => { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(value)); };
  const data = <T>(r: {data?: T; error?: unknown}): T => { if (r.error || r.data === undefined) throw new Error('OpenCode SDK request failed'); return r.data; };
  async function changesFor(id: string) {
    let remaining = 96000;
    const changes = [];
    try {
      for (const {file, before, after} of data(await client.session.diff({path: {id}, query: {directory}}))) {
        if (typeof file !== 'string' || file.length > 500 || /[\x00-\x1f]/.test(file) ||
            typeof before !== 'string' || typeof after !== 'string') continue;
        if (file.split('/').some(part => /^(\.env(?:\.|$)|\.git$|\.ssh$)|\.(?:pem|key|p12)$/i.test(part))) continue;
        const size = Buffer.byteLength(before) + Buffer.byteLength(after);
        if (size > 24000 || size > remaining) continue;
        remaining -= size;
        changes.push({file, before, after});
        if (changes.length === 16) break;
      }
      return changes;
    } catch { return undefined; }
  }
  async function snapshot() {
    if (syncing || socket?.readyState !== WebSocket.OPEN) return;
    syncing = true;
    try {
      const list = data(await client.session.list({query: {directory}}));
      const state = data(await client.session.status({query: {directory}}));
      const sessions = [];
      // Bounded snapshots of this project's active/recent sessions only.
      for (const s of list.filter(s => s.directory === directory).sort((a,b)=>b.time.updated-a.time.updated).slice(0, 12)) {
        const messages = data(await client.session.messages({path: {id: s.id}, query: {directory, limit: 80}}));
        const changes = shareChanges ? await changesFor(s.id) : undefined;
        sessions.push({id: s.id, title: s.title, project: directory, changes,
          status: permissions.has(s.id) ? 'permission' : (statuses[s.id] || state[s.id]?.type || 'idle'),
          messages: messages.flatMap(m => {
            const text = m.parts.filter(p => p.type === 'text').map(p => p.type === 'text' ? p.text : '').join('\n');
            const tools = m.parts.filter(p => p.type === 'tool').map(p => p.type === 'tool' ? {role: 'tool', content: JSON.stringify({tool: p.tool, state: p.state}).slice(0, 64000)} : null).filter(Boolean);
            return [{role: m.info.role, content: text.slice(0,64000)}, ...tools];
          }).slice(-200)});
      }
      let value = JSON.stringify({type: 'snapshot', sessions});
      if (Buffer.byteLength(value) > 1024*1024 && shareChanges) {
        value = JSON.stringify({type: 'snapshot', sessions: sessions.map(({changes, ...session}) => session)});
      }
      if (Buffer.byteLength(value) <= 1024*1024) socket?.send(value);
    } catch { /* Retry on the next event/timer; never send secrets in diagnostics. */ }
    finally { syncing = false; }
  }
  function connect() {
    socket = new WebSocket(url);
    socket.onopen = () => send({type: 'hello', key, client: 'opencode', instance, host: hostname()});
    socket.onmessage = async event => {
      let command: {type: string; id: string; action: 'send' | 'stop'; session_id: string; text: string} | undefined;
      try {
        command = JSON.parse(String(event.data));
        if (!command || typeof command !== 'object') return;
        if (command.type === 'welcome') { await snapshot(); return; }
        if (command.type !== 'command' || !['send', 'stop'].includes(command.action) || typeof command.id !== 'string' || typeof command.session_id !== 'string') return;
        if (delivered.has(command.id)) { send({type:'ack', id:command.id, ok:false, detail:'Duplicate delivery ignored'}); return; }
        // Validate ownership against the SDK, not arbitrary server-supplied session IDs.
        const sessions = data(await client.session.list({query:{directory}}));
        if (!sessions.some(s=>s.id === command!.session_id && s.directory === directory)) throw new Error('Unknown local session');
        delivered.add(command.id);
        if (delivered.size > 1000) delivered.delete(delivered.values().next().value!);
        if (command.action === 'stop') {
          const result = await client.session.abort({path:{id:command.session_id},query:{directory}});
          if (result.error) throw new Error('Abort failed');
        } else {
          if (typeof command.text !== 'string' || !command.text.trim() || command.text.length > 20000) throw new Error('Invalid follow-up');
          const states = data(await client.session.status({query:{directory}}));
          if (states[command.session_id]?.type && states[command.session_id].type !== 'idle' || permissions.has(command.session_id)) throw new Error('Session became busy; follow-up not sent');
          const result = await client.session.promptAsync({path:{id:command.session_id},query:{directory},body:{parts:[{type:'text',text:command.text}]}});
          if (result.error) throw new Error('Follow-up failed');
        }
        send({type:'ack',id:command.id,ok:true});
        await snapshot();
      } catch { if (command?.id) send({type:'ack',id:command.id,ok:false,detail:'Client rejected command; inspect OpenCode'}); }
    };
    socket.onclose = event => {
      if (![4401,4403,4409].includes(event.code)) { reconnect = setTimeout(connect, 3000); reconnect.unref?.(); }
    };
    socket.onerror = () => socket?.close();
  }
  connect();
  const interval = setInterval(()=>{send({type:'ping'}); void snapshot();}, 3000);
  interval.unref?.();
  process.once('exit',()=>{clearInterval(interval);clearTimeout(reconnect);socket?.close();});
  return {
    event: async ({ event }) => {
      if (event.type === 'session.status') statuses[event.properties.sessionID] = event.properties.status.type;
      if (event.type === 'permission.updated') permissions.add(event.properties.sessionID);
      if (event.type === 'permission.replied') permissions.delete(event.properties.sessionID);
      if (event.type === 'session.idle') { statuses[event.properties.sessionID]='idle'; permissions.delete(event.properties.sessionID); }
      await snapshot();
    },
    'chat.headers': async ({model, sessionID}, output) => {
      if (model.providerID !== 'tq-arena') return;
      output.headers['X-Arena-Client']='opencode';
      output.headers['X-Arena-Session']=sessionID;
      output.headers['X-Arena-Instance']=instance;
    },
  };
};
