// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-head.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Theme initialization — must run before body renders to prevent flash
(function() {
  var stored = null;
  try { stored = localStorage.getItem('__da_theme_pref'); } catch(e) {}
  var pref = stored || 'system';
  var isDark = (pref === 'dark') || (pref === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
  window.__DA_THEME_PREF = pref;
})();
// Language: decided before any script that renders text reads it. Same order
// as the tool pages (loader.js): ?lang= in the URL, then the saved choice, then
// the browser. A valid ?lang= is saved, so the tools opened from here follow it.
(function() {
  var param = new URLSearchParams(window.location.search).get('lang');
  if (param === 'zh' || param === 'en') {
    try { localStorage.setItem('__da_lang_pref', param); } catch(e) {}
  }
  var stored = null;
  try { stored = localStorage.getItem('__da_lang_pref'); } catch(e) {}
  var lang = param === 'zh' || param === 'en' ? param
    : stored === 'zh' || stored === 'en' ? stored
    : (navigator.language && navigator.language.indexOf('zh') === 0 ? 'zh' : 'en');
  window.__DA_HUB_LANG = lang;
  document.documentElement.setAttribute('lang', lang === 'zh' ? 'zh-Hant' : 'en');
})();
