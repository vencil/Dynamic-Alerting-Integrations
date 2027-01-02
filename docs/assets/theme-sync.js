/*
 * One theme for the docs site and the tools.
 *
 * The tools save the reader's choice (light / dark / system) in localStorage
 * as `__da_theme_pref`; Material saves its own as `__palette`. Both are on one
 * origin, so this file makes the first the source and the second follow:
 *   - in the <head> (docs/overrides/main.html), before Material reads
 *     `__palette`: write it from the saved choice, so no page flashes in the
 *     other theme;
 *   - when the reader uses the theme button here: save the choice for the tools.
 * It also sets <html data-theme>, which design-tokens.css reads.
 *
 * __md_get / __md_set are Material's own, defined earlier in the <head>.
 */
(function () {
  var KEY = "__da_theme_pref";
  // By position: the order of `theme.palette` in mkdocs.yml.
  var MODES = ["system", "light", "dark"];
  var MEDIA = {
    system: "(prefers-color-scheme)",
    light: "(prefers-color-scheme: light)",
    dark: "(prefers-color-scheme: dark)",
  };
  var osDark = window.matchMedia("(prefers-color-scheme: dark)");

  function saved() {
    var pref = null;
    try {
      pref = localStorage.getItem(KEY);
      if (MODES.indexOf(pref) === -1) {
        // A reader who chose dark while this site had its own two-entry
        // palette (no media in it) keeps dark.
        var old = __md_get("__palette");
        pref = old && old.color && old.color.scheme === "slate" && !old.color.media ? "dark" : null;
        if (pref) localStorage.setItem(KEY, pref);
      }
    } catch (e) { /* storage blocked: the system's theme */ }
    return pref || "system";
  }

  function setDataTheme(mode) {
    var dark = mode === "dark" || (mode === "system" && osDark.matches);
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  }

  var mode = saved();
  __md_set("__palette", {
    index: MODES.indexOf(mode),
    color: {
      media: MEDIA[mode],
      scheme: mode === "dark" ? "slate" : "default",
      primary: "custom",
      accent: "custom",
    },
  });
  setDataTheme(mode);

  osDark.addEventListener("change", function () {
    if (mode === "system") setDataTheme(mode);
  });

  // The theme button's radio inputs: #__palette_0, _1, _2.
  document.addEventListener("change", function (e) {
    var at = /^__palette_(\d)$/.exec((e.target && e.target.id) || "");
    if (!at || !MODES[at[1]]) return;
    mode = MODES[at[1]];
    setDataTheme(mode);
    try { localStorage.setItem(KEY, mode); } catch (err) { /* kept for this page only */ }
  });

  // Back from a tool out of the browser's back/forward cache: no script ran
  // again, and the theme may have been changed there.
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted || saved() === mode) return;
    var input = document.getElementById("__palette_" + MODES.indexOf(saved()));
    if (input) input.click();
  });
})();
