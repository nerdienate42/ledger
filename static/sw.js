// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 The Ledger authors
'use strict';
// Only shows notifications. It never stores or intercepts pages.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('push', e => {
  let m = {};
  try { m = e.data.json(); } catch {}
  e.waitUntil(self.registration.showNotification(m.title || 'Ledger', {
    body: m.body || '', tag: m.tag || 'ledger', icon: '/icon-512.png', badge: '/icon-180.png', data: {receipt: m.receipt || '', b: m.b || ''}}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const d = e.notification.data || {};
  e.waitUntil((async () => {
    const open = (await self.clients.matchAll({type: 'window', includeUncontrolled: true}))[0];
    if (open) { await open.focus(); if (d.receipt) open.postMessage(d); return; }
    await self.clients.openWindow(d.receipt ? `/#receipt=${d.receipt}${d.b ? '.' + d.b : ''}` : '/');
  })());
});
