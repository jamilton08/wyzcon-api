#!/usr/bin/env node
/**
 * One whole assignment, start to finish, against a running API. It plays every part:
 * two teachers and a student, with the same cryptography the site and the lesson kit use.
 *
 *   node scripts/e2e.mjs http://127.0.0.1:8000
 *   INVITE=your-code ORIGIN=https://your-site node scripts/e2e.mjs https://api.wyzcon.com
 *
 * It makes two throwaway teacher accounts and deletes them at the end, with everything under them.
 * Needs Node 20 or later. Exits with 1 if any check fails.
 */
const API = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const INVITE = process.env.INVITE || '';
const ORIGIN = process.env.ORIGIN || '';
const { subtle } = globalThis.crypto;
const enc = new TextEncoder(), dec = new TextDecoder();
const b64 = (buf) => Buffer.from(buf).toString('base64');
const unb64 = (s) => new Uint8Array(Buffer.from(s, 'base64'));

let failed = 0;
function check(what, ok, detail = '') {
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${what}${ok || !detail ? '' : '  -> ' + detail}`);
  if (!ok) failed++;
}

async function call(method, path, { token, body, raw } = {}) {
  const headers = {};
  if (ORIGIN) headers.Origin = ORIGIN;
  if (token) headers.Authorization = 'Bearer ' + token;
  if (body !== undefined || raw !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(API + path, { method, headers, body: raw !== undefined ? raw : body !== undefined ? JSON.stringify(body) : undefined });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
  return { status: res.status, data, text };
}

/* ---- what the teacher's browser does ---- */
async function lock(privateKey, secret) {
  // The private key, encrypted with a key made from a passphrase. This blob is all the server ever gets.
  const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12)), rounds = 600000;
  const base = await subtle.importKey('raw', enc.encode(secret), 'PBKDF2', false, ['deriveKey']);
  const k = await subtle.deriveKey({ name: 'PBKDF2', salt, iterations: rounds, hash: 'SHA-256' }, base, { name: 'AES-GCM', length: 256 }, false, ['encrypt']);
  const ct = await subtle.encrypt({ name: 'AES-GCM', iv }, k, await subtle.exportKey('pkcs8', privateKey));
  return JSON.stringify({ v: 1, kdf: 'PBKDF2-SHA256', rounds, salt: b64(salt), iv: b64(iv), ct: b64(ct) });
}
async function unlock(blob, secret) {
  const o = JSON.parse(blob);
  const base = await subtle.importKey('raw', enc.encode(secret), 'PBKDF2', false, ['deriveKey']);
  const k = await subtle.deriveKey({ name: 'PBKDF2', salt: unb64(o.salt), iterations: o.rounds, hash: 'SHA-256' }, base, { name: 'AES-GCM', length: 256 }, false, ['decrypt']);
  const pkcs8 = await subtle.decrypt({ name: 'AES-GCM', iv: unb64(o.iv) }, k, unb64(o.ct));
  return subtle.importKey('pkcs8', pkcs8, { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['unwrapKey']);
}
const SEALED = new Set(['key', 'iv', 'data', 'keep', 'keepIv']);
async function open(envelope, privateKey) {
  // The header is whatever is not ciphertext, in the order it arrived. It was authenticated when sealed.
  const header = {};
  for (const k of Object.keys(envelope)) if (!SEALED.has(k)) header[k] = envelope[k];
  const aes = await subtle.unwrapKey('raw', unb64(envelope.key), privateKey, { name: 'RSA-OAEP' }, { name: 'AES-GCM', length: 256 }, false, ['decrypt']);
  const plain = await subtle.decrypt({ name: 'AES-GCM', iv: unb64(envelope.iv), additionalData: enc.encode(JSON.stringify(header)) }, aes, unb64(envelope.data));
  return JSON.parse(dec.decode(plain));
}

/* ---- what the lesson kit does when a student finishes (kit/wyz-lesson.js, with the 2.1 header) ---- */
async function seal(opened, payload) {
  const pub = await subtle.importKey('jwk', opened.public_jwk, { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['wrapKey']);
  const header = { wyz: 1, kit: '2.1', lesson: 'home-network-setup', title: 'Set up the Rivera home network', finished: payload.finished, badge: 'WYZ-E2E1', kid: opened.kid, run: opened.run };
  const aes = await subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt']);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await subtle.encrypt({ name: 'AES-GCM', iv, additionalData: enc.encode(JSON.stringify(header)) }, aes, enc.encode(JSON.stringify(payload)));
  const wrapped = await subtle.wrapKey('raw', aes, pub, { name: 'RSA-OAEP' });
  return { ...header, key: b64(wrapped), iv: b64(iv), data: b64(data) };
}

const stamp = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
const PASSWORD = 'e2e ' + crypto.randomUUID();
const accounts = [];
async function teacher(label) {
  const email = `e2e-${label}-${stamp}@example.org`;
  const r = await call('POST', '/api/auth/signup/', { body: { email, password: PASSWORD, name: 'E2E ' + label, invite: INVITE } });
  if (r.status !== 201) throw new Error(`sign-up failed (${r.status}): ${r.text.slice(0, 200)}`);
  accounts.push(r.data.token);
  return r.data.token;
}

try {
  check('the API answers', (await call('GET', '/api/health/')).status === 200);
  const ana = await teacher('ana'), ben = await teacher('ben');

  // Ana makes her grading key in "her browser" and uploads the public half and two locked backups.
  const pair = await subtle.generateKey({ name: 'RSA-OAEP', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['wrapKey', 'unwrapKey']);
  const publicJwk = await subtle.exportKey('jwk', pair.publicKey);
  const passphrase = 'grading passphrase ' + stamp, recovery = 'RECOVERY-' + stamp.toUpperCase();
  const put = await call('PUT', '/api/key/', { token: ana, body: { public_jwk: publicJwk, backup_passphrase: await lock(pair.privateKey, passphrase), backup_recovery: await lock(pair.privateKey, recovery) } });
  check('Ana stores her public key and locked backups', put.status === 200 && !!put.data.kid, put.text);
  const privateJwk = await subtle.exportKey('jwk', pair.privateKey);
  check('the server refuses a private key', (await call('PUT', '/api/key/', { token: ben, body: { public_jwk: privateJwk, backup_passphrase: 'x', backup_recovery: 'y' } })).status === 400);

  const made = await call('POST', '/api/assignments/', { token: ana, body: { world: 'networking/home-network-setup', title: 'E2E lab', class_label: 'Period 3' } });
  check('Ana makes an assignment and gets a code', made.status === 201 && /^[A-Z2-9]{8}$/.test(made.data.code), made.text);
  const a = made.data;

  // A student opens the link (no sign-in), finishes, and the kit sends the sealed result.
  const opened = (await call('GET', `/api/a/${a.code}/`)).data;
  check('a student opening the link gets the world, the key and a run id', opened.open === true && opened.kid === put.data.kid && !!opened.run);
  const payload = { student: 'Sam Rivera', score: 87, total: 100, seconds: 1412, run: opened.run, finished: new Date().toISOString(), log: ['modem -> router', 'router -> switch'] };
  const envelope = await seal(opened, payload);
  const sent = await call('POST', `/api/a/${a.code}/submissions/`, { raw: JSON.stringify(envelope) });
  check('the sealed result is accepted, with a receipt', sent.status === 201 && /^[0-9A-F]{12}$/.test(sent.data.receipt), sent.text);
  check('a result with the name outside the seal is refused', (await call('POST', `/api/a/${a.code}/submissions/`, { raw: JSON.stringify({ ...await seal((await call('GET', `/api/a/${a.code}/`)).data, payload), student: 'Sam Rivera' }) })).status === 400);

  // Ana downloads the sealed files and opens them with her private key. Nothing was readable on the way.
  const list = await call('GET', `/api/assignments/${a.id}/submissions/`, { token: ana });
  check('Ana sees one result', list.status === 200 && list.data.length === 1);
  check('what the server sends back does not contain the name or the score', !list.text.includes('Sam Rivera') && !list.text.includes('"score"'));
  const result = await open(list.data[0].envelope, await subtle.importKey('pkcs8', await subtle.exportKey('pkcs8', pair.privateKey), { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['unwrapKey']));
  check('Ana opens it with her private key: name, score and log are intact', result.student === 'Sam Rivera' && result.score === 87 && result.log.length === 2);
  check('the run id inside the seal matches the one the server recorded', result.run === opened.run && !!list.data[0].run && !!list.data[0].opened_at);

  // A new laptop: Ana gets her key back from the server's locked backup, with the passphrase or the recovery code.
  const backup = (await call('GET', '/api/key/', { token: ana })).data;
  check('the backup opens with the grading passphrase', (await open(list.data[0].envelope, await unlock(backup.backup_passphrase, passphrase))).score === 87);
  check('the backup opens with the recovery code', (await open(list.data[0].envelope, await unlock(backup.backup_recovery, recovery))).score === 87);
  let wrong = false;
  try { await unlock(backup.backup_passphrase, 'not the passphrase'); } catch { wrong = true; }
  check('the backup does not open with a wrong passphrase', wrong);

  // Ben is another teacher. He must not see any of it.
  check("Ben's list is empty", ((await call('GET', '/api/assignments/', { token: ben })).data || []).length === 0);
  check("Ben cannot read Ana's assignment", (await call('GET', `/api/assignments/${a.id}/`, { token: ben })).status === 404);
  check("Ben cannot read Ana's results", (await call('GET', `/api/assignments/${a.id}/submissions/`, { token: ben })).status === 404);
  check("Ben cannot change or delete Ana's assignment", (await call('PATCH', `/api/assignments/${a.id}/`, { token: ben, body: { open: false } })).status === 404 && (await call('DELETE', `/api/assignments/${a.id}/`, { token: ben })).status === 404);
  check('nobody reads results without signing in', (await call('GET', `/api/assignments/${a.id}/submissions/`)).status === 401);
} catch (e) {
  check('the run finished', false, e.message);
} finally {
  for (const token of accounts) {
    const r = await call('DELETE', '/api/auth/me/', { token, body: { password: PASSWORD } });
    check('a test account is deleted', r.status === 204, r.text);
  }
}
console.log(failed ? `\n${failed} check(s) FAILED` : '\nAll checks passed.');
process.exit(failed ? 1 : 0);
