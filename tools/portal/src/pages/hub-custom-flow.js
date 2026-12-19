// A classic script, not a module: docs/interactive/index.html loads it with
// <script src="../assets/dist/page-hub-custom-flow.js">, which tools/portal/build.mjs
// copies from here. Not inline, so the CSP needs no 'unsafe-inline' (#4984).

// Custom Flow Builder logic
(function() {
  var lang = window.__DA_HUB_LANG || 'en';
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function(c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  // Every tool of the journey (the registry's tools outside 'internal'),
  // titled as the registry titles them; filled once dist/tool-registry.json
  // is read.
  var TOOL_LIST = [];
  var selected = [];
  var container = document.getElementById('builder-tools');
  var selLabel = document.getElementById('builder-selected');
  var launchBtn = document.getElementById('builder-launch');
  var arrow = document.getElementById('builder-arrow');

  document.getElementById('custom-flow-builder').addEventListener('toggle', function(e) {
    arrow.style.transform = e.target.open ? 'rotate(90deg)' : '';
  });

  function render() {
    // Each tool is a toggle: aria-pressed says whether it is in the flow;
    // the number shown is its place in the flow (decoration: the order is
    // also said by #builder-selected).
    container.innerHTML = TOOL_LIST.map(function(t) {
      var idx = selected.indexOf(t.key);
      var isOn = idx >= 0;
      var badge = isOn ? '<span class="builder-tool-order" aria-hidden="true">' + (idx + 1) + '</span>' : '';
      return '<button type="button" class="builder-tool" data-key="' + esc(t.key) + '" aria-pressed="' + (isOn ? 'true' : 'false') + '">' +
        badge + esc(t.label) + '</button>';
    }).join('');
    var names = selected.map(function(key) {
      for (var i = 0; i < TOOL_LIST.length; i++) if (TOOL_LIST[i].key === key) return TOOL_LIST[i].label;
      return key;
    });
    selLabel.textContent = selected.length === 0
      ? (lang === 'zh' ? '未選擇工具' : 'No tools selected')
      : lang === 'zh'
        ? '已選 ' + selected.length + ' 個工具：' + names.join(' → ')
        : selected.length + (selected.length === 1 ? ' tool' : ' tools') + ' selected: ' + names.join(' → ');
    launchBtn.disabled = selected.length < 2;
    launchBtn.style.opacity = selected.length < 2 ? '0.5' : '1';
  }

  container.addEventListener('click', function(e) {
    var btn = e.target.closest('[data-key]');
    if (!btn) return;
    var key = btn.getAttribute('data-key');
    var idx = selected.indexOf(key);
    if (idx >= 0) selected.splice(idx, 1);
    else selected.push(key);
    render();
  });

  launchBtn.addEventListener('click', function() {
    if (selected.length < 2) return;
    window.location.href = '../assets/jsx-loader.html?flow=custom&tools=' +
      encodeURIComponent(selected.join(',')) + '&lang=' + encodeURIComponent(lang);
  });

  render();
  window.__hubRegistry.then(function(tools) {
    TOOL_LIST = tools
      .filter(function(t) { return t.journey_phase !== 'internal'; })
      .map(function(t) {
        var title = t.title || {};
        return { key: t.key, label: title[lang] || title.en || t.key };
      });
    render();
  }).catch(function() {});
})();
