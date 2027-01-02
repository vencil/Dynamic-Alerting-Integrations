---
title: "Alert Noise Analyzer"
lang: en
---

import React, { useState, useMemo } from 'react';

// PR-portal-22: alert-history analysis (counts, MTTR, flapping, dedup) + time
// helpers extracted to a unit-testable, i18n-free module (was inline + 0%-covered).
import { readAlerts, alertsNotListed, analyzeAlerts, formatDuration } from './alert-noise-analyzer/analysis.js';

const t = window.__t || ((zh, en) => en);

// ── Sample Data ───────────────────────────────────────────────────
const SAMPLE_ALERTS = [
  { alertname: "MariaDBHighConnections", tenant: "db-a", severity: "warning",  startsAt: "2025-01-15T10:00:00Z", endsAt: "2025-01-15T10:05:00Z", status: "resolved" },
  { alertname: "MariaDBHighConnections", tenant: "db-a", severity: "warning",  startsAt: "2025-01-15T10:10:00Z", endsAt: "2025-01-15T10:12:00Z", status: "resolved" },
  { alertname: "MariaDBHighConnections", tenant: "db-a", severity: "warning",  startsAt: "2025-01-15T10:20:00Z", endsAt: "2025-01-15T10:22:00Z", status: "resolved" },
  { alertname: "MariaDBHighConnections", tenant: "db-a", severity: "warning",  startsAt: "2025-01-15T10:35:00Z", endsAt: "2025-01-15T10:40:00Z", status: "resolved" },
  { alertname: "MariaDBHighThreadsRunning", tenant: "db-a", severity: "warning",  startsAt: "2025-01-15T10:01:00Z", endsAt: "2025-01-15T10:30:00Z", status: "resolved" },
  { alertname: "PostgreSQLHighConnections", tenant: "db-b", severity: "warning", startsAt: "2025-01-15T11:00:00Z", endsAt: "2025-01-15T11:45:00Z", status: "resolved" },
  { alertname: "RedisHighMemory",        tenant: "db-a", severity: "warning",  startsAt: "2025-01-15T12:00:00Z", endsAt: "2025-01-15T14:00:00Z", status: "resolved" },
  { alertname: "MariaDBHighConnectionsCritical", tenant: "db-a", severity: "critical", startsAt: "2025-01-15T10:03:00Z", endsAt: "2025-01-15T10:08:00Z", status: "resolved" },
];

// ── Severity Badge ─────────────────────────────────────────────────

function SeverityBadge({ severity }) {
  const colors = {
    critical: 'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] border-[color:var(--da-color-error)]',
    warning: 'bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)] border-[color:var(--da-color-warning)]',
    info: 'bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-info-text)] border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]',
  };
  return (
    <span className={`inline-block px-2 py-0.5 text-xs font-medium rounded border ${colors[severity] || 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] border-[color:var(--da-color-surface-border)]'}`}>
      {severity}
    </span>
  );
}

// ── Stat Card ───────────────────────────────────────────────────────

function StatCard({ label, value, sub, color = 'blue' }) {
  const borderColor = {
    blue: 'border-[color:var(--da-color-info)]', red: 'border-[color:var(--da-color-error)]',
    yellow: 'border-[color:var(--da-color-warning)]', green: 'border-[color:var(--da-color-success)]',
  }[color] || 'border-[color:var(--da-color-surface-border)]';
  return (
    <div className={`bg-[color:var(--da-color-card-bg)] rounded-lg shadow p-4 border-l-4 ${borderColor}`}>
      <div className="text-sm text-[color:var(--da-color-muted)]">{label}</div>
      <div className="text-2xl font-bold mt-1">{value}</div>
      {sub && <div className="text-xs text-[color:var(--da-color-muted)] mt-1">{sub}</div>}
    </div>
  );
}

// ── Bar Chart ───────────────────────────────────────────────────────

function HorizontalBar({ items, maxVal }) {
  return (
    <div className="space-y-2">
      {items.map(({ label, value, pct }) => {
        const barStyle = { width: `${Math.max(2, (value / maxVal) * 100)}%` };
        return (
        <div key={label} className="flex items-center gap-2">
          <div className="w-40 text-sm text-[color:var(--da-color-fg)] truncate" title={label}>{label}</div>
          <div className="flex-1 bg-[color:var(--da-color-surface-hover)] rounded-full h-5">
            <div
              className="bg-[color:var(--da-color-accent)] h-5 rounded-full transition-all"
              style={barStyle}
            />
          </div>
          <span className="w-20 text-right text-xs text-[color:var(--da-color-muted)]">
            {value} ({pct}%)
          </span>
        </div>
        );
      })}
    </div>
  );
}

// ── Main Component ──────────────────────────────────────────────────

export default function AlertNoiseAnalyzer() {
  const [jsonInput, setJsonInput] = useState('');
  const [alerts, setAlerts] = useState(SAMPLE_ALERTS);
  const [error, setError] = useState('');
  const [notListed, setNotListed] = useState(0);

  const handleLoad = () => {
    try {
      const parsed = JSON.parse(jsonInput);
      const arr = readAlerts(parsed);
      const missing = alertsNotListed(parsed);
      if (!arr.length) {
        setError(missing
          ? t(`這份報告有 ${missing} 筆告警，但都沒有成群，報告裡沒有列出內容，無法分析`,
              `The report counts ${missing} alerts, but none is in a cluster and it does not list them, so there is nothing to analyze`)
          : t('沒有已觸發的告警可以分析', 'No fired alerts to analyze'));
        return;
      }
      setAlerts(arr);
      setNotListed(missing);
      setError('');
    } catch (e) {
      setError(t('JSON 解析失敗: ', 'JSON parse error: ') + e.message);
    }
  };

  const handleLoadSample = () => {
    setAlerts(SAMPLE_ALERTS);
    setNotListed(0);
    setJsonInput('');
    setError('');
  };

  const analysis = useMemo(() => analyzeAlerts(alerts), [alerts]);

  return (
    <div className="max-w-4xl mx-auto p-4 space-y-6">
      <div className="text-center">
        <h2 className="text-2xl font-bold text-[color:var(--da-color-fg)]">
          {t('告警噪音分析器', 'Alert Noise Analyzer')}
        </h2>
        <p className="text-[color:var(--da-color-muted)] mt-1">
          {t('分析告警歷史，找出噪音來源與改善機會',
             'Analyze alert history to find noise sources and improvement opportunities')}
        </p>
      </div>

      {/* Input Section */}
      <div className="bg-[color:var(--da-color-card-bg)] rounded-lg shadow p-4">
        <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-2">
          {t('載入告警資料', 'Load Alert Data')}
        </h3>
        <textarea
          className="w-full h-24 border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-fg)] rounded p-2 text-sm font-mono"
          placeholder={t(
            '貼上 Alertmanager JSON 或 da-tools alert-correlate --json 輸出...',
            'Paste Alertmanager JSON or da-tools alert-correlate --json output...'
          )}
          value={jsonInput}
          onChange={e => setJsonInput(e.target.value)}
        />
        <div className="flex gap-2 mt-2">
          <button
            className="px-3 py-1 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded text-sm hover:bg-[color:var(--da-color-accent-hover)]"
            onClick={handleLoad}
            disabled={!jsonInput.trim()}
          >
            {t('載入', 'Load')}
          </button>
          <button
            className="px-3 py-1 bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-fg)] rounded text-sm hover:bg-[color:var(--da-color-accent-soft)]"
            onClick={handleLoadSample}
          >
            {t('載入範例', 'Load Sample')}
          </button>
        </div>
        {error && <p className="text-[color:var(--da-color-error-text)] text-sm mt-2">{error}</p>}
        <p className="text-xs text-[color:var(--da-color-muted)] mt-2">
          {t(`目前載入 ${alerts.length} 筆告警`, `Currently loaded: ${alerts.length} alerts`)}
        </p>
        {notListed > 0 && (
          <p className="text-xs text-[color:var(--da-color-warning-text)] mt-1">
            {t(`報告另有 ${notListed} 筆沒有成群的告警，內容沒有列出，不在以下統計內`,
               `The report counts ${notListed} more alerts that are in no cluster; it does not list them, so they are not in the figures below`)}
          </p>
        )}
      </div>

      {/* Stats Overview */}
      {analysis && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <StatCard
              label={t('總告警數', 'Total Alerts')}
              value={analysis.totalAlerts}
              color="blue"
            />
            <StatCard
              label={t('平均解決時間 (MTTR)', 'MTTR')}
              value={analysis.mttrCount ? formatDuration(analysis.mttr) : '—'}
              sub={t(`依 ${analysis.mttrCount} 筆起訖時間已知的告警`, `from ${analysis.mttrCount} resolved alerts with known times`)}
              color="green"
            />
            <StatCard
              label={t('震盪告警', 'Flapping Alerts')}
              value={analysis.flapping.length}
              sub={t('≥3 次/小時', '≥3 fires/hour')}
              color={analysis.flapping.length ? 'red' : 'green'}
            />
            <StatCard
              label={t('去重空間', 'Dedup Opportunity')}
              value={`${analysis.dedupRate}%`}
              sub={t('同名同租戶的重複告警，不比對時間', 'Repeats of the same alert and tenant; times not compared')}
              color="yellow"
            />
          </div>

          {/* Severity Breakdown */}
          <div className="bg-[color:var(--da-color-card-bg)] rounded-lg shadow p-4">
            <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-3">
              {t('嚴重度分佈', 'Severity Breakdown')}
            </h3>
            <div className="flex gap-4 flex-wrap">
              {Object.entries(analysis.bySeverity).map(([sev, count]) => (
                <div key={sev} className="flex items-center gap-2">
                  <SeverityBadge severity={sev} />
                  <span className="text-lg font-bold">{count}</span>
                  <span className="text-sm text-[color:var(--da-color-muted)]">
                    ({(count / analysis.totalAlerts * 100).toFixed(0)}%)
                  </span>
                </div>
              ))}
            </div>
          </div>

          {/* Top Noisy Alerts */}
          <div className="bg-[color:var(--da-color-card-bg)] rounded-lg shadow p-4">
            <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-3">
              {t('最頻繁告警 Top 5', 'Top 5 Noisiest Alerts')}
            </h3>
            <HorizontalBar
              items={analysis.topNoisy.map(n => ({
                label: n.name, value: n.count, pct: n.pct,
              }))}
              maxVal={Math.max(...analysis.topNoisy.map(n => n.count), 1)}
            />
          </div>

          {/* Tenant Distribution */}
          <div className="bg-[color:var(--da-color-card-bg)] rounded-lg shadow p-4">
            <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-3">
              {t('租戶分佈', 'Tenant Distribution')}
            </h3>
            <HorizontalBar
              items={Object.entries(analysis.byTenant)
                .sort((a, b) => b[1] - a[1])
                .map(([name, count]) => ({
                  label: name, value: count,
                  pct: (count / analysis.totalAlerts * 100).toFixed(1),
                }))}
              maxVal={Math.max(...Object.values(analysis.byTenant), 1)}
            />
          </div>

          {/* Flapping Alerts Detail */}
          {analysis.flapping.length > 0 && (
            <div className="bg-[color:var(--da-color-error-soft)] border border-[color:var(--da-color-error)] rounded-lg p-4">
              <h3 className="font-semibold text-[color:var(--da-color-error-text)] mb-2">
                {t('震盪告警詳情', 'Flapping Alert Details')}
              </h3>
              <p className="text-sm text-[color:var(--da-color-error-text)] mb-2">
                {t('以下告警在 1 小時內觸發 ≥3 次，建議調整閾值或增加 for 持續時間。',
                   'These alerts fired ≥3 times within 1 hour. Consider adjusting thresholds or increasing `for` duration.')}
              </p>
              <ul className="space-y-1">
                {analysis.flapping.map(f => (
                  <li key={f.key} className="text-sm font-mono bg-[color:var(--da-color-card-bg)] px-2 py-1 rounded">
                    {f.key} — {f.count} {t('次', 'fires')}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Recommendations */}
          <div className="bg-[color:var(--da-color-info-soft)] border border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)] rounded-lg p-4">
            <h3 className="font-semibold text-[color:var(--da-color-info-text)] mb-2">
              {t('改善建議', 'Recommendations')}
            </h3>
            <ul className="text-sm text-[color:var(--da-color-info-text)] space-y-1 list-disc list-inside">
              {analysis.flapping.length > 0 && (
                <li>{t('調整震盪告警的 for 持續時間或 group_wait 參數',
                       'Tune flapping alerts: increase `for` duration or `group_wait`')}</li>
              )}
              {parseFloat(analysis.dedupRate) > 30 && (
                <li>{t('啟用 Alertmanager group_by 以減少重複通知',
                       'Enable Alertmanager group_by to reduce duplicate notifications')}</li>
              )}
              {analysis.mttr > 60 && (
                <li>{t('MTTR 偏高，建議增加 runbook_url 加速處理',
                       'MTTR is high — add runbook_url annotations to speed resolution')}</li>
              )}
              {analysis.topNoisy[0] && analysis.topNoisy[0].count > analysis.totalAlerts * 0.3 && (
                <li>{t(`"${analysis.topNoisy[0].name}" 佔 ${analysis.topNoisy[0].pct}% 告警量，建議重新評估閾值`,
                       `"${analysis.topNoisy[0].name}" accounts for ${analysis.topNoisy[0].pct}% of alerts — review threshold`)}</li>
              )}
              {Object.keys(analysis.bySeverity).includes('critical') &&
               analysis.bySeverity.critical > analysis.totalAlerts * 0.2 && (
                <li>{t('Critical 告警比例偏高，建議檢查是否濫用嚴重度',
                       'High critical ratio — review if severity levels are being used appropriately')}</li>
              )}
            </ul>
          </div>
        </>
      )}
    </div>
  );
}
