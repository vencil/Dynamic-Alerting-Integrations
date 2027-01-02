// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-render.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

(function() {
  // i18n strings for the static elements (by id). Language is decided in
  // the <head> (window.__DA_HUB_LANG) before any script here runs.
  var i18n = {
    en: {
      'area-docs': 'Docs',
      'area-tools': 'Tools',
      'hub-badge': 'INTERACTIVE TOOLS HUB',
      'hero-title': 'Dynamic Alerting — Interactive Tools Hub',
      'hero-desc': '{N} tools, grouped by where you are in the journey. Pick your role to see what you do most.',
      'roles-title': 'Start with your role',
      'role-clear': 'Change role',
      'role-combine-hint': 'Pick another role to add its tools; pick a chosen role again to take it out.',
      'all-tools-title': 'All tools',
      'flows-title': 'Guided Flows',
      'flows-desc': 'Step-by-step interactive paths to accomplish key tasks. Track your progress across the platform.',
      'analytics-label': 'Your Progress',
      'analytics-empty': 'No usage data yet. Start any Guided Flow to see progress analytics.',
      'builder-title': 'Build Custom Flow',
      'builder-btn-label': 'Launch Custom Flow',
      'phase-title-deploy': 'Deploy',
      'phase-title-configure': 'Configure',
      'phase-title-monitor': 'Monitor',
      'phase-title-troubleshoot': 'Troubleshoot',
      'phase-title-reference': 'Reference',
      'deploy-badge': '{N} Tools',
      'configure-badge': '{N} Tools',
      'monitor-badge': '{N} Tools',
      'troubleshoot-badge': '{N} Tools',
      'reference-badge': '{N} Tools',
      'stat-label-tools': 'tools',
      'stat-label-packs': 'Rule Packs',
      'stat-label-flows': 'guided flows',
      'docs-title': 'Documentation',
      'link-readme-text': 'README',
      'link-arch-text': 'Architecture',
      'link-gs-text': 'Getting Started',
      'link-cli-text': 'CLI Reference',
      'link-adr-text': 'ADRs',
      'footer-text': 'Dynamic Alerting Platform',
      'footer-link': 'Platform Setup',
    },
    zh: {
      'area-docs': '文件',
      'area-tools': '工具',
      'hub-badge': '互動工具中心',
      'hero-title': '動態告警平台 — 互動工具中心',
      'hero-desc': '{N} 個工具，依使用旅程分段。先選你的角色，看你最常做的事。',
      'roles-title': '從你的角色開始',
      'role-clear': '換個角色',
      'role-combine-hint': '再點一個角色可以把它的工具一起列出；點已選的角色可以取消。',
      'all-tools-title': '全部工具',
      'flows-title': '引導式流程',
      'flows-desc': '分步互動路徑，完成平台上的關鍵任務。追蹤你在平台上的進度。',
      'analytics-label': '你的進度',
      'analytics-empty': '尚無使用紀錄。開始任一引導式流程後即顯示進度分析。',
      'builder-title': '自己組一條流程',
      'builder-btn-label': '開始這條流程',
      'phase-title-deploy': '部署',
      'phase-title-configure': '設定',
      'phase-title-monitor': '監控',
      'phase-title-troubleshoot': '排錯',
      'phase-title-reference': '參考資料',
      'deploy-badge': '{N} 個工具',
      'configure-badge': '{N} 個工具',
      'monitor-badge': '{N} 個工具',
      'troubleshoot-badge': '{N} 個工具',
      'reference-badge': '{N} 個工具',
      'stat-label-tools': '個工具',
      'stat-label-packs': '個 Rule Pack',
      'stat-label-flows': '條引導式流程',
      'docs-title': '文件',
      'link-readme-text': '專案說明',
      'link-arch-text': '架構',
      'link-gs-text': '入門指南',
      'link-cli-text': 'CLI 參考',
      'link-adr-text': '架構決策',
      'footer-text': '動態告警平台',
      'footer-link': '平台部署',
    }
  };

  var PHASES = ['deploy', 'configure', 'monitor', 'troubleshoot', 'reference'];

  function lang() { return window.__DA_HUB_LANG === 'zh' ? 'zh' : 'en'; }
  // A registry {en, zh} text in the page's language.
  function tr(obj) {
    if (!obj) return '';
    if (typeof obj === 'string') return obj;
    return obj[lang()] || obj.en || '';
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function(c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // Tool counts, set once dist/tool-registry.json is read. __applyHubI18n
  // puts them in for the {N} of *-badge and hero-desc; until then (and if
  // the registry cannot be read) a badge shows "—" and hero-desc no number.
  window.__hubPhaseCounts = {};
  window.__hubTotalCount = undefined;

  // Shown by a [data-stat] element (the platform summary).
  window.__hubSetStat = function(name, n) {
    var el = document.querySelector('[data-stat="' + name + '"]');
    if (el && typeof n === 'number') el.textContent = String(n);
  };

  window.__applyHubI18n = function() {
    var strings = i18n[lang()];
    Object.keys(strings).forEach(function(key) {
      var el = document.getElementById(key);
      if (!el) return;
      var text = strings[key];
      if (text.indexOf('{N}') !== -1) {
        var n;
        if (key === 'hero-desc') {
          n = window.__hubTotalCount;
        } else if (/^([a-z]+)-badge$/.test(key)) {
          n = window.__hubPhaseCounts[key.replace(/-badge$/, '')];
        }
        if (typeof n === 'number') {
          text = text.replace('{N}', String(n));
        } else {
          text = key === 'hero-desc' ? text.replace(/^\{N\}\s*/, '') : text.replace('{N}', '—');
        }
      }
      if (key === 'footer-text') {
        // Keep the changelog link and the setup link that follow the text.
        var textNode = el.firstChild;
        if (textNode && textNode.nodeType === 3) textNode.textContent = text + ' — ';
      } else {
        el.textContent = text;
      }
    });
  };
  window.__applyHubI18n();
  (function() {
    var zh = lang() === 'zh';
    var nav = document.getElementById('area-nav');
    if (nav) nav.setAttribute('aria-label', zh ? '網站區域' : 'Site areas');
    // The docs site's language is in its path: Chinese at the root, English in en/.
    var docs = document.getElementById('area-docs');
    if (docs && zh) docs.setAttribute('href', docs.getAttribute('href').replace(/en\/$/, ''));
  })();

  var hub = { tools: [], roles: [], icons: {} };

  function roleByName(name) {
    for (var i = 0; i < hub.roles.length; i++) {
      if (hub.roles[i].role === name) return hub.roles[i];
    }
    return null;
  }
  function toolByKey(key) {
    for (var i = 0; i < hub.tools.length; i++) {
      if (hub.tools[i].key === key) return hub.tools[i];
    }
    return null;
  }
  function toolHref(key) { return '../assets/jsx-loader.html?component=' + encodeURIComponent(key); }
  // ── The view: which roles the page is narrowed to (#962, #4828) ──
  //
  // A view is a set of roles. ?role=a,b shows the union of the roles'
  // audiences and merges their tasks, each tool once (#962 LD-1). An empty
  // set is every tool, and in the URL it is the reserved value ?role=all
  // (#4839; no role may be named all, check_hub_registry.py): a link to
  // "every tool" must say so, or its reader gets their own saved view.
  //
  // Where the view comes from on arrival, the first that has one wins:
  //   1. the URL (?role=a,b or ?role=all): a shared or bookmarked link;
  //   2. the choice the user saved on this page (#962 option-2), where
  //      "every tool" is a choice of its own;
  //   3. a default derived from who the user is (#962 LD-5, deferred):
  //      identityDefault() is where it goes;
  //   4. none: every tool.
  // After arrival the URL is the view: a saved or derived view, "every
  // tool" included, is written into it (replaceState), so Back and Forward
  // show what each entry showed and the address bar can be shared as is.
  // Each entry the page has shown is marked in history.state (HUB_ENTRY); a reload of a marked
  // entry (the language switch reloads) is not an arrival: it shows the
  // entry's URL, so a saved choice cannot replace the view the user went
  // Back to.
  var HUB_ENTRY = { hubView: 1 };
  var VIEW_KEY = '__da_hub_view';
  var ALL_ROLES = 'all';
  // Saved as {"v":1,"view":"all"} or {"v":1,"view":"roles","roles":[...]};
  // no key means the user never chose. Anything else (bad JSON, another
  // version, only unknown roles) is read as no key. The earlier
  // '__da_hub_roles' is not read: its "[]" meant both "chose every tool"
  // and "never chose".

  // *names* that are roles of the registry, each once, in registry order.
  function knownRoles(names) {
    return hub.roles.map(function(r) { return r.role; }).filter(function(name) {
      return names.indexOf(name) !== -1;
    });
  }
  // The roles in ?role= ([] for ?role=all: every tool), or null when it
  // names none.
  function urlRoles(search) {
    var raw = new URLSearchParams(search).get('role');
    if (raw !== null && raw.trim() === ALL_ROLES) return [];
    var roles = raw ? knownRoles(raw.split(',').map(function(s) { return s.trim(); })) : [];
    return roles.length ? roles : null;
  }
  // The saved choice: an array of roles ([] = every tool), or null.
  function savedRoles() {
    var raw = null;
    try { raw = localStorage.getItem(VIEW_KEY); } catch (e) { return null; }
    if (raw === null) return null;
    var saved;
    try { saved = JSON.parse(raw); } catch (e) { return null; }
    if (!saved || saved.v !== 1) return null;
    if (saved.view === 'all') return [];
    if (saved.view !== 'roles' || !Array.isArray(saved.roles)) return null;
    var roles = knownRoles(saved.roles.filter(function(r) { return typeof r === 'string'; }));
    return roles.length ? roles : null;
  }
  function saveRoles(roles) {
    var value = roles.length ? { v: 1, view: 'roles', roles: roles } : { v: 1, view: 'all' };
    try { localStorage.setItem(VIEW_KEY, JSON.stringify(value)); } catch (e) {}
  }
  // #962 LD-5: the view a signed-in user's identity would preset. Deferred
  // (see #962 for what blocks it); it returns null, so the page falls
  // through to "none". It must stay below the URL and the saved choice.
  function identityDefault() { return null; }

  // The view on arrival, and which source gave it.
  function arrivalView() {
    var roles = urlRoles(window.location.search);
    if (roles) return { roles: roles, source: 'url' };
    roles = savedRoles();
    if (roles) return { roles: roles, source: 'saved' };
    roles = identityDefault();
    if (roles) return { roles: roles, source: 'identity' };
    return { roles: [], source: 'none' };
  }
  // The view of a history entry: its URL alone.
  function urlView() {
    var roles = urlRoles(window.location.search);
    return roles ? { roles: roles, source: 'url' } : { roles: [], source: 'none' };
  }

  // This page's URL with ?role= set to *roles* (?role=all for none).
  // Appended by hand, not with searchParams.set: that would write the
  // comma as %2C, and the link people copy should read ?role=a,b.
  function roleHref(roles) {
    var url = new URL(window.location.href);
    url.searchParams.delete('role');
    var search = url.search;
    search += (search ? '&' : '?') + 'role=' + (roles.length ? roles.join(',') : ALL_ROLES);
    return url.pathname + search + url.hash;
  }
  // *roles* with *name* added, or taken out if it is there.
  function toggled(roles, name) {
    var next = roles.indexOf(name) === -1 ? roles.concat([name]) : roles.filter(function(r) { return r !== name; });
    return knownRoles(next);
  }
  var view = { roles: [], source: 'none' };
  function iconHtml(tool) {
    var name = tool.icon || '';
    return '<div class="card-icon ' + esc(name) + '" aria-hidden="true">' + esc(hub.icons[name] || '') + '</div>';
  }

  function renderRoles() {
    // A registry without roles: (an operator's own tool-registry.json) has
    // no role entries; the page is then the full list.
    document.getElementById('roles').hidden = hub.roles.length === 0;
    var el = document.getElementById('role-cards');
    el.innerHTML = hub.roles.map(function(r) {
      return '<a class="role-card" href="' + esc(roleHref([r.role])) + '" data-role="' + esc(r.role) + '" aria-current="false">' +
        '<span class="role-card-title">' + esc(tr(r.title)) + '</span>' +
        '<span class="role-card-desc">' + esc(tr(r.desc)) + '</span></a>';
    }).join('');
  }

  function renderTools() {
    var phases = {};
    PHASES.forEach(function(p) { phases[p] = []; });
    hub.tools.forEach(function(tool) {
      if (phases[tool.journey_phase]) phases[tool.journey_phase].push(tool);
    });
    PHASES.forEach(function(phase) {
      document.getElementById(phase + '-cards').innerHTML = phases[phase].map(function(tool) {
        var tags = (tool.tags && tool.tags[lang()]) || [];
        return '<a class="card" href="' + esc(toolHref(tool.key)) + '" data-key="' + esc(tool.key) +
          '" data-audience="' + esc((tool.audience || []).join(',')) + '">' +
          iconHtml(tool) +
          '<div class="card-title">' + esc(tr(tool.title)) + '</div>' +
          '<div class="card-desc">' + esc(tr(tool.desc)) + '</div>' +
          '<div class="tags">' + tags.map(function(t) { return '<div class="tag">' + esc(t) + '</div>'; }).join('') +
          '</div></a>';
      }).join('');
    });
  }

  // Show *v*: the chosen roles' tasks, merged, and the full list folded and
  // narrowed to the tools any of them can use; ?role=all shows the whole
  // list open, and an arrival with no view keeps it folded.
  function applyView(v) {
    view = v;
    var chosen = v.roles.map(roleByName);
    var audience = chosen.length ? [] : null;
    chosen.forEach(function(role) {
      (role.audience || []).forEach(function(a) { if (audience.indexOf(a) === -1) audience.push(a); });
    });
    document.getElementById('roles').setAttribute('data-view-source', v.source);

    // Each entry links to the view with its role added or taken out.
    document.querySelectorAll('#role-cards a.role-card').forEach(function(a) {
      var name = a.getAttribute('data-role');
      a.setAttribute('aria-current', v.roles.indexOf(name) !== -1 ? 'true' : 'false');
      a.setAttribute('href', roleHref(toggled(v.roles, name)));
    });

    document.getElementById('role-cards').toggleAttribute('data-chosen', chosen.length > 0);
    document.getElementById('role-combine-hint').hidden = chosen.length === 0;
    var tasksEl = document.getElementById('role-tasks');
    if (chosen.length) {
      var titles = chosen.map(function(role) { return tr(role.title); });
      document.getElementById('role-tasks-title').textContent = lang() === 'zh'
        ? titles.join('、') + '最常做的事'
        : chosen.length === 1
          ? 'What a ' + titles[0].toLowerCase() + ' does most'
          : 'What ' + plural(titles) + ' do most';
      document.getElementById('role-clear').setAttribute('href', roleHref([]));
      // The roles' tasks in registry order, each tool once (the first
      // role's label for it).
      var seen = [];
      var tasks = [];
      chosen.forEach(function(role) {
        (role.tasks || []).forEach(function(task) {
          if (seen.indexOf(task.tool) !== -1) return;
          seen.push(task.tool);
          tasks.push(task);
        });
      });
      document.getElementById('task-cards').innerHTML = tasks.map(function(task) {
        var tool = toolByKey(task.tool);
        if (!tool) return '';
        return '<a class="task-card" href="' + esc(toolHref(tool.key)) + '" data-key="' + esc(tool.key) + '">' +
          iconHtml(tool) +
          '<span class="task-card-title">' + esc(tr(task.label)) + '</span>' +
          '<span class="task-card-tool">' + esc(tr(tool.title)) + '</span></a>';
      }).join('');
    }
    tasksEl.hidden = chosen.length === 0;

    var total = 0, shown = 0;
    window.__hubPhaseCounts = {};
    PHASES.forEach(function(phase) {
      var n = 0;
      document.querySelectorAll('#' + phase + '-cards a.card').forEach(function(card) {
        var hit = !audience || (card.getAttribute('data-audience') || '').split(',').some(function(a) {
          return audience.indexOf(a) !== -1;
        });
        card.setAttribute('data-hidden', hit ? 'false' : 'true');
        total += 1;
        if (hit) n += 1;
      });
      shown += n;
      window.__hubPhaseCounts[phase] = n;
      document.querySelector('.phase-section[data-phase="' + phase + '"]').hidden = n === 0;
    });
    window.__applyHubI18n();

    var hint = document.getElementById('filter-hint');
    if (chosen.length) {
      var names = chosen.map(function(role) { return tr(role.title); });
      hint.innerHTML = esc(lang() === 'zh'
        ? '只列出與「' + names.join('」「') + '」相關的 ' + shown + ' / ' + total + ' 個工具。'
        : 'Showing the ' + shown + ' of ' + total + ' tools for ' + plural(names) + '. ') +
        ' <a class="text-link" href="' + esc(roleHref([])) + '" id="filter-show-all">' +
        esc(lang() === 'zh' ? '看所有角色的工具' : 'Show every role’s tools') + '</a>';
      hint.hidden = false;
    } else {
      hint.hidden = true;
    }
    // Folded until a view is asked for: the role entries are the way in, and
    // every tool is one click away. Without roles the list is the page.
    document.getElementById('all-tools').open = chosen.length === 0
      && (v.source !== 'none' || hub.roles.length === 0);
  }
  // "tenants", "tenants and domain experts", "a, b and cs" (English only).
  function plural(titles) {
    var words = titles.map(function(t) { return t.toLowerCase() + 's'; });
    return words.length < 2 ? words.join('')
      : words.slice(0, -1).join(', ') + ' and ' + words[words.length - 1];
  }

  // Choosing on this page changes the URL in place (shareable, Back
  // returns) and saves the choice, "every tool" included (#962 option-2).
  // Arriving by a link saves nothing.
  document.addEventListener('click', function(e) {
    var a = e.target.closest && e.target.closest('a.role-card, #role-clear, #filter-show-all');
    if (!a || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    var href = a.getAttribute('href');
    history.pushState(HUB_ENTRY, '', href);
    var next = urlView();
    saveRoles(next.roles);
    applyView(next);
    if (a.classList.contains('role-card')) {
      var tasks = document.getElementById('role-tasks');
      if (!tasks.hidden) tasks.scrollIntoView({ block: 'nearest' });
    } else {
      // The link just used is gone from the page. Without this the focus
      // falls to <body> and a screen reader starts the page over (#4898).
      var all = a.id === 'filter-show-all' && document.querySelector('#all-tools > summary');
      (all || document.getElementById('roles-title')).focus();
    }
  });
  window.addEventListener('popstate', function() { applyView(urlView()); });

  // The tool list: docs/assets/tool-registry.yaml as the portal build
  // writes it (tools/portal/build.mjs → dist/tool-registry.json). Tools of
  // the 'internal' phase (the maintainers' own) are not on the public Hub.
  window.__hubRegistry = fetch('../assets/dist/tool-registry.json')
    .then(function(r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function(data) {
      hub.tools = ((data && data.tools) || []).filter(function(t) { return t.journey_phase !== 'internal'; });
      hub.roles = (data && data.roles) || [];
      hub.icons = (data && data.icons) || {};
      return hub.tools;
    });
  window.__hubRegistry
    .then(function(tools) {
      window.__hubTotalCount = tools.length;
      window.__hubSetStat('tools', tools.length);
      renderRoles();
      renderTools();
      var shown = history.state && history.state.hubView;
      var arrival = shown ? urlView() : arrivalView();
      // A view that did not come from the URL is written into it ("every
      // tool" as ?role=all), and the entry is marked as shown. "None"
      // writes nothing: the user never chose.
      var href = arrival.source === 'saved' || arrival.source === 'identity'
        ? roleHref(arrival.roles) : window.location.href;
      history.replaceState(HUB_ENTRY, '', href);
      applyView(arrival);
    })
    .catch(function() {
      var el = document.getElementById('role-cards');
      el.textContent = lang() === 'zh'
        ? '讀不到工具清單（../assets/dist/tool-registry.json）。若是本機開發，先執行 make portal-build 再重新整理。'
        : 'Could not load the tool list (../assets/dist/tool-registry.json). If you are developing locally, run make portal-build and reload.';
    });

  // Rule Pack count, from the same data the Rule Pack tools read.
  fetch('../assets/platform-data.json')
    .then(function(r) { return r.ok ? r.json() : null; })
    .then(function(d) {
      var packs = d && ((d.totals && d.totals.packs) || (d.rulePacks && Object.keys(d.rulePacks).length));
      window.__hubSetStat('packs', packs);
    })
    .catch(function() {});
})();
