---
title: "YAML Validator Tab"
version: v2.9.0
lang: en
---

import React, { useState, useMemo, useCallback, useEffect } from 'react';
// Direct ESM imports (dev-rules §S6) — the previous module-scope
// destructure of `window.__portalShared` crashed the whole bundle at
// load time: no module in the graph imported portal-shared.jsx, so
// the producer never ran.
import {
  getAllMetricKeys, getDeclaredKeys, getValueCounterexample, counterexampleComment,
  DEFAULT_ON_PACKS,
} from './_common/data/rule-packs.js';
import { parseTenantYaml } from './_common/validation/yaml-parser.js';
import { generateSampleYaml, validateConfig } from './_common/sim/alert-engine.js';
import { MetricAutocomplete, RulePackSelector } from './portal-shared.jsx';

const t = window.__t || ((zh, en) => en);
const REPO_BASE = "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main";

/**
 * Insert a metric line into the user's YAML, with its measured counter-example
 * directly above it (#1176).
 *
 * ⛔ This inserts a LIVE platform value into an editable buffer on one click —
 * a comment in `alert-engine.js` used to claim the starter template's defaults
 * loop was "the one face that hands a number over as a live, copy-paste
 * value", and this button proved it wrong (blind review, #1344).
 *
 * ⛔ Pure, exported, and tested as such. Inside the click handler it was
 * reachable only by driving an autocomplete, so the only assertion anyone
 * could write was a regex over this file's source — a test that passes on
 * code that never runs. Rendered from the registry field, so a key with
 * nothing measured inserts exactly one line.
 */
function insertMetricIntoYaml(prev, m) {
  const line = `${m.key}: "${m.value}"  # ${m.desc || ''}`;
  const caveat = counterexampleComment(getValueCounterexample(m.key));
  const lines = String(prev ?? '').split('\n');
  // Insert before first _ key or at end of metric section
  let insertIdx = lines.length;
  for (let i = 0; i < lines.length; i++) {
    const trimmed = lines[i].trim();
    if (trimmed.startsWith('_') && !trimmed.startsWith('#')) {
      insertIdx = i;
      break;
    }
  }
  // Caveat FIRST: a comment below the value it qualifies reads as a note on
  // the next key.
  lines.splice(insertIdx, 0, ...(caveat ? [`# ${caveat}`, line] : [line]));
  return lines.join('\n');
}

function YamlValidatorTab() {
  // The catalog's default_on packs (#4989: was typed here as ['mariadb', 'kubernetes']).
  const [selectedPacks, setSelectedPacks] = useState(() => [...DEFAULT_ON_PACKS]);
  const [yaml, setYaml] = useState('');
  const [result, setResult] = useState(null);

  // Generate initial YAML from selected packs
  useEffect(() => {
    if (!yaml) {
      setYaml(generateSampleYaml(selectedPacks, false));
    }
  }, []);

  const allMetrics = useMemo(() => getAllMetricKeys(selectedPacks), [selectedPacks]);
  const insertableMetrics = useMemo(
    () => [...allMetrics, ...getDeclaredKeys(selectedPacks)], [allMetrics, selectedPacks]);

  // Saturation `_critical` educational hint (display-only, never blocks
  // validation): scan the textarea for `<base>_critical:` keys whose base
  // metric is classed `saturation` in platform-data / fallback catalog —
  // keys with a platform value and declared ones alike (#4195: most
  // saturation keys have no platform value).
  const saturationCriticalHits = useMemo(() => {
    const saturationKeys = new Set(
      [...allMetrics, ...getDeclaredKeys(selectedPacks)]
        .filter((m) => m.metricClass === 'saturation').map((m) => m.key));
    if (saturationKeys.size === 0) return [];
    const hits = [];
    const seen = new Set();
    for (const line of yaml.split('\n')) {
      if (line.trim().startsWith('#')) continue;
      const m = line.match(/^\s*([A-Za-z0-9_]+)_critical\s*:/);
      if (m && saturationKeys.has(m[1]) && !seen.has(m[1])) {
        seen.add(m[1]);
        hits.push(`${m[1]}_critical`);
      }
    }
    return hits;
  }, [allMetrics, selectedPacks, yaml]);

  const validate = useCallback(() => {
    // parseTenantYaml, not parseYaml: thresholds are read from the text that
    // was written, as the exporter reads them (#3919).
    const { config, errors } = parseTenantYaml(yaml);
    const validation = validateConfig(config, selectedPacks);
    // A syntax error leaves config = {} (#2033: the js-yaml parser no longer
    // guesses past it), and validateConfig({}) has nothing to report — so the
    // parse errors must be shown, or a broken file would read "all passed".
    const parseIssues = errors.map((msg) => ({ level: 'error', field: 'YAML', msg }));
    setResult({ config, parseErrors: errors, ...validation, issues: [...parseIssues, ...validation.issues] });
  }, [yaml, selectedPacks]);

  const handleInsertMetric = useCallback(
    (m) => setYaml(prev => insertMetricIntoYaml(prev, m)), []);

  const issueIcon = (level) => {
    if (level === 'error') return '🔴';
    if (level === 'warning') return '🟡';
    return '🔵';
  };

  return (
    <div>
      <h3 className="text-lg font-semibold mb-3">
        {t('YAML 驗證', 'YAML Validation')}
      </h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('選擇 Rule Pack，自動帶入 metric key。貼入或編輯 tenant YAML，即時檢查 schema、routing、policy 問題。',
           'Select Rule Packs for metric key suggestions. Paste or edit tenant YAML to check schema, routing, and policy issues.')}
      </p>

      {/* Rule Pack Selector */}
      <div className="mb-4 p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg border">
        <div className="text-sm font-medium text-[color:var(--da-color-fg)] mb-2">
          {t('選擇 Rule Pack', 'Select Rule Packs')}
          <span className="ml-2 text-[color:var(--da-color-muted)] text-xs font-normal">
            {t(`已選 ${selectedPacks.length} 個`, `${selectedPacks.length} selected`)}
          </span>
        </div>
        <RulePackSelector selected={selectedPacks} onChange={setSelectedPacks} />
      </div>

      {/* Metric autocomplete */}
      <div className="mb-3">
        <div className="text-sm font-medium text-[color:var(--da-color-fg)] mb-1">
          {t('插入 Metric Key', 'Insert Metric Key')}
        </div>
        {/* platform values and declared keys alike (#4195); an inserted
            declared key carries its reference value and any measured caveat */}
        <MetricAutocomplete allMetrics={insertableMetrics} onInsert={handleInsertMetric} />
      </div>

      {/* Quick actions */}
      <div className="flex gap-2 mb-2">
        <button
          onClick={() => setYaml(generateSampleYaml(selectedPacks, false))}
          className="text-xs px-2 py-1 bg-[color:var(--da-color-surface-hover)] hover:bg-[color:var(--da-color-accent-soft)] rounded"
        >{t('產生範例：直接 routing', 'Generate: Direct routing')}</button>
        <button
          onClick={() => setYaml(generateSampleYaml(selectedPacks, true))}
          className="text-xs px-2 py-1 bg-[color:var(--da-color-surface-hover)] hover:bg-[color:var(--da-color-accent-soft)] rounded"
        >{t('產生範例：Routing Profile', 'Generate: Routing Profile')}</button>
      </div>

      {saturationCriticalHits.length > 0 && (
        <p
          className="text-xs mt-1 mb-2 pl-2 border-l-2 border-[color:var(--da-color-warning)] text-[color:var(--da-color-warning-text)]"
          data-testid="saturation-critical-hint"
        >
          <code className="font-mono">{saturationCriticalHits.join(', ')}</code>
          {' — '}
          {t('這是飽和類指標的 critical 層：飽和屬容量訊號，建議先確認有配對的症狀告警（如慢查詢），或考慮 warning＋容量規劃——詳見',
             'This sets a critical tier on a saturation metric — saturation is a capacity signal; confirm a paired symptom alert (e.g. slow queries) exists first, or consider warning + capacity planning. See ')}
          <a
            href={`${REPO_BASE}/docs/alerting-design-fundamentals.md`}
            target="_blank"
            rel="noopener noreferrer"
            className="underline"
          >{t('〈告警該響之前〉', "'Before the Alert Fires'")}</a>
          {t('。', '.')}
        </p>
      )}

      <textarea
        value={yaml}
        onChange={(e) => setYaml(e.target.value)}
        className="w-full h-64 font-mono text-sm p-3 border rounded-lg bg-[color:var(--da-color-surface-hover)] focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)] focus:border-[color:var(--da-color-accent)]"
        placeholder={t('貼入 tenant YAML...', 'Paste tenant YAML...')}
        aria-label={t('租戶設定 YAML', 'Tenant config YAML')}
      />

      <button
        onClick={validate}
        className="mt-3 px-4 py-2 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded-lg hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
      >
        {t('驗證', 'Validate')}
      </button>

      {result && (
        <div className="mt-4 space-y-2">
          {result.issues.length === 0 ? (
            <div className="p-3 bg-[color:var(--da-color-success-soft)] border border-[color:var(--da-color-success)] rounded-lg text-[color:var(--da-color-success-text)]">
              <><span aria-hidden="true">✓</span> {t('所有檢查通過', 'All checks passed')}</>
            </div>
          ) : (
            result.issues.map((issue, i) => (
              <div key={i} data-issue-level={issue.level} className={`p-3 rounded-lg border ${
                issue.level === 'error' ? 'bg-[color:var(--da-color-error-soft)] border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]' :
                issue.level === 'warning' ? 'bg-[color:var(--da-color-warning-soft)] border-[color:var(--da-color-warning)] text-[color:var(--da-color-warning-text)]' :
                'bg-[color:var(--da-color-accent-soft)] border-[color:var(--da-color-accent-border-soft)] text-[color:var(--da-color-info-text)]'
              }`}>
                <span className="mr-2">{issueIcon(issue.level)}</span>
                <code className="text-xs font-mono bg-[color:var(--da-color-surface)] px-1 rounded">{issue.field}</code>
                <span className="ml-2">{issue.msg}</span>
              </div>
            ))
          )}

          <div className="mt-3 p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg">
            <span className="text-sm font-medium text-[color:var(--da-color-fg)]">
              {t(`共 ${result.issues.filter(i => i.level === 'error').length} 錯誤、` +
                 `${result.issues.filter(i => i.level === 'warning').length} 警告、` +
                 `${result.issues.filter(i => i.level === 'info').length} 建議`,
                 `${result.issues.filter(i => i.level === 'error').length} errors, ` +
                 `${result.issues.filter(i => i.level === 'warning').length} warnings, ` +
                 `${result.issues.filter(i => i.level === 'info').length} info`)}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}

// <!-- jsx-loader-compat: ignore -->
export { YamlValidatorTab, insertMetricIntoYaml };
