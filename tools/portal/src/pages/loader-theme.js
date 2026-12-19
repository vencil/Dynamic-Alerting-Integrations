// A classic script, not a module: docs/assets/jsx-loader.html loads it with
// <script src="../assets/dist/page-loader-theme.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

  // Theme toggle: Light / Dark / System (three-state)
  // Priority: localStorage > System preference > Light
  (function() {
    var stored = null;
    try { stored = localStorage.getItem('__da_theme_pref'); } catch(e) {}
    var pref = stored || 'system';
    var isDark = (pref === 'dark') || (pref === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
    window.__DA_THEME_PREF = pref;
  })();
