#!/usr/bin/env node
/**
 * One team assignment, start to finish, against a running API: a teacher, two students in a
 * team room over websockets, a second teacher who must see nothing.
 *
 *   ORIGIN=http://localhost:5173 node scripts/e2e-teams.mjs http://127.0.0.1:8000
 *   INVITE=your-code ORIGIN=https://your-site node scripts/e2e-teams.mjs https://api.wyzcon.com
 *
 * ORIGIN must be one of the API's allowed site addresses: team sockets refuse any other.
 * It makes two throwaway teacher accounts and deletes them, and everything under them, at the end.
 * Needs Node 22 or later.
 */
const API = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const WS = API.replace(/^http/, 'ws');
const INVITE = process.env.INVITE || '';
const ORIGIN = process.env.ORIGIN || 'http://localhost:5173';
const { subtle } = globalThis.crypto;
const enc = new TextEncoder(), dec = new TextDecoder();
const b64 = (buf) => Buffer.from(buf).toString('base64');
const unb64 = (s) => new Uint8Array(Buffer.from(s, 'base64'));

let failed = 0;
function check(what, ok, detail = '') {
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${what}${ok || !detail ? '' : '  -> ' + detail}`);
  if (!ok) failed++;
}
async function call(method, path, { token, body } = {}) {
  const headers = { Origin: ORIGIN };
  if (token) headers.Authorization = 'Bearer ' + token;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(API + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
  return { status: res.status, data, text };
}

/** A team socket that remembers what it was sent, so a test can wait for one kind of message. */
function room(code, token, origin = ORIGIN) {
  const ws = new WebSocket(`${WS}/ws/team/${code}/?token=${encodeURIComponent(token)}`, { headers: { Origin: origin } });
  const got = [], waiting = [];
  ws.addEventListener('message', (e) => {
    const msg = JSON.parse(e.data);
    const i = waiting.findIndex((w) => w.kind === msg.type && w.when(msg));
    if (i >= 0) waiting.splice(i, 1)[0].resolve(msg); else got.push(msg);
  });
  const opened = new Promise((resolve) => { ws.addEventListener('open', () => resolve(true)); ws.addEventListener('close', () => resolve(false)); ws.addEventListener('error', () => resolve(false)); });
  const next = (kind, when = () => true) => new Promise((resolve, reject) => {
    const i = got.findIndex((m) => m.type === kind && when(m));
    if (i >= 0) return resolve(got.splice(i, 1)[0]);
    waiting.push({ kind, when, resolve });
    setTimeout(() => reject(new Error(`no "${kind}" message within 8 seconds`)), 8000);
  });
  return { ws, opened, next, send: (m) => ws.send(JSON.stringify(m)), close: () => ws.close() };
}

const stamp = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
const PASSWORD = 'e2e ' + crypto.randomUUID();
const accounts = [], rooms = [];
async function teacher(label) {
  const r = await call('POST', '/api/auth/signup/', { body: { email: `e2e-${label}-${stamp}@example.org`, password: PASSWORD, name: 'E2E ' + label, invite: INVITE } });
  if (r.status !== 201) throw new Error(`sign-up failed (${r.status}): ${r.text.slice(0, 200)}`);
  accounts.push(r.data.token);
  return r.data.token;
}

try {
  const ana = await teacher('ana'), ben = await teacher('ben');
  const pair = await subtle.generateKey({ name: 'RSA-OAEP', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['wrapKey', 'unwrapKey']);
  await call('PUT', '/api/key/', { token: ana, body: { public_jwk: await subtle.exportKey('jwk', pair.publicKey), backup_passphrase: '{"v":1,"ct":"e2e"}', backup_recovery: '{"v":1,"ct":"e2e"}' } });
  const a = (await call('POST', '/api/assignments/', { token: ana, body: { world: 'networking/manolo-squishy-mafia', class_label: 'Period 3', group_mode: true, max_members: 3 } })).data;
  check('Ana makes a team assignment', a && a.group_mode === true && a.max_members === 3, JSON.stringify(a));

  const made = await call('POST', '/api/teams/', { body: { assignment: a.code, name: 'Sam Rivera', team: 'Blue' } });
  check('Sam makes a team and gets a team code', made.status === 201 && /^[A-Z2-9]{3}-[A-Z2-9]{3}$/.test(made.data.team.code), made.text);
  const code = made.data.team.code;
  const joined = await call('POST', '/api/teams/join/', { body: { code, name: 'Tia Ng' } });
  check('Tia joins with the code', joined.status === 200 && joined.data.team.members.length === 2, joined.text);

  const stranger = room(code, made.data.token, 'https://not-the-site.example'); rooms.push(stranger);
  check('a page that is not the Wyzcon site cannot open a team socket', (await stranger.opened) === false);
  const guess = room(code, 'made-up-token'); rooms.push(guess);
  check('a made-up member token cannot open a team socket', (await guess.opened) === false);

  const sam = room(code, made.data.token), tia = room(code, joined.data.token); rooms.push(sam, tia);
  check('both teammates connect', (await sam.opened) && (await tia.opened));
  const hello = await sam.next('hello');
  check('the room says hello with the team and the key to seal to', hello.team.name === 'Blue' && hello.assignment.kid === a.kid && hello.assignment.teacherKey.kty === 'RSA');
  await tia.next('hello');

  sam.send({ type: 'state', version: 0, state: { cables: ['modem>router'] }, summary: { earned: 25, possible: 100, label: 'Closet' } });
  const state = await tia.next('state');
  check("Sam's change reaches Tia", state.version === 1 && state.state.cables[0] === 'modem>router' && state.by.name === 'Sam Rivera');
  tia.send({ type: 'state', version: 0, state: { cables: [] } });
  check('a change based on an old version is refused and corrected', (await tia.next('state', (m) => m.stale)).version === 1);
  sam.send({ type: 'event', t: 3.5, kind: 'cable', data: { from: 'modem', to: 'router' } });
  check("Sam's log entry reaches Tia", (await tia.next('event')).kind === 'cable');
  tia.send({ type: 'pos', map: 'street', x: 6, y: 9, facing: 'left' });
  const pos = await sam.next('pos');
  check("Tia's position reaches Sam", pos.member.name === 'Tia Ng' && pos.x === 6 && pos.y === 9);

  const board = await call('GET', `/api/assignments/${a.id}/board/`, { token: ana });
  const row = board.data && board.data.teams[0];
  check("Ana's board shows the team, both online, at 25%", board.status === 200 && row.name === 'Blue' && row.online === 2 && row.percent === 25, board.text.slice(0, 300));
  check("Ben cannot see Ana's board or the team's log", (await call('GET', `/api/assignments/${a.id}/board/`, { token: ben })).status === 404 && (await call('GET', `/api/teams/${code}/log/`, { token: ben })).status === 404);

  // The team turns in: sealed to Ana's key, the way the kit does it, with no member name outside the seal.
  const payload = { student: { name: 'Sam Rivera' }, team: { code, members: ['Sam Rivera', 'Tia Ng'] }, score: { earned: 90, possible: 100 } };
  const header = { wyz: 1, kit: '2.2', lesson: 'manolo-squishy-mafia', title: 'E2E team', finished: new Date().toISOString(), badge: 'WYZ-E2ET', kid: a.kid, team: code, teamName: 'Blue' };
  const pub = await subtle.importKey('jwk', hello.assignment.teacherKey, { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['wrapKey']);
  const aes = await subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt']);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await subtle.encrypt({ name: 'AES-GCM', iv, additionalData: enc.encode(JSON.stringify(header)) }, aes, enc.encode(JSON.stringify(payload)));
  const envelope = { ...header, key: b64(await subtle.wrapKey('raw', aes, pub, { name: 'RSA-OAEP' })), iv: b64(iv), data: b64(data) };
  const sent = await call('POST', `/api/teams/${code}/submit/`, { body: { token: made.data.token, envelope, summary: { earned: 90, possible: 100, tier: 'Gold' } } });
  check('the team turns in one sealed result', sent.status === 201 && sent.data.created === true, sent.text.slice(0, 200));
  check('Tia hears that the team turned in', (await tia.next('submitted')).badge === 'WYZ-E2ET');

  const list = await call('GET', `/api/assignments/${a.id}/submissions/`, { token: ana });
  const env = list.data[0].envelope, head = {};
  for (const k of Object.keys(env)) if (!['key', 'iv', 'data', 'keep', 'keepIv'].includes(k)) head[k] = env[k];
  const key = await subtle.unwrapKey('raw', unb64(env.key), pair.privateKey, { name: 'RSA-OAEP' }, { name: 'AES-GCM', length: 256 }, false, ['decrypt']);
  const opened = JSON.parse(dec.decode(await subtle.decrypt({ name: 'AES-GCM', iv: unb64(env.iv), additionalData: enc.encode(JSON.stringify(head)) }, key, unb64(env.data))));
  check('Ana opens the team result with her key', list.data[0].team === code && opened.score.earned === 90 && opened.team.members.length === 2);
  check("Ben cannot read the team's result", (await call('GET', `/api/assignments/${a.id}/submissions/`, { token: ben })).status === 404);
} catch (e) {
  check('the run finished', false, e.message);
} finally {
  rooms.forEach((r) => { try { r.close(); } catch { /* already closed */ } });
  for (const token of accounts) {
    const r = await call('DELETE', '/api/auth/me/', { token, body: { password: PASSWORD } });
    check('a test account is deleted', r.status === 204, r.text);
  }
}
console.log(failed ? `\n${failed} check(s) FAILED` : '\nAll checks passed.');
process.exit(failed ? 1 : 0);
