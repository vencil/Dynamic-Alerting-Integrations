---
title: "Migration Dry-Run Simulator"
lang: en
---

import React, { useState, useMemo } from 'react';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
import { severityBadgeClass } from './_common/format/severity.js';

const t = window.__t || ((zh, en) => en);

const EXAMPLE_RULES = `groups:
  - name: mysql_alerts
    rules:
      - alert: MySQLReplicationLag
        expr: mysql_slave_status_seconds_behind_master > 30
        for: 5m
        labels:
          severity: warning
        annotations:
          summary: "Replica lagging on {{ $labels.instance }}"
      - alert: MySQLReplicationLagCritical
        expr: mysql_slave_status_seconds_behind_master > 120
        for: 2m
        labels:
          severity: critical
        annotations:
          summary: "Replica far behind on {{ $labels.instance }}"
      - alert: HighMySQLConnections
        expr: mysql_global_status_threads_connected > 100
        for: 5m
        labels:
          severity: warning
        annotations:
          summary: "High MySQL connections on {{ $labels.instance }}"
      - alert: MySQLSlowQueries
        expr: rate(mysql_global_status_slow_queries[5m]) > 10
        for: 10m
        labels:
          severity: warning
        annotations:
          summary: "Slow query rate above threshold"`;

// Simple PromQL parser that extracts metric, operator, threshold from basic expressions
function parsePromQLExpr(expr) {
  expr = expr.trim();
  // Handle rate(...[5m]) > N
  const rateMatch = expr.match(/^rate\((\w+)(?:\{[^}]*\})?\[(\w+)\]\)\s*([><=!]+)\s*(\d+(?:\.\d+)?)$/);
  if (rateMatch) {
    return {
      metric: rateMatch[1],
      window: rateMatch[2],
      operator: rateMatch[3],
      threshold: rateMatch[4],
      type: 'rate',
    };
  }
  // Handle metric{labels} > N or metric > N
  const simpleMatch = expr.match(/^(\w+)(?:\{[^}]*\})?\s*([><=!]+)\s*(\d+(?:\.\d+)?)$/);
  if (simpleMatch) {
    return {
      metric: simpleMatch[1],
      operator: simpleMatch[2],
      threshold: simpleMatch[3],
      type: 'instant',
    };
  }
  return null;
}

// Map common Prometheus metric names to Dynamic Alerting threshold keys.
// Values MUST be flat threshold keys of rule-packs/threshold-registry.yaml
// (mirrored in docs/assets/platform-data.json `rulePacks[*].defaults` and
// `declaredKeys`) — a key outside the registry is silently never emitted
// (#1189), so an invented key here generates config that looks migrated but
// never fires.
// Drift-gated by tests/migration-simulator-metric-map.test.ts.
// Deliberately unmapped (rules flow to Manual Review):
//   mysql_global_status_slow_queries — mysql_slow_queries_rate is compared with
//     the sum over a cluster, an old rule mostly with one instance
//   redis_evicted_keys_total — not remapped yet: the registry key is the rate
//     redis_evicted_keys_rate (#1196), and this map does no counter→rate step
const METRIC_MAP = {
  mysql_global_status_threads_connected: 'mysql_connection_usage_percent',
  mysql_slave_status_seconds_behind_master: 'mysql_replication_lag',
  mysql_slave_status_seconds_behind_source: 'mysql_replication_lag', // MySQL 8.4
  pg_stat_activity_count: 'pg_connections',
  redis_memory_used_bytes: 'redis_memory_used_bytes',
  redis_connected_clients: 'redis_connected_clients',
  kafka_consumergroup_lag: 'kafka_consumer_lag',
};

// Source metrics whose mapped key is a PERCENTAGE of a denominator
// (`unit: '% of max_connections'` in threshold-registry.yaml): an old rule's
// absolute count (`threads_connected > 100`) cannot be copied into the key —
// 100 would read as 100 %, 200 as 200 % and never fire (#3778). Such rules go
// to Manual Review with the conversion spelled out. Drift-gated by the same
// test file: every METRIC_MAP value whose registry unit is a `%` must be here.
const NEEDS_DENOMINATOR = {
  mysql_global_status_threads_connected: 'mysql_global_variables_max_connections',
  pg_stat_activity_count: 'pg_settings_max_connections',
};

// Threshold keys that ship a critical tier (`<key>_critical` exists in
// threshold-registry.yaml). Critical-severity rules mapping to any other key
// flow to Manual Review — a `<key>_critical` override with no consuming
// critical-tier alert is dead config (same disease, critical shape).
// Drift-gated by the same test file.
const CRITICAL_CAPABLE = new Set([
  'mysql_connection_usage_percent',
  'mysql_replication_lag',
  'pg_connections',
  'redis_memory_used_bytes',
  'redis_connected_clients',
  'kafka_consumer_lag',
]);

function convertRules(input) {
  const results = [];
  const thresholds = {};
  const unconverted = [];

  // Very simple YAML rule extractor (regex-based, not a full parser)
  const alertBlocks = input.split(/^\s*- alert:\s*/m).slice(1);

  alertBlocks.forEach(block => {
    const lines = block.split('\n');
    const alertName = lines[0].trim();
    let expr = '', severity = 'warning', forDur = '';

    lines.forEach(line => {
      const trimmed = line.trim();
      if (trimmed.startsWith('expr:')) expr = trimmed.replace('expr:', '').trim();
      // severity labels are free-form ('CRITICAL', '"critical"') — normalize so
      // the critical-tier routing can't be bypassed by case or quoting
      if (trimmed.startsWith('severity:')) {
        severity = trimmed.replace('severity:', '').trim()
          .replace(/^['"]|['"]$/g, '').toLowerCase();
      }
      if (trimmed.startsWith('for:')) forDur = trimmed.replace('for:', '').trim();
    });

    const parsed = parsePromQLExpr(expr);
    if (!parsed) {
      unconverted.push({ alertName, expr, reason: 'Complex PromQL expression — manual review needed' });
      return;
    }

    const mappedKey = METRIC_MAP[parsed.metric];
    if (!mappedKey) {
      unconverted.push({ alertName, expr, reason: `Unknown metric "${parsed.metric}" — not in standard Rule Pack metrics` });
      return;
    }

    const denominator = NEEDS_DENOMINATOR[parsed.metric];
    if (denominator) {
      unconverted.push({
        alertName,
        expr,
        reason: `"${mappedKey}" is a % of ${denominator}, but this rule compares an absolute count — set ${mappedKey} to ${parsed.threshold} / ${denominator} × 100 by hand`,
      });
      return;
    }

    if (severity === 'critical' && !CRITICAL_CAPABLE.has(mappedKey)) {
      unconverted.push({
        alertName,
        expr,
        reason: `"${mappedKey}" has no critical tier (no ${mappedKey}_critical threshold key) — keep this rule in Prometheus or map it to the warning tier manually`,
      });
      return;
    }

    const thresholdKey = severity === 'critical' ? mappedKey + '_critical' : mappedKey;
    thresholds[thresholdKey] = parsed.threshold;

    results.push({
      alertName,
      expr,
      severity,
      forDur,
      mappedKey: thresholdKey,
      threshold: parsed.threshold,
      type: parsed.type,
      status: 'converted',
    });
  });

  // Generate YAML
  const yamlLines = ['tenants:', '  migrated-tenant:'];
  Object.entries(thresholds).forEach(([key, val]) => {
    yamlLines.push(`    ${key}: "${val}"`);
  });

  return {
    results,
    unconverted,
    yaml: yamlLines.join('\n'),
    thresholdCount: Object.keys(thresholds).length,
  };
}

export default function MigrationSimulator() {
  const [input, setInput] = useState(EXAMPLE_RULES);
  const [showResults, setShowResults] = useState(false);
  const { copy } = useCopyToClipboard();

  const conversion = useMemo(() => convertRules(input), [input]);

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-6xl mx-auto">
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('遷移模擬器', 'Migration Dry-Run Simulator')}</h1>
          <p className="text-[color:var(--da-color-muted)]">
            {t('貼上現有的 Prometheus 告警規則，預覽轉換為 Dynamic Alerting YAML 的結果',
               'Paste existing Prometheus alert rules and preview the Dynamic Alerting YAML conversion')}
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Left: Input */}
          <div className="space-y-4">
            <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
              <div className="flex items-center justify-between mb-3">
                <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)]">{t('原始 Prometheus 規則', 'Original Prometheus Rules')}</h3>
                <button
                  onClick={() => setInput(EXAMPLE_RULES)}
                  className="text-xs text-[color:var(--da-color-accent)] hover:underline"
                >
                  {t('載入範例', 'Load Example')}
                </button>
              </div>
              <textarea
                value={input}
                onChange={(e) => { setInput(e.target.value); setShowResults(false); }}
                rows={20}
                className="w-full font-mono text-xs bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-fg)] p-4 rounded-lg focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)] resize-none"
                spellCheck="false"
                placeholder={t('貼上 Prometheus rule groups YAML...', 'Paste Prometheus rule groups YAML...')}
              />
              <button
                onClick={() => setShowResults(true)}
                className="mt-3 w-full px-4 py-3 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded-lg text-sm font-medium hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
              >
                {t('模擬轉換', 'Simulate Conversion')}
              </button>
            </div>
          </div>

          {/* Right: Results */}
          <div className="space-y-4">
            {!showResults ? (
              <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 text-center">
                <div className="text-4xl mb-4">🔄</div>
                <p className="text-[color:var(--da-color-muted)] text-sm">
                  {t('點擊「模擬轉換」查看結果', 'Click "Simulate Conversion" to see results')}
                </p>
              </div>
            ) : (
              <>
                {/* Summary */}
                <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
                  <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('轉換摘要', 'Conversion Summary')}</h3>
                  <div className="grid grid-cols-3 gap-3 text-center">
                    <div className="bg-[color:var(--da-color-success-soft)] border border-[color:var(--da-color-success)] rounded-lg p-3">
                      <div className="text-xl font-bold text-[color:var(--da-color-success)]">{conversion.results.length}</div>
                      <div className="text-xs text-[color:var(--da-color-success-text)]">{t('已轉換', 'Converted')}</div>
                    </div>
                    <div className="bg-[color:var(--da-color-warning-soft)] border border-[color:var(--da-color-warning)] rounded-lg p-3">
                      <div className="text-xl font-bold text-[color:var(--da-color-warning-text)]">{conversion.unconverted.length}</div>
                      <div className="text-xs text-[color:var(--da-color-warning-text)]">{t('需人工檢查', 'Manual Review')}</div>
                    </div>
                    <div className="bg-[color:var(--da-color-info-soft)] border border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)] rounded-lg p-3">
                      <div className="text-xl font-bold text-[color:var(--da-color-info-text)]">{conversion.thresholdCount}</div>
                      <div className="text-xs text-[color:var(--da-color-info-text)]">{t('閾值', 'Thresholds')}</div>
                    </div>
                  </div>
                </div>

                {/* Converted Rules Detail */}
                {conversion.results.length > 0 && (
                  <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
                    <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('轉換詳情', 'Conversion Details')}</h3>
                    <div className="space-y-3">
                      {conversion.results.map((r, i) => (
                        <div key={i} className="border border-[color:var(--da-color-surface-border)] rounded-lg p-3">
                          <div className="flex items-center gap-2 mb-2">
                            <span className="text-[color:var(--da-color-success)] text-xs font-bold"><span aria-hidden="true">✓</span></span>
                            <span className="font-mono text-sm font-semibold text-[color:var(--da-color-fg)]">{r.alertName}</span>
                            <span className={`text-xs px-1.5 py-0.5 rounded ${
                              severityBadgeClass(r.severity)
                            }`}>{r.severity}</span>
                          </div>
                          <div className="grid grid-cols-2 gap-2 text-xs">
                            <div>
                              <div className="text-[color:var(--da-color-muted)] mb-1">{t('原始', 'Original')}</div>
                              <code className="bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] px-2 py-1 rounded block whitespace-pre-wrap break-words">{r.expr}</code>
                            </div>
                            <div>
                              <div className="text-[color:var(--da-color-muted)] mb-1">{t('轉換為', 'Converts to')}</div>
                              <code className="bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)] px-2 py-1 rounded block">
                                {r.mappedKey}: "{r.threshold}"
                              </code>
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Unconverted */}
                {conversion.unconverted.length > 0 && (
                  <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-warning)] p-6">
                    <h3 className="text-sm font-semibold text-[color:var(--da-color-warning-text)] mb-3">{t('需人工檢查', 'Needs Manual Review')}</h3>
                    <div className="space-y-2">
                      {conversion.unconverted.map((u, i) => (
                        <div key={i} className="bg-[color:var(--da-color-warning-soft)] rounded-lg p-3 text-sm">
                          <div className="font-mono font-semibold text-[color:var(--da-color-fg)] mb-1">{u.alertName}</div>
                          <code className="text-xs text-[color:var(--da-color-warning-text)] block mb-1">{u.expr}</code>
                          <div className="text-xs text-[color:var(--da-color-warning-text)]">{u.reason}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Generated YAML */}
                <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
                  <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('生成的 YAML', 'Generated YAML')}</h3>
                  <pre tabIndex={0} role="region" aria-label={t('生成的 YAML', 'Generated YAML')} className="bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-fg)] p-4 rounded-lg text-xs overflow-x-auto font-mono max-h-48 overflow-y-auto">
                    {conversion.yaml}
                  </pre>
                  <div className="flex gap-2 mt-3">
                    <button
                      onClick={() => copy(conversion.yaml)}
                      className="flex-1 px-3 py-2 bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)] rounded-lg text-xs font-medium hover:bg-[color:var(--da-color-accent-soft)]"
                    >
                      {t('複製 YAML', 'Copy YAML')}
                    </button>
                    <a
                      href={`../assets/jsx-loader.html?component=../playground.jsx#yaml=${btoa(unescape(encodeURIComponent(conversion.yaml)))}`}
                      className="flex-1 px-3 py-2 bg-[color:var(--da-color-success)] text-[color:var(--da-color-accent-fg)] rounded-lg text-xs font-medium hover:opacity-90 text-center"
                    >
                      {t('在 Playground 驗證', 'Validate in Playground')}
                    </a>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

// Tail export clause (jsx-loader-compat: no inline named exports) — test seam for
// tests/migration-simulator-metric-map.test.ts.
export { METRIC_MAP, NEEDS_DENOMINATOR, CRITICAL_CAPABLE, convertRules };
