'use strict';
// Runs before first paint so the page never flashes the wrong theme.
function getTheme() { try { return localStorage.getItem('theme') || 'system'; } catch { return 'system'; } }
function setTheme(t) {
  try { localStorage.setItem('theme', t); } catch {}
  applyTheme(t);
}
function applyTheme(t = getTheme()) {
  const dark = t === 'dark' || (t === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  document.querySelector('meta[name=theme-color]').content = dark ? '#0e1116' : '#f4f5f7';
}
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme());
applyTheme();
