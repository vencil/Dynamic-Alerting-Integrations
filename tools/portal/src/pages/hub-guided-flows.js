// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-guided-flows.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Load Guided Flow cards from flows.json
(function() {
  var lang = window.__DA_HUB_LANG || 'en';
  function t(obj) {
    if (!obj) return '';
    if (typeof obj === 'string') return obj;
    return obj[lang] || obj.en || '';
  }
  var STEP_ICONS = {
    wizard: '🧭', 'rule-pack-selector': '📦', 'capacity-planner': '📐',
    playground: '✏️', 'config-lint': '✅',
    'template-gallery': '📁', 'threshold-calculator': '🎯',
    'rule-pack-detail': '📖', 'self-service-portal': '⚡',
    'alert-timeline': '⏱️'
  };
  function getProgress(key) {
    try {
      var p = parseInt(sessionStorage.getItem('__da_flow_progress_' + key) || '-1', 10);
      var c = sessionStorage.getItem('__da_flow_completed_' + key);
      return { step: p, completed: !!c };
    } catch(e) { return { step: -1, completed: false }; }
  }

  fetch('../assets/flows.json')
    .then(function(r) { return r.ok ? r.json() : null; })
    .then(function(data) {
      if (!data || !data.flows) return;
      // Defined by page-hub-render.js: if that script failed to load, still
      // render the cards below.
      if (typeof window.__hubSetStat === 'function') window.__hubSetStat('flows', Object.keys(data.flows).length);
      var container = document.getElementById('flow-cards');
      var html = '';
      Object.keys(data.flows).forEach(function(key) {
        var flow = data.flows[key];
        var title = t(flow.title);
        var desc = t(flow.desc);
        var steps = flow.steps || [];
        var progress = getProgress(key);

        var badgeHtml;
        if (progress.completed) {
          badgeHtml = '<span class="flow-card-badge is-done">✓ ' + (lang === 'zh' ? '已完成' : 'Completed') + '</span>';
        } else if (progress.step >= 0) {
          badgeHtml = '<span class="flow-card-badge is-progress">' + (lang === 'zh' ? '進行中' : 'In progress') + ' — ' + (lang === 'zh' ? '步驟' : 'Step') + ' ' + (progress.step + 1) + '/' + steps.length + '</span>';
        } else {
          badgeHtml = '<span class="flow-card-badge">' + steps.length + (lang === 'zh' ? ' 步導覽' : '-step guide') + '</span>';
        }

        var stepsHtml = steps.map(function(s, i) {
          var icon = STEP_ICONS[s.tool] || '•';
          var done = i <= progress.step;
          return '<span class="flow-card-step' + (done ? ' is-done' : '') + '">' + (done ? '✓ ' : '<span aria-hidden="true">' + icon + ' </span>') + t(s.title) + '</span>';
        }).join('');

        var resumeStep = (progress.step >= 0 && !progress.completed) ? Math.min(progress.step + 1, steps.length - 1) : 0;
        var href = '../assets/jsx-loader.html?flow=' + key + '&step=' + resumeStep + '&lang=' + lang;

        html += '<a class="flow-card" href="' + href + '">' +
          badgeHtml +
          '<div class="flow-card-title">' + title + '</div>' +
          '<div class="flow-card-desc">' + desc + '</div>' +
          '<div class="flow-card-steps">' + stepsHtml + '</div></a>';
      });
      container.innerHTML = html;
    })
    .catch(function() {});
})();
