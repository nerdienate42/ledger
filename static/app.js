'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const pad = n => String(n).padStart(2, '0');
const fmt = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
const fmt0 = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 0});
const money = c => (c % 100 ? fmt : fmt0).format(c / 100);
const exact = c => fmt.format(c / 100);
const now = () => new Date();
const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const thisMonth = () => iso(now()).slice(0, 7);
const TABS = ['overview', 'activity'];
let tab = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'overview';
let month = thisMonth(), data = null;

async function api(method, path, body) {
  let r;
  try {
    r = await fetch('/api/' + path, {method, headers: {'X-Ledger': '1'}, body: body && JSON.stringify(body)});
  } catch { throw Error("Can't reach the server. Check your connection."); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(j.error || 'Something went wrong.');
  return j;
}
async function load() {
  const m = month;
  const [y, mo] = m.split('-');
  $('#month').textContent = new Date(y, mo - 1, 1).toLocaleDateString('en-US', {month: 'long', year: 'numeric'});
  try {
    const d = await api('GET', 'month?m=' + m);
    if (m !== month) return;
    data = d; $('#env').hidden = d.env === 'prod'; document.title = d.env === 'prod' ? 'Ledger' : 'Ledger (dev)';
    render();
  } catch (e) {
    if (m !== month) return;
    data = null;
    $('#view').innerHTML = `<div class="empty"><p>${esc(e.message)}</p><button class="link" data-act="retry">Try again</button></div>`;
  }
}
function toast(t) {
  $('#toast').textContent = t; $('#toast').classList.add('on');
  clearTimeout(toast.t); toast.t = setTimeout(() => $('#toast').classList.remove('on'), 1800);
}
const meter = (spent, limit) => {
  const p = limit ? spent / limit : 0, cls = p > 1 ? 'over' : p >= .9 && p < 1 ? 'near' : '';
  return `<div class="meter ${cls}"><i style="width:${Math.min(100, p * 100)}%"></i></div>`;
};
const sum = a => a.reduce((t, x) => t + x.amount_cents, 0);

function render() {
  document.querySelectorAll('nav [data-tab]').forEach(b =>
    b.dataset.tab === tab ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
  if (data) $('#view').innerHTML = tab === 'overview' ? overview() : activity();
}
function overview() {
  const ex = data.transactions.filter(t => t.kind === 'expense');
  const income = sum(data.transactions.filter(t => t.kind === 'income')), spent = sum(ex);
  const cats = data.categories.map(c => ({...c, spent: sum(ex.filter(t => t.category_id === c.id))}))
    .filter(c => !c.archived || c.spent);
  const budget = cats.reduce((t, c) => t + (c.archived ? 0 : c.limit_cents), 0), left = budget - spent;
  const hero = budget
    ? `<p>${left < 0 ? 'Over budget by' : 'Left to spend'}</p><strong>${money(Math.abs(left))}</strong>${meter(spent, budget)}<p class="sub">${money(spent)} of ${money(budget)} spent</p>`
    : `<p>Spent this month</p><strong>${money(spent)}</strong><p class="sub">Tap a category to set its budget</p>`;
  return `<section class="hero">${hero}</section>
  <section class="pair"><div><span>Income</span><b>${money(income)}</b></div><div><span>Spent</span><b>${money(spent)}</b></div></section>
  <div class="head"><h2>Categories</h2><button class="link" data-act="newcat">Add category</button></div>
  ${cats.length ? `<div class="list">${cats.map(c => {
    const l = c.limit_cents - c.spent;
    const state = c.archived ? 'Removed category' : !c.limit_cents ? 'No budget set' : l < 0 ? `⚠ ${money(-l)} over` : `${money(l)} left`;
    return `<button class="row" ${c.archived ? 'disabled' : ''} data-cat="${c.id}"><span class="ico">${esc(c.icon || '•')}</span><span class="grow">
      <span class="line"><span class="name">${esc(c.name)}</span><span class="amt">${money(c.spent)}${c.limit_cents ? `<span class="sub"> / ${money(c.limit_cents)}</span>` : ''}</span></span>
      ${c.limit_cents ? meter(c.spent, c.limit_cents) : ''}<span class="sub">${state}</span></span></button>`;
  }).join('')}</div>` : '<p class="empty">No categories yet. Add one to start budgeting.</p>'}`;
}
function activity() {
  if (!data.transactions.length) return '<p class="empty">Nothing here yet. Tap + to add your first transaction this month.</p>';
  const byId = Object.fromEntries(data.categories.map(c => [c.id, c])), days = {};
  data.transactions.forEach(t => (days[t.date] ||= []).push(t));
  return Object.entries(days).map(([d, ts]) => {
    const [y, m, dd] = d.split('-');
    const name = d === iso(now()) ? 'Today' : new Date(y, m - 1, dd).toLocaleDateString('en-US', {weekday: 'short', month: 'short', day: 'numeric'});
    return `<h3>${name}</h3><div class="list">${ts.map(t => {
      const inc = t.kind === 'income', c = byId[t.category_id], cn = inc ? 'Income' : c?.name ?? '';
      return `<button class="row" data-tx="${t.id}"><span class="ico">${inc ? '💰' : esc(c?.icon || '•')}</span><span class="grow"><span class="line"><span class="name">${esc(t.note || cn)}</span><span class="amt">${inc ? '+' : ''}${exact(t.amount_cents)}</span></span>${t.note ? `<span class="sub">${esc(cn)}</span>` : ''}</span></button>`;
    }).join('')}</div>`;
  }).join('');
}

const toCents = (s, allowEmpty) => {
  s = s.replace(/[$,\s]/g, '');
  if (!s && allowEmpty) return 0;
  if (!/^(\d+\.?\d{0,2}|\.\d{1,2})$/.test(s)) return NaN;
  return Math.round(parseFloat(s) * 100);
};
const plain = c => c == null ? '' : (c / 100).toFixed(c % 100 ? 2 : 0);
function sheet(title, inner, {save, del, delLabel}) {
  const d = $('#sheet');
  d.innerHTML = `<form novalidate><div class="top"><h2>${title}</h2><button type="button" class="round" data-x aria-label="Close">×</button></div>${inner}
    <p class="err" role="alert"></p><button class="primary">Save</button>${del ? `<button type="button" class="danger">${delLabel}</button>` : ''}</form>`;
  const f = d.firstChild, go = async (fn, msg) => {
    const bs = f.querySelectorAll('button'); bs.forEach(b => b.disabled = true);
    try { const r = await fn(new FormData(f)); d.close(); toast(msg); await load(); return r; }
    catch (e) { f.querySelector('.err').textContent = e.message; }
    finally { bs.forEach(b => b.disabled = false); }
  };
  f.onsubmit = e => { e.preventDefault(); go(save, 'Saved'); };
  f.querySelector('[data-x]').onclick = () => d.close();
  const db = f.querySelector('.danger');
  if (db) db.onclick = () => db.dataset.sure ? go(del, 'Removed') : (db.dataset.sure = 1, db.textContent = 'Tap again to confirm');
  d.showModal();
  f.querySelector('[autofocus]')?.focus();
  return f;
}
function txSheet(t) {
  const cats = data.categories.filter(c => !c.archived || c.id === t?.category_id);
  const date = t?.date ?? (month === thisMonth() ? iso(now()) : month + '-01');
  const on = k => (t?.kind ?? 'expense') === k ? 'checked' : '';
  const f = sheet(t ? 'Edit transaction' : 'Add transaction', `
    <div class="seg"><label><input type="radio" name="kind" value="expense" ${on('expense')}><span>Expense</span></label><label><input type="radio" name="kind" value="income" ${on('income')}><span>Income</span></label></div>
    <input class="big" name="amount" inputmode="decimal" autocomplete="off" placeholder="$0.00" aria-label="Amount" value="${t ? plain(t.amount_cents) : ''}" ${t ? '' : 'autofocus'}>
    <label id="catf">Category<select name="cat"><option value="">Choose…</option>${cats.map(c => `<option value="${c.id}" ${c.id === t?.category_id ? 'selected' : ''}>${esc(c.icon)} ${esc(c.name)}</option>`).join('')}</select></label>
    <label>Note (optional)<input name="note" maxlength="120" autocomplete="off" value="${esc(t?.note ?? '')}"></label>
    <label>Date<input type="date" name="date" value="${date}"></label>`, {
    save: async fd => {
      const amount_cents = toCents(fd.get('amount'));
      if (!amount_cents) throw Error('Enter an amount, like 12.50.');
      const kind = fd.get('kind');
      if (kind === 'expense' && !fd.get('cat')) throw Error('Choose a category.');
      await api(t ? 'PUT' : 'POST', 'transactions' + (t ? '/' + t.id : ''),
        {kind, amount_cents, category_id: kind === 'expense' ? +fd.get('cat') : null, note: fd.get('note'), date: fd.get('date')});
    },
    del: t && (() => api('DELETE', 'transactions/' + t.id)), delLabel: 'Delete transaction'});
  const sync = () => f.querySelector('#catf').hidden = f.elements.kind.value === 'income';
  f.querySelectorAll('[name=kind]').forEach(r => r.onchange = sync); sync();
}
function catSheet(c) {
  sheet(c ? 'Edit category' : 'Add category', `
    <div class="two"><label>Icon<input name="icon" maxlength="16" autocomplete="off" placeholder="🎁" value="${esc(c?.icon ?? '')}"></label><label>Name<input name="name" maxlength="40" autocomplete="off" value="${esc(c?.name ?? '')}"></label></div>
    <label>Monthly budget<input name="limit" inputmode="decimal" autocomplete="off" placeholder="$0" value="${c?.limit_cents ? plain(c.limit_cents) : ''}"></label>`, {
    save: async fd => {
      const limit_cents = toCents(fd.get('limit'), true);
      if (Number.isNaN(limit_cents)) throw Error('Enter a budget, like 250.');
      await api(c ? 'PUT' : 'POST', 'categories' + (c ? '/' + c.id : ''), {name: fd.get('name'), icon: fd.get('icon'), limit_cents});
    },
    del: c && (() => api('DELETE', 'categories/' + c.id)), delLabel: 'Remove category'});
}
function shift(n) {
  const [y, m] = month.split('-'); const d = new Date(y, m - 1 + n, 1);
  month = iso(d).slice(0, 7); data = null; load();
}
$('#prev').onclick = () => shift(-1);
$('#next').onclick = () => shift(1);
$('#add').onclick = () => data && txSheet();
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => { tab = b.dataset.tab; history.replaceState(null, '', '#' + tab); render(); scrollTo(0, 0); });
$('#view').onclick = e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.tx) txSheet(data.transactions.find(t => t.id === +b.dataset.tx));
  else if (b.dataset.cat) catSheet(data.categories.find(c => c.id === +b.dataset.cat));
  else if (b.dataset.act === 'newcat') catSheet();
  else if (b.dataset.act === 'retry') load();
};
$('#sheet').onclick = e => { if (e.target === e.currentTarget) e.currentTarget.close(); };
document.addEventListener('visibilitychange', () => { if (!document.hidden && !$('#sheet').open) load(); });
load();
