// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 The Ledger authors
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const pad = n => String(n).padStart(2, '0');
const fmt = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
const fmt0 = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 0});
const money = c => (c % 100 ? fmt : fmt0).format(c / 100);
const exact = c => fmt.format(c / 100);
const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const today = () => iso(new Date());
const thisMonth = () => today().slice(0, 7);
const sum = a => a.reduce((t, x) => t + x.amount_cents, 0);
const plain = c => c ? (c / 100).toFixed(c % 100 ? 2 : 0) : '';
const toCents = s => {
  s = String(s ?? '').replace(/[$,\s]/g, '');
  if (!s) return 0;
  return /^(\d+\.?\d{0,2}|\.\d{1,2})$/.test(s) ? Math.round(parseFloat(s) * 100) : NaN;
};
const amount = (s, what) => { const c = toCents(s); if (Number.isNaN(c)) throw Error(`Enter ${what} as a number, like 250.`); return c; };
const P = {
  overview: '<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>', activity: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
  budget: '<path d="M4 7.5A2.500 2.500 0 0 1 6.500 5H18v3M4 7.500V17a2 2 0 0 0 2 2h14V8H6.500A2.500 2.500 0 0 1 4 7.500zM16 13.500h.01"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  upload: '<path d="M12 16V5M7.5 9.5L12 5l4.5 4.5M5 19h14"/>',
  edit: '<path d="M5 19h3.500L19 8.500 15.500 5 5 15.500zM13 7.500l3.500 3.500"/>',
  camera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
  trends: '<path d="M5 20V11M12 20V4M19 20v-6"/>', search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>', filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', left: '<path d="M14 6l-6 6 6 6"/>', right: '<path d="M10 6l6 6-6 6"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>',
  out: '<path d="M10 4H5v16h5M15 8l4 4-4 4M19 12H9"/>', sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z"/>',
  grip: '<path d="M5 8h14M5 12h14M5 16h14"/>'
};
const icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${P[n]}</svg>`;
const SETTABS = {general: 'General', sharing: 'Sharing', receipts: 'Receipts', admin: 'Admin'};
let setTab = 'general';
const TABS = {overview: 'Overview', activity: 'Activity', budget: 'Budget', trends: 'Statistics', settings: 'Settings'};
let bid = '';
try { bid = localStorage.getItem('budget') || ''; } catch {}
const NOFILTER = {q: '', kind: '', cat: '', range: 'all', from: '', to: '', min: '', max: '', who: '', account: ''};
let F = {...NOFILTER}, filtersOpen = false, trend = null, trendN = 6, trendCat = '', trash = null;
let statView = 'trends', stats = null, SF = {period: 'month', from: '', to: '', account: '', cat: ''};
let S = null, data = null, people = null, month = thisMonth();
let tab = TABS[location.hash.slice(1)] ? location.hash.slice(1) : 'overview';

const BUDGETED = /^(month|settings|onboard|transactions|categories|recurring|restore|trash|search|trends|statistics|receipts|memory|accounts)\b/;
async function api(method, path, body, b = bid) {
  if (BUDGETED.test(path)) path += `${path.includes('?') ? '&' : '?'}today=${today()}${b ? '&b=' + b : ''}`;
  let r;
  try { r = await fetch('/api/' + path, {method, headers: {'X-Ledger': '1'}, body: body && JSON.stringify(body)}); }
  catch { throw Error("Can't reach the server. Check your connection."); }
  const j = await r.json().catch(() => ({}));
  if (r.status === 428 && S?.user) { S.user.must_2fa = true; setup2fa(true); throw Error(j.error); }
  if (r.status === 423 && S?.user && !S.user.locked) { lockView(); throw Object.assign(Error(j.error), {status: 423}); }
  if (r.status === 401) { data = people = null; if (S) S.user = null; if ($('#sheet').open) $('#sheet').close(); authView('login'); }
  if (!r.ok) throw Object.assign(Error(j.error || 'Something went wrong.'), {status: r.status});
  return j;
}
function toast(t, undo, label = 'Undo') {
  const el = $('#toast');
  el.textContent = t; el.classList.add('on'); el.classList.toggle('has', !!undo);
  if (undo) {
    const b = document.createElement('button');
    b.textContent = label;
    b.onclick = async () => { el.classList.remove('on', 'has'); try { await undo(); if (label === 'Undo') toast('Restored'); } catch (e) { toast(e.message); } };
    el.append(b);
  }
  clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove('on', 'has'), undo ? 8000 : 2000);
}
function wire(f, save) {
  f.onsubmit = async e => {
    e.preventDefault();
    const b = $('[type=submit]', f), er = $('.err', f);
    b.disabled = true; er.textContent = '';
    try { await save(new FormData(f)); } catch (x) { er.textContent = x.message; } finally { b.disabled = false; }
  };
}
const brand = () => `<div class="brand"><img src="/icon.svg" alt=""><span>Ledger</span>${S?.env === 'dev' ? '<span class="env">DEV</span>' : ''}</div>`;
const panel = (html, wide) => $('#app').innerHTML = `<div class="center"><main class="panel ${wide ? 'wide' : ''}">${brand()}<div class="card">${html}</div></main></div>`;

/* ---------- budgets ---------- */
const cur_budget = () => S.shared.find(b => b.id === bid);
function setBudget(id) { bid = id; data = trend = trash = stats = null; F = {...NOFILTER}; Object.assign(SF, {account: '', cat: ''}); trendCat = ''; try { localStorage.setItem('budget', id); } catch {} }
async function openBudget(id) {
  setBudget(id);
  const b = cur_budget();
  if (b && !b.onboarded) return wizard(b);
  if (!$('#view')) shell();
  await load();
}
async function refresh() { S = await api('GET', 'state'); if (!S.user) return boot(); if (bid && !cur_budget()) { setBudget(''); await load(); } else render(); }
const switcher = () => !S.shared.length ? '' : `<select class="switch" aria-label="Budget"><option value="">My budget</option>${S.shared.map(b => `<option value="${b.id}" ${b.id === bid ? 'selected' : ''}>${esc(b.name)}</option>`).join('')}</select>`;


/* ---------- notifications ---------- */
const canPush = () => isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
let pushSub;  // undefined until checked
async function checkPush() {
  if (!canPush()) return;
  try { pushSub = await (await navigator.serviceWorker.getRegistration())?.pushManager.getSubscription() ?? null; } catch { pushSub = null; }
  // Keep the server's copy current, and make it this person's if they've just signed in here.
  if (pushSub && Notification.permission === 'granted') try { await api('POST', 'push', {subscription: pushSub.toJSON()}); } catch {}
  if (tab === 'settings' && setTab === 'general' && !$('#sheet').open) render();
}
async function pushOn() {
  try {
    if (await Notification.requestPermission() !== 'granted') throw Error("Notifications are blocked. Allow them for this site in your browser's or phone's settings.");
    const {key} = await api('GET', 'push');
    await navigator.serviceWorker.register('/sw.js');
    const reg = await navigator.serviceWorker.ready, raw = Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
    await (await reg.pushManager.getSubscription())?.unsubscribe();
    pushSub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: raw});
    await api('POST', 'push', {subscription: pushSub.toJSON()});
    toast('Notifications are on');
  } catch (e) { toast(e.message); }
  render();
}
async function pushOff() {
  const s = pushSub; pushSub = null;
  if (s) { try { await api('DELETE', 'push', {endpoint: s.endpoint}); } catch {} try { await s.unsubscribe(); } catch {} }
}
async function pushTest() { try { await api('POST', 'push/test'); toast('Sent. It should arrive in a few seconds.'); } catch (e) { toast(e.message); } }
const alertsBox = () => `<label class="check"><input type="checkbox" name="signin_alerts" ${S.user.settings.signin_alerts !== false ? 'checked' : ''}><span>Security alerts<span class="sub hint">When a new device signs in to your account, or your password changes. Sent to every device with notifications on.</span></span></label>`;
/* ---------- passkeys: Face ID, Touch ID, or another device's screen lock ---------- */
const PK = {
  // Browsers only offer passkeys on a web address with HTTPS (or localhost), never on a bare IP address.
  ok: () => !!window.PublicKeyCredential && isSecureContext && !/^[\d.]+$|:/.test(location.hostname),
  apple: () => /iPhone|iPad|Macintosh/.test(navigator.userAgent),
  how: () => PK.apple() ? 'Face ID or Touch ID' : 'a passkey',
  buf: s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - s.length % 4) % 4)), c => c.charCodeAt(0)).buffer,
  b64: b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''),
  prf: o => ({prf: {eval: {first: PK.buf(o.extensions.prf.eval.first)}}}),
  quiet: e => ['NotAllowedError', 'AbortError'].includes(e.name),  // cancelled, or Face ID didn't match: nothing to say
};
let passkeyList = null;
async function passkeySignIn(f) {
  $('.err', f).textContent = '';
  try {
    const {options: o} = await api('POST', 'passkeys/signin/start');
    const cred = await navigator.credentials.get({publicKey: {...o, challenge: PK.buf(o.challenge), extensions: PK.prf(o)}});
    const r = cred.response, prf = cred.getClientExtensionResults().prf?.results?.first;
    await api('POST', 'passkeys/signin', {id: cred.id, authenticator: PK.b64(r.authenticatorData), client: PK.b64(r.clientDataJSON), signature: PK.b64(r.signature), prf: prf && PK.b64(prf)});
    if (!/^#(join|receipt)=/.test(location.hash)) history.replaceState(null, '', location.pathname);
    tab = 'overview'; month = thisMonth(); boot();
  } catch (e) { if (!PK.quiet(e)) $('.err', f).textContent = e.message; }
}
function passkeysCard() {
  const list = passkeyList || [], day = t => new Date(t * 1000).toLocaleDateString('en-US', {month: 'short', day: 'numeric', year: 'numeric'});
  return `<section class="card pad"><div><h2>${PK.apple() ? 'Face ID and passkeys' : 'Passkeys'}</h2><p class="sub">Sign in with ${PK.how()} instead of typing your password. A passkey is two factors on its own, so no authenticator code is asked for.</p></div>
    ${list.map(p => `<div class="setrow"><span>${esc(p.name)}<br><span class="sub">Added ${day(p.created)}${p.used ? ` · last used ${day(p.used)}` : ''}</span></span><button class="mini danger" data-passkey="${esc(p.id)}">Remove</button></div>`).join('')}
    ${PK.ok() ? `<button class="${list.length ? 'ghost' : 'btn'}" data-act="addpasskey">Add a passkey</button>` : `<p class="sub">To add one, open Ledger at its web address with HTTPS, such as https://ledger.example.com. Passkeys don't work at an IP address.</p>`}</section>`;
}
function addPasskeySheet() {
  sheet(PK.apple() ? 'Turn on Face ID or Touch ID' : 'Add a passkey', `<p>${PK.apple() ? "Ledger will save a passkey in your iCloud Keychain, so your other Apple devices can use it too." : "Your device or password manager will save a passkey for Ledger."} You can still sign in with your password.</p>${cur}`, {
    label: 'Continue', done: 'Passkey added',
    save: async fd => {
      const {options: o} = await api('POST', 'passkeys/new', {current: fd.get('current')});
      if (S.user.encrypted && (await PublicKeyCredential.getClientCapabilities?.().catch(() => null))?.['extension:prf'] === false)
        throw Error("This browser can't use a passkey to unlock encrypted data. On an iPhone or iPad, that needs iOS 18 or later.");
      let cred;
      try {
        cred = await navigator.credentials.create({publicKey: {...o, challenge: PK.buf(o.challenge), user: {...o.user, id: PK.buf(o.user.id)},
          excludeCredentials: o.excludeCredentials.map(x => ({...x, id: PK.buf(x.id)})), extensions: {credProps: true, ...PK.prf(o)}}});
      } catch (e) { throw Error(e.name === 'InvalidStateError' ? 'This device already has a passkey for your account.' : PK.quiet(e) ? 'Cancelled.' : e.message); }
      const made = cred.getClientExtensionResults().prf;
      let secret = made?.results?.first;
      if (!secret && made?.enabled) {  // some devices only give the unlocking secret when the passkey is used, so use it once now
        try {
          const g = await navigator.credentials.get({publicKey: {challenge: crypto.getRandomValues(new Uint8Array(32)), rpId: o.rp.id, userVerification: 'required',
            allowCredentials: [{type: 'public-key', id: cred.rawId}], extensions: PK.prf(o)}});
          secret = g.getClientExtensionResults().prf?.results?.first;
        } catch (e) { if (!PK.quiet(e)) throw e; }
      }
      try {
        passkeyList = (await api('POST', 'passkeys', {attestation: PK.b64(cred.response.attestationObject), client: PK.b64(cred.response.clientDataJSON), prf: secret && PK.b64(secret)})).passkeys;
        S.user.passkeys = passkeyList.length;
      } catch (e) {  // not kept: tell the device's password manager to forget it, where it can
        PublicKeyCredential.signalUnknownCredential?.({rpId: o.rp.id, credentialId: PK.b64(cred.rawId)}).catch(() => {});
        throw e;
      }
    }});
}
function removePasskeySheet(id) {
  const p = (passkeyList || []).find(x => x.id === id);
  if (!p) return;
  sheet('Remove this passkey?', `<p><b>${esc(p.name)}</b> won't be able to sign in to Ledger any more. To stop your device offering it, also delete it from your passwords (on an iPhone: Settings, Passwords).</p>`, {
    label: 'Remove', done: 'Passkey removed', save: async () => { passkeyList = (await api('DELETE', 'passkeys/' + id)).passkeys; S.user.passkeys = passkeyList.length; }});
}
const loadPasskeys = () => api('GET', 'passkeys').then(r => { passkeyList = r.passkeys; S.user.passkeys = r.passkeys.length; if (tab === 'settings' && setTab === 'general') render(); }, () => {});
/* ---------- app lock: Face ID or the password when Ledger is opened, set per device and enforced by the server ---------- */
const LOCKS = [[null, 'Off'], [0, 'Every time Ledger opens'], [60, 'After 1 minute away'], [300, 'After 5 minutes away'], [900, 'After 15 minutes away']];
let hiddenAt = 0;
function lockView() {
  if (!S?.user) return boot();
  S.user.locked = true;
  data = people = trash = stats = null;  // nothing of the budget stays in the page
  if ($('#sheet').open) $('#sheet').close();
  const pk = S.user.passkeys > 0 && PK.ok();
  panel(`<div><h1>Ledger is locked</h1><p class="lead">${esc(S.user.name)}, ${pk ? 'use biometrics or your password to carry on.' : 'enter your password to carry on.'}</p></div>
    <form><label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="200"></label><p class="err" role="alert"></p>
    <button type="submit" class="${pk ? 'ghost' : 'btn'}">Unlock</button><button type="button" class="link" id="lockout">Sign out</button></form>
    ${pk ? '<button type="button" class="btn thumb" id="pkunlock">Unlock with Biometrics</button>' : ''}`);
  if (pk) $('.center').classList.add('hasthumb');
  const f = $('form');
  wire(f, async fd => { await api('POST', 'unlock', {password: fd.get('password')}); boot(); });
  $('#lockout').onclick = signOut;
  if (!pk) return;
  const btn = $('#pkunlock');
  let asking = null, pending = null;  // the request in progress, so a tap can replace the automatic one
  const unlock = async auto => {
    asking?.abort(); asking = new AbortController();
    const {signal} = asking;
    await pending;  // the browser allows one request at a time: let the cancelled one finish
    if (signal.aborted) return;  // tapped again meanwhile: that one goes ahead
    $('.err', f).textContent = '';
    let done;
    pending = new Promise(r => done = r);
    try {
      const {options: o} = await api('POST', 'unlock/start');
      const cred = await navigator.credentials.get({signal, publicKey: {...o, challenge: PK.buf(o.challenge), allowCredentials: o.allowCredentials.map(x => ({...x, id: PK.buf(x.id)}))}});
      const r = cred.response;
      await api('POST', 'unlock/passkey', {id: cred.id, authenticator: PK.b64(r.authenticatorData), client: PK.b64(r.clientDataJSON), signature: PK.b64(r.signature)});
      boot();
    } catch (e) { if (!auto && !signal.aborted && !PK.quiet(e)) $('.err', f).textContent = e.message; }
    finally { done(); }
  };
  btn.onclick = () => unlock(false);
  // Ask straight away, once, while the lock screen is showing. Locked as the phone went to the background:
  // wait until Ledger is back on screen. If the browser wants a tap first, the button is there.
  const ask = () => { if (document.body.contains(btn)) unlock(true); };
  if (!document.hidden) ask();
  else document.addEventListener('visibilitychange', function back() {
    if (document.hidden) return;
    document.removeEventListener('visibilitychange', back); ask();
  });
}
document.addEventListener('visibilitychange', () => {
  const after = S?.user?.lock_after;
  if (after == null || after === undefined || S.user.locked) return;
  if (document.hidden) {
    hiddenAt = Date.now();
    if (after === 0) {  // lock now, and cover the page before the phone takes its app-switcher picture
      fetch('/api/lock', {method: 'POST', keepalive: true, headers: {'X-Ledger': '1'}, body: '{}'}).catch(() => {});
      lockView();
    }
  } else if (hiddenAt && Date.now() - hiddenAt > after * 1000) lockView();
});
function appLockCard() {
  const v = S.user.lock_after ?? null, pk = S.user.passkeys > 0 && PK.ok();
  return `<section class="card pad"><div><h2>App lock</h2><p class="sub">Ask for ${pk ? `${PK.how()}, or your password,` : 'your password'} when Ledger is opened on this device. Each device has its own setting.${!pk && PK.ok() ? ' Add a passkey above to use Face ID or Touch ID instead.' : ''}</p></div>
    <label>Lock<select name="applock">${LOCKS.map(([k, label]) => `<option value="${k ?? ''}" ${k === v ? 'selected' : ''}>${label}</option>`).join('')}</select></label></section>`;
}
function twoFactorCard() {
  const on = S.user.totp_on;
  return `<section class="card pad"><div><h2>Two-factor sign-in</h2><p class="sub">Ask for a code from an authenticator app, as well as your password.${S.require_2fa ? ' Required by your administrator.' : ''}</p></div>
    <div class="setrow"><span>Status</span><b>${on ? 'On' : 'Off'}</b></div>
    ${on ? `<button class="ghost" data-act="backupcodes">New backup codes</button>${S.require_2fa ? '' : '<button class="ghost" data-act="off2fa">Turn off</button>'}` : '<button class="btn" data-act="on2fa">Turn on</button>'}</section>`;
}
function off2faSheet() {
  sheet('Turn off two-factor sign-in?', `<p>Only your password will be needed to sign in.</p>${cur}<label>Code from your app, or a backup code<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="20"></label>`, {
    label: 'Turn off', done: 'Two-factor sign-in is off',
    save: async fd => { await api('POST', '2fa/off', {current: fd.get('current'), code: fd.get('code')}); S = await api('GET', 'state'); }});
}
function backupCodesSheet() {
  sheet('New backup codes', `<p class="sub">Your old backup codes will stop working.</p>${cur}`, {label: 'Create codes', save: async fd => {
    const r = await api('POST', '2fa/backup', {current: fd.get('current')});
    sheet('Your new backup codes', `<div class="code backups">${r.backup.map(esc).join('<br>')}</div><p class="sub">Each signs you in once. Save them somewhere safe; they won't be shown again.</p>`, {});
    return true;
  }});
}
function require2faSheet() {
  const on = S.require_2fa;
  if (!on && !S.user.totp_on) return sheet('Turn it on for yourself first', '<p>Before requiring two-factor sign-in for everyone, turn it on for your own account in Settings, General.</p>', {});
  sheet(on ? 'Stop requiring two-factor sign-in?' : 'Require two-factor sign-in?', `<p>${on ? 'People can then turn it off for their own accounts.' : 'Everyone without it will have to set it up before they can use Ledger, the next time they open it.'}</p>${cur}`, {
    label: on ? 'Stop requiring' : 'Require it', done: 'Saved',
    save: async fd => { await api('PUT', '2fa/require', {required: !on, current: fd.get('current')}); S = await api('GET', 'state'); loadPeople(); }});
}
function remove2faSheet(id) {
  const p = people.people.find(x => x.id === id);
  sheet(`Turn off two-factor for ${esc(p.name)}?`, `<p>For when they've lost their phone and backup codes. They'll be told, and can sign in with just their password${S.require_2fa ? ', then set it up again' : ''}.</p>${cur.replace('Current', 'Your')}`, {
    label: 'Turn off', done: 'Turned off', save: async fd => { await api('DELETE', `people/${id}/2fa`, {current: fd.get('current')}); loadPeople(); }});
}
function pushCard() {
  const head = '<div><h2>Notifications</h2><p class="sub">Get told on this device when a scanned receipt is ready, and about sign-ins.</p></div>';
  const why = !isSecureContext ? `Notifications need HTTPS with a certificate this device trusts. You're using plain HTTP.`
    : !canPush() ? (isIOS() ? 'On an iPhone or iPad, add Ledger to your home screen first (Share, then Add to Home Screen), then open it from there.' : "This browser doesn't support notifications.")
    : Notification.permission === 'denied' ? "Blocked for this site. Allow notifications in your browser's or phone's settings, then reload." : '';
  if (why) return `<section class="card pad">${head}<p class="sub">${why}</p>${alertsBox()}</section>`;
  return `<section class="card pad">${head}<div class="setrow"><span>This device</span><b>${pushSub ? 'On' : 'Off'}</b></div>${pushSub ? '<button class="ghost" data-act="pushtest">Send a test</button><button class="ghost" data-act="pushoff">Turn off</button>' : '<button class="btn" data-act="pushon">Turn on</button>'}${alertsBox()}</section>`;
}
async function goReceipt(id, b = '') {
  if (b !== bid) { if (b && !S.shared.some(x => x.id === b)) return; await openBudget(b); }
  if (!$('#view')) { shell(); await load(); }
  await load(); openReceipt(id);
}
navigator.serviceWorker?.addEventListener('message', e => { if (S?.user && /^[0-9a-f]{16}$/.test(e.data?.receipt)) goReceipt(e.data.receipt, e.data.b || ''); });

/* ---------- start ---------- */
async function boot() {
  try { S = await api('GET', 'state'); }
  catch (e) { panel(`<p>${esc(e.message)}</p><button class="btn" id="retry">Try again</button>`); $('#retry').onclick = boot; return; }
  document.title = S.env === 'dev' ? 'Ledger (dev)' : 'Ledger';
  const opening = !boot.done;
  boot.done = true;
  if (S.user?.locked) return lockView();
  if (opening && S.user?.lock_after === 0) {  // "every time Ledger opens"
    try { await api('POST', 'lock'); } catch {}
    return lockView();
  }
  const invite = /^#invite=([\w-]+)$/.exec(location.hash)?.[1];
  if (!S.user) return authView(S.first_run || invite ? 'register' : 'login', invite);
  if (S.user.must_2fa) return setup2fa(true);
  if (bid && !cur_budget()) setBudget('');
  const join = /^#join=([\w-]+)$/.exec(location.hash)?.[1];
  if (!S.user.settings.onboarded) { setBudget(''); return wizard(); }
  if (join) {
    history.replaceState(null, '', location.pathname);
    try { const r = await api('POST', 'shared/join', {code: join}); setBudget(r.id); S = await api('GET', 'state'); toast('Joined shared budget'); }
    catch (e) { toast(e.message); }
  }
  if (cur_budget() && !cur_budget().onboarded) return wizard(cur_budget());
  const rec = /^#receipt=([0-9a-f]{16})(?:\.([0-9a-f]{16}))?$/.exec(location.hash);
  if (rec) history.replaceState(null, '', location.pathname);
  shell(); load().then(opened).then(() => rec && goReceipt(rec[1], rec[2] || ''));
  checkPush();
}
function authView(mode, invite) {
  const F = {
    name: '<label>Your name<input name="name" autocomplete="name" required maxlength="40"></label>',
    user: '<label>Username<input name="username" autocomplete="username" autocapitalize="none" spellcheck="false" required maxlength="32"></label>',
    pass: n => `<label>${n ? 'New password' : 'Password'}<input name="password" type="password" autocomplete="${n ? 'new-password' : 'current-password'}" required maxlength="200"></label>`,
    again: '<label>Confirm password<input name="again" type="password" autocomplete="new-password" required></label>',
    go: t => `<p class="err" role="alert"></p><button type="submit" class="btn">${t}</button>`
  };
  const enc = `<label class="check"><input type="checkbox" name="encrypt"><span>Encrypt my data<span class="sub hint">If off, anyone with the database file can read your data, and the administrator can reset your password. If on, you'll get a recovery code, and without it a forgotten password can't be reset.</span></span></label>`;
  const tls = S.first_run && S.https ? `<label class="check"><input type="checkbox" name="require_https"><span>Require HTTPS<span class="sub hint">Plain-HTTP visits are sent to this HTTPS address, and can't sign in.</span></span></label>` : '';
  const V = {
    login: ['Sign in', '', F.user + F.pass() + F.go('Sign in') + (PK.ok() ? `<button type="button" class="ghost" id="pksignin">Sign in with ${PK.how()}</button>` : '') + '<button type="button" class="link" data-m="recover">Forgot your password?</button>'],
    register: [S.first_run ? 'Welcome to Ledger' : 'Create your account',
      S.first_run ? 'Create the first account. It will be the administrator and can invite others.' : "You've been invited. Your budget is private to you.",
      (S.first_run ? '<label>Setup code<input name="setup" autocomplete="off" autocapitalize="characters" spellcheck="false" required><span class="sub hint">Shown when Ledger was installed. On the server, run: sudo ledger setup-code</span></label>' : '')
      + F.name + F.user.replace('Username', 'Username, for signing in') + F.pass(1) + F.again + '<p class="sub">At least 10 characters. A few unrelated words works well.</p>' + enc + tls + F.go('Create account') + (S.first_run ? '' : '<button type="button" class="link" data-m="login">Sign in instead</button>')],
    recover: ['Reset your password', 'Enter the recovery code you saved. No code? If your account isn\'t encrypted, the administrator can reset your password.',
      F.user + '<label>Recovery code<input name="recovery" autocomplete="off" autocapitalize="characters" spellcheck="false" required></label>' + F.pass(1) + F.again + F.go('Reset password') + '<button type="button" class="link" data-m="login">Back to sign in</button>']
  }[mode];
  panel(`<div><h1>${V[0]}</h1>${V[1] ? `<p class="lead">${V[1]}</p>` : ''}</div><form>${V[2]}</form>`);
  $$('[data-m]').forEach(b => b.onclick = () => authView(b.dataset.m));
  if ($('#pksignin')) $('#pksignin').onclick = () => passkeySignIn($('form'));
  wire($('form'), async fd => {
    const b = Object.fromEntries(fd);
    if (mode === 'register') { b.encrypt = 'encrypt' in b; b.require_https = 'require_https' in b; }
    if ('again' in b && b.again !== b.password) throw Error("The passwords don't match.");
    const r = await api('POST', mode, {...b, invite});
    if (!/^#(join|receipt)=/.test(location.hash)) history.replaceState(null, '', location.pathname);
    tab = 'overview'; month = thisMonth();
    r.two_factor ? codeView(r.ticket) : r.recovery ? recoveryView(r.recovery) : boot();
  });
  if (matchMedia('(hover:hover)').matches) $('input').focus();
}
function codeView(ticket) {
  panel(`<div><h1>Enter your code</h1><p class="lead">Open your authenticator app and enter the 6-digit code for Ledger. No phone? Use one of your backup codes.</p></div>
    <form><label>Code<input name="code" inputmode="numeric" autocomplete="one-time-code" autocapitalize="none" spellcheck="false" maxlength="20" required></label>
    <label class="check"><input type="checkbox" name="remember"> Don't ask again on this device for 30 days</label>
    <p class="err" role="alert"></p><button type="submit" class="btn">Sign in</button><button type="button" class="link" id="back">Back</button></form>`);
  $('#back').onclick = () => authView('login');
  const f = $('form');
  f.elements.code.oninput = e => { if (/^\d{6}$/.test(e.target.value.replace(/\s/g, ''))) f.requestSubmit(); };
  wire(f, async fd => {
    try { await api('POST', 'login/code', {ticket, code: fd.get('code'), remember: fd.has('remember')}); }
    catch (e) { f.elements.code.value = ''; f.elements.code.focus(); if (/took too long/.test(e.message)) setTimeout(() => authView('login'), 1500); throw e; }
    tab = 'overview'; month = thisMonth(); boot();
  });
  f.elements.code.focus();
}
function backupView(codes, done = boot, forced) {
  panel(`<div><h1>Save your backup codes</h1><p class="lead">If you lose your phone, each of these signs you in once. Keep them somewhere safe, away from your phone.</p></div>
    <div class="code backups">${codes.map(esc).join('<br>')}</div><button type="button" class="ghost" id="copycodes">Copy codes</button>
    <form><label class="check"><input type="checkbox" required> I've saved these codes</label><p class="err"></p><button type="submit" class="btn">${forced ? 'Continue' : 'Done'}</button></form>`);
  $('#copycodes').onclick = async () => { try { await navigator.clipboard.writeText(codes.join('\n')); toast('Copied'); } catch { toast('Select and copy the codes above'); } };
  wire($('form'), async () => done());
}
// Turning on two-factor sign-in. forced: the administrator requires it, so there's no way around it.
async function setup2fa(forced) {
  const title = 'Set up two-factor sign-in';
  const leave = forced ? '<button type="button" class="link" id="quit">Sign out</button>' : '<button type="button" class="link" id="quit">Cancel</button>';
  const step1 = `<div><h1 class="h2">${title}</h1><p class="lead">${forced ? 'Your administrator requires a code from an authenticator app, as well as your password, to sign in. ' : ''}You'll need an authenticator app, such as Google Authenticator, Microsoft Authenticator, 1Password or your phone's password manager.</p></div>
    <form><label>Your password<input type="password" name="current" autocomplete="current-password" required></label><p class="err" role="alert"></p><button type="submit" class="btn">Continue</button>${leave}</form>`;
  const go = (html, fn) => {
    if ($('#sheet').open) $('#sheet').close();
    panel(html);
    wire($('form'), fn);
    $('#quit').onclick = forced ? signOut : () => { shell(); load().then(() => { tab = 'settings'; render(); }); };
    return $('form');
  };
  go(step1, async fd => {
    const r = await api('POST', '2fa/start', {current: fd.get('current')});
    const qr = qrcode(0, 'M'); qr.addData(r.link); qr.make();
    const touch = matchMedia('(pointer:coarse)').matches;
    const f = go(`<div><h1 class="h2">Add Ledger to your app</h1><p class="lead">${touch ? 'Tap the button to open your authenticator app, or scan the code from another device.' : 'Scan this with your authenticator app.'}</p></div>
      ${touch ? `<a class="btn" href="${esc(r.link)}">Open in authenticator app</a>` : ''}
      <div class="qr">${qr.createSvgTag({cellSize: 5, margin: 3, scalable: true})}</div>
      <details><summary>Can't scan? Enter this key instead</summary><div class="code" style="font-size:15px">${esc(r.secret.match(/.{1,4}/g).join(' '))}</div></details>
      <form><label>Then enter the 6-digit code it shows<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="8" required></label><p class="err" role="alert"></p><button type="submit" class="btn">Turn on</button>${leave}</form>`, async fd => {
      const x = await api('POST', '2fa/confirm', {code: fd.get('code')});
      S = await api('GET', 'state');
      backupView(x.backup, forced ? boot : () => { shell(); load().then(() => { tab = 'settings'; render(); }); }, forced);
    });
    f.elements.code.focus();
  });
}
function recoveryView(code, done = boot) {
  panel(`<div><h1>Save your recovery code</h1><p class="lead">Your data is encrypted with your password. If you forget it, this code is the only way back in. Nobody, including the administrator, can reset it for you.</p></div>
    <div class="code">${esc(code)}</div>
    <form><label class="check"><input type="checkbox" required> I've saved this code somewhere safe</label><p class="err"></p><button type="submit" class="btn">Continue</button></form>`);
  wire($('form'), async () => done());
}

/* ---------- first-time setup ---------- */
const SUGGEST = [['🏠', 'Housing'], ['🛒', 'Groceries'], ['💡', 'Utilities'], ['🚗', 'Transportation'], ['🍽️', 'Dining out'], ['🩺', 'Health'], ['🛡️', 'Insurance'], ['🎬', 'Entertainment'], ['👕', 'Shopping'], ['🔁', 'Subscriptions'], ['🧸', 'Kids'], ['🐾', 'Pets'], ['✈️', 'Travel'], ['🎁', 'Gifts'], ['🏦', 'Savings']];
function wizard(shared) {
  const w = {step: 0, budget: 0, cats: SUGGEST.map(([icon, name]) => ({icon, name, on: false, limit_cents: 0}))};
  const draw = () => {
    const on = w.cats.filter(c => c.on);
    const body = [
      () => `<div><h1>${shared ? `Set up ${esc(shared.name)}` : 'How much do you want to spend each month?'}</h1><p class="lead">${shared ? 'How much do you want to spend together each month?' : 'Your total across everything.'} You can change it any time.</p></div><input class="big" name="budget" inputmode="decimal" placeholder="$0" aria-label="Monthly spending budget" autocomplete="off" value="${plain(w.budget)}">`,
      () => `<div><h1>What do you spend money on?</h1><p class="lead">Pick your categories. You can add sub-categories later in Budget.</p></div>
        <div class="chips">${w.cats.map((c, i) => `<label class="chip"><input type="checkbox" name="c${i}" ${c.on ? 'checked' : ''}><span>${esc(c.icon)} ${esc(c.name)}</span></label>`).join('')}</div>
        <div class="inline"><input id="own" maxlength="40" placeholder="Add your own" aria-label="Add your own category" autocomplete="off"><button type="button" class="ghost" id="ownadd">Add</button></div>`,
      () => `<div><h1>Divide up your budget</h1><p class="lead">Set an amount for each category, or leave any blank.</p></div>
        <p id="rest" class="num" aria-live="polite"></p>${on.map(c => `<label class="alloc"><span class="ico">${esc(c.icon || '•')}</span><span>${esc(c.name)}</span><input name="a${w.cats.indexOf(c)}" inputmode="decimal" placeholder="$0" autocomplete="off" value="${plain(c.limit_cents)}"></label>`).join('')}`
    ][w.step]();
    panel(`<div class="steps" role="img" aria-label="Step ${w.step + 1} of 3">${[0, 1, 2].map(i => `<i class="${i <= w.step ? 'on' : ''}"></i>`).join('')}</div>
      <form>${body}<p class="err" role="alert"></p><div class="foot">${w.step ? '<button type="button" class="ghost" id="back">Back</button>' : `<button type="button" class="link" id="quit">${shared ? 'Not now' : 'Sign out'}</button>`}<button type="submit" class="btn">${w.step === 2 ? 'Finish' : 'Continue'}</button></div></form>`, true);
    const f = $('form');
    const keep = strict => {
      const read = (n, what) => { const c = toCents(f.elements[n].value); if (Number.isNaN(c)) { if (strict) throw Error(`Enter ${what} as a number, like 250.`); return 0; } return c; };
      if (w.step === 0) w.budget = read('budget', 'your budget');
      if (w.step === 1) w.cats.forEach((c, i) => c.on = f.elements['c' + i].checked);
      if (w.step === 2) on.forEach(c => c.limit_cents = read('a' + w.cats.indexOf(c), c.name));
    };
    if (w.step === 1) {
      const add = () => { const n = $('#own').value.trim(); if (!n) return; keep(); w.cats.push({icon: '', name: n, on: true, limit_cents: 0}); draw(); $('#own').focus(); };
      $('#ownadd').onclick = add;
      $('#own').onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); add(); } };
    }
    if (w.step === 2) {
      const rest = () => {
        const left = w.budget - on.reduce((t, c) => t + (toCents(f.elements['a' + w.cats.indexOf(c)].value) || 0), 0);
        $('#rest').textContent = !w.budget ? '' : left < 0 ? `⚠ ${money(-left)} more than your ${money(w.budget)} budget` : `${money(left)} of ${money(w.budget)} left to assign`;
      };
      f.oninput = rest; rest();
    }
    if ($('#back')) $('#back').onclick = () => { keep(); w.step--; draw(); };
    if ($('#quit')) $('#quit').onclick = shared ? () => { setBudget(''); shell(); load(); } : signOut;
    wire(f, async () => {
      keep(true);
      if (w.step === 0 && !w.budget) throw Error('Enter an amount, like 3000.');
      if (w.step < 2 && !(w.step === 1 && !w.cats.some(c => c.on))) { w.step++; return draw(); }
      await api('POST', 'onboard', {budget_cents: w.budget, categories: w.cats.filter(c => c.on).map(({icon, name, limit_cents}) => ({icon, name, limit_cents}))});
      tab = 'overview'; await boot();
    });
    if (w.step === 0) f.elements.budget.focus();
    scrollTo(0, 0);
  };
  draw();
}

/* ---------- app shell ---------- */
async function signOut() { await pushOff(); try { await api('POST', 'logout'); } catch {} setBudget(''); data = people = null; history.replaceState(null, '', location.pathname); boot(); }
const themeBtn = () => { const d = document.documentElement.dataset.theme === 'dark'; return `<button class="iconbtn" data-act="theme" aria-label="Switch to ${d ? 'light' : 'dark'} mode" title="Switch to ${d ? 'light' : 'dark'} mode">${icon(d ? 'sun' : 'moon')}</button>`; };
function shell() {
  const nav = t => `<button class="nav" data-tab="${t}">${icon(t)}<span>${t === 'trends' ? 'Stats' : TABS[t]}</span></button>`;
  $('#app').innerHTML = `<div class="shell"><nav class="side" aria-label="Main">${brand()}${nav('overview')}${nav('activity')}<button class="btn add" data-act="add" aria-label="Add transaction">${icon('plus')}<span>Add transaction</span></button>${nav('budget')}${nav('trends')}${nav('settings')}
    <div class="me"><b>${esc(S.user.name)}</b><button class="iconbtn" data-act="signout" aria-label="Sign out" title="Sign out">${icon('out')}</button></div></nav>
    <main class="main" id="view"></main><button id="pill" hidden></button></div>`;
}
async function load() {
  const m = month, b0 = bid;
  try {
    const d = await api('GET', 'month?m=' + m);
    if (m !== month || b0 !== bid) return;
    data = d; found = []; render(); watchReceipts();
    if (tab === 'trends') loadStats();
    if (tab === 'settings') loadTrash();
  } catch (e) {
    if (e.status === 410 && bid) { setBudget(''); toast('You no longer have access to that budget'); return boot(); }
    if (m !== month || b0 !== bid || !$('#view')) return;
    $('#view').innerHTML = `<div class="empty"><p>${esc(e.message)}</p><button class="link" data-act="retry">Try again</button></div>`;
  }
}
async function loadPeople() {
  if (!S.user?.is_admin) return;
  try { people = await api('GET', 'people'); } catch { return; }
  if (tab === 'settings') render();
}
function monthPicker() {
  const [y, mo] = month.split('-');
  const label = new Date(y, mo - 1, 1).toLocaleDateString('en-US', {month: 'long', year: 'numeric'});
  return `<div class="month"><button class="iconbtn" data-shift="-1" aria-label="Previous month">${icon('left')}</button><b>${label}</b><button class="iconbtn" data-shift="1" aria-label="Next month">${icon('right')}</button></div>`;
}
function render() {
  if (!data || !$('#view')) return;
  $$('.nav').forEach(b => b.dataset.tab === tab ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
  document.body.dataset.tab = tab;
  const picker = monthPicker();
  $('#view').innerHTML = `<div class="mobilebrand">${switcher() || brand()}${themeBtn()}</div><div class="top"><div class="title"><h1>${TABS[tab]}</h1>${switcher()}</div>${tab === 'overview' || (tab === 'activity' && !filtering()) ? picker : ''}</div>${{overview, activity, budget, trends, settings}[tab]()}`;
  if (tab === 'activity' && filtering()) runSearch();
  drawProgress();
}

/* ---------- budget math ----------
   A category's budget covers its sub-categories. If sub-category budgets add up
   to more than the parent's own amount, the larger total is used. */
function tree() {
  const ex = data.transactions.filter(t => t.kind === 'expense');
  const own = c => sum(ex.filter(t => t.category_id === c.id));
  // A month shows the categories it had: not ones added later, and still ones removed later.
  const gone = c => c.archived && (!c.archived_m || c.archived_m <= month);
  const inUse = c => !gone(c) && !(c.created_m > month);
  return data.categories.filter(c => !c.parent).map(c => {
    const kids = data.categories.filter(k => k.parent === c.id).map(k => ({...k, archived: gone(k), spent: own(k)})).filter(k => inUse(k) || k.spent);
    const spent = own(c) + kids.reduce((t, k) => t + k.spent, 0);
    return {...c, archived: gone(c), kids, spent, limit: Math.max(c.limit_cents, kids.reduce((t, k) => t + (k.archived ? 0 : k.limit_cents), 0))};
  }).filter(c => (inUse(c) || c.spent));
}
// What categories add up to today, whichever month is being viewed.
const assignedNow = () => {
  const live = data.categories.filter(c => !c.archived);
  return live.filter(c => !c.parent).reduce((t, c) => t + Math.max(c.limit_now, live.filter(k => k.parent === c.id).reduce((a, k) => a + k.limit_now, 0)), 0);
};
const assigned = () => tree().reduce((t, c) => t + (c.archived ? 0 : c.limit), 0);
const meter = (spent, limit, kind = '') => {
  const p = limit ? spent / limit : 0, cls = kind || (p > 1 ? 'over' : p >= .9 && p < 1 ? 'near' : '');
  return `<div class="meter ${cls}"><i style="width:${Math.min(100, p * 100)}%"></i></div>`;
};
const pctOf = (a, b) => { const p = a / b * 100; return `${p > 0 && p < 1 ? '<1' : Math.round(p)}%`; };
const ofLimit = (s, l) => `<span class="amt">${money(s)}${l ? `<span class="sub"> / ${money(l)}</span>` : ''}</span>`;

function overview() {
  const cats = tree(), ex = data.transactions.filter(t => t.kind === 'expense');
  const income = sum(data.transactions.filter(t => t.kind === 'income')), spent = sum(ex);
  const fromIncome = !!data.settings.from_income;  // the budget is whatever income has come in this month
  const budget = fromIncome ? income : data.settings.budget_cents || assigned(), left = budget - spent;
  const saved = income ? `<span class="sub">${income >= spent ? `${money(income - spent)} saved` : `${money(spent - income)} more than came in`}</span>` : '';
  const hero = fromIncome && !income
    ? `<span class="sub">Spent this month</span><strong>${money(spent)}</strong><p class="sub">Your budget is this month's income, and none is recorded yet.</p>`
    : budget
    ? `<span class="sub">${left < 0 ? '⚠ Over budget by' : 'Left to spend'}</span><strong>${money(Math.abs(left))}</strong><div>${meter(spent, budget)}<p class="sub" style="margin-top:8px">${money(spent)} of ${money(budget)}${fromIncome ? ' income' : ''} spent</p></div>`
    : `<span class="sub">Spent this month</span><strong>${money(spent)}</strong><button class="link" data-tab="budget">Set a spending budget</button>`;
  const rows = cats.map(c => {
    // No budget of its own: the bar is its share of the month's spending budget instead
    const share = !c.limit && budget > 0 && !(fromIncome && !income), l = c.limit - c.spent;
    const state = (c.archived ? (c.ended ? `Ended after ${monYear(c.until)}` : 'Removed category') : !c.limit ? `No budget set${share && c.spent > 0 ? ` · ${pctOf(c.spent, budget)} of your ${fromIncome ? 'income' : 'monthly budget'}` : ''}` : l < 0 ? `⚠ ${money(-l)} over` : `${money(l)} left`)
      + (c.until && !c.archived ? ` · until ${monYear(c.until)}` : '');
    return `<button class="row" data-ovcat="${c.id}"><span class="ico">${esc(c.icon || '•')}</span><span class="grow"><span class="line"><span class="name">${esc(c.name)}</span>${ofLimit(c.spent, c.limit)}</span>${c.limit ? meter(c.spent, c.limit) : share ? meter(c.spent, budget, 'share') : ''}<span class="sub">${state}</span></span></button>` +
      c.kids.map(k => `<button class="row child" data-ovcat="${k.id}"><span class="grow"><span class="line"><span class="name">${esc(k.name)}${k.limit_cents && k.spent > k.limit_cents ? ' ⚠' : ''}</span>${ofLimit(k.spent, k.limit_cents)}</span>${k.limit_cents ? meter(k.spent, k.limit_cents) : ''}</span></button>`).join('');
  }).join('');
  const recent = purchases(data.transactions).slice(0, 7);
  const warn = (backupBad(S.backup) ? '<div class="card pad notice"><span>⚠ Backups aren\'t working.</span><button class="link" data-tab="settings" data-set="admin">See details</button></div>' : '') + (S.updates?.available && !updBusy(S.updates) ? `<div class="card pad notice info"><span>Ledger ${esc(S.updates.latest)} is available.</span><button class="link" data-tab="settings" data-set="admin">Update</button></div>` : '');
  return `${warn}${receiptCard()}<section class="stats"><div class="card hero">${hero}</div><div class="card"><span class="sub">Income</span><strong>${money(income)}</strong>${saved}</div><div class="card"><span class="sub">Spent</span><strong>${money(spent)}</strong></div></section>
  <div class="cols"><section class="card list"><div class="chead"><h2>Categories</h2><button class="link" data-tab="budget">Edit</button></div>${rows || '<div class="empty"><p>No categories yet.</p><button class="ghost" data-tab="budget">Add categories</button></div>'}</section>
  <div class="stack"><section class="card list"><div class="chead"><h2>Recent</h2>${recent.length ? '<button class="link" data-tab="activity">View all</button>' : ''}</div>${recent.map(t => txRow(t, true)).join('') || '<div class="empty"><p>No transactions this month.</p><button class="ghost" data-act="add">Add one</button></div>'}</section>${upcoming()}</div></div>`;
}
function catPurchases(id) {
  const c = data.categories.find(x => x.id === id);
  if (!c) return;
  const ids = [id, ...data.categories.filter(k => k.parent === id).map(k => k.id)];
  const list = purchases(data.transactions.filter(t => t.kind === 'expense' && ids.includes(t.category_id)));
  const n = catName(id), total = data.transactions.filter(t => t.kind === 'expense' && ids.includes(t.category_id)).reduce((a, t) => a + t.amount_cents, 0);
  sheet(`${esc(n.icon)} ${esc(n.name)}`, `<p class="sub">${mName(month, true)} · ${list.length} purchase${list.length === 1 ? '' : 's'} · ${exact(total)}</p>
    <div class="card list catlist">${list.length ? dayList(list) : '<div class="empty"><p>Nothing spent in this category this month.</p></div>'}</div>`, {});
  $('#sheet .catlist').onclick = e => {  // the sheet sits outside the page, so its rows need their own handler
    const b = e.target.closest('[data-tx],[data-receipt]');
    if (b) b.dataset.tx ? openTx(b.dataset.tx) : openReceipt(b.dataset.receipt);
  };
}
// newest first, each with its date
const dayList = list => [...list].sort((a, b) => b.date.localeCompare(a.date)).map(t => txRow(t, true)).join('');
function catName(id) {
  const c = data.categories.find(x => x.id === id), p = c?.parent && data.categories.find(x => x.id === c.parent);
  return {icon: c?.icon || p?.icon || '•', name: c ? (p ? `${p.name} › ${c.name}` : c.name) : ''};
}
// Members show their current name; someone who has left keeps the name saved with the entry.
const byName = t => cur_budget()?.members.find(m => m.id === t.by_id)?.name ?? t.by;
// A receipt is one purchase, though each category's share is its own transaction for the budget: show it as one row.
// A list filtered to some categories shows only the matching share, and says what the whole receipt came to.
function purchases(list) {
  const out = [], seen = {};
  for (const t of list) {
    if (!t.receipt) { out.push(t); continue; }
    const g = seen[t.receipt];
    if (g) { g.parts.push(t); g.amount_cents += t.amount_cents; g.items = [...g.items, ...(t.items || [])]; continue; }
    out.push(seen[t.receipt] = {...t, parts: [t], items: [...(t.items || [])]});
  }
  for (const g of out.filter(g => g.parts)) {
    const all = (data?.transactions || []).filter(x => x.receipt === g.receipt);
    if (all.length > g.parts.length) g.whole = all.reduce((n, x) => n + x.amount_cents, 0);
    if (g.parts.length > 1) g.category_id = [...g.parts].sort((a, b) => b.amount_cents - a.amount_cents)[0].category_id;  // the icon of its biggest share
  }
  return out;
}
function txRow(t, withDate) {
  const inc = t.kind === 'income', c = inc ? {icon: '💰', name: 'Income'} : catName(t.category_id);
  if (t.parts?.length > 1) c.name = t.parts.length > 2 ? `${t.parts.length} categories` : t.parts.map(x => catName(x.category_id).name.split(' › ').pop()).join(' + ');
  const meta = [t.note ? c.name : '', t.whole ? `part of a ${exact(t.whole)} receipt` : '', t.account_id ? acct(t.account_id)?.name ?? '' : '', bid ? byName(t) : '', t.recurring ? 'Repeats' : '', t.fuel?.quantity ? `${t.fuel.quantity.toFixed(1)} ${t.fuel.unit === 'liters' ? 'L' : 'gal'}` : t.receipt ? `Receipt, ${t.items.length} item${t.items.length === 1 ? '' : 's'}` : '', withDate ? dayName(t.date) : ''].filter(Boolean).join(' · ');
  return `<button class="row" ${t.receipt ? `data-receipt="${t.receipt}"` : `data-tx="${t.id}"`}><span class="ico">${esc(c.icon)}</span><span class="grow"><span class="line"><span class="name">${esc(t.note || c.name)}</span><span class="amt">${inc ? '+' : ''}${exact(t.amount_cents)}</span></span>${meta ? `<span class="sub">${esc(meta)}</span>` : ''}</span></button>`;
}
function dayName(d) {
  const [y, m, dd] = d.split('-');
  return d === today() ? 'Today' : new Date(y, m - 1, dd).toLocaleDateString('en-US', {weekday: 'short', month: 'short', day: 'numeric', ...(y === today().slice(0, 4) ? {} : {year: 'numeric'})});
}
function dayGroups(list) {
  const days = {};
  list.forEach(t => (days[t.date] ||= []).push(t));
  return Object.entries(days).map(([d, ts]) => `<h3>${dayName(d)}</h3><div class="card list">${purchases(ts).map(t => txRow(t)).join('')}</div>`).join('');
}
const catOptions = (sel, ok = c => !c.archived) => {
  const opt = (c, kid) => `<option value="${c.id}" ${c.id === sel ? 'selected' : ''}>${kid ? '   – ' : esc(c.icon) + ' '}${esc(c.name)}</option>`;
  return data.categories.filter(c => !c.parent).map(c => (ok(c) ? opt(c) : '') + data.categories.filter(k => k.parent === c.id && ok(k)).map(k => opt(k, true)).join('')).join('');
};

/* ---------- activity, search and filters ---------- */
const filtering = () => Object.keys(NOFILTER).some(k => F[k] !== NOFILTER[k]);
const filterCount = () => Object.keys(NOFILTER).filter(k => k !== 'q' && k !== 'from' && k !== 'to' && F[k] !== NOFILTER[k]).length;
function activity() {
  const sel = (n, o) => `<select name="${n}">${o.map(([v, t]) => `<option value="${esc(v)}" ${F[n] === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>`;
  const members = cur_budget()?.members ?? [];
  return `<form class="searchbar" data-form="search" role="search"><label class="searchbox">${icon('search')}<input type="search" name="q" placeholder="Search notes, categories, amounts" aria-label="Search all transactions" autocomplete="off" value="${esc(F.q)}"></label>
      <button type="button" class="ghost fbtn" data-act="filters" aria-expanded="${filtersOpen}">${icon('filter')}<span>Filters</span><b id="fcount">${filterCount() || ''}</b></button></form>
    <form class="card pad filters" data-form="filters" ${filtersOpen ? '' : 'hidden'}>
      <label>Type${sel('kind', [['', 'All'], ['expense', 'Expenses'], ['income', 'Income']])}</label>
      <label>Category<select name="cat"><option value="">All</option>${catOptions(F.cat, () => true)}</select></label>
      <label>Dates${sel('range', [['all', 'All time'], ['month', 'This month'], ['3', 'Last 3 months'], ['year', 'This year'], ['custom', 'Custom']])}</label>
      ${data.accounts.length ? `<label>Account<select name="account"><option value="">All</option>${data.accounts.map(a => `<option value="${a.id}" ${F.account === a.id ? 'selected' : ''}>${esc(acctName(a.id))}</option>`).join('')}<option value="none" ${F.account === 'none' ? 'selected' : ''}>No account</option></select></label>` : ''}
      ${members.length > 1 ? `<label>Added by${sel('who', [['', 'Anyone'], ...members.map(m => [m.id, m.name])])}</label>` : ''}
      <label class="custom" ${F.range === 'custom' ? '' : 'hidden'}>From<input type="date" name="from" value="${F.from}"></label>
      <label class="custom" ${F.range === 'custom' ? '' : 'hidden'}>To<input type="date" name="to" value="${F.to}"></label>
      <label>Smallest amount<input name="min" inputmode="decimal" autocomplete="off" placeholder="$0" value="${esc(F.min)}"></label>
      <label>Largest amount<input name="max" inputmode="decimal" autocomplete="off" placeholder="Any" value="${esc(F.max)}"></label>
      <button type="button" class="link" data-act="clearfilters">Clear all</button></form>
    <div id="results" class="activity" aria-live="polite">${filtering() ? '' : monthList()}</div>`;
}
const monthList = () => data.transactions.length ? dayGroups(data.transactions) : '<div class="card empty"><p>No transactions this month.</p><button class="ghost" data-act="add">Add one</button></div>';
function rangeDates() {
  const t = new Date();
  if (F.range === 'month') return [thisMonth() + '-01', ''];
  if (F.range === '3') return [iso(new Date(t.getFullYear(), t.getMonth() - 2, 1)), ''];
  if (F.range === 'year') return [t.getFullYear() + '-01-01', ''];
  return F.range === 'custom' ? [F.from, F.to] : ['', ''];
}
let found = [];
async function runSearch() {
  const n = runSearch.n = (runSearch.n || 0) + 1, b0 = bid, p = new URLSearchParams(), [from, to] = rangeDates();
  Object.entries({q: F.q, kind: F.kind, cat: F.cat, who: F.who, account: F.account, from, to}).forEach(([k, v]) => v && p.set(k, v));
  for (const k of ['min', 'max']) { const c = toCents(F[k]); if (F[k] && !Number.isNaN(c)) p.set(k, c); }
  try {
    const d = await api('GET', 'search?' + p);
    if (n !== runSearch.n || b0 !== bid || tab !== 'activity' || !filtering()) return;
    found = d.transactions;
    const totals = [d.expense && `${exact(d.expense)} spent`, d.income && `${exact(d.income)} income`].filter(Boolean).join(', ');
    const shown = d.count > found.length ? d.count : purchases(found).length;  // a receipt's shares are one purchase
    $('#results').innerHTML = `<p class="sub found">${d.count ? `${shown} transaction${shown === 1 ? '' : 's'}${totals ? ' · ' + totals : ''}${d.count > found.length ? ` · showing the newest ${found.length}` : ''}` : ''}</p>` +
      (d.count ? dayGroups(found) : '<div class="card empty"><p>Nothing matches.</p><button class="ghost" data-act="clearfilters">Clear search</button></div>');
  } catch (e) { if (n === runSearch.n && $('#results')) $('#results').innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}
function filterChanged(wait) {
  const was = !!$('.top .month'), now = filtering();
  $('#fcount').textContent = filterCount() || '';
  $$('.custom').forEach(l => l.hidden = F.range !== 'custom');
  clearTimeout(filterChanged.t);
  if (!now) { runSearch.n = (runSearch.n || 0) + 1; $('#results').innerHTML = monthList(); }
  else filterChanged.t = setTimeout(runSearch, wait);
  if (was === now) {  // the month picker doesn't apply to search results
    if (now) $('.top .month').remove(); else $('.top').insertAdjacentHTML('beforeend', monthPicker());
  }
}

/* ---------- trends ---------- */
async function loadTrends() {
  const n = trendN, b0 = bid;
  try {
    const d = await api('GET', 'trends?n=' + n);
    if (n !== trendN || b0 !== bid) return;
    trend = d.months; if (tab === 'trends') render();
  } catch (e) { if (tab === 'trends') toast(e.message); }
}
const mName = (m, long) => { const [y, mo] = m.split('-'); return new Date(y, mo - 1, 1).toLocaleDateString('en-US', long ? {month: 'long', year: 'numeric'} : {month: 'short'}); };
const loadStats = () => statView === 'trends' ? loadTrends() : loadStatistics();
function periodDates() {
  const t = new Date(), y = t.getFullYear(), m = t.getMonth(), d = (a, b, c) => iso(new Date(a, b, c));
  return {month: [d(y, m, 1), today()], last: [d(y, m - 1, 1), d(y, m, 0)], m3: [d(y, m - 2, 1), today()], m12: [d(y, m - 11, 1), today()],
    year: [d(y, 0, 1), today()], lastyear: [d(y - 1, 0, 1), d(y - 1, 11, 31)], all: ['', today()], custom: [SF.from, SF.to || today()]}[SF.period];
}
async function loadStatistics() {
  const n = loadStatistics.n = (loadStatistics.n || 0) + 1, b0 = bid, [from, to] = periodDates(), p = new URLSearchParams();
  Object.entries({from, to, account: statView === 'accounts' ? '' : SF.account, cat: SF.cat}).forEach(([k, v]) => v && p.set(k, v));
  try {
    const d = await api('GET', 'statistics?' + p);
    if (n !== loadStatistics.n || b0 !== bid || statView === 'trends') return;
    stats = d; if (tab === 'trends') render();
  } catch (e) { if (tab === 'trends' && n === loadStatistics.n) toast(e.message); }
}
function trends() {
  const nav = `<div class="seg statnav">${Object.entries({trends: 'Trends', purchases: 'Purchases', accounts: 'Accounts'}).map(([k, v]) => `<button type="button" data-stat="${k}" ${k === statView ? 'aria-current="true"' : ''}>${v}</button>`).join('')}</div>`;
  return nav + (statView === 'trends' ? trendView() : statFilters() + (!stats ? '<p class="empty">Loading…</p>' : statView === 'purchases' ? purchaseView() : accountView()));
}
function statFilters() {
  const P = {month: 'This month', last: 'Last month', m3: 'Last 3 months', m12: 'Last 12 months', year: 'This year', lastyear: 'Last year', all: 'All time', custom: 'Custom dates'};
  const c = SF.period === 'custom' ? '' : 'hidden';
  return `<div class="statbar"><select data-sf="period" aria-label="Period">${Object.entries(P).map(([k, v]) => `<option value="${k}" ${k === SF.period ? 'selected' : ''}>${v}</option>`).join('')}</select>
    <label class="sfcustom" ${c}>From<input type="date" data-sf="from" value="${SF.from}"></label><label class="sfcustom" ${c}>To<input type="date" data-sf="to" value="${SF.to}"></label>
    ${statView === 'purchases' && data.accounts.length ? `<select data-sf="account" aria-label="Account"><option value="">All accounts</option>${data.accounts.map(a => `<option value="${a.id}" ${SF.account === a.id ? 'selected' : ''}>${esc(acctName(a.id))}</option>`).join('')}<option value="none" ${SF.account === 'none' ? 'selected' : ''}>No account</option></select>` : ''}
    <select data-sf="cat" aria-label="Category"><option value="">All categories</option>${catOptions(SF.cat, () => true)}</select></div>`;
}
const pct = (a, b) => b ? Math.round(100 * a / b) : 0;
// A ranked list with a bar for size. Rows: {name, icon, value, sub, attr}.
function ranked(title, rows, note = '') {
  const max = Math.max(...rows.map(x => x.value), 1);
  return `<section class="card list ranked"><div class="chead"><h2>${title}</h2><span class="sub">${note}</span></div>${rows.map(x => `<${x.attr ? `button ${x.attr}` : 'div'} class="row">${x.icon ? `<span class="ico">${esc(x.icon)}</span>` : ''}<span class="grow"><span class="line"><span class="name">${esc(x.name)}</span><span class="amt">${money(x.value)}</span></span><span class="meter"><i style="width:${Math.max(0, x.value / max * 100)}%"></i></span><span class="sub">${x.sub}</span></span></${x.attr ? 'button' : 'div'}>`).join('')}</section>`;
}
const buys = n => `${n} purchase${n === 1 ? '' : 's'}`;
function purchaseView() {
  const x = stats;
  if (!x.count) return '<div class="card empty"><p>No purchases match.</p></div>';
  const d = x.previous === null ? null : x.total - x.previous;
  const change = d === null ? '' : !x.previous ? 'Nothing the period before' : d === 0 ? 'Same as the period before' : `${d > 0 ? '▲' : '▼'} ${money(Math.abs(d))} (${pct(Math.abs(d), x.previous)}%) ${d > 0 ? 'more' : 'less'} than the period before`;
  const tile = (n, v, sub = '') => `<div class="card"><span class="sub">${n}</span><strong>${v}</strong>${sub ? `<span class="sub">${sub}</span>` : ''}</div>`;
  const dayN = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'], wm = Math.max(...x.weekday, 1);
  const big = x.largest.map(p => `<button class="row" ${p.receipt ? `data-receipt="${p.receipt}"` : `data-tx="${p.id}"`}><span class="ico">${esc(catName(p.category_id).icon)}</span><span class="grow"><span class="line"><span class="name">${esc(p.note || catName(p.category_id).name)}</span><span class="amt">${exact(p.amount_cents)}</span></span><span class="sub">${[dayName(p.date), acctName(p.account_id)].filter(Boolean).map(esc).join(' · ')}</span></span></button>`).join('');
  const fuel = Object.entries(x.fuel).map(([u, f]) => `<div class="setrow"><span>${f.quantity.toFixed(1)} ${u} in ${f.count} fill-up${f.count === 1 ? '' : 's'}</span><b>${exact(f.total)}</b></div><p class="sub">Average $${(f.total / 100 / f.quantity).toFixed(3)} per ${u === 'liters' ? 'liter' : 'gallon'}</p>`).join('');
  return `<section class="stats four">${tile('Total spent', money(x.total), change)}${tile('Purchases', x.count)}${tile('Average purchase', money(Math.round(x.total / x.count)))}${tile('Average per day', money(Math.round(x.total / x.days)), `over ${x.days} day${x.days === 1 ? '' : 's'}`)}</section>
  <div class="statgrid"><div class="stack">
    ${ranked('By category', x.categories.map(g => ({name: catName(g.key).name, icon: catName(g.key).icon, value: g.total, sub: `${pct(g.total, x.total)}% of spending`, attr: `data-bycat="${g.key}"`})), SF.cat ? 'Tap again to clear' : 'Tap to focus')}
    ${x.stores.length ? ranked('Stores and payees', x.stores.slice(0, 10).map(g => ({name: g.label, value: g.total, sub: `${buys(g.count)} · ${money(Math.round(g.total / g.count))} average · last ${dayName(g.last)}`})), x.store_count > 10 ? `Top 10 of ${x.store_count}` : '') : ''}
  </div><div class="stack">
    <section class="card list"><div class="chead"><h2>Largest purchases</h2></div>${big}</section>
    <section class="card pad"><h2>By day of the week</h2><div class="chart small" data-n="7">${x.weekday.map((v, i) => `<button class="bar" aria-label="${dayN[i]}: ${money(v)}"><span class="tip">${dayN[i]}: ${money(v)}</span><i style="height:${v > 0 ? Math.max(1.5, v / wm * 100) : 0}%"></i><em>${dayN[i].slice(0, 3)}</em></button>`).join('')}</div></section>
    ${x.items.length ? ranked('Items from receipts', x.items.slice(0, 10).map(g => ({name: g.label, value: g.total, sub: `Bought ${g.count} time${g.count === 1 ? '' : 's'} · ${exact(Math.round(g.total / g.count))} average · last ${exact(g.price)}`})), x.item_count > 10 ? `Top 10 of ${x.item_count}` : '') : ''}
    ${fuel ? `<section class="card pad"><h2>Fuel</h2>${fuel}</section>` : ''}
  </div></div>`;
}
function accountView() {
  const x = stats;
  if (!data.accounts.length) return '<div class="card empty"><p>Add the cards, bank accounts or cash you pay with, then see what you spend on each.</p><button class="ghost" data-act="newaccount">Add account</button></div>';
  const by = Object.fromEntries(x.accounts.map(a => [a.id, a])), none = {spent: 0, income: 0, count: 0, months: {}, top: null, last: ''};
  const list = [...data.accounts.filter(a => !a.archived || by[a.id]).map(a => ({...none, ...by[a.id], id: a.id, name: acctName(a.id), icon: ATYPES[a.type][0], type: ATYPES[a.type][1] + (a.archived ? ', removed' : '')})),
    ...(by.none ? [{...by.none, name: 'No account', icon: '•', type: 'Not assigned'}] : [])].sort((a, b) => b.spent - a.spent);
  const months = [...new Set(x.accounts.flatMap(a => Object.keys(a.months)))].sort().slice(-12), top = list[0];
  const tile = (n, v, sub = '') => `<div class="card"><span class="sub">${n}</span><strong>${v}</strong>${sub ? `<span class="sub">${sub}</span>` : ''}</div>`;
  const assigned = x.all_spent - (by.none?.spent || 0);
  return `<section class="stats tri">${tile('Spent on all accounts', money(x.all_spent))}${tile('Used most', top?.spent ? esc(top.name) : '–', top?.spent ? `${money(top.spent)}, ${pct(top.spent, x.all_spent)}% of spending` : '')}${tile('Assigned to an account', x.all_spent ? pct(assigned, x.all_spent) + '%' : '–', by.none?.spent ? `${money(by.none.spent)} not assigned` : '')}</section>
  <div class="acctgrid">${list.map(a => {
    const m = Math.max(...months.map(k => a.months[k] || 0), 1);
    const line = (n, v) => `<div class="setrow"><span class="sub">${n}</span><span class="num">${v}</span></div>`;
    return `<section class="card pad acctcard"><div class="setrow"><span class="grow"><b class="name">${a.icon} ${esc(a.name)}</b><br><span class="sub">${a.type}</span></span><b class="num">${money(a.spent)}</b></div>
      <div class="meter"><i style="width:${pct(a.spent, x.all_spent)}%"></i></div>
      ${line('Share of spending', pct(a.spent, x.all_spent) + '%')}${line('Purchases', a.count)}${line('Average purchase', a.count ? money(Math.round(a.spent / a.count)) : '–')}${line('Top category', a.top ? esc(catName(a.top).name) : '–')}${line('Last used', a.last ? dayName(a.last) : '–')}${a.income ? line('Money in', '+' + money(a.income)) : ''}
      ${months.length > 1 ? `<div class="line"><span class="sub">${mName(months[0])} – ${mName(months.at(-1))}</span><span class="spark" role="img" aria-label="Spending by month">${months.map(k => `<i title="${mName(k, true)}: ${money(a.months[k] || 0)}" style="height:${a.months[k] ? Math.max(6, a.months[k] / m * 100) : 0}%"></i>`).join('')}</span></div>` : ''}
      ${a.count ? `<button class="link" data-byaccount="${a.id}">See purchases</button>` : ''}</section>`;
  }).join('')}</div>`;
}
function trendView() {
  if (!trend) return '<p class="empty">Loading…</p>';
  const all = t => Object.values(t.by).reduce((a, b) => a + b, 0);
  const inCat = id => { const ids = [id, ...data.categories.filter(c => c.parent === id).map(c => c.id)]; return t => ids.reduce((a, i) => a + (t.by[i] || 0), 0); };
  const val = trendCat === '' ? all : trendCat === 'income' ? t => t.income : trendCat === 'saved' ? t => t.income - all(t) : inCat(trendCat);
  const firstIdx = trend.findIndex(t => t.income || all(t));
  if (firstIdx < 0) return '<div class="card empty"><p>Trends appear once you have some transactions.</p><button class="ghost" data-act="add">Add one</button></div>';
  // Averages use complete months only, from the first month with any activity.
  const done = trend.slice(firstIdx, -1), avg = f => done.length ? Math.round(done.reduce((a, t) => a + f(t), 0) / done.length) : null;
  const vals = trend.map(val), max = Math.max(...vals.map(Math.abs), 1), now = vals.at(-1), top = done.length ? done.reduce((a, t) => val(t) > val(a) ? t : a) : null;
  const tops = data.categories.filter(c => !c.parent).map(c => ({...c, f: inCat(c.id)})).map(c => ({...c, total: trend.reduce((a, t) => a + c.f(t), 0)})).filter(c => c.total).sort((a, b) => b.total - a.total);
  const name = trendCat === '' ? 'Spending' : trendCat === 'income' ? 'Income' : trendCat === 'saved' ? 'Saved' : data.categories.find(c => c.id === trendCat)?.name ?? '';
  const bars = trend.map((t, i) => {
    const cur = i === trend.length - 1, label = `${mName(t.m, true)}${cur ? ' so far' : ''}: ${money(vals[i])}`;
    return `<button class="bar ${cur ? 'cur' : ''}" data-bar="${i}" aria-label="${esc(label)}"><span class="tip">${esc(label)}</span><i class="${vals[i] < 0 ? 'neg' : ''}" style="height:${vals[i] ? Math.max(1.5, Math.abs(vals[i]) / max * 100) : 0}%"></i><em>${mName(t.m)}</em></button>`;
  }).join('');
  const spark = f => { const v = trend.map(f), m = Math.max(...v, 1); return `<span class="spark" aria-hidden="true">${v.map((x, i) => `<i class="${i === v.length - 1 ? 'cur' : ''}" style="height:${x ? Math.max(6, x / m * 100) : 0}%"></i>`).join('')}</span>`; };
  const a = avg(val);
  return `<div class="trendbar"><select name="trendcat" aria-label="Show"><option value="">All spending</option><option value="income" ${trendCat === 'income' ? 'selected' : ''}>Income</option><option value="saved" ${trendCat === 'saved' ? 'selected' : ''}>Saved (income − spending)</option>${catOptions(trendCat, () => true)}</select>
      <div class="seg" role="radiogroup" aria-label="Period">${[6, 12, 24].map(n => `<label><input type="radio" name="trendn" value="${n}" ${n === trendN ? 'checked' : ''}><span>${n} mo</span></label>`).join('')}</div></div>
    <section class="stats tri"><div class="card"><span class="sub">Monthly average</span><strong>${a === null ? '–' : money(Math.round(a / 100) * 100)}</strong></div><div class="card"><span class="sub">Highest month</span><strong>${top && val(top) ? money(val(top)) : '–'}</strong><span class="sub">${top && val(top) ? mName(top.m, true) : ''}</span></div><div class="card"><span class="sub">This month so far</span><strong>${money(now)}</strong></div></section>
    <section class="card pad"><div class="line"><h2>${esc(name)} by month</h2><span class="sub">up to ${money(max === 1 ? 0 : max)}</span></div><div class="chart" data-n="${trend.length}">${bars}</div>
      <details><summary>Show as a table</summary><div class="scroll"><table><thead><tr><th>Month</th><th>${esc(name)}</th></tr></thead><tbody>${trend.map((t, i) => `<tr><td>${mName(t.m, true)}${i === trend.length - 1 ? ' (so far)' : ''}</td><td>${exact(vals[i])}</td></tr>`).reverse().join('')}</tbody></table></div></details></section>
    <section class="card list catlist"><div class="chead"><h2>By category</h2><span class="sub">Average per month</span></div>${tops.map(c => { const v = avg(c.f); return `<button class="row" data-trend="${c.id}" ${c.id === trendCat ? 'aria-current="true"' : ''}><span class="ico">${esc(c.icon || '•')}</span><span class="grow name">${esc(c.name)}</span>${spark(c.f)}<span class="amt tavg">${v === null ? '–' : money(Math.round(v / 100) * 100)}</span></button>`; }).join('') || '<p class="empty">No spending in this period.</p>'}</section>`;
}

/* ---------- payment accounts ---------- */
const ATYPES = {credit: ['💳', 'Credit card'], debit: ['💳', 'Debit card'], bank: ['🏦', 'Bank account'], cash: ['💵', 'Cash'], other: ['👛', 'Other']};
const acct = id => data.accounts.find(a => a.id === id);
const acctName = id => { const a = acct(id); return a ? a.name + (a.last4 ? ` ··${a.last4}` : '') : ''; };
const acctOptions = sel => data.accounts.filter(a => !a.archived || a.id === sel).map(a => `<option value="${a.id}" ${a.id === sel ? 'selected' : ''}>${ATYPES[a.type][0]} ${esc(acctName(a.id))}</option>`).join('');
const acctField = (sel, label = 'Account') => data.accounts.some(a => !a.archived || a.id === sel) ? `<label>${label}<select name="account"><option value="">None</option>${acctOptions(sel)}</select></label>` : '';
const defaultAcct = () => data.accounts.find(a => a.default && !a.archived)?.id ?? null;
const accountsCard = () => `<section class="card list"><div class="chead"><h2>Payment accounts</h2><button class="link" data-act="newaccount">Add account</button></div>${data.accounts.filter(a => !a.archived).map(a =>
  `<button class="row" data-account="${a.id}"><span class="ico">${ATYPES[a.type][0]}</span><span class="grow"><span class="line"><span class="name">${esc(acctName(a.id))}</span>${a.default ? '<span class="sub">Default</span>' : ''}</span><span class="sub">${ATYPES[a.type][1]}</span></span></button>`).join('') || '<p class="empty">Add the cards, bank accounts or cash you pay with to track what you spend on each.</p>'}</section>`;
function accountSheet(a) {
  sheet(a ? 'Edit account' : 'Add account', `<label>Name<input name="name" maxlength="40" autocomplete="off" placeholder="Everyday Visa" value="${esc(a?.name)}" ${a ? '' : 'autofocus'}></label>
    <label>Type<select name="type">${Object.entries(ATYPES).map(([k, [i, n]]) => `<option value="${k}" ${k === (a?.type ?? 'credit') ? 'selected' : ''}>${i} ${n}</option>`).join('')}</select></label>
    <label>Last 4 digits (optional)<input name="last4" inputmode="numeric" maxlength="4" autocomplete="off" value="${esc(a?.last4)}"></label><p class="sub">Scanned receipts that show these digits are filed here. Never enter a full card number.</p>
    <label class="check"><input type="checkbox" name="default" ${a?.default ? 'checked' : ''}> Use by default for new expenses</label>`, {
    save: async fd => { await api(a ? 'PUT' : 'POST', 'accounts' + (a ? '/' + a.id : ''), {name: fd.get('name'), type: fd.get('type'), last4: fd.get('last4'), default: fd.has('default')}); },
    del: a && (async () => { await api('DELETE', 'accounts/' + a.id); }), delLabel: 'Remove account', undo: a && `restore/accounts/${a.id}`});
}

/* ---------- recurring ---------- */
const FREQS = {weekly: 'Every week', biweekly: 'Every 2 weeks', monthly: 'Every month', quarterly: 'Every 3 months', yearly: 'Every year'};
const ruleName = x => x.note || (x.kind === 'income' ? 'Income' : catName(x.category_id).name);
function ruleRow(x, sub) {
  const inc = x.kind === 'income';
  return `<button class="row" data-rule="${x.id}"><span class="ico">${inc ? '💰' : esc(catName(x.category_id).icon)}</span><span class="grow"><span class="line"><span class="name">${esc(ruleName(x))}</span><span class="amt">${inc ? '+' : ''}${exact(x.amount_cents)}</span></span><span class="sub">${sub}</span></span></button>`;
}
function upcoming() {
  const lim = iso(new Date(Date.now() + 31 * 864e5)), list = data.recurring.filter(x => x.next && x.next <= lim).sort((a, b) => a.next < b.next ? -1 : 1).slice(0, 5);
  return list.length ? `<section class="card list"><div class="chead"><h2>Upcoming</h2><button class="link" data-tab="budget">Manage</button></div>${list.map(x => ruleRow(x, dayName(x.next))).join('')}</section>` : '';
}
const recurringCard = () => `<section class="card list"><div class="chead"><h2>Recurring</h2><button class="link" data-act="newrule">Add recurring</button></div>${[...data.recurring].sort((a, b) => (a.next || '9') < (b.next || '9') ? -1 : 1).map(x =>
  ruleRow(x, `${FREQS[x.freq]} · ${x.paused ? 'Paused' : x.next ? 'next ' + dayName(x.next) : 'Ended'}`)).join('') || '<p class="empty">Rent, paychecks and subscriptions can add themselves.</p>'}</section>`;

/* ---------- receipts ---------- */
const MAX_PHOTOS = 4, MAX_PIECES = 6;
async function shrink(file) {
  // Re-encoding keeps uploads small and drops location data from the photo.
  let img;
  try { img = await createImageBitmap(file); } catch { throw Error(/heic|heif/i.test(file.type + file.name) ? "This browser can't read HEIC photos. Use Safari, or save it as a JPEG first." : "That file isn't an image this browser can read."); }
  // A long screenshot keeps its text size, and is cut into pieces when it's sent (pieces()).
  const tall = img.height / img.width > 1.8;
  const k = Math.min(1, 1100 / Math.min(img.width, img.height), (tall ? 14000 : 3600) / Math.max(img.width, img.height));
  const c = document.createElement('canvas');
  c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
  return c;
}
// Vision models read a very tall image poorly, or not at all, so long screenshots go as overlapping pieces of a
// normal shape, like photos of a long receipt taken top to bottom.
function pieces(c) {
  const h = Math.round(c.width * 1.5);
  if (c.height <= h * 1.2) return [c];
  const n = Math.ceil((c.height - h) / (h * .88)) + 1, step = (c.height - h) / (n - 1);
  return Array.from({length: n}, (_, i) => {
    const t = document.createElement('canvas'); t.width = c.width; t.height = h;
    t.getContext('2d').drawImage(c, 0, Math.round(i * step), c.width, h, 0, 0, c.width, h);
    return t;
  });
}
// JPEG for sending, made in the background by the browser (toBlob doesn't hold up the page the way toDataURL does)
const jpeg = c => new Promise((ok, no) => c.toBlob(b => {
  if (!b) return no(Error("That photo couldn't be prepared. Try another."));
  const r = new FileReader(); r.onload = () => ok(r.result.split(',')[1]); r.onerror = () => no(Error("That photo couldn't be prepared.")); r.readAsDataURL(b);
}, 'image/jpeg', .85));
// Receipts on their way to the server, shown in the Receipts card until it has them
// (one that couldn't be sent stays, to try again, until it's sent or removed; only in this page, not saved anywhere)
let sending = [];
async function sendReceipt(parts, extra, b0, job = {b: b0, kind: extra.kind || '', parts, extra}) {
  job.failed = ''; if (!sending.includes(job)) sending.push(job);
  if (tab === 'overview' && b0 === bid) render();
  try {
    await api('POST', 'receipts', {images: (await Promise.all(parts)).flat(), ...extra}, b0);
    sending = sending.filter(x => x !== job);
    if (b0 === bid) { toast(extra.kind === 'pump' ? 'Reading the pump' : 'Reading your receipt'); await load(); }
  } catch (e) {  // nothing changed on the server, which may be out of reach: just show it can be tried again
    job.failed = e.message;
    toast(`Couldn't send the ${extra.kind === 'pump' ? 'photo' : 'receipt'}. ${e.message}`, () => sendReceipt(parts, extra, b0, job), 'Try again');
    if (tab === 'overview' && b0 === bid) render();
  }
}
function scanSheet(kind = '') {
  if (!S.scanning) {
    sheet('Set up scanning first', `<p>To read photos, Ledger needs an AI: an Ollama server on your network, or an online service such as Google Gemini or ChatGPT. ${S.user.is_admin ? "It takes about a minute to connect one." : 'Ask your administrator to set it up in Settings.'}</p><p class="sub">Until then, you can enter a receipt by hand.</p>${S.user.is_admin ? '<button type="button" class="btn" id="goscan">Set up scanning</button>' : ''}<button type="button" class="ghost" id="gohand">Enter by hand</button>`, {});
    if ($('#goscan')) $('#goscan').onclick = scanningSheet;
    $('#gohand').onclick = manualReceipt;
    return;
  }
  let taken = '';
  const shots = [], pump = kind === 'pump', most = pump ? 1 : MAX_PHOTOS, touch = matchMedia('(pointer:coarse)').matches;
  const f = sheet(pump ? 'Scan a gas pump' : 'Scan a receipt', `<p class="sub">${pump ? 'After fueling, fill the photo with the sale, gallons and price. Tilt to avoid glare.' : 'Lay it flat in good light and get the whole receipt in. For a long one, add photos from top to bottom. Screenshots of online orders work too.'}</p>
    <div class="shots"></div>${touch ? '' : '<p class="sub">You can also drag an image here or paste one.</p>'}
    <div class="pick">${touch ? `<label class="ghost">${icon('camera')} Take photo<input type="file" accept="image/*" capture="environment" hidden></label>` : ''}<label class="ghost">${icon('upload')} Upload image<input type="file" accept="image/*" ${pump ? '' : 'multiple'} hidden></label></div>`, {
    label: 'Scan',
    save: async fd => {
      if (!shots.length) throw Error('Add a photo first.');
      if (shots.reduce((n, x) => n + x.n, 0) > MAX_PIECES) throw Error('These screenshots are too long to read together. Remove one, or scan one order at a time.');
      // Closes straight away: the photos were prepared as they were added, and they're sent in the background.
      $('#sheet').close();
      sendReceipt(shots.map(x => x.parts), pump ? {kind, taken} : {}, bid);
      return true;
    }});
  const draw = () => {
    $('.shots', f).replaceChildren(...shots.map(({c}, i) => {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'shot'; b.setAttribute('aria-label', `Remove photo ${i + 1}`);
      const t = document.createElement('canvas'); t.height = 220; t.width = Math.round(c.width * 220 / c.height); t.getContext('2d').drawImage(c, 0, 0, t.width, t.height);
      b.append(t, '×'); b.onclick = () => { shots.splice(i, 1); draw(); };
      return b;
    }));
    $('.pick', f).hidden = shots.length >= most;
  };
  const addFiles = async files => {
    if (!files.length) return;
    $('.err', f).textContent = '';
    try {
      for (const x of [...files].slice(0, most - shots.length)) {
        const c = await shrink(x), cut = pieces(c), parts = Promise.all(cut.map(jpeg));
        parts.catch(() => {});  // reported when it's sent
        shots.push({c, n: cut.length, parts}); taken = iso(new Date(x.lastModified));
      }
    }
    catch (e) { $('.err', f).textContent = e.message; }
    draw();
  };
  $$('input[type=file]', f).forEach(i => i.onchange = async () => { await addFiles([...i.files]); i.value = ''; });
  f.ondragover = e => { e.preventDefault(); f.classList.add('drop'); };
  f.ondragleave = e => { if (!f.contains(e.relatedTarget)) f.classList.remove('drop'); };
  f.ondrop = e => { e.preventDefault(); f.classList.remove('drop'); addFiles([...e.dataTransfer.files]); };
  const paste = e => { if (!f.isConnected) return document.removeEventListener('paste', paste); addFiles([...e.clipboardData.files]); };
  document.addEventListener('paste', paste);
}
function receiptCard() {
  const going = sending.filter(x => x.b === bid);
  if (!data.receipts.length && !going.length) return '';
  const text = {reading: 'Reading…', review: 'Ready to review', failed: "Couldn't be read"};
  return `<section class="card list waiting"><div class="chead"><h2>Receipts</h2></div>${going.map((x, i) => x.failed
    ? `<div class="setcat"><button class="row" data-resend="${i}"><span class="ico">⚠</span><span class="grow"><span class="name">${x.kind === 'pump' ? 'Gas pump' : 'New receipt'}</span><br><span class="sub">Couldn't send. Tap to try again</span></span></button><button class="mini danger" data-unsend="${i}">Remove</button></div>`
    : `<div class="row"><span class="ico"><span class="spin"></span></span><span class="grow"><span class="name">${x.kind === 'pump' ? 'Gas pump' : 'New receipt'}</span><br><span class="sub">Sending…</span></span></div>`).join('')}${data.receipts.map(x => `<button class="row" data-receipt="${x.id}"><span class="ico">${x.status === 'reading' ? '<span class="spin"></span>' : x.status === 'failed' ? '⚠' : x.kind === 'pump' ? '⛽' : '🧾'}</span><span class="grow"><span class="name">${esc(x.merchant || (x.kind === 'pump' ? 'Gas pump' : 'New receipt'))}</span>${bid ? ` <span class="sub">${esc(x.by)}</span>` : ''}${x.status === 'reading' ? `<span class="prog" data-progress="${x.id}">${bar(x.progress)}<span class="sub">${progressText(x.progress)}</span></span>` : `<br><span class="sub">${text[x.status]}</span>`}</span></button>`).join('')}</section>`;
}
function progressText(p) {
  if (!p || p.stage === 'queued') return 'Waiting its turn';
  const left = p.left > 90 ? `about ${Math.round(p.left / 60)} min left` : p.left > 20 ? 'about a minute left' : 'almost done';
  const what = {looking: 'Looking at the photo', reading: p.kind === 'pump' ? 'Reading the numbers' : `Reading items${p.n ? ` · ${p.n} found` : ''}`, sorting: `Choosing categories · ${p.n} of ${p.of}`, checking: `Second opinion · ${p.n} of ${p.of}`}[p.stage];
  return p.stage !== 'looking' || p.left > 20 ? `${what} · ${left}` : what;
}
const ring = p => `<span class="ring" style="--p:${p?.percent ?? 0}"></span>`;
const bar = p => `<div class="meter work" role="progressbar" aria-valuenow="${p?.percent ?? 0}" aria-valuemin="0" aria-valuemax="100" aria-label="Reading receipt"><i style="width:${p?.percent ?? 0}%"></i></div>`;
// Update progress in place, wherever it's showing.
function drawProgress() {
  const busy = data?.receipts.filter(x => x.status === 'reading') ?? [], pill = $('#pill');
  if (pill) {
    pill.hidden = !busy.length || tab === 'overview';
    if (busy.length) { pill.innerHTML = `${ring(busy[0].progress)}<span>${busy.length > 1 ? `${busy.length} receipts` : 'Receipt'} · ${busy[0].progress?.percent ?? 0}%</span>`; pill.dataset.receipt = busy[0].id; pill.setAttribute('aria-label', 'Receipt being read'); }
  }
  busy.forEach(x => $$(`[data-progress="${x.id}"]`).forEach(el => { el.innerHTML = `${bar(x.progress)}<span class="sub">${progressText(x.progress)}</span>`; }));
}
// Watch receipts being read, and say when they're done.
function watchReceipts() {
  clearTimeout(watchReceipts.t);
  drawProgress();
  if (!data?.receipts.some(x => x.status === 'reading')) return;
  const b0 = bid;
  watchReceipts.t = setTimeout(async () => {
    if (!S?.user || bid !== b0 || !data) return;
    if (document.hidden) return watchReceipts();
    try {
      const was = data.receipts.filter(x => x.status === 'reading').map(x => x.id), d = await api('GET', 'receipts');
      if (bid !== b0 || !data) return;
      data.receipts = d.receipts;
      const fin = d.receipts.find(x => was.includes(x.id) && x.status !== 'reading');
      if (fin) {
        if (tab === 'overview') render();
        if ($(`#sheet[open] [data-progress="${fin.id}"]`)) openReceipt(fin.id);
        else toast(fin.status === 'review' ? 'Receipt ready' : "A receipt couldn't be read", () => openReceipt(fin.id), fin.status === 'review' ? 'Review' : 'Details');
      }
    } catch {}
    watchReceipts();
  }, 2000);
}
async function openReceipt(id) {
  let x;
  try { x = await api('GET', 'receipts/' + id); } catch (e) { return toast(e.message); }
  const b0 = bid, del = async () => { await api('DELETE', 'receipts/' + id); };
  const photos = n => Array.from({length: n}, (_, i) => `<img src="/api/receipts/${id}/image/${i}${bid ? '?b=' + bid : ''}" alt="Receipt photo ${i + 1}" loading="lazy">`).join('');
  if (x.status === 'reading') return sheet('Reading receipt', `<div class="prog" data-progress="${id}">${bar(x.progress)}<span class="sub">${progressText(x.progress)}</span></div><p class="sub">You can close this and carry on. Ledger will tell you when it's ready.</p><details><summary>Show photo</summary><div class="photos">${photos(x.images)}</div></details>`, {del, delLabel: 'Discard', undo: `restore/receipts/${id}`});
  if (x.status === 'failed') {
    sheet("Couldn't read receipt", `<p class="err">${esc(x.error)}</p>${S.user.is_admin && /Ollama server any more|doesn't offer the model|refused the API key/.test(x.error) ? '<button type="button" class="ghost" id="fixmodel">Install or change models</button>' : ''}<button type="button" class="ghost" id="byhand">Enter it by hand</button><div class="photos">${photos(x.images)}</div>`, {
    label: 'Try again', done: 'Reading again', save: async () => { await api('POST', `receipts/${id}/scan`, {}); }, del, delLabel: 'Discard', undo: `restore/receipts/${id}`});
    if ($('#fixmodel')) $('#fixmodel').onclick = scanningSheet;
    $('#byhand').onclick = () => reviewReceipt({...blankReceipt(), status: 'failed', images: x.images, account_id: x.account_id, ...(x.kind === 'pump' ? {kind: 'pump', date: x.taken, items: [{k: -1, name: 'Fuel', amount_cents: 0, category_id: null}]} : {})}, id, b0, photos, del);
    return;
  }
  if (x.status === 'saved') return viewReceipt(x, id, b0, photos, del);
  reviewReceipt(x, id, b0, photos, del);
}
// A saved receipt, to look at. Edit opens it in the editor.
function viewReceipt(x, id, b0, photos, del) {
  const pump = x.kind === 'pump', fuel = x.fuel;
  const sub = x.items.reduce((t, i) => t + i.amount_cents, 0);
  const part = 'tax_cents' in x ? [['Tax', x.tax_cents], ['Tips and fees', x.fees_cents], ['Discounts', -(x.discount_cents || 0)]] : [['Tax, tips and discounts', x.extra_cents]];
  const gift = x.credit_cents && x.count_credit === false ? x.credit_cents : 0, total = sub + (x.extra_cents || 0);
  const row = (label, cents, cls = '') => `<div class="setrow ${cls}"><span>${label}</span><span class="num">${exact(cents)}</span></div>`;
  const items = x.items.map(i => { const c = catName(i.category_id);
    return `<div class="setrow"><span>${esc(i.name)}<br><span class="sub">${esc(c.icon)} ${esc(c.name)}</span></span><span class="num">${exact(i.amount_cents)}</span></div>`; }).join('');
  const about = [dayName(x.date), acctName(x.account_id), bid && x.by_id ? byName(x) : ''].filter(Boolean).map(esc).join(' · ');
  sheet(esc(x.merchant || (pump ? 'Gas' : 'Receipt')), `
    <p class="sub">${about}</p>
    ${fuel ? `<p class="num">${[fuel.quantity && `${fuel.quantity.toFixed(3)} ${fuel.unit || 'units'}`, fuel.price && `$${fuel.price.toFixed(3)} each`, esc(fuel.grade)].filter(Boolean).join(' · ')}</p>` : ''}
    <div class="receiptview">${items}</div>
    <div class="receiptview totals">${pump && !x.extra_cents ? '' : row('Subtotal', sub) + part.filter(([, v]) => v).map(([l, v]) => row(l, v)).join('')}
      ${gift ? `${row('Paid with a gift card, not counted', -gift)}` : ''}
      ${row('<b>Total</b>', total - gift, 'strong')}</div>
    ${x.credit_cents && !gift ? `<p class="sub">${exact(x.credit_cents)} of this was paid with a gift card, store credit or points, and counts as spending.</p>` : ''}
    ${x.images ? `<details><summary>Show photo</summary><div class="photos">${photos(x.images)}</div></details>` : ''}
    <button type="button" class="btn" id="editreceipt">Edit</button>`,
    {del, delLabel: pump ? 'Delete' : 'Delete receipt', doneDel: 'Deleted', undo: `restore/receipts/${id}`});
  $('#sheet').classList.add('wide');
  $('#editreceipt').onclick = () => reviewReceipt(x, id, b0, photos, del);
}
const blankReceipt = () => ({status: 'new', merchant: '', date: today(), date_sure: true, extra_cents: 0, images: 0, items: [{k: -1, name: '', amount_cents: 0, category_id: null}]});
const manualReceipt = () => reviewReceipt(blankReceipt(), null, bid, () => '', null);
// id is null for a receipt entered by hand.
function reviewReceipt(x, id, b0, photos, del) {
  const pump = x.kind === 'pump', fuel = x.fuel, saved = x.status === 'saved', used = x.items.map(i => i.category_id);
  // Show what deserves a look: new items and inconsistencies. Familiar ones are tucked away.
  const focus = x.status === 'review' && !pump;
  let items = x.items.map(i => ({...i, known: focus && i.by === 'memory'})), showKnown = false;
  // Receipts saved before these were separate have one amount: shown as tax if it added, as a discount if it took off.
  const part = 'tax_cents' in x ? {tax: x.tax_cents, fees: x.fees_cents || 0, discount: x.discount_cents || 0}
    : {tax: Math.max(x.extra_cents || 0, 0), fees: 0, discount: Math.max(-(x.extra_cents || 0), 0)};
  const f = sheet(pump ? (saved ? 'Gas' : 'Review gas') : saved ? 'Receipt' : x.status === 'review' ? 'Review receipt' : 'Enter a receipt', `
    ${x.duplicate && !saved ? '<p class="warn">⚠ You already saved one with this store, date and total. Discard this if it\'s the same.</p>' : ''}${x.note ? `<p class="err">${esc(x.note)}</p>` : ''}${!saved ? (x.checks || []).map(c => `<p class="warn">⚠ ${esc(c)}</p>`).join('') : ''}
    ${x.images ? `<details><summary>Show photo</summary><div class="photos">${photos(x.images)}</div></details>` : ''}
    ${fuel ? `<p class="num">${[fuel.quantity && `${fuel.quantity.toFixed(3)} ${fuel.unit || 'units'}`, fuel.price && `$${fuel.price.toFixed(3)} each`, esc(fuel.grade)].filter(Boolean).join(' · ')}</p>${saved ? '' : fuel.checked === true ? '<p class="sub">✓ The numbers on the pump agree with each other.</p>' : `<p class="warn">⚠ ${fuel.checked === false ? "The sale, quantity and price don't agree. Check the amount against the photo." : fuel.total_read ? "The amount couldn't be confirmed from the other numbers, so check it." : "The sale amount couldn't be read, so this was worked out. Check it."}</p>`}` : ''}
    <div class="half"><label>${pump ? 'Station (optional)' : 'Store'}<input name="merchant" maxlength="60" autocomplete="off" value="${esc(x.merchant)}"></label><label><span>Date${!saved && !x.date_sure ? ' <b class="warn">check</b>' : ''}</span><input type="date" name="date" value="${x.date}"></label></div>
    ${acctField(x.account_id ?? (x.status === 'saved' ? null : x.status === 'review' ? x.account_id : defaultAcct()))}${saved ? '' : x.last4 && !x.account_id ? `<p class="sub">The receipt shows a card ending in ${esc(x.last4)}, which isn't one of your accounts.</p>` : x.last4 && x.account_id ? `<p class="sub">Chosen from the card ending in ${esc(x.last4)}. Change it if that's wrong.</p>` : ''}
    <p id="unsure" aria-live="polite"></p><p id="allgood" class="sub"></p><div id="lines"></div>
    <button type="button" class="link" id="addline" ${pump ? 'hidden' : ''}>Add an item</button>
    <div class="thirds" ${pump && !x.extra_cents ? 'hidden' : ''}>${[['tax', 'Tax', part.tax], ['fees', 'Tips and fees', part.fees], ['discount', 'Discounts', part.discount]].map(([n, label, v]) =>
      `<label>${label}<input name="${n}" inputmode="decimal" autocomplete="off" value="${v ? (v / 100).toFixed(2) : ''}" placeholder="0.00"></label>`).join('')}</div>
    <p class="sub" id="offnote"></p>
    ${x.credit_cents ? `<label class="check"><input type="checkbox" name="countcredit" ${(saved ? x.count_credit !== false : S.user.settings.count_gift_cards !== false) ? 'checked' : ''}><span>Count the ${exact(x.credit_cents)} paid with a gift card as spending<span class="sub hint">Gift cards, store credit and points all count here. Leave this off to count only what was charged.</span></span></label>` : ''}
    <p id="sumline" class="num"></p><p class="sub">${pump ? '' : 'Each category becomes one transaction, with tax, tips and discounts shared between them. '}Ledger learns each item when you save.${x.images ? ' The photo is erased 60 days after scanning; the items stay.' : ''}</p>`, {
    label: saved ? 'Save changes' : 'Save', del, delLabel: saved ? (pump ? 'Delete' : 'Delete receipt') : 'Discard', doneDel: 'Deleted', undo: id && `restore/receipts/${id}`,
    save: async fd => {
      if (!items.length) throw Error('Add at least one item.');
      if (items.some(i => !i.category_id)) { $('.line.ask', f)?.scrollIntoView({block: 'center'}); throw Error('Choose a category for every item.'); }
      if (items.some(i => !i.name.trim())) { if ($('#known')) $('#known').open = true; throw Error('Every item needs a name.'); }
      if (items.some(i => !i.amount_cents)) { if ($('#known')) $('#known').open = true; } if (items.some(i => !i.amount_cents)) throw Error('Every item needs an amount, like 12.50.');
      const [tax, fees, discount] = ['tax', 'fees', 'discount'].map(n => signed(fd.get(n)));
      if ([tax, fees, discount].some(Number.isNaN)) throw Error('Enter tax, tips and discounts as amounts, like 3.91.');
      await api(id ? 'PUT' : 'POST', 'receipts/' + (id || 'manual'), {merchant: fd.get('merchant'), date: fd.get('date'), tax_cents: tax, fees_cents: Math.abs(fees), discount_cents: Math.abs(discount), ...(x.credit_cents ? {credit_cents: x.credit_cents, count_credit: fd.get('countcredit') === 'on'} : {}), account_id: fd.get('account') || null, items: items.map(({k, name, amount_cents, category_id, off_cents}) => ({k, name, amount_cents, category_id, ...(off_cents ? {off_cents} : {})}))}, b0);
      if (x.credit_cents) S.user.settings.count_gift_cards = fd.get('countcredit') === 'on';
      const m = String(fd.get('date')).slice(0, 7);
      if (m !== month) {  // filed under another month, such as an online order from weeks ago: say where it went
        $('#sheet').close(); await load();
        toast(`Saved in ${mName(m, true)}`, () => { month = m; return load(); }, 'Show');
        return true;
      }
    }});
  $('#sheet').classList.add('wide');
  const signed = v => { v = String(v ?? '').trim(); const neg = /^[-−]/.test(v), c = toCents(v.replace(/^[-−]/, '')); return neg ? -c : c; };
  const ok = c => !c.archived || used.includes(c.id);
  const totals = () => {
    const v = n => signed(f.elements[n].value) || 0;
    const left = items.filter(i => !i.category_id).length, add = items.reduce((t, i) => t + (i.amount_cents || 0), 0) + v('tax') + Math.abs(v('fees')) - Math.abs(v('discount'));
    const fresh = focus ? items.filter(i => !i.known).length : 0;
    const tied = items.reduce((t, i) => t + (i.off_cents || 0), 0);
    $('#offnote').textContent = tied ? `Discounts include ${exact(tied)} of savings printed under items. Each comes off its own item's category.` : '';
    $('#unsure').textContent = left ? `${left} item${left === 1 ? ' needs' : 's need'} a category` : '';
    $('#allgood').textContent = !focus || left ? '' : fresh ? `${fresh} item${fresh === 1 ? '' : 's'} to check` : x.duplicate ? '' : '✓ Nothing new here. Check the date and total, then save.';
    const off = x.total_cents ? add - x.total_cents : 0;
    const gift = x.credit_cents && !f.elements.countcredit.checked ? x.credit_cents : 0;
    $('#sumline').innerHTML = `<b>Total ${exact(add)}</b>${gift ? ` · ${exact(add - gift)} counts as spending` : ''}${off ? ` <span class="warn">⚠ The receipt says ${exact(x.total_cents)}. Check for a missed or misread item.</span>` : ''}`;
  };
  const draw = () => {
    const row = (i, n) => {
      const live = id => !i.category_id && id && data.categories.find(c => c.id === id && !c.archived), g = live(i.guess), g2 = live(i.guess2);
      return `<div class="line ${i.category_id ? '' : 'ask'}" data-n="${n}"><div class="l1"><input name="n" maxlength="80" aria-label="Item" autocomplete="off" value="${esc(i.name)}"><input name="a" inputmode="decimal" aria-label="Amount" autocomplete="off" value="${i.amount_cents ? (i.amount_cents / 100).toFixed(2) : ''}"><button type="button" class="iconbtn" data-rm aria-label="Remove ${esc(i.name)}">${icon('x')}</button></div>
        ${i.means && norm(i.means) !== norm(i.name) ? `<span class="sub">${esc(i.means)}</span>` : ''}${i.off_cents ? `<span class="sub">Savings −${exact(i.off_cents)}, in Discounts</span>` : ''}
        <div class="l2"><select name="c" aria-label="Category for ${esc(i.name)}"><option value="">Choose a category…</option>${catOptions(i.category_id, ok)}</select>${g ? `<button type="button" class="mini" data-guess>${esc(catName(g.id).name)}?</button>${g2 ? `<button type="button" class="mini" data-guess2>${esc(catName(g2.id).name)}?</button>` : ''}` : i.by === 'memory' ? '<span class="sub">Remembered</span>' : focus && i.by === 'ai' ? '<span class="sub">New</span>' : ''}</div></div>`;
    };
    const all = items.map((i, n) => [i, n]), look = all.filter(([i]) => !i.known), known = all.filter(([i]) => i.known);
    $('#lines').innerHTML = look.map(a => row(...a)).join('') + (known.length ? `<details id="known" ${showKnown ? 'open' : ''}><summary>${known.length} familiar item${known.length === 1 ? '' : 's'}, ${exact(known.reduce((t, [i]) => t + i.amount_cents, 0))}</summary><div class="knownlist">${known.map(a => row(...a)).join('')}</div></details>` : '');
    if ($('#known')) $('#known').ontoggle = e => showKnown = e.target.open;
    totals();
  };
  const norm = v => v.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const pick = (n, c) => { Object.assign(items[n], {category_id: c || null, by: null}); const y = $('#sheet').scrollTop; draw(); $('#sheet').scrollTop = y; };
  $('#lines').onclick = e => {
    const n = +e.target.closest('[data-n]')?.dataset.n;
    if (e.target.closest('[data-rm]')) {
      const off = items[n].off_cents || 0, d = f.elements.discount;
      if (off) d.value = (Math.max(0, (signed(d.value) || 0) - off) / 100).toFixed(2);
      items.splice(n, 1); draw();
    }
    else if (e.target.closest('[data-guess]')) pick(n, items[n].guess);
    else if (e.target.closest('[data-guess2]')) pick(n, items[n].guess2);
  };
  $('#lines').onchange = e => { if (e.target.name === 'c') pick(+e.target.closest('[data-n]').dataset.n, e.target.value); };
  f.oninput = e => {
    const i = items[e.target.closest('[data-n]')?.dataset.n];
    if (e.target.name === 'n') i.name = e.target.value;
    if (e.target.name === 'a') i.amount_cents = signed(e.target.value) || 0;
    if (['a', 'tax', 'fees', 'discount'].includes(e.target.name)) totals();
    if (e.target.name === 'countcredit') totals();
  };
  // Past choices fill in categories as you type names, with or without AI.
  f.addEventListener('change', async e => {
    if (e.target.name !== 'n') return;
    const i = items[e.target.closest('[data-n]')?.dataset.n];
    if (!i || i.category_id || !i.name.trim()) return;
    try {
      const g = await api('POST', 'receipts/suggest', {store: f.elements.merchant.value, name: i.name}, b0);
      if (i.category_id || !items.includes(i) || !f.isConnected || !(g.category_id || g.guess)) return;
      Object.assign(i, {category_id: g.category_id, guess: g.guess, by: g.category_id ? 'memory' : null});
      const a = document.activeElement, n = a.closest?.('[data-n]')?.dataset.n, name = a.name;
      draw();
      if (n !== undefined && name) $(`[data-n="${n}"] [name=${name}]`)?.focus();
    } catch {}
  });
  $('#addline').onclick = () => { items.push({k: -1, name: '', amount_cents: 0, category_id: null}); draw(); $('#lines .line:last-child input').focus(); };
  draw();
}
async function memorySheet() {
  let m;
  try { m = (await api('GET', 'memory')).items; } catch (e) { return toast(e.message); }
  const live = id => data.categories.some(c => c.id === id && !c.archived);
  const f = sheet('Remembered items', `<p class="sub">Used to sort your receipts. To change one, change its category on a receipt, or forget it here to be asked again.</p><div class="trash">${m.map(x => `<div class="setrow"><span class="grow"><span class="name">${esc(x.label)}</span><br><span class="sub">${x.mixed ? 'Different each time' : esc(live(x.category_id) ? catName(x.category_id).name : 'Removed category')}${x.store ? ' · ' + esc(x.store) : ''}</span></span><button type="button" class="mini danger" data-forget="${x.id}">Forget</button></div>`).join('') || '<p class="sub">Nothing yet. Choices you make while reviewing receipts appear here.</p>'}</div>`, {});
  $$('[data-forget]', f).forEach(b => b.onclick = async () => { try { await api('DELETE', 'memory/' + b.dataset.forget); b.closest('.setrow').remove(); } catch (e) { $('.err', f).textContent = e.message; } });
}
async function scanningSheet() {
  let v;
  try { v = await api('GET', 'scanning'); } catch (e) { return toast(e.message); }
  const f = sheet('Receipt scanning', `<label>AI that reads receipts<select name="provider">${Object.entries(AIS).map(([k, a]) => `<option value="${k}" ${k === v.provider ? 'selected' : ''}>${a.label}</option>`).join('')}</select></label>
    <p class="sub" id="ainote"></p>
    <label id="urlf">${'Address'}<input name="url" autocomplete="off" autocapitalize="none" spellcheck="false" value="${esc(v.provider === 'gemini' || v.provider === 'openai' ? '' : v.url)}"></label>
    <label id="keyf">API key<input name="key" type="password" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="300"><span class="sub hint" id="keyhint"></span></label>
    <button type="button" class="ghost" id="connect">Connect</button>
    <div id="models" class="stack" hidden><label>Reads the photo<select name="model"></select></label><label>Chooses categories<select name="text_model"></select></label><label>Second opinion on categories<select name="check_model"></select></label><p class="sub" id="mnote"></p></div>
    <div id="installs" class="stack" hidden><h3>Install models</h3><div id="pulls"></div><div class="inline"><input id="other" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="120" placeholder="Another model, like qwen3.5:4b" aria-label="Another model to install"><button type="button" class="ghost" id="pullother">Install</button></div><p class="sub">Your Ollama server downloads these from the internet, several gigabytes each. You can close this while it works.</p></div>`, {
    save: async fd => {
      if ($('#models').hidden) throw Error('Connect first.');
      if (!fd.get('model')) throw Error('Choose a model that can read photos.');
      await api('PUT', 'scanning', {provider: fd.get('provider'), url: fd.get('url'), key: fd.get('key'), model: fd.get('model'), text_model: fd.get('text_model'), check_model: fd.get('check_model')}); S = await api('GET', 'state');
    },
    del: v.url && (async () => { await api('PUT', 'scanning', {url: ''}); S = await api('GET', 'state'); }), delLabel: 'Turn off scanning', doneDel: 'Turned off'});
  // Installing: recommended models, any chosen one that's missing, and anything in progress.
  let server = null, pulls = [];
  const gb = n => (n / 1e9).toFixed(1);
  const drawPulls = () => {
    if (!f.isConnected || !server) return;
    const has = n => server.models.some(m => m.name === n), mine = pulls.filter(p => p.url === server.url);
    const names = [...new Set([...server.recommended.map(m => m.name), ...[v.model, v.text_model, v.check_model].filter(n => n && !has(n)), ...mine.map(p => p.model)])];
    $('#pulls').innerHTML = names.map(n => {
      const rec = server.recommended.find(m => m.name === n), p = mine.find(x => x.model === n), run = p?.state === 'running';
      const pct = p?.of ? Math.floor(100 * p.n / p.of) : 0;
      const note = run ? (p.of && p.n < p.of ? `${gb(p.n)} of ${gb(p.of)} GB` : p.of ? 'Finishing…' : 'Starting…') : p?.state === 'failed' ? `<span class="err">${esc(p.error)}</span>` : rec ? `${rec.use} · ${rec.gb} GB` : '';
      return `<div class="pullrow"><div class="setrow"><span class="grow"><span class="name">${esc(n)}</span>${rec ? ' <span class="sub">recommended</span>' : ''}</span>${run ? `<button type="button" class="mini danger" data-stop="${esc(n)}">Stop</button>` : has(n) ? '<span class="sub">✓ Installed</span>' : `<button type="button" class="mini" data-pull="${esc(n)}">${p?.state === 'failed' ? 'Try again' : 'Install'}</button>`}</div>${run ? `<div class="meter work" role="progressbar" aria-label="Installing ${esc(n)}" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${pct}%"></i></div>` : ''}<span class="sub">${note}</span></div>`;
    }).join('');
  };
  const watch = async () => {
    clearTimeout(watch.t);
    if (!f.isConnected) return;
    const was = pulls.filter(p => p.state === 'running').map(p => p.model);
    try { pulls = (await api('GET', 'scanning/pulls')).pulls; } catch { return; }
    if (!f.isConnected) return;
    if (pulls.some(p => p.state === 'done' && was.includes(p.model))) { toast('Model installed'); return connect(true); }
    drawPulls();
    if (pulls.some(p => p.state === 'running')) watch.t = setTimeout(watch, 1500);
  };
  const pull = async (model, path = 'pull') => {
    $('.err', f).textContent = '';
    try { await api('POST', 'scanning/' + path, {url: server.url, model}); await watch(); } catch (e) { $('.err', f).textContent = e.message; }
  };
  $('#pulls').onclick = e => { const D = e.target.dataset; if (D.pull) pull(D.pull); if (D.stop) pull(D.stop, 'pull/cancel').then(() => setTimeout(watch, 800)); };
  $('#pullother').onclick = () => { const n = $('#other').value.trim(); if (n) { $('#other').value = ''; pull(n); } };
  $('#other').onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); $('#pullother').click(); } };
  const connect = async keep => {
    if (keep === true) v = {...v, model: f.elements.model.value || v.model, text_model: f.elements.text_model.value, check_model: f.elements.check_model.value};
    const b = $('#connect'); b.disabled = true; $('.err', f).textContent = '';
    try {
      const prov = f.elements.provider.value, cloud = prov !== 'ollama';
      const r = await api('POST', 'scanning/models', {provider: prov, url: f.elements.url.value, key: f.elements.key.value}), eyes = r.models.filter(m => m.vision !== false);
      if (!f.isConnected || f.elements.provider.value !== prov) return;  // closed, or another AI chosen meanwhile
      if (prov === 'ollama' || prov === 'other') f.elements.url.value = r.url;
      const gone = cur => cur && !r.models.some(m => m.name === cur);
      const opts = (l, cur) => (gone(cur) ? `<option value="${esc(cur)}" selected>${esc(cur)} (not on the server)</option>` : '') + l.map(m => `<option ${m.name === cur ? 'selected' : ''}>${esc(m.name)}</option>`).join('');
      // Start with the recommended models where they're installed.
      if ((!v.url || v.provider !== prov) && keep !== true) {
        const pick = n => r.models.some(m => m.name === n) ? n : '';
        v = cloud ? {...v, provider: prov, model: r.suggested || '', text_model: '', check_model: ''}
          : {...v, provider: prov, model: pick('qwen3.5:9b'), text_model: pick('ministral-3:8b'), check_model: pick('ministral-3:8b') && pick('qwen3.5:9b')};
      }
      f.elements.model.innerHTML = opts(eyes, v.model);
      f.elements.text_model.innerHTML = `<option value="">Same model</option>` + opts(r.models, v.text_model);
      f.elements.check_model.innerHTML = `<option value="">None (faster)</option>` + opts(r.models, v.check_model);
      server = r;
      const missing = [...new Set([v.model, v.text_model, v.check_model].filter(gone))];
      $('#mnote').textContent = cloud ? (missing.length ? `⚠ Not offered any more: ${missing.join(', ')}. Choose another.` : `${r.suggested ? `${r.suggested} is a good, inexpensive start. ` : ''}Choose a model that can read photos. With a second opinion, you're asked about any item the two models disagree on.`)
        : missing.length ? `⚠ No longer on the server: ${missing.join(', ')}. Install ${missing.length > 1 ? 'them' : 'it'} below or choose another.` : eyes.length ? 'Only models that can see photos are listed for reading. With a second opinion, you\'re asked about any item the two models disagree on.' : '⚠ None of the models there can read photos. Install one below.';
      $('#models').hidden = false; $('#installs').hidden = cloud;
      drawPulls(); watch();
    } catch (e) { $('.err', f).textContent = e.message; } finally { b.disabled = false; }
  };
  $('#connect').onclick = () => connect();
  // What each service needs, and where photos go
  const show = () => {
    const prov = f.elements.provider.value, a = AIS[prov], same = prov === v.provider && v.url;
    $('#urlf').hidden = !a.url; $('#keyf').hidden = !a.key;
    $('#urlf').firstChild.textContent = prov === 'ollama' ? 'Ollama address' : 'Service address (OpenAI-compatible)';
    f.elements.url.placeholder = prov === 'ollama' ? 'http://192.168.1.50:11434' : 'https://api.example.com/v1';
    f.elements.key.placeholder = same && v.has_key ? 'Saved. Leave empty to keep it' : prov === 'other' ? 'If the service needs one' : '';
    $('#keyhint').innerHTML = a.keyAt ? `Get one at <a href="${a.keyAt}" target="_blank" rel="noopener noreferrer">${a.keyAt.replace('https://', '')}</a>.${a.free ? ' ' + a.free : ''}` : '';
    $('#ainote').innerHTML = a.note;
    if (!same) { $('#models').hidden = $('#installs').hidden = true; }
  };
  f.elements.provider.onchange = show;
  show();
  if (v.url) connect();
}
// The AIs that can read receipts. Online ones all take OpenAI's way of asking.
const AIS = {
  ollama: {label: 'Ollama, on your own network', url: true, note: 'Receipt photos and your category names go to your Ollama server and nowhere else.'},
  gemini: {label: 'Google Gemini', key: true, keyAt: 'https://aistudio.google.com/apikey', free: 'Free to start, with a daily limit.',
    note: '⚠ Receipt photos, the items on them and your category names are sent to Google to be read, for everyone on this Ledger, including accounts with encryption on. On the free tier, Google may use what\'s sent to improve its products and people may review it; with billing turned on, it doesn\'t.'},
  openai: {label: 'OpenAI (ChatGPT)', key: true, keyAt: 'https://platform.openai.com/api-keys', free: 'Paid by use: a receipt costs a fraction of a cent with a mini model.',
    note: '⚠ Receipt photos, the items on them and your category names are sent to OpenAI to be read, for everyone on this Ledger, including accounts with encryption on. OpenAI doesn\'t train on what\'s sent through its API by default.'},
  other: {label: 'Another service (OpenAI-compatible)', url: true, key: true,
    note: '⚠ Receipt photos, the items on them and your category names are sent to this service, for everyone on this Ledger. Works with OpenRouter, Groq, LM Studio and others that accept OpenAI\'s requests.'},
};

/* ---------- recently deleted ---------- */
async function loadTrash() {
  const b0 = bid;
  try { const d = await api('GET', 'trash'); if (b0 !== bid) return; trash = d; if (tab === 'settings' && !$('#sheet').open) render(); } catch {}
}
async function restoreItem(path, b = bid) {
  await api('POST', path, undefined, b);
  if (path.startsWith('shared/')) S = await api('GET', 'state');
  if (b === bid) await load();
}
const trashCount = () => trash ? trash.items.length + trash.categories.length + trash.accounts.length + trash.budgets.length : 0;
function trashSheet() {
  const when = t => new Date(t * 1000).toLocaleDateString('en-US', {month: 'short', day: 'numeric'});
  const row = (path, name, sub) => `<div class="setrow"><span class="grow"><span class="name">${esc(name)}</span><br><span class="sub">${esc(sub)}</span></span><button type="button" class="mini" data-restore="${path}">Restore</button></div>`;
  const items = trash.budgets.map(b => row(`shared/${b.id}/restore`, b.name, `Shared budget · deleted ${when(b.deleted)}`)).join('') +
    trash.items.map(t => row(`restore/${t.table}/${t.id}`, `${t.table === 'receipts' ? t.merchant : ruleName(t)} · ${exact(t.amount_cents)}`, `${t.table === 'recurring' ? 'Recurring' : t.table === 'receipts' ? 'Receipt' : dayName(t.date)} · deleted ${when(t.deleted)}`)).join('') +
    trash.categories.map(c => row(`restore/categories/${c.id}`, catName(c.id).name, 'Category')).join('') +
    trash.accounts.map(a => row(`restore/accounts/${a.id}`, acctName(a.id), 'Payment account')).join('');
  const f = sheet('Recently deleted', `<p class="sub">Transactions, recurring items, receipts and shared budgets are erased after ${trash.days} days. Categories and payment accounts can always be restored.</p><div class="trash">${items || '<p class="sub">Nothing here.</p>'}</div>`, {
    del: trash.items.length ? (async () => { await api('DELETE', 'trash'); }) : null, delLabel: 'Erase deleted items now', doneDel: 'Erased'});
  $$('[data-restore]', f).forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await restoreItem(b.dataset.restore); trash = await api('GET', 'trash'); toast('Restored'); trashSheet(); }
    catch (e) { $('.err', f).textContent = e.message; b.disabled = false; }
  });
}

/* ---------- settings ---------- */
const backupBad = b => b?.on && (b.error || b.stale);
function backupCard() {
  const b = S.backup;
  if (!b?.on) return '<section class="card pad"><div><h2>Backups</h2><p class="sub">⚠ Turned off on this server.</p></div></section>';
  const last = b.last ? new Date(b.last * 1000).toLocaleString('en-US', {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}) : 'Not yet';
  return `<section class="card pad"><div><h2>Backups</h2><p class="sub">Made automatically every day and kept for ${b.days} days, on this server.</p></div>
    <div class="setrow"><span>Last backup</span><b>${last}</b></div>${b.error ? `<p class="err">⚠ The last backup failed: ${esc(b.error)}</p>` : b.stale ? '<p class="err">⚠ There hasn\'t been a backup for over two days.</p>' : `<p class="sub">${b.count} kept</p>`}
    <button class="ghost" data-act="backup">Back up now</button></section>`;
}
async function backupNow() {
  try { S.backup = await api('POST', 'backup'); toast('Backed up'); render(); } catch (e) { toast(e.message); }
}
const monthWord = n => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth() + n, 1).toLocaleDateString('en-US', {month: 'long'}); };
const whenField = () => `<label>Applies<select name="when"><option value="now">From ${monthWord(0)} on</option><option value="next">From ${monthWord(1)} on</option><option value="all">All months, including past ones</option></select></label>`;
function budget() {
  const fromIncome = !!data.settings.from_income, income = sum(data.transactions.filter(t => t.kind === 'income'));
  const b = fromIncome ? income : data.settings.budget_now, a = assignedNow(), live = data.categories.filter(c => !c.archived);
  const catRow = (c, kid) => `<div class="setcat ${kid ? 'kid' : ''}"><button class="row" data-cat="${c.id}">${kid ? "" : `<span class="ico">${esc(c.icon || "•")}</span>`}<span class="grow"><span class="line"><span class="name">${esc(c.name)}${c.until ? ` <span class="sub">until ${monYear(c.until)}</span>` : ''}</span><span class="amt sub">${c.limit_now ? money(c.limit_now) : 'No budget'}${c.limit_next !== c.limit_now ? ` → ${c.limit_next ? money(c.limit_next) : 'none'}` : ''}</span></span></span></button>${kid ? '' : `<button class="mini" data-sub="${c.id}" aria-label="Add sub-category to ${esc(c.name)}">+ Sub</button>`}</div>`;
  const status = !b ? `${money(a)} assigned to categories` : a > b ? `⚠ Categories add up to ${money(a)}, which is ${money(a - b)} over your budget` : `${money(a)} assigned to categories, ${money(b - a)} unassigned`;
  return `<div class="settings"><div class="stack">
    <section class="card pad"><div><h2>Spending budget${bid ? ': ' + esc(cur_budget().name) : ''}</h2><p class="sub">The most you want to spend each month.${bid ? ' Shared with everyone in this budget.' : ''}</p></div>
      <div class="seg" role="radiogroup" aria-label="Budget is"><label><input type="radio" name="budgetmode" value="fixed" ${fromIncome ? '' : 'checked'}><span>A fixed amount</span></label><label><input type="radio" name="budgetmode" value="income" ${fromIncome ? 'checked' : ''}><span>This month's income</span></label></div>
      ${fromIncome ? `<p class="sub">Each month, you can spend what's come in that month: ${money(income)} so far in ${mName(month, true)}. It grows as you record income, so it starts small until payday.</p>` : ''}
      <form data-form="budget" ${fromIncome ? 'hidden' : ''}><div class="inline"><input name="budget" inputmode="decimal" placeholder="$0" autocomplete="off" aria-label="Monthly spending budget" value="${plain(b)}"><button type="submit" class="btn">Save</button></div>${whenField()}${data.settings.budget_next !== b ? `<p class="sub">Changes to ${money(data.settings.budget_next)} next month.</p>` : ''}<p class="err" role="alert"></p></form>
      ${b ? meter(a, b).replace(' near', '') : ''}<p class="sub">${status}</p></section>
    <section class="card list"><div class="chead"><h2>Categories</h2><span class="links">${live.filter(c => !c.parent).length > 1 || live.some(k => k.parent && live.filter(x => x.parent === k.parent).length > 1) ? '<button class="link" data-act="reorder">Reorder</button>' : ''}<button class="link" data-act="newcat">Add category</button></span></div>
      ${live.filter(c => !c.parent).map(c => catRow(c) + live.filter(k => k.parent === c.id).map(k => catRow(k, true)).join('')).join('') || '<p class="empty">No categories yet.</p>'}</section>
    ${(() => {  // temporary categories that have ended, newest first, to extend if a trip runs long
      const ended = data.categories.filter(c => c.ended && c.archived && !c.parent).sort((x, y) => y.until.localeCompare(x.until)).slice(0, 5);
      return ended.length ? `<section class="card list"><div class="chead"><h2>Ended</h2><span class="sub">Temporary categories</span></div>${ended.map(c =>
        `<button class="row" data-cat="${c.id}"><span class="ico">${esc(c.icon || '•')}</span><span class="grow"><span class="line"><span class="name">${esc(c.name)}</span><span class="amt sub">Extend</span></span><span class="sub">Ended after ${monYear(c.until)}</span></span></button>`).join('')}</section>` : '';
    })()}
  </div><div class="stack">
    ${recurringCard()}
    ${accountsCard()}
  </div></div>`;
}
function settings() {
  const tabs = Object.keys(SETTABS).filter(t => t !== 'admin' || S.user.is_admin);
  if (!tabs.includes(setTab)) setTab = 'general';
  const nav = `<div class="seg statnav settabs">${tabs.map(t => `<button type="button" data-set="${t}" ${t === setTab ? 'aria-current="true"' : ''}>${SETTABS[t]}${t === 'admin' && backupBad(S.backup) ? ' ⚠' : t === 'admin' && S.updates?.available ? ' •' : ''}</button>`).join('')}</div>`;
  return nav + {general: setGeneral, sharing: setSharing, receipts: setReceipts, admin: setAdmin}[setTab]();
}
function setGeneral() {
  const th = getTheme();
  return `<div class="settings even"><div class="stack">
    <section class="card pad"><div><h2>Your profile</h2><p class="sub">${S.user.is_admin ? 'Administrator' : ''}</p></div>
      <div class="setrow"><span>Name</span><span><b>${esc(S.user.name)}</b><button class="mini" data-act="name">Change</button></span></div><div class="setrow"><span>Username</span><span class="sub">${esc(S.user.username)}</span></div>
      <div class="setrow"><span>Data encryption</span><b>${S.user.encrypted ? 'On' : 'Off'}</b></div><p class="sub">${S.user.encrypted ? 'Only your password or recovery code can unlock your data.' : 'Anyone with the database file can read your data. The administrator can reset your password.'}</p>
      <button class="ghost" data-act="encryption">Turn ${S.user.encrypted ? 'off' : 'on'} encryption</button><button class="ghost" data-act="password">Change password</button>${S.user.encrypted ? '<button class="ghost" data-act="recovery">New recovery code</button>' : ''}<button class="ghost" data-act="signout">Sign out</button></section>
  </div><div class="stack">
    ${twoFactorCard()}
    ${passkeysCard()}
    ${appLockCard()}
    ${pushCard()}
    <section class="card pad"><h2>Appearance</h2><div class="seg" role="radiogroup" aria-label="Theme">${['light', 'dark', 'system'].map(t => `<label><input type="radio" name="theme" value="${t}" ${t === th ? 'checked' : ''}><span>${t[0].toUpperCase() + t.slice(1)}</span></label>`).join('')}</div></section>
    <section class="card pad"><div class="setrow"><div><h2>Recently deleted</h2><p class="sub">${trash ? (trashCount() ? `${trashCount()} item${trashCount() === 1 ? '' : 's'} you can restore` : 'Nothing to restore') : ''}</p></div><button class="ghost" data-act="trash" ${trashCount() ? '' : 'disabled'}>View</button></div></section>
    <p class="sub">Ledger ${esc(S.version)}${S.https ? '' : ' · connection not encrypted'} · <a href="/source.tar.gz" download="ledger-source.tar.gz">Source code</a> (AGPL 3)</p>
  </div></div>`;
}
const setSharing = () => `<div class="settings even"><div class="stack">
    <section class="card pad"><div><h2>Shared budgets</h2><p class="sub">Optional. Budget together with someone else on this Ledger. Your own budget stays private.</p></div>
      ${S.shared.map(b => `<div class="sharebox"><div class="setrow"><b>${esc(b.name)}</b><button class="mini" data-manage="${b.id}">Manage</button></div><p class="sub">${b.members.map(m => esc(m.name) + (m.is_owner ? ' (owner)' : '')).join(', ')}</p>${b.members.every(m => m.encrypted) ? '' : '<p class="sub">⚠ Not encrypted, because a member has encryption off.</p>'}</div>`).join('')}
      <button class="ghost" data-act="newshared">Create a shared budget</button><button class="ghost" data-act="join">Join with a link</button></section>
  </div></div>`;
const setReceipts = () => `<div class="settings even"><div class="stack">
    <section class="card pad"><div><h2>Scanning</h2><p class="sub">${S.scanning ? 'On. Use Add transaction, then Scan receipt or Gas pump.' : `Photograph receipts and gas pumps, and have Ledger fill them in. Needs an AI: an Ollama server on your network, or an online service such as Google Gemini.${S.user.is_admin ? '' : ' Ask your administrator to set it up.'}`}</p></div>${S.user.is_admin ? `<button class="${S.scanning ? 'ghost' : 'btn'}" data-act="scanning">${S.scanning ? 'Change scanning setup' : 'Set up scanning'}</button>` : ''}</section>
  </div><div class="stack">
    <section class="card pad"><div><h2>Remembered items</h2><p class="sub">What Ledger has learned from receipts you've saved, used to sort the next ones.</p></div><button class="ghost" data-act="memory">View remembered items</button></section>
  </div></div>`;
/* Updates, on servers set up with install.sh. S.updates is null where updates are managed another way. */
let updWait = 0;
const when = t => t ? new Date(t * 1000).toLocaleString('en-US', {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}) : 'Never';
const updBusy = u => u && (u.requested || u.status === 'updating');
function updatesCard() {
  const u = S.updates;
  if (!u) return '';
  const busy = updBusy(u) || updWait;
  const note = busy ? `<p class="sub">${u.status === 'updating' || updWait === 2 ? 'Updating… Ledger restarts in a moment, and this page reloads when it’s back.' : updWait === 3 ? 'Changing channel…' : 'Checking…'}</p>`
    : u.status === 'failed' ? `<p class="err">${esc(u.message || 'The last update failed.')}</p>`
    : u.message && !u.available && !/^Updated to/.test(u.message) ? `<p class="sub">${esc(u.message)}</p>` : '';
  return `<section class="card pad"><div><h2>Updates</h2><p class="sub">${u.available ? `Ledger ${esc(u.latest)} is available.` : 'Ledger is up to date.'}${u.auto ? ' New releases install themselves daily.' : ''}</p></div>
    <div class="setrow"><span>This version</span><b>${esc(u.current || 'Unknown')}</b></div>
    <div class="setrow"><span>Newest release</span><span>${esc(u.latest || '—')}</span></div>
    <div class="setrow"><span>Channel</span><span>${u.channel === 'beta' ? 'Beta' : 'Main'}<button class="mini" data-act="channel" ${busy ? 'disabled' : ''}>Change</button></span></div>
    <div class="setrow"><span>Last checked</span><span>${when(u.checked)}</span></div>${note}
    ${u.available ? `<button class="btn" data-act="update" ${busy ? 'disabled' : ''}>Update to ${esc(u.latest)}</button>` : ''}<button class="ghost" data-act="checkupdates" ${busy ? 'disabled' : ''}>Check now</button></section>`;
}
async function askUpdates(action, channel) {
  try { await api('POST', 'updates', {action, channel}); } catch (x) { updWait = 0; toast(x.message); render(); return; }
  const from = S.updates.current, until = Date.now() + 10 * 60e3;
  updWait = {update: 2, channel: 3}[action] || 1; render();
  await new Promise(r => setTimeout(r, 2000));
  while (Date.now() < until) {
    let u = null;
    try { u = await api('GET', 'updates'); } catch (x) { /* restarting */ }
    if (u && !updBusy(u)) {
      updWait = 0; S.updates = u;
      if (u.current !== from) { toast(`Updated to ${u.current}`); setTimeout(() => location.reload(), 800); return; }
      if (u.status === 'failed') toast('The update didn’t work. Nothing changed.');
      else if (action === 'check') toast(u.available ? `${u.latest} is available` : 'Ledger is up to date');
      else if (action === 'channel') toast(u.channel === channel ? `Following ${channel === 'beta' ? 'beta' : 'main'}${u.available ? `. ${u.latest} is available` : ''}` : (u.message || 'The channel didn’t change'));
      if (tab === 'settings') render();
      return;
    }
    await new Promise(r => setTimeout(r, 2500));
  }
  updWait = 0; toast('Still working. Check again in a few minutes.'); render();
}
function channelSheet() {
  const u = S.updates, cur = u.channel === 'beta' ? 'beta' : 'main';
  sheet('Update channel', `<p class="sub">Which releases this server is offered. Changing it installs nothing by itself.</p>
    <label class="check"><input type="radio" name="channel" value="main" ${cur === 'main' ? 'checked' : ''}><span>Main<span class="sub hint">Releases that have already run as a beta. The steady choice.</span></span></label>
    <label class="check"><input type="radio" name="channel" value="beta" ${cur === 'beta' ? 'checked' : ''}><span>Beta<span class="sub hint">New versions first, before they reach main. They’ve been tested, but may still have rough edges.</span></span></label>
    ${cur === 'beta' && /-beta\./.test(u.current || '') ? `<p class="sub">Going back to main keeps ${esc(u.current)} until main has a newer release; then updates follow main.</p>` : ''}`, {
    label: 'Use this channel', done: 'Changing channel…', save: f => { const ch = f.get('channel'); if (ch !== cur) askUpdates('channel', ch); }});
}
const updateSheet = () => sheet(`Update to ${esc(S.updates.latest)}?`, `<p>Ledger backs up all data first, then restarts with the new version. It’s unavailable for a few seconds, and everyone stays signed in.</p><p class="sub">If the new version doesn’t start, Ledger goes back to ${esc(S.updates.current || 'this version')} by itself, with the data as it was.</p>`,
  {label: 'Update now', save: () => { askUpdates('update'); }});

const setAdmin = () => `<div class="settings even"><div class="stack">
    <section class="card pad"><div><h2>People</h2><p class="sub">Everyone has their own private budget.</p></div>
      ${people ? people.people.map(p => `<div class="setrow"><span>${esc(p.name)} <span class="sub">${esc(p.username)}${p.is_admin ? ' · Admin' : ''}${p.totp_on ? ' · 2FA' : ''}</span></span>${p.id === S.user.id ? '' : `<span>${p.totp_on ? `<button class="mini" data-off2fa="${p.id}">Turn off 2FA</button>` : ''}${p.encrypted ? '' : `<button class="mini" data-reset="${p.id}">Reset password</button>`}<button class="mini danger" data-person="${p.id}">Remove</button></span>`}</div>`).join('') + people.invites.map(i => `<div class="setrow"><span class="sub">Invitation, expires ${new Date(i.expires * 1000).toLocaleDateString()}</span><button class="mini danger" data-invite="${i.id}">Cancel</button></div>`).join('') : '<p class="sub">Loading…</p>'}
      <button class="ghost" data-act="invite">Invite someone</button></section>
  </div><div class="stack">
    ${backupCard()}
    ${updatesCard()}
    <section class="card pad"><div><h2>Security</h2><p class="sub">Applies to everyone on this server.</p></div>
      <div class="setrow"><span>Require HTTPS</span><b>${S.https_required ? 'On' : 'Off'}</b></div><p class="sub">${S.https_required ? 'Plain HTTP redirects to HTTPS, through your reverse proxy.' : 'Plain HTTP is allowed. Behind a reverse proxy that adds HTTPS, that\'s fine; otherwise others on your network could read passwords and budgets.'}</p>
      <div class="setrow"><span>Require two-factor sign-in</span><b>${S.require_2fa ? 'On' : 'Off'}</b></div><p class="sub">${S.require_2fa ? 'Everyone must use a code from an authenticator app to sign in.' : 'Each person decides for themselves.'}</p><button class="ghost" data-act="require2fa">${S.require_2fa ? 'Stop requiring it' : 'Require it for everyone'}</button>
      <button class="ghost" data-act="https">${S.https_required ? 'Make HTTPS optional' : 'Require HTTPS'}</button></section>
  </div></div>`;

/* ---------- dialogs ---------- */
function sheet(title, inner, {save, label = 'Save', done = 'Saved', del, delLabel, doneDel = 'Removed', undo}) {
  const d = $('#sheet');
  d.classList.remove('wide');
  d.innerHTML = `<form novalidate><div class="dtop"><h2>${title}</h2><button type="button" class="iconbtn" data-x aria-label="Close">${icon('x')}</button></div>${inner}
    <p class="err" role="alert"></p>${save ? `<button type="submit" class="btn">${label}</button>` : ''}${del ? `<button type="button" class="link danger">${delLabel}</button>` : ''}</form>`;
  const f = d.firstChild;
  const go = async (fn, msg, btn) => {
    btn.disabled = true;
    try { const keep = await fn(new FormData(f)); if (keep === true) return; d.close(); toast(msg, fn === del && undo); await load(); }
    catch (e) { $('.err', f).textContent = e.message; } finally { btn.disabled = false; }
  };
  f.onsubmit = e => { e.preventDefault(); if (save) go(save, done, $('[type=submit]', f)); };
  $('[data-x]', f).onclick = () => d.close();
  const db = $('.link.danger', f);
  const b0 = bid, u = undo;
  if (u) undo = () => restoreItem(u, b0);
  if (db) db.onclick = () => undo || db.dataset.sure ? go(del, doneDel, db) : (db.dataset.sure = 1, db.textContent = 'Tap again to confirm');
  if (!d.open) d.showModal();
  $('[autofocus]', f)?.focus();
  return f;
}
function txSheet(t, rule, repeat = '') {
  // t: edit an entry. rule: edit a recurring item. repeat: preset for a new one.
  const x = t || rule;
  const on = k => (x?.kind ?? 'expense') === k ? 'checked' : '';
  const freq = rule?.freq ?? repeat;
  const f = sheet(rule ? 'Edit recurring' : t ? 'Edit transaction' : 'Add transaction', `${!x && !repeat ? `<div class="pick"><button type="button" class="ghost scanbtn" id="scan">${icon('camera')} Scan receipt</button><button type="button" class="ghost scanbtn" id="pump">${icon('camera')} Gas pump</button><button type="button" class="ghost scanbtn" id="manual">${icon('edit')} Enter receipt</button></div>` : ''}
    <div class="seg"><label><input type="radio" name="kind" value="expense" ${on('expense')}><span>Expense</span></label><label><input type="radio" name="kind" value="income" ${on('income')}><span>Income</span></label></div>
    <input class="big" name="amount" inputmode="decimal" autocomplete="off" placeholder="$0.00" aria-label="Amount" value="${x ? plain(x.amount_cents) : ''}" ${x ? '' : 'autofocus'}>
    <label id="catf">Category<select name="cat"><option value="">Choose…</option>${catOptions(x?.category_id, c => !c.archived || c.id === x?.category_id)}</select></label>
    ${acctField(x ? x.account_id : defaultAcct())}
    <label>Note (optional)<input name="note" maxlength="120" autocomplete="off" value="${esc(x?.note)}"></label>
    <div class="half"><label><span id="datel">Date</span><input type="date" name="date" value="${x?.date ?? (month === thisMonth() ? today() : month + '-01')}"></label>
    ${t ? '' : `<label>Repeats<select name="freq">${rule ? '' : '<option value="">Never</option>'}${Object.entries(FREQS).map(([k, v]) => `<option value="${k}" ${k === freq ? 'selected' : ''}>${v}</option>`).join('')}</select></label>`}</div>
    ${t ? '' : `<div id="rep"><label>Ends (optional)<input type="date" name="end" value="${rule?.end ?? ''}"></label>${rule ? `<label class="check"><input type="checkbox" name="paused" ${rule.paused ? 'checked' : ''}> Paused</label>` : ''}<p class="sub">${rule ? 'Changes apply to future entries. Ones already added stay as they are.' : 'Added automatically when someone opens this budget, including any dates missed since the start.'}</p></div>`}
    ${t?.recurring ? '<p class="sub">Added automatically. Changes here only affect this entry; manage the repeat in Budget.</p>' : ''}`, {
    save: async fd => {
      const amount_cents = toCents(fd.get('amount')), kind = fd.get('kind'), freq = fd.get('freq');
      if (!amount_cents) throw Error('Enter an amount, like 12.50.');
      if (kind === 'expense' && !fd.get('cat')) throw Error('Choose a category.');
      const body = {kind, amount_cents, category_id: kind === 'expense' ? fd.get('cat') : null, note: fd.get('note'), date: fd.get('date'), account_id: fd.get('account') || null};
      if (rule || freq) await api(rule ? 'PUT' : 'POST', 'recurring' + (rule ? '/' + rule.id : ''), {...body, freq, end: fd.get('end'), paused: fd.has('paused')});
      else await api(t ? 'PUT' : 'POST', 'transactions' + (t ? '/' + t.id : ''), body);
    },
    del: x && (async () => { await api('DELETE', (rule ? 'recurring/' : 'transactions/') + x.id); }), delLabel: rule ? 'Delete recurring' : 'Delete transaction', doneDel: 'Deleted',
    undo: x && `restore/${rule ? 'recurring' : 'transactions'}/${x.id}`});
  const sync = () => {
    $('#catf').hidden = f.elements.kind.value === 'income';
    if (!t) { const r = !!f.elements.freq.value; $('#rep').hidden = !r; $('#datel').textContent = r ? 'Starts' : 'Date'; }
  };
  if ($('#scan')) $('#scan').onclick = () => scanSheet();
  if ($('#pump')) $('#pump').onclick = () => scanSheet('pump');
  if ($('#manual')) $('#manual').onclick = manualReceipt;
  $$('[name=kind],[name=freq]', f).forEach(e => e.addEventListener('change', sync)); sync();
}
// Rows can come from any month, so get the full entry if it isn't loaded.
async function openTx(id) {
  let t = data.transactions.find(t => t.id === id) ?? found.find(t => t.id === id);
  if (!t) try { t = await api('GET', 'transactions/' + id); } catch (e) { return toast(e.message); }
  txSheet(t);
}
const monYear = m => { const [y, mo] = m.split('-'); return new Date(y, mo - 1, 1).toLocaleDateString('en-US', {month: 'short', year: 'numeric'}); };
const addMonths = (m, n) => { const [y, mo] = m.split('-').map(Number), i = y * 12 + mo - 1 + n; return `${Math.floor(i / 12)}-${String(i % 12 + 1).padStart(2, '0')}`; };
// Drag a category by its handle, or use the arrow keys on it. Sub-categories move with their category, and within it.
function reorderSheet() {
  const live = data.categories.filter(c => !c.archived), row = (c, kid) => `<div class="ritem" data-id="${c.id}"><div class="rrow ${kid ? 'kid' : ''}">
      <button type="button" class="handle" aria-label="Move ${esc(c.name)}. Use the up and down arrow keys.">${icon('grip')}</button>${kid ? '' : `<span class="ico">${esc(c.icon || '•')}</span>`}<span class="name">${esc(c.name)}</span></div>
      ${kid ? '' : `<div class="rlist">${live.filter(k => k.parent === c.id).map(k => row(k, true)).join('')}</div>`}</div>`;
  const f = sheet('Reorder categories', `<p class="sub rhelp">Drag ${icon('grip')} to move a category. Its sub-categories move with it. This order is used everywhere${bid ? ', for everyone in this budget' : ''}.</p>
    <div class="rlist rtop">${live.filter(c => !c.parent).map(c => row(c)).join('')}</div>`, {
    save: async () => { await api('PUT', 'categories/order', {ids: [...f.querySelectorAll('.ritem')].map(x => x.dataset.id)}); }, done: 'Order saved'});
  const move = (item, by) => {
    const sib = by < 0 ? item.previousElementSibling : item.nextElementSibling;
    if (sib) by < 0 ? sib.before(item) : sib.after(item);
  };
  f.addEventListener('keydown', e => {
    const h = e.target.closest('.handle');
    if (!h || !['ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault(); move(h.closest('.ritem'), e.key === 'ArrowUp' ? -1 : 1); h.focus();
  });
  f.addEventListener('pointerdown', e => {
    const h = e.target.closest('.handle');
    if (!h) return;
    e.preventDefault();
    const item = h.closest('.ritem'), box = $('#sheet');
    item.classList.add('dragging');  // no pointer capture: moving the row in the page would lose it
    let y = e.clientY, on = true;
    const place = () => {  // past the middle of a neighbour: swap with it
      const prev = item.previousElementSibling, next = item.nextElementSibling, mid = el => { const r = el.querySelector('.rrow').getBoundingClientRect(); return r.top + r.height / 2; };
      if (prev && y < mid(prev)) prev.before(item);
      else if (next && y > mid(next)) next.after(item);
    };
    const edge = () => {  // follow the finger; held near the top or bottom of the sheet: scroll it, faster closer to the edge
      if (!on) return;
      const r = box.getBoundingClientRect(), up = r.top + 70 - y, down = y - (r.bottom - 70);
      if (up > 0 || down > 0) { box.scrollTop += up > 0 ? -Math.min(up, 70) / 4 : Math.min(down, 70) / 4; }
      place();  // every frame, so it catches up after a quick flick
      requestAnimationFrame(edge);
    };
    const id = e.pointerId, go = ev => { if (ev.pointerId === id) { y = ev.clientY; place(); } };
    const stop = ev => { if (ev.pointerId !== id) return; on = false; item.classList.remove('dragging'); removeEventListener('pointermove', go); removeEventListener('pointerup', stop); removeEventListener('pointercancel', stop); };
    addEventListener('pointermove', go); addEventListener('pointerup', stop); addEventListener('pointercancel', stop);
    requestAnimationFrame(edge);
  });
}
function catSheet(c, parent = c?.parent ?? null) {
  const p = parent && data.categories.find(x => x.id === parent);
  const hasKids = c && data.categories.some(k => k.parent === c.id && !k.archived);
  const name = `<label>Name<input name="name" maxlength="40" autocomplete="off" value="${esc(c?.name)}" ${c ? '' : 'autofocus'}></label>`;
  const f = sheet(`${c ? 'Edit' : 'Add'} ${p ? 'sub-category' : 'category'}`, `${p ? `<p class="sub">In ${esc(p.icon)} ${esc(p.name)}</p>${name}` : `<div class="two"><label>Icon<input name="icon" maxlength="16" autocomplete="off" placeholder="🎁" value="${esc(c?.icon)}"></label>${name}</div>`}
    ${p ? '' : (() => {
      const now = thisMonth(), until = c?.until && c.until >= now ? c.until : addMonths(now, 1);
      return `<label class="check"><input type="checkbox" name="temp" ${c?.until ? 'checked' : ''}><span>Temporary<span class="sub hint">For a trip or something one-off. It disappears after the month you choose, and stays in the months it was used.${c?.ended ? ` It ended after ${monYear(c.until)}; choose a new last month to bring it back.` : ''}</span></span></label>
        <label id="untilf" ${c?.until ? '' : 'hidden'}>Last month<select name="until">${Array.from({length: 12}, (_, i) => addMonths(now, i)).map(m => `<option value="${m}" ${m === until ? 'selected' : ''}>${mName(m, true)}</option>`).join('')}</select></label>`;
    })()}
    <label>Monthly budget${p ? ' (optional)' : ''}<input name="limit" inputmode="decimal" autocomplete="off" placeholder="$0" value="${plain(c?.limit_now)}"></label>${c ? whenField() : ''}${c && c.limit_next !== c.limit_now ? `<p class="sub">Changes to ${money(c.limit_next)} next month.</p>` : ''}${hasKids ? '<p class="sub">This covers its sub-categories too.</p>' : ''}${c ? '<button type="button" class="ghost" id="mergecat">Merge into another category</button>' : ''}`, {
    save: async fd => { await api(c ? 'PUT' : 'POST', 'categories' + (c ? '/' + c.id : ''), {name: fd.get('name'), icon: fd.get('icon') ?? '', limit_cents: amount(fd.get('limit'), 'the budget'), parent, when: fd.get('when') ?? 'now', ...(p ? {} : {until: fd.has('temp') ? fd.get('until') : null})}); },
    del: c && (async () => { await api('DELETE', 'categories/' + c.id); }), undo: c && `restore/categories/${c.id}`, delLabel: hasKids ? 'Remove with its sub-categories' : 'Remove'});
  if ($('#mergecat')) $('#mergecat').onclick = () => mergeSheet(c);
  if (f.elements.temp) f.elements.temp.onchange = e => $('#untilf').hidden = !e.target.checked;
}
async function mergeSheet(c) {
  let n;
  try { n = await api('GET', `categories/${c.id}/usage`); } catch (e) { return toast(e.message); }
  const kids = data.categories.filter(k => k.parent === c.id && !k.archived), list = data.categories.filter(x => !x.archived && x.id !== c.id && x.parent !== c.id && !(kids.length && x.parent));
  const order = list.filter(x => !x.parent).flatMap(x => [x, ...list.filter(k => k.parent === x.id)]);
  const what = [[n.transactions, 'transaction'], [n.recurring, 'recurring item'], [n.learned, 'learned item'], [kids.length, 'sub-category']].filter(([k]) => k).map(([k, t]) => `${k} ${k === 1 ? t : t === 'sub-category' ? 'sub-categories' : t + 's'}`);
  if (!order.length) return toast('Add another category to merge into first');
  const f = sheet(`Merge ${esc(c.name)}`, `<label>Into<select name="into" autofocus><option value="">Choose a category…</option>${order.map(x => `<option value="${x.id}">${x.parent ? '\u00a0\u00a0\u00a0– ' : esc(x.icon) + ' '}${esc(x.name)}</option>`).join('')}</select></label>
    <label class="check" id="addb" ${c.limit_now || c.limit_next ? '' : 'hidden'}><input type="checkbox" name="add" checked> Add its budget (${money(c.limit_now)} a month)</label>
    <p>${what.length ? `This moves ${what.join(', ')}, in past months too, and removes “${esc(c.name)}”.` : `Nothing uses “${esc(c.name)}”, so it will just be removed.`}</p><p class="warn">This can't be undone.</p>`, {
    label: 'Merge', done: 'Merged',
    save: async fd => {
      if (!fd.get('into')) throw Error('Choose a category to merge into.');
      await api('POST', `categories/${c.id}/merge`, {into: fd.get('into'), add_budget: fd.has('add')});
      if (trendCat === c.id) trendCat = '';
      if (SF.cat === c.id) SF.cat = '';
      if (F.cat === c.id) F.cat = '';
      trend = stats = null;
    }});
  f.elements.into.onchange = e => $('#addb').hidden = !(c.limit_now || c.limit_next) || e.target.value === c.parent;
}
const cur = '<label>Current password<input type="password" name="current" autocomplete="current-password" autofocus></label>';
function nameSheet() {
  sheet('Your name', `<label>Name<input name="name" maxlength="40" autocomplete="name" value="${esc(S.user.name)}" autofocus></label>`, {
    save: async fd => { await api('PUT', 'profile', {name: fd.get('name')}); S = await api('GET', 'state'); $('.me b').textContent = S.user.name; loadPeople(); }});
}
function passwordSheet() {
  sheet('Change password', cur + '<label>New password<input type="password" name="password" autocomplete="new-password"></label><label>Confirm new password<input type="password" name="again" autocomplete="new-password"></label><p class="sub">This signs you out on your other devices.</p>', {
    done: 'Password changed',
    save: async fd => {
      if (fd.get('password') !== fd.get('again')) throw Error("The passwords don't match.");
      await api('POST', 'password', {current: fd.get('current'), password: fd.get('password')});
    }});
}
function recoverySheet() {
  sheet('New recovery code', cur + '<p class="sub">Your old code will stop working.</p>', {
    label: 'Create code',
    save: async fd => {
      const r = await api('POST', 'recovery-code', {current: fd.get('current')});
      sheet('Your new recovery code', `<div class="code">${esc(r.recovery)}</div><p class="sub">Save it somewhere safe. It won't be shown again.</p>`, {});
      return true;
    }});
}
function linkSheet(url, note) {
  sheet('Invitation link', `<div class="code" style="font-size:14px">${esc(url)}</div><p class="sub">${note}</p><button type="button" class="ghost" id="copy">Copy link</button>`, {});
  $('#copy').onclick = async () => { try { await navigator.clipboard.writeText(url); toast('Copied'); } catch { toast('Select and copy the link above'); } };
}
async function invite() {
  try {
    const r = await api('POST', 'invites'), url = `${location.origin}/#invite=${r.code}`;
    linkSheet(url, `Send this to one person. It works once and expires in ${r.days} days. It won't be shown again.`);
    loadPeople();
  } catch (e) { toast(e.message); }
}
const nameField = v => `<label>Name<input name="name" maxlength="40" autocomplete="off" placeholder="Household" value="${esc(v)}" autofocus></label>`;
function newShared() {
  sheet('Create a shared budget', nameField('') + "<p class=\"sub\">It has its own spending budget and categories. You'll set those up next, then invite people.</p>", {label: 'Create', done: 'Created', save: async fd => {
    const r = await api('POST', 'shared', {name: fd.get('name')});
    S = await api('GET', 'state'); tab = 'overview'; $('#sheet').close(); await openBudget(r.id); return true;
  }});
}
function joinShared() {
  sheet('Join a shared budget', '<label>Invitation link<input name="link" autocomplete="off" spellcheck="false" autofocus></label>', {label: 'Join', done: 'Joined', save: async fd => {
    const r = await api('POST', 'shared/join', {code: fd.get('link').trim().split('#join=').pop()});
    S = await api('GET', 'state'); tab = 'overview'; $('#sheet').close(); await openBudget(r.id); return true;
  }});
}
function manageShared(id) {
  const b = S.shared.find(x => x.id === id), me = S.user.id;
  const list = b.members.map(m => `<div class="setrow"><span>${esc(m.name)}${m.is_owner ? ' <span class="sub">Owner</span>' : ''}</span>${b.is_owner && m.id !== me ? `<button type="button" class="mini danger" data-kick="${m.id}">Remove</button>` : ''}</div>`).join('');
  const alone = b.members.length === 1;
  const f = sheet(esc(b.name), `${b.is_owner ? nameField(b.name).replace(' autofocus', '') : ''}<div>${list}</div>${b.is_owner ? '<button type="button" class="ghost" id="sinv">Invite someone</button>' : ''}${alone ? '' : `<button type="button" class="ghost" id="sleave">Leave this budget</button>`}`, {
    save: b.is_owner && (async fd => { await api('PUT', 'shared/' + id, {name: fd.get('name')}); await refresh(); }), label: 'Save name',
    del: b.is_owner && (async () => { await api('DELETE', 'shared/' + id); await refresh(); toast('Deleted. You can restore it from Recently deleted in Settings.'); $('#sheet').close(); loadTrash(); return true; }), delLabel: 'Delete for everyone'});
  const run = (btn, fn, msg) => { if (btn) btn.onclick = async () => {
    if (!btn.dataset.sure) { btn.dataset.sure = 1; btn.textContent = 'Tap again to confirm'; return; }
    try { await fn(); await refresh(); $('#sheet').close(); toast(msg); } catch (e) { $('.err', f).textContent = e.message; }
  }; };
  run($('#sleave', f), () => api('POST', `shared/${id}/leave`), 'You left the budget');
  $$('[data-kick]', f).forEach(k => run(k, () => api('DELETE', `shared/${id}/members/${k.dataset.kick}`), 'Removed'));
  if ($('#sinv', f)) $('#sinv', f).onclick = async () => {
    try { const r = await api('POST', `shared/${id}/invites`); linkSheet(`${location.origin}/#join=${r.code}`, `Send this to someone who already has an account here. It works once and expires in ${r.days} days. Anyone with an account who has this link can join.`); }
    catch (e) { $('.err', f).textContent = e.message; }
  };
}
function httpsSheet() {
  const off = S.https_required;
  if (!off && !S.https) return sheet('Require HTTPS?', `<p>Ledger gets HTTPS from a reverse proxy in front of it, such as Caddy or nginx. Open Ledger at its HTTPS address through that proxy, so we know it works, then come back to this setting.</p>`, {});
  sheet(off ? 'Make HTTPS optional?' : 'Require HTTPS?', `<p>${off ? 'People can then use http:// with no certificate. Without a proxy that adds HTTPS, others on your network could read passwords and budgets.' : 'Plain HTTP will redirect to HTTPS, and anyone signed in over plain HTTP will be signed out.'}</p>${cur}`, {
    label: off ? 'Make optional' : 'Require HTTPS',
    save: async fd => { await api('PUT', 'https', {required: !off, current: fd.get('current')}); await refresh(); }});
}
function encryptionSheet() {
  const on = S.user.encrypted;
  sheet(`Turn ${on ? 'off' : 'on'} encryption?`, `<p>${on ? 'Anyone who gets the database file or a backup will be able to read your budgets, including any you share. The administrator will be able to reset your password.' : "You'll get a recovery code. If you lose it and your password, your data can't be recovered. Backups made while encryption was off stay readable until they expire."}</p>${!on && passkeyList?.some(p => !p.unlocks) ? `<p class="warn">⚠ Passkeys made on devices that can't unlock encrypted data will be removed. You can add them again on a newer device.</p>` : ''}${cur}`, {
    label: `Turn ${on ? 'off' : 'on'}`,
    save: async fd => {
      const r = await api('PUT', 'encryption', {encrypted: !on, current: fd.get('current')});
      if (r.recovery) { $('#sheet').close(); S = await api('GET', 'state'); recoveryView(r.recovery); return true; }
      await refresh();
    }});
}
function resetPerson(id) {
  const p = people.people.find(x => x.id === id);
  sheet(`Reset ${esc(p.name)}'s password?`, `<p>You'll get a temporary password to give them, and they'll be signed out everywhere.</p>${cur.replace('Current', 'Your')}`, {label: 'Reset password', save: async fd => {
    const r = await api('POST', `people/${id}/reset`, {current: fd.get('current')});
    sheet('Temporary password', `<div class="code">${esc(r.password)}</div><p class="sub">Give this to ${esc(p.name)}. They sign in as <b>${esc(p.username)}</b> and should change it in Settings. It won't be shown again.</p>`, {});
    return true;
  }});
}
const removePerson = id => {
  const p = people.people.find(x => x.id === id);
  sheet(`Remove ${esc(p.name)}?`, `<p>This permanently deletes the account <b>${esc(p.username)}</b> and its budget. It can't be undone.</p>`, {label: 'Delete account', done: 'Account deleted', save: async () => { await api('DELETE', 'people/' + id); loadPeople(); }});
};

/* ---------- events ---------- */
function opened() {
  if (tab === 'trends') loadStats();
  if (tab !== 'settings') return;
  loadTrash();
  if (setTab === 'general') loadPasskeys();
  if (S.user.is_admin && setTab === 'admin') {
    loadPeople();
    api('GET', 'backup').then(b => { S.backup = b; if (tab === 'settings') render(); }, () => {});
  }
}
$('#app').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || !S?.user) return;
  const D = b.dataset;
  if (D.tab || D.set) { if (D.set) setTab = D.set; if (D.tab) tab = D.tab; history.replaceState(null, '', '#' + tab); render(); scrollTo(0, 0); opened(); }
  else if (D.shift) { const [y, m] = month.split('-'); month = iso(new Date(y, m - 1 + +D.shift, 1)).slice(0, 7); load(); }
  else if (D.tx) openTx(D.tx);
  else if (D.ovcat) catPurchases(D.ovcat);
  else if (D.resend) { const x = sending.filter(y => y.b === bid)[D.resend]; if (x) sendReceipt(x.parts, x.extra, x.b, x); }
  else if (D.unsend) { const x = sending.filter(y => y.b === bid)[D.unsend]; sending = sending.filter(y => y !== x); render(); }
  else if (D.receipt) openReceipt(D.receipt);
  else if (D.account) accountSheet(acct(D.account));
  else if (D.stat) { statView = D.stat; stats = null; render(); loadStats(); }
  else if (D.byaccount) { SF.account = D.byaccount; statView = 'purchases'; stats = null; render(); loadStats(); scrollTo(0, 0); }
  else if (D.bycat) { SF.cat = SF.cat === D.bycat ? '' : D.bycat; loadStats(); }
  else if (D.rule) txSheet(null, data.recurring.find(x => x.id === D.rule));
  else if (D.trend) { trendCat = trendCat === D.trend ? '' : D.trend; render(); scrollTo(0, 0); }
  else if (D.cat) catSheet(data.categories.find(c => c.id === D.cat));
  else if (D.sub) catSheet(null, D.sub);
  else if (D.manage) manageShared(D.manage);
  else if (D.reset) resetPerson(D.reset);
  else if (D.off2fa) remove2faSheet(D.off2fa);
  else if (D.passkey) removePasskeySheet(D.passkey);
  else if (D.person) removePerson(D.person);
  else if (D.invite) { try { await api('DELETE', 'invites/' + D.invite); loadPeople(); } catch (x) { toast(x.message); } }
  else if (D.act) ({add: () => data && txSheet(), scan: () => scanSheet(), memory: memorySheet, scanning: scanningSheet, newaccount: () => accountSheet(), on2fa: () => setup2fa(false), off2fa: off2faSheet, backupcodes: backupCodesSheet, require2fa: require2faSheet, pushon: pushOn, pushtest: pushTest, pushoff: async () => { await pushOff(); toast('Notifications are off'); render(); }, newrule: () => txSheet(null, null, 'monthly'), trash: () => trash && trashSheet(),
    filters: () => { filtersOpen = !filtersOpen; $('.filters').hidden = !filtersOpen; b.setAttribute('aria-expanded', filtersOpen); },
    clearfilters: () => { F = {...NOFILTER}; render(); }, newcat: () => catSheet(), reorder: reorderSheet, retry: load, signout: signOut, password: passwordSheet, backup: backupNow, name: nameSheet, recovery: recoverySheet, invite, newshared: newShared, join: joinShared, https: httpsSheet, encryption: encryptionSheet, addpasskey: addPasskeySheet, update: updateSheet, checkupdates: () => askUpdates('check'), channel: channelSheet,
    theme: () => { setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'); render(); }})[D.act]?.();
});
$('#app').addEventListener('change', e => {
  if (e.target.name === 'theme') setTheme(e.target.value);
  if (e.target.name === 'signin_alerts') api('PUT', 'alerts', {on: e.target.checked}).then(() => { S.user.settings.signin_alerts = e.target.checked; toast(e.target.checked ? 'Security alerts on' : 'Security alerts off'); }, x => { e.target.checked = !e.target.checked; toast(x.message); });
  if (e.target.matches('.switch')) openBudget(e.target.value);
  if (e.target.name === 'trendcat') { trendCat = e.target.value; render(); }
  if (e.target.name === 'applock') {
    const after = e.target.value === '' ? null : +e.target.value;
    api('PUT', 'lock', {after}).then(() => { S.user.lock_after = after; toast(after === null ? 'App lock is off' : 'App lock is on for this device'); }, x => { toast(x.message); render(); });
  }
  if (e.target.name === 'budgetmode') api('PUT', 'settings', {from_income: e.target.value === 'income'}).then(load, x => toast(x.message));
  if (e.target.dataset.sf) { SF[e.target.dataset.sf] = e.target.value; $$('.sfcustom').forEach(x => x.hidden = SF.period !== 'custom'); loadStats(); }
  if (e.target.name === 'trendn') { trendN = +e.target.value; loadTrends(); }
});
$('#app').addEventListener('input', e => {
  if (!['search', 'filters'].includes(e.target.form?.dataset.form)) return;
  F[e.target.name] = e.target.value;
  filterChanged(250);
});
$('#app').addEventListener('submit', async e => {
  if (['search', 'filters'].includes(e.target.dataset.form)) { e.preventDefault(); document.activeElement?.blur(); return; }
  if (e.target.dataset.form !== 'budget') return;
  e.preventDefault();
  try { await api('PUT', 'settings', {budget_cents: amount(new FormData(e.target).get('budget'), 'your budget'), when: new FormData(e.target).get('when')}); toast('Saved'); await load(); }
  catch (x) { $('.err', e.target).textContent = x.message; }
});
$('#sheet').onclick = e => { if (e.target === e.currentTarget) e.currentTarget.close(); };
$('#sheet').addEventListener('close', () => { if (!$('#sheet').open) $('#sheet').innerHTML = ''; });  // don't leave passwords or codes in the page
document.addEventListener('visibilitychange', () => { if (!document.hidden && S?.user && data && !$('#sheet').open && tab !== 'settings' && tab !== 'budget' && !document.activeElement?.closest('.searchbar,.filters')) load(); });
boot();
