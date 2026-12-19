// A classic script, the first resource its page loads (before any stylesheet):
// docs/interactive/index.html and docs/assets/jsx-loader.html each load a copy,
// tools/portal/build.mjs copies it to dist/page-<name>.js. The two copies are
// the same file (tests/shared/test_portal_asset_notice.py), since a source
// only one page loads is what tools/_lib_portal_pages.py maps.
//
// The page's own files (its page-*.js and every stylesheet it links) are
// separate requests. One that fails, as when a rolling update sends it to a
// pod of the other version, leaves the page without its styles or its code
// (#4984). The page's static #da-asset-notice says so and offers a reload; it
// never reloads by itself (owner ruling 2026-12-15, #4868: a reload drops
// unsaved input). This script:
//   - shows the notice when one of those files fails (window 'error' in the
//     capture phase: a <script> or <link> load error does not bubble), at
//     any time, also after the page has loaded;
//   - hides it (.is-loaded) at DOMContentLoaded when none had failed by
//     then. A classic script holds the parser until it has run, and each
//     page ends with one, so the markup's files have answered by then;
//     measured in Chromium, a stylesheet's error event arrives before
//     DOMContentLoaded even when the script after it ran first. A later
//     error still shows the notice.
// With no script at all the notice is still there: design-tokens.css
// reveals it after a delay, and without that stylesheet it is never hidden.
// A tool's own bundle (dist/<tool>.js, chunk-*.js) is not one of the page's
// files: jsx-loader reports those itself.
(function() {
  var failed = false;

  function show() {
    var notice = document.getElementById('da-asset-notice');
    if (notice) notice.classList.add('is-shown');
  }

  function isPageFile(el) {
    if (el.tagName === 'LINK') return /(^|\s)stylesheet(\s|$)/i.test(el.rel || '');
    if (el.tagName !== 'SCRIPT') return false;
    var name = (el.getAttribute('src') || '').split(/[?#]/)[0].split('/').pop();
    return name.indexOf('page-') === 0;
  }

  window.addEventListener('error', function(e) {
    var el = e.target;
    if (!el || el === window || !el.tagName || !isPageFile(el)) return;
    failed = true;
    show();
  }, true);

  // A <head> file can fail before the notice is parsed.
  document.addEventListener('DOMContentLoaded', function() {
    if (failed) { show(); return; }
    var notice = document.getElementById('da-asset-notice');
    if (notice) notice.classList.add('is-loaded');
  });
})();
