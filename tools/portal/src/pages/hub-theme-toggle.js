// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-theme-toggle.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Theme toggle: Light / Dark / System (three-state cycle)
(function() {
  var btn = document.getElementById('theme-toggle');
  if (!btn) return;
  var CYCLE = ['light', 'dark', 'system'];
  var ICONS = { light: '☀️', dark: '🌙', system: '💻' };
  // The same names as the tool pages' theme button (ToolShell), in the
  // page's language.
  var zh = window.__DA_HUB_LANG === 'zh';
  var LABELS = zh
    ? { light: '主題：淺色（點擊切換）', dark: '主題：深色（點擊切換）', system: '主題：跟隨系統（點擊切換）' }
    : { light: 'Theme: light (click to change)', dark: 'Theme: dark (click to change)', system: 'Theme: system (click to change)' };
  var pref = window.__DA_THEME_PREF || 'system';

  function applyTheme(mode) {
    var isDark = (mode === 'dark') || (mode === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
    btn.innerHTML = '<span aria-hidden="true">' + ICONS[mode] + '</span>';
    btn.title = LABELS[mode];
    btn.setAttribute('aria-label', LABELS[mode]);
    try { localStorage.setItem('__da_theme_pref', mode); } catch(e) {}
    window.__DA_THEME_PREF = mode;
  }
  applyTheme(pref);

  btn.addEventListener('click', function() {
    var idx = CYCLE.indexOf(window.__DA_THEME_PREF);
    var next = CYCLE[(idx + 1) % CYCLE.length];
    applyTheme(next);
  });

  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function() {
    if (window.__DA_THEME_PREF === 'system') applyTheme('system');
  });
})();
