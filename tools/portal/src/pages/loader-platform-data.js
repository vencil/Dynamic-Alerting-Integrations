// A classic script, not a module: docs/assets/jsx-loader.html loads it with
// <script src="../assets/dist/page-loader-platform-data.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

  (function() {
    // Pre-fetch platform-data.json (shared Rule Pack data source)
    try {
      var pdXhr = new XMLHttpRequest();
      pdXhr.open('GET', 'platform-data.json', false);
      pdXhr.send();
      if (pdXhr.status === 200) {
        window.__PLATFORM_DATA = JSON.parse(pdXhr.responseText);
        console.log('[DA] Loaded platform-data.json (' + Object.keys(window.__PLATFORM_DATA.rulePacks || {}).length + ' packs)');
      }
    } catch(e) {
      console.warn('[DA] platform-data.json not available, JSX tools will use fallback data');
      window.__PLATFORM_DATA = null;
    }
  })();
