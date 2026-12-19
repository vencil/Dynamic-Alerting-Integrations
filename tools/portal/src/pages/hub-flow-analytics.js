// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-flow-analytics.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Flow Analytics Dashboard
(function() {
  var lang = window.__DA_HUB_LANG || 'en';

  document.getElementById('flow-analytics').addEventListener('toggle', function(e) {
    var arrow = document.querySelector('#flow-analytics summary > span:first-child');
    if (arrow) arrow.style.transform = e.target.open ? 'rotate(90deg)' : '';
  });

  fetch('../assets/flows.json')
    .then(function(r) { return r.ok ? r.json() : null; })
    .then(function(data) {
      if (!data || !data.flows) return;
      var content = document.getElementById('flow-analytics-content');
      var flowKeys = Object.keys(data.flows);
      var hasAnyData = false;
      var cards = [];

      flowKeys.forEach(function(key) {
        var flow = data.flows[key];
        var steps = flow.steps || [];
        var total = steps.length;
        var title = (flow.title[lang] || flow.title.en || key);

        var progressVal = -1;
        var completed = false;
        try {
          progressVal = parseInt(sessionStorage.getItem('__da_flow_progress_' + key) || '-1', 10);
          completed = !!sessionStorage.getItem('__da_flow_completed_' + key);
        } catch(e) {}

        if (progressVal < 0 && !completed) return;
        hasAnyData = true;

        var stepsReached = completed ? total : Math.min(progressVal + 1, total);
        var pct = Math.round((stepsReached / total) * 100);
        // State classes, not colours: hub.css maps them to --da-* tokens.
        var state = completed ? 'is-done' : (pct >= 50 ? 'is-half' : 'is-started');

        var statusText = completed
          ? (lang === 'zh' ? '已完成' : 'Completed')
          : (lang === 'zh' ? '進行到步驟 ' : 'Reached step ') + stepsReached + '/' + total;

        var dropOffHtml = '';
        if (!completed && progressVal >= 0 && progressVal < total - 1) {
          var dropStep = steps[progressVal + 1];
          var dropLabel = dropStep ? (dropStep.title[lang] || dropStep.title.en) : '';
          if (dropLabel) {
            dropOffHtml = '<div class="flow-stat-drop ' + state + '">' +
              (lang === 'zh' ? '停在：' : 'Stopped before: ') + dropLabel + '</div>';
          }
        }

        cards.push(
          '<div class="flow-stat-card">' +
            '<div class="flow-stat-name">' + title + '</div>' +
            '<div class="flow-stat-bar"><div class="flow-stat-fill ' + state + '" data-pct="' + pct + '"></div></div>' +
            '<div class="flow-stat-detail">' + statusText + ' (' + pct + '%)' + '</div>' +
            dropOffHtml +
          '</div>'
        );
      });

      try {
        var customProgress = parseInt(sessionStorage.getItem('__da_flow_progress_custom') || '-1', 10);
        var customCompleted = !!sessionStorage.getItem('__da_flow_completed_custom');
        if (customProgress >= 0 || customCompleted) {
          hasAnyData = true;
          var cStatus = customCompleted
            ? (lang === 'zh' ? '已完成' : 'Completed')
            : (lang === 'zh' ? '進行到步驟 ' : 'Reached step ') + (customProgress + 1);
          cards.push(
            '<div class="flow-stat-card">' +
              '<div class="flow-stat-name">' + (lang === 'zh' ? '自定義流程' : 'Custom Flow') + '</div>' +
              '<div class="flow-stat-bar"><div class="flow-stat-fill ' + (customCompleted ? 'is-done' : 'is-custom') + '" data-pct="100"></div></div>' +
              '<div class="flow-stat-detail">' + cStatus + '</div>' +
            '</div>'
          );
        }
      } catch(e) {}

      if (!hasAnyData) {
        content.innerHTML = '<div class="flow-analytics-empty">' +
          (lang === 'zh' ? '尚無使用紀錄。開始任一引導式流程後即顯示進度分析。' : 'No usage data yet. Start any Guided Flow to see progress analytics.') +
          '</div>';
      } else {
        content.innerHTML = '<div class="flow-analytics-grid">' + cards.join('') + '</div>';
        // The width goes through the CSSOM, not a style="…" in the markup:
        // the CSP's style-src has no 'unsafe-inline' for attributes (#4984).
        Array.prototype.forEach.call(content.querySelectorAll('.flow-stat-fill[data-pct]'), function(fill) {
          fill.style.width = fill.getAttribute('data-pct') + '%';
        });
      }
    })
    .catch(function() {});
})();
