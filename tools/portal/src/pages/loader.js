// A classic script, not a module: docs/assets/jsx-loader.html loads it with
// <script src="../assets/dist/page-loader.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Prevent stale DOM from bfcache when navigating back in flow mode.
// Without this, browser back/forward may show the wrong step's UI.
window.addEventListener('pageshow', function(e) {
  if (e.persisted) window.location.reload();
});

(function() {
  var params = new URLSearchParams(window.location.search);
  var componentPath = params.get('component');
  var flowName = params.get('flow');
  var flowStep = parseInt(params.get('step') || '0', 10);

  // Detect language (in priority order):
  // 1. URL param ?lang=zh (highest priority, for flow links)
  // 2. localStorage.__da_lang_pref (user preference)
  // 3. Browser navigator.language
  // 4. Default: 'en'
  var langParam = params.get('lang');
  var storedLang = null;
  try { storedLang = localStorage.getItem('__da_lang_pref'); } catch(e) {}
  var detectedLang = langParam || storedLang || (navigator.language && navigator.language.startsWith('zh') ? 'zh' : 'en');
  // Reflected-XSS hardening: __DA_LANG is concatenated into href/onclick
  // strings that renderFlowUI assigns via innerHTML, so a raw ?lang= value
  // (or a previously-poisoned localStorage entry) would break out of the
  // attribute. Only 'zh' / 'en' are ever meaningful (every reader compares
  // `=== 'zh'`), so collapse any other value to 'en' — behavior-preserving
  // and closes both the reflected and the localStorage-persisted vectors.
  window.__DA_LANG = (detectedLang === 'zh') ? 'zh' : 'en';
  // The page's language, for screen readers and CJK font choice.
  document.documentElement.lang = window.__DA_LANG === 'zh' ? 'zh-Hant' : 'en';
  // Expose a helper components can import: window.__t(zhText, enText)
  window.__t = function(zh, en) { return window.__DA_LANG === 'zh' ? zh : en };
  // Store preference when explicitly set via URL param (normalized value
  // only — never persist an unvalidated param into localStorage). Also
  // self-heal a stored pref that differs from the normalized value — a
  // pref poisoned before ?lang= validation landed would otherwise survive
  // in localStorage indefinitely.
  if (langParam || (storedLang && storedLang !== window.__DA_LANG)) {
    try { localStorage.setItem('__da_lang_pref', window.__DA_LANG); } catch(e) {}
  }

  // Flow state: shared data between steps (persists via sessionStorage)
  window.__FLOW_STATE = {};
  window.__FLOW_NAME = flowName || null;
  window.__FLOW_STEP = flowStep;
  if (flowName) {
    try {
      var saved = sessionStorage.getItem('__da_flow_' + flowName);
      if (saved) window.__FLOW_STATE = JSON.parse(saved);
    } catch(e) {}
    // Components can call this to persist data for subsequent steps
    window.__flowSave = function(data) {
      Object.assign(window.__FLOW_STATE, data);
      try { sessionStorage.setItem('__da_flow_' + flowName, JSON.stringify(window.__FLOW_STATE)); } catch(e) {}
    };
    // Save progress: highest step reached (for resume button in Hub)
    try {
      var progressKey = '__da_flow_progress_' + flowName;
      var prev = parseInt(sessionStorage.getItem(progressKey) || '0', 10);
      if (flowStep >= prev) sessionStorage.setItem(progressKey, String(flowStep));
    } catch(e) {}
  }

  // Tool keys that were retired or merged into another tool. A bookmark or a
  // doc link to an old key opens the tool that replaced it (at the tab that
  // holds the old tool, via the target's own query) instead of a failed bundle
  // load; null = retired with no replacement, said in words. Hand-written on
  // purpose — it lists keys the registry no longer has. Guarded by
  // tests/lint/test_jsx_loader_tool_aliases.py: every target is a key of
  // docs/assets/tool-registry.yaml, and no alias is itself a current key.
  var TOOL_ALIASES = {
    'alert-simulator': 'self-service-portal',
    'cost-estimator': 'capacity-planner?tab=cost',
    'roi-calculator': null,
    'migration-roi-calculator': null,
    'platform-health': 'health-dashboard?tab=platform',
    'component-health': null,
    'runbook-viewer': 'rule-pack-detail',
    'master-onboarding': 'wizard?role=platform',
    'architecture-quiz': 'wizard?role=platform',
    'onboarding-checklist': 'wizard'
  };

  // Resolve a bare tool name through TOOL_ALIASES. Returns
  // { name, query } for a live key, { retired: true } for a retired one.
  function resolveToolAlias(name) {
    if (!Object.prototype.hasOwnProperty.call(TOOL_ALIASES, name)) return { name: name, query: '' };
    var target = TOOL_ALIASES[name];
    if (!target) return { retired: true };
    var q = target.indexOf('?');
    return q === -1 ? { name: target, query: '' } : { name: target.slice(0, q), query: target.slice(q + 1) };
  }

  // dist/ also holds the pages' own scripts (page-*.js, #4984) and the shared
  // chunks (chunk-*.js): neither is a tool, and loading one as a tool would
  // run it against the wrong page. Both entry points (a flow step and
  // ?component=) refuse such a name before loadDistBundle.
  function isDistNonTool(name) {
    return /^(?:page|chunk)-/.test(name);
  }

  // ── Flow mode ──
  if (flowName) {
    // Custom flow: ?flow=custom&tools=wizard,playground,config-lint
    var customTools = params.get('tools');
    var flowPromise;
    if (flowName === 'custom' && customTools) {
      // Only keys the registry lists become steps: a step's title lands in
      // the stepper's markup, so ?tools= must not carry anything else.
      flowPromise = fetch('dist/tool-registry.json').then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function(reg) {
        return { flows: { custom: buildCustomFlow(customTools, reg.tools || []) } };
      });
    } else {
      flowPromise = fetch('flows.json').then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }
    // Filter steps by condition against __FLOW_STATE
    function filterSteps(steps) {
      return steps.filter(function(s) {
        if (!s.condition) return true;
        // s.condition is an object like { "role": ["platform", "domain"] }
        // All condition keys must match: the state value must be in the allowed array
        var keys = Object.keys(s.condition);
        for (var i = 0; i < keys.length; i++) {
          var k = keys[i];
          var allowed = s.condition[k];
          var stateVal = window.__FLOW_STATE[k];
          if (!stateVal) return true; // No state yet → show step (don't hide before user picks)
          if (Array.isArray(allowed) && allowed.indexOf(stateVal) === -1) return false;
        }
        return true;
      });
    }

    flowPromise
      .then(function(data) {
        // Own keys only: ?flow=__proto__ (or constructor, toString…) must not
        // resolve to an inherited object.
        var found = Object.prototype.hasOwnProperty.call(data.flows, flowName) ? data.flows[flowName] : null;
        if (!found) { showError('Unknown flow: ' + flowName + '. Available: ' + Object.keys(data.flows).join(', ')); return; }

        // A copy with the conditionally filtered steps: nothing is written to
        // the object the URL picked.
        var flow = Object.assign({}, found, { steps: filterSteps(found.steps) });
        // ?flow=custom&tools= naming only retired or unknown keys.
        if (!flow.steps.length) {
          showError('This flow has no tool to open: the tools it names were retired or do not exist. See the Interactive Tools Hub for the current tools.');
          return null;
        }

        if (flowStep < 0) flowStep = 0;
        if (flowStep >= flow.steps.length) flowStep = flow.steps.length - 1;
        var step = flow.steps[flowStep];

        renderFlowUI(flow, flowStep, flowName);

        // Update page title
        var t = window.__t;
        var stepTitle = step.title[window.__DA_LANG] || step.title.en || step.title;
        var flowTitle = flow.title[window.__DA_LANG] || flow.title.en || flow.title;
        document.title = stepTitle + ' — ' + flowTitle;

        // step.tool is the registry key, which names the dist bundle
        // (`../assets/dist/<key>.js`). A flows.json a deployment supplies
        // (helm customData) may still use the older `component` path
        // (`../interactive/tools/<key>.jsx`) or name a retired key: take the
        // key from that path's file name, and resolve it through
        // TOOL_ALIASES as single-component mode does.
        var stepName = step.tool || String(step.component || '').split('/').pop().replace('.jsx', '');
        if (!/^[A-Za-z0-9_-]+$/.test(stepName) || isDistNonTool(stepName)) {
          showError('This flow step names no tool.');
          return null;
        }
        var stepAlias = resolveToolAlias(stepName);
        if (stepAlias.retired) {
          showError('The tool "' + stepName + '" in this flow was retired and has no replacement. See the Interactive Tools Hub for the current tools.');
          return null;
        }
        if (stepAlias.query) {
          // The replacement tool reads its tab from the address bar.
          new URLSearchParams(stepAlias.query).forEach(function(v, k) { if (!params.has(k)) params.set(k, v); });
          try { history.replaceState(null, '', window.location.pathname + '?' + params.toString() + window.location.hash); } catch (e) {}
        }
        loadDistBundle(stepAlias.name);
        return null;
      })
      .catch(function(err) {
        showError('Failed to load flow: ' + err.message);
      });
    // Skip single-component mode
  }
  // ── Single component mode (existing) ──
  else if (componentPath) {
    // Reflected-XSS hardening: the param flows into the dist URL and into
    // showError text; restrict to path-safe characters so no markup or
    // attribute syntax can ride along (defense-in-depth — showError also
    // renders via textContent).
    if (!/^[A-Za-z0-9_./-]+$/.test(componentPath)) {
      showError('Invalid component name. Use ?component=playground.jsx or ?flow=onboarding');
      return;
    }
    // The tool key names the bundle: `?component=<key>`, or the older
    // `?component=../interactive/tools/<key>.jsx` a link may still carry.
    var name = componentPath.split('/').pop().replace('.jsx', '');
    if (isDistNonTool(name)) {
      showError('Invalid component name. Use ?component=playground.jsx or ?flow=onboarding');
      return;
    }
    var alias = resolveToolAlias(name);
    if (alias.retired) {
      showError('The tool "' + name + '" was retired and has no replacement. See the Interactive Tools Hub for the current tools.');
      return;
    }
    if (alias.name !== name) {
      // Rewrite the address bar to the new key (and the tab it carries) so a
      // re-bookmark points at the live tool, and the tool reads its tab from it.
      name = alias.name;
      params.set('component', name);
      new URLSearchParams(alias.query).forEach(function(v, k) { if (!params.has(k)) params.set(k, v); });
      try { history.replaceState(null, '', window.location.pathname + '?' + params.toString() + window.location.hash); } catch (e) {}
    }
    document.title = name.replace(/-/g, ' ').replace(/\b\w/g, function(c) {
      return c.toUpperCase();
    }) + ' — Dynamic Alerting';

    // Every tool is a pre-built ESM bundle: single-component mode loads
    // `../assets/dist/<name>.js` as a module script (no in-browser
    // transpile).
    loadDistBundle(name);
  } else {
    showError('No component or flow specified. Use ?component=playground.jsx or ?flow=onboarding');
  }

  // The steps of ?flow=custom&tools=a,b,c: the keys the registry lists
  // (dist/tool-registry.json), titled as the registry titles them.
  function buildCustomFlow(toolsParam, registryTools) {
    var byKey = {};
    registryTools.forEach(function(tool) { byKey[tool.key] = tool; });
    var keys = toolsParam.split(',')
      .map(function(k) { var a = resolveToolAlias(k.trim()); return a.retired ? '' : a.name; })
      .filter(function(k) { return Object.prototype.hasOwnProperty.call(byKey, k); });
    return {
      title: { en: 'Custom Flow', zh: '自定義流程' },
      desc: { en: keys.length + ' tools selected', zh: '已選 ' + keys.length + ' 個工具' },
      steps: keys.map(function(key) {
        return {
          tool: key,
          title: byKey[key].title || { en: key, zh: key },
          hint: { en: '', zh: '' }
        };
      })
    };
  }

  function renderFlowUI(flow, stepIdx, fName) {
    var t = window.__t;
    var step = flow.steps[stepIdx];
    var flowTitle = flow.title[window.__DA_LANG] || flow.title.en;
    var stepHint = step.hint ? (step.hint[window.__DA_LANG] || step.hint.en) : '';
    var lang = window.__DA_LANG;
    // fName comes from ?flow=: encode it before it goes into an href.
    var flowQ = encodeURIComponent(fName);

    // Build stepper bar
    var stepper = document.createElement('div');
    stepper.className = 'flow-stepper';
    var inner = '<div class="flow-stepper-inner">';
    inner += '<div class="flow-stepper-title">' + flowTitle + '</div>';
    inner += '<div class="flow-steps">';
    flow.steps.forEach(function(s, i) {
      var sTitle = s.title[lang] || s.title.en;
      var cls = i === stepIdx ? 'flow-step active' : (i < stepIdx ? 'flow-step done' : 'flow-step');
      var href = '?flow=' + flowQ + '&step=' + i + '&lang=' + lang;
      inner += '<a class="' + cls + '" href="' + href + '">';
      inner += '<span class="flow-step-dot">' + (i < stepIdx ? '✓' : (i + 1)) + '</span>';
      inner += '<span class="flow-step-label">' + sTitle + '</span>';
      inner += '</a>';
      if (i < flow.steps.length - 1) {
        inner += '<span class="flow-step-line' + (i < stepIdx ? ' done' : '') + '"></span>';
      }
    });
    inner += '</div></div>';
    stepper.innerHTML = inner;
    document.body.insertBefore(stepper, document.getElementById('loading'));

    // Hint banner
    if (stepHint) {
      var hint = document.createElement('div');
      hint.className = 'flow-hint';
      hint.innerHTML = '<span class="flow-hint-icon">💡</span> ' + stepHint;
      document.body.insertBefore(hint, document.getElementById('loading'));
    }

    // Bottom navigation bar
    document.body.classList.add('has-flow-nav');
    var nav = document.createElement('div');
    nav.className = 'flow-nav';
    var prevHtml = stepIdx > 0
      ? '<a class="flow-nav-btn flow-nav-prev" href="?flow=' + flowQ + '&step=' + (stepIdx - 1) + '&lang=' + lang + '">← ' + t('上一步', 'Previous') + '</a>'
      : '<span></span>';
    var nextHtml;
    if (stepIdx < flow.steps.length - 1) {
      // Store next step validation data for the gate check
      var nextStep = flow.steps[stepIdx + 1];
      var nextHref = '?flow=' + flowQ + '&step=' + (stepIdx + 1) + '&lang=' + lang;
      if (nextStep && nextStep.validation) {
        // Validation gate: the click listener below checks __FLOW_STATE
        // before navigating
        nextHtml ='<a class="flow-nav-btn flow-nav-next" href="' + nextHref + '" data-validation=\'' + JSON.stringify(nextStep.validation).replace(/'/g, '&#39;') + '\' data-flow-gate>' + t('下一步', 'Next') + ' →</a>';
      } else {
        nextHtml = '<a class="flow-nav-btn flow-nav-next" href="' + nextHref + '">' + t('下一步', 'Next') + ' →</a>';
      }
    } else {
      nextHtml = '<a class="flow-nav-btn flow-nav-done" href="../interactive/index.html" data-flow-done>✓ ' + t('完成', 'Done') + '</a>';
    }
    var stepLabel = t('步驟', 'Step') + ' ' + (stepIdx + 1) + ' / ' + flow.steps.length;
    nav.innerHTML = prevHtml + '<span class="flow-nav-label">' + stepLabel + '</span>' + nextHtml;
    // Listeners, not onclick="…" in the markup above: an inline handler
    // needs 'unsafe-inline' in the CSP's script-src, which the image's
    // policy does not have (#4984).
    var gate = nav.querySelector('[data-flow-gate]');
    if (gate) {
      gate.addEventListener('click', function(e) {
        if (!window.__checkFlowGate(gate)) e.preventDefault();
      });
    }
    var done = nav.querySelector('[data-flow-done]');
    if (done) {
      done.addEventListener('click', function() {
        try { sessionStorage.setItem('__da_flow_completed_' + fName, Date.now()); } catch (e) {}
      });
    }
    document.body.appendChild(nav);
  }

  function showError(msg) {
    document.getElementById('loading').style.display = 'none';
    var el = document.getElementById('error');
    el.style.display = 'block';
    // msg can carry URL-derived strings (?component= / ?flow=) — render it
    // as inert text, never markup. The hint's fixed link is built as DOM.
    el.textContent = '';
    var icon = document.createElement('div');
    icon.className = 'error-icon';
    icon.textContent = '⚠';
    var msgEl = document.createElement('div');
    msgEl.className = 'error-msg';
    msgEl.textContent = msg;
    var hint = document.createElement('div');
    hint.className = 'error-hint';
    hint.appendChild(document.createTextNode('Check the browser console for details, or '));
    var backLink = document.createElement('a');
    backLink.href = '../interactive/index.html';
    backLink.className = 'error-back-link';
    backLink.textContent = 'return to tools';
    hint.appendChild(backLink);
    hint.appendChild(document.createTextNode('.'));
    el.appendChild(icon);
    el.appendChild(msgEl);
    el.appendChild(hint);
  }

  /**
   * TD-030z: load a tool's dist bundle as a `<script type="module">` and
   * hide #loading once the module finishes loading + executing (the
   * bundle's entry script does ReactDOM.createRoot(...).render(...)
   * synchronously on top-level evaluation, so script.onload fires after
   * the first React render call).
   *
   * Hiding #loading before the script appends would leave #root empty
   * just long enough for tests / users to see a flicker.
   */
  function loadDistBundle(name) {
    // const: the asset-shipping lint traces only a binding the language keeps to one value
    const distUrl = '../assets/dist/' + name + '.js';
    var script = document.createElement('script');
    script.type = 'module';
    script.src = distUrl;
    // Module-evaluation errors do NOT fire script.onerror (that only
    // covers fetch/parse failures): the exception is reported to the
    // window 'error' event and the script element still fires onload.
    // Without this listener an eval-time throw produced a silent blank
    // page (spinner hidden, #root empty, no banner).
    var evalError = null;
    var onWinError = function(e) {
      if (evalError === null) evalError = e.error || e.message || 'unknown error';
    };
    window.addEventListener('error', onWinError);
    script.onload = function() {
      window.removeEventListener('error', onWinError);
      var root = document.getElementById('root');
      if (evalError !== null && root && !root.hasChildNodes()) {
        var detail = (evalError && evalError.message) ? evalError.message : String(evalError);
        // The page says which tool failed; where its file lives and the
        // exception are for the console, not the page (#4828).
        console.error('[DA] Tool bundle failed to start: ' + distUrl + '\n' + detail);
        showError(window.__t('工具「' + name + '」無法啟動。', 'The tool "' + name + '" could not start.'));
        return;
      }
      var loading = document.getElementById('loading');
      if (loading) loading.style.display = 'none';
      console.log('[DA] Loaded ESM bundle: ' + distUrl);
    };
    script.onerror = function() {
      window.removeEventListener('error', onWinError);
      // script.onerror cannot tell a missing bundle (404) from one that could
      // not be fetched (offline, 5xx), so the page says neither for sure: it
      // names the key the reader asked for and the causes, never the file
      // path the loader tried (#4828). It also fires when the entry loaded
      // but a chunk it imports did not: after a deploy renamed the chunks
      // (a rolling update, or this page opened before it), which a reload
      // usually fixes: during a rolling update the reload can reach the
      // other version again. The page only offers it, it never reloads by
      // itself (#4868).
      console.error('[DA] Could not load the tool bundle at ' + distUrl);
      showError(window.__t('無法載入工具「' + name + '」：入口網站可能剛更新，或這個工具不存在、暫時連不上。請重新整理再試一次。',
        'Could not load the tool "' + name + '": the portal may have just been updated, or the tool may not exist or could not be reached. Reload to try again.'));
    };
    document.body.appendChild(script);
  }

})();

// Flow validation gate: the Next button's click listener (renderFlowUI) calls
// it when the next step has validation; false keeps the reader on this step.
window.__checkFlowGate = function(el) {
  try {
    var v = JSON.parse(el.getAttribute('data-validation'));
    if (v && v.required_state) {
      for (var i = 0; i < v.required_state.length; i++) {
        var key = v.required_state[i];
        var val = window.__FLOW_STATE[key];
        var missing = (val === undefined || val === null || val === '');
        if (!missing && Array.isArray(val) && val.length === 0) missing = true;
        if (missing) {
          var lang = window.__DA_LANG || 'en';
          var msg = (v.warn && (v.warn[lang] || v.warn.en)) || 'Please complete this step first.';
          // Show inline warning toast
          var existing = document.getElementById('flow-gate-toast');
          if (existing) existing.remove();
          var toast = document.createElement('div');
          toast.id = 'flow-gate-toast';
          toast.textContent = msg;
          document.body.appendChild(toast);
          setTimeout(function() { toast.remove(); }, 3500);
          return false; // Prevent navigation
        }
      }
    }
  } catch(e) {}
  return true; // Allow navigation
};

// The skip link, first in the page: past the flow's steps and the page header
// to the tool (`#tool-content`, ToolShell), or to the error or the spinner
// shown in its place. The click moves focus itself: a `#tool-content` in the
// address bar would replace the state some tools keep in the hash. The target
// is focusable only while it has that focus: left focusable, it would take
// every click on plain text in the tool, and the next Tab would start over
// from the tool's first control.
(function() {
  var link = document.createElement('a');
  link.className = 'da-skip-link';
  link.href = '#tool-content';
  link.textContent = window.__t('跳到主要內容', 'Skip to main content');
  link.addEventListener('click', function(e) {
    e.preventDefault();
    var error = document.getElementById('error');
    var target = document.getElementById('tool-content')
      || (error.hasChildNodes() ? error : document.getElementById('loading'));
    target.tabIndex = -1;
    target.style.outline = 'none'; // a ring round the whole tool says nothing
    target.addEventListener('blur', function() {
      target.removeAttribute('tabindex');
      target.style.outline = '';
    }, { once: true });
    target.focus();
  });
  document.body.insertBefore(link, document.body.firstChild);
})();

// What the page header's buttons (ToolShell) and the keyboard shortcuts do:
// window.__daChrome = { toggleLang, cycleTheme, showShortcuts }.
window.__daChrome = {};

// Language toggle with persistence and re-render
(function() {
  function setLanguage(newLang) {
    window.__DA_LANG = newLang;
    document.documentElement.lang = newLang === 'zh' ? 'zh-Hant' : 'en';
    // Update __t function for new language
    window.__t = function(zh, en) { return window.__DA_LANG === 'zh' ? zh : en };
    // Persist preference
    try { localStorage.setItem('__da_lang_pref', newLang); } catch(e) {}

    // TD-030z: dist-bundle ESM modules can't be re-rendered in-place
    // (no JSX source on hand and bundled React's tree was committed at
    // mount). Always reload with new lang param so the bundle re-mounts
    // with `window.__DA_LANG` set to the new value.
    var url = new URL(window.location.href);
    url.searchParams.set('lang', window.__DA_LANG);
    window.location.href = url.toString();
  }

  window.__daChrome.toggleLang = function() {
    setLanguage(window.__DA_LANG === 'zh' ? 'en' : 'zh');
  };
})();

// Dark mode toggle — Light / Dark / System (three-state cycle)
// The page header's theme button shows the mode it hears in 'da:themechange'.
(function() {
  var CYCLE = ['light', 'dark', 'system'];
  // page-loader-theme.js sets __DA_THEME_PREF from the stored choice. When
  // that file did not load, read the choice here instead of assuming 'system'.
  var pref = window.__DA_THEME_PREF;
  if (CYCLE.indexOf(pref) === -1) {
    try { pref = localStorage.getItem('__da_theme_pref'); } catch(e) { pref = null; }
    if (CYCLE.indexOf(pref) === -1) pref = 'system';
  }

  // Only cycleTheme (the reader's click) stores the choice: showing the page
  // must not overwrite what the reader picked with a value this page
  // assumed (#4984).
  function applyTheme(mode, store) {
    var isDark = (mode === 'dark') || (mode === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
    if (store) { try { localStorage.setItem('__da_theme_pref', mode); } catch(e) {} }
    window.__DA_THEME_PREF = mode;
    window.dispatchEvent(new CustomEvent('da:themechange', { detail: mode }));
  }
  applyTheme(pref, false);

  window.__daChrome.cycleTheme = function() {
    var idx = CYCLE.indexOf(window.__DA_THEME_PREF);
    var next = CYCLE[(idx + 1) % CYCLE.length];
    applyTheme(next, true);
    return next;
  };

  // Listen for OS theme changes when in "system" mode
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function() {
    if (window.__DA_THEME_PREF === 'system') applyTheme('system', false);
  });
})();

// Global keyboard shortcuts
(function() {
  // Overlay element
  var overlay = document.createElement('div');
  overlay.id = 'kbd-overlay';
  // Styled by #kbd-overlay in loader.css; .is-open shows it.
  overlay.innerHTML = '<div class="kbd-panel">' +
    '<h3>Keyboard Shortcuts</h3>' +
    '<div class="kbd-grid">' +
    '<kbd>?</kbd><span>Show this help</span>' +
    '<kbd>d</kbd><span>Toggle dark mode</span>' +
    '<kbd>l</kbd><span>Toggle language</span>' +
    '<kbd>h</kbd><span>Go to Hub</span>' +
    (window.__FLOW_NAME ? '<kbd>n</kbd><span>Next step (flow)</span>' +
    '<kbd>p</kbd><span>Previous step (flow)</span>' : '') +
    '<kbd>Esc</kbd><span>Close overlay</span>' +
    '</div>' +
    '<p class="kbd-foot">Press <kbd>?</kbd> or <kbd>Esc</kbd> to close</p>' +
    '</div>';
  document.body.appendChild(overlay);

  function toggleOverlay() {
    overlay.classList.toggle('is-open');
  }
  window.__daChrome.showShortcuts = function() { overlay.classList.add('is-open'); };

  document.addEventListener('keydown', function(e) {
    // Skip if user is typing in an input/textarea
    var tag = e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target.contentEditable === 'true') return;

    if (e.key === '?' || (e.key === '/' && e.shiftKey)) {
      e.preventDefault();
      toggleOverlay();
    } else if (e.key === 'Escape') {
      overlay.classList.remove('is-open');
    } else if (e.key === 'd' && !e.ctrlKey && !e.metaKey) {
      window.__daChrome.cycleTheme();
    } else if (e.key === 'l' && !e.ctrlKey && !e.metaKey) {
      window.__daChrome.toggleLang();
    } else if (e.key === 'h' && !e.ctrlKey && !e.metaKey) {
      window.location.href = '../interactive/index.html';
    } else if (window.__FLOW_NAME && e.key === 'n' && !e.ctrlKey && !e.metaKey) {
      var nextBtn = document.querySelector('.flow-nav-next');
      if (nextBtn) nextBtn.click();
    } else if (window.__FLOW_NAME && e.key === 'p' && !e.ctrlKey && !e.metaKey) {
      var prevBtn = document.querySelector('.flow-nav-prev');
      if (prevBtn) prevBtn.click();
    }
  });

  // Close overlay on click outside
  overlay.addEventListener('click', function(e) {
    if (e.target === overlay) overlay.classList.remove('is-open');
  });
})();
