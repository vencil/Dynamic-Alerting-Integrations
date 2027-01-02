// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-language.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Language initialization
(function() {
  // The language itself is decided in the <head>, before the page's scripts.
  window.__setHubLanguage = function(newLang) {
    window.__DA_HUB_LANG = newLang;
    try { localStorage.setItem('__da_lang_pref', newLang); } catch(e) {}
    // A ?lang= in the URL beats the saved choice, so it has to change too. The
    // entry keeps its history.state: hub-render.js reads it after the reload.
    var url = new URL(window.location.href);
    if (url.searchParams.has('lang')) {
      url.searchParams.set('lang', newLang);
      window.history.replaceState(window.history.state, '', url.href);
    }
    window.location.reload();
  };

  var btn = document.getElementById('lang-toggle');
  if (btn) {
    // The button shows the language it switches to, in that language; its
    // name starts with that visible text (WCAG 2.5.3), as the tool pages'
    // header does (ToolShell).
    function updateLbl() {
      var zh = window.__DA_HUB_LANG === 'zh';
      btn.textContent = zh ? 'EN' : '中文';
      btn.setAttribute('lang', zh ? 'en' : 'zh');
      btn.setAttribute('aria-label', zh ? 'EN – Switch to English' : '中文 – 切換成中文');
    }
    updateLbl();
    btn.addEventListener('click', function() {
      var newLang = window.__DA_HUB_LANG === 'zh' ? 'en' : 'zh';
      window.__setHubLanguage(newLang);
    });
  }
})();
