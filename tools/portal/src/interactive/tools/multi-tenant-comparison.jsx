---
title: "Multi-Tenant Comparison"
version: v2.9.0
lang: en
---

import React, { useState, useMemo } from 'react';
import { computeStats, detectOutliers, findCommonSettings, findDivergent, DEFAULTS } from './multi-tenant-comparison/calc.js';
import {
  getValueCounterexample, counterexampleVerdict, counterexampleLabel,
  counterexampleObserved,
} from './_common/data/rule-packs.js';
import { MetricCard as MetricCardBase } from './_common/components/MetricCard.jsx';

const t = window.__t || ((zh, en) => en);

// Style tokens: all colors mapped to var(--da-color-*) tokens (#444 Phase 1 B2).
// Semantic-first mapping: primary text -> --da-color-fg, outlier/error -> --da-color-error,
// common-settings -> --da-color-success(-soft), silent-mode icon -> --da-color-mode-silent
// (matches the sibling maintenance icon's --da-color-warning; the old hardcoded #8b5cf6
// purple was off-system). px values in CSS shorthand strings remain (layout).

// ── Sample Data ───────────────────────────────────────────────────
// Simulates multiple tenant YAML configs with threshold overrides.
// NOTE: mysql_threads_running = running-threads SATURATION (threads_running, NOT
// host CPU%; #944; renamed from mysql_cpu, #1231). The platform ships no default
// for it — set it per host (#3778); the demo baseline is 30.
// mysql_connection_usage_percent = % of max_connections (#3778). The values
// below are per-tenant override thresholds.
const SAMPLE_TENANTS = [
  {
    name: "db-a",
    profile: "high-load",
    thresholds: {
      mysql_connection_usage_percent: 70, mysql_threads_running: 25, container_cpu: 80,
      container_memory: 85, oracle_sessions_active: 250,
      oracle_tablespace_used_pct: 90, db2_connections_active: 200,
    },
    silentMode: "none", maintenance: false,
  },
  {
    name: "db-b",
    profile: "standard",
    thresholds: {
      mysql_connection_usage_percent: 80, mysql_threads_running: 30, container_cpu: 80,
      container_memory: 85, oracle_sessions_active: 200,
      oracle_tablespace_used_pct: 85, db2_connections_active: 200,
    },
    silentMode: "none", maintenance: false,
  },
  {
    name: "db-c",
    profile: "high-load",
    thresholds: {
      mysql_connection_usage_percent: 65, mysql_threads_running: 35, container_cpu: 90,
      container_memory: 95, oracle_sessions_active: 300,
      oracle_tablespace_used_pct: 88, db2_connections_active: 180,
    },
    silentMode: "warning", maintenance: false,
  },
  {
    name: "db-d",
    profile: "standard",
    thresholds: {
      mysql_connection_usage_percent: 80, mysql_threads_running: 30, container_cpu: 80,
      container_memory: 85, oracle_sessions_active: 200,
      oracle_tablespace_used_pct: 85, db2_connections_active: 200,
    },
    silentMode: "none", maintenance: true,
  },
  {
    name: "db-e",
    profile: "relaxed",
    thresholds: {
      mysql_connection_usage_percent: 95, mysql_threads_running: 50, container_cpu: 95,
      container_memory: 98, oracle_sessions_active: 500,
      oracle_tablespace_used_pct: 95, db2_connections_active: 400,
    },
    silentMode: "none", maintenance: false,
  },
];

// ── Components ────────────────────────────────────────────────────

// Converged to the shared _common MetricCard (Phase B2); `sub` maps to the
// shared card's `subtitle` slot.
function MetricCard({ sub, ...rest }) {
  return <MetricCardBase subtitle={sub} {...rest} />;
}

function BarChart({ data, maxVal, label }) {
  const containerStyle = { marginBottom: 8 };
  const labelStyle = { fontSize: 12, color: 'var(--da-color-muted)', marginBottom: 4 };
  return (
    <div style={containerStyle}>
      <div style={labelStyle}>{label}</div>
      {data.map((item, i) => {
        const pct = maxVal > 0 ? (item.value / maxVal) * 100 : 0;
        const isOutlier = item.outlier;
        const rowStyle = { display: 'flex', alignItems: 'center', marginBottom: 3 };
        const labelSpanStyle = { width: 50, fontSize: 11, color: 'var(--da-color-tag-fg)', textAlign: 'right', marginRight: 8 };
        const barContainerStyle = { flex: 1, background: 'var(--da-color-tag-bg)', borderRadius: 4, height: 20, position: 'relative' };
        const barStyle = {
          width: `${Math.min(pct, 100)}%`, height: '100%', borderRadius: 4,
          background: isOutlier ? 'var(--da-color-error)' : 'var(--da-color-accent)',
          transition: 'width 0.3s',
        };
        const valueSpanStyle = { width: 45, fontSize: 11, color: isOutlier ? 'var(--da-color-error-text)' : 'var(--da-color-tag-fg)', textAlign: 'right', marginLeft: 8, fontWeight: isOutlier ? 700 : 400 };
        return (
          <div key={i} style={rowStyle}>
            <span style={labelSpanStyle}>{item.label}</span>
            <div style={barContainerStyle}>
              <div style={barStyle} />
            </div>
            <span style={valueSpanStyle}>{item.value}</span>
          </div>
        );
      })}
    </div>
  );
}

function HeatmapRow({ metric, tenants, stats }) {
  const range = stats.max - stats.min || 1;
  const metricCellStyle = { padding: '6px 12px', fontSize: 13, fontWeight: 500, borderBottom: '1px solid var(--da-color-section-border)' };
  const statsCellStyle = { padding: '6px 12px', textAlign: 'center', fontSize: 12, color: 'var(--da-color-muted)', borderBottom: '1px solid var(--da-color-section-border)' };
  return (
    <tr>
      <td style={metricCellStyle}>{metric}</td>
      {tenants.map((tenant, i) => {
        const val = tenant.thresholds[metric];
        const norm = (val - stats.min) / range;
        const hue = 120 - norm * 120; // green(low) → red(high)
        // A translucent tint over whatever is beneath it, so the cell follows
        // the theme: pale on the light surface, deep on the dark one. The
        // text keeps the fg / muted tokens, which pass AA on either (#4838;
        // an opaque light fill under dark-theme text was ~1.1:1).
        const bg = `hsla(${hue}, 70%, 45%, 0.18)`;
        const isDefault = val === DEFAULTS[metric];
        const cellStyle = {
          padding: '6px 12px', textAlign: 'center', fontSize: 13,
          background: bg, borderBottom: '1px solid var(--da-color-section-border)',
          fontWeight: isDefault ? 400 : 700,
          color: isDefault ? 'var(--da-color-muted)' : 'var(--da-color-fg)',
        };
        const defaultBadgeStyle = { fontSize: 10, color: 'var(--da-color-muted)' };
        return (
          <td key={i} style={cellStyle}>
            {val}{isDefault && <span style={defaultBadgeStyle}> (d)</span>}
          </td>
        );
      })}
      <td style={statsCellStyle}>
        {stats.mean} ± {stats.stddev}
      </td>
    </tr>
  );
}

// ── Main Component ────────────────────────────────────────────────

function MultiTenantComparison() {
  const [tenants] = useState(SAMPLE_TENANTS);
  const [selectedMetric, setSelectedMetric] = useState('mysql_connection_usage_percent');
  const [outlierThreshold, setOutlierThreshold] = useState(1.5);

  const metrics = useMemo(() => Object.keys(DEFAULTS), []);

  const stats = useMemo(
    () => Object.fromEntries(metrics.map(m => [m, computeStats(tenants, m)])),
    [tenants, metrics]
  );

  const outliers = useMemo(
    () => detectOutliers(tenants, selectedMetric, outlierThreshold),
    [tenants, selectedMetric, outlierThreshold]
  );

  const commonSettings = useMemo(() => findCommonSettings(tenants), [tenants]);
  const divergent = useMemo(() => findDivergent(tenants), [tenants]);

  const outlierTenantNames = new Set(outliers.map(o => o.tenant));

  const barData = tenants.map(tenant => ({
    label: tenant.name,
    value: tenant.thresholds[selectedMetric] || 0,
    outlier: outlierTenantNames.has(tenant.name),
  }));

  const maxBarVal = Math.max(...barData.map(d => d.value), DEFAULTS[selectedMetric] || 0);

  // Summary
  const totalTenants = tenants.length;
  const customCount = tenants.filter(t => {
    return Object.entries(t.thresholds).some(([k, v]) => v !== DEFAULTS[k]);
  }).length;
  const maintenanceCount = tenants.filter(t => t.maintenance).length;
  const silentCount = tenants.filter(t => t.silentMode !== 'none').length;

  const mainContainerStyle = { fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif', maxWidth: 960, margin: '0 auto', padding: 24 };
  const titleStyle = { fontSize: 22, fontWeight: 700, color: 'var(--da-color-fg)', marginBottom: 4 };
  const descriptionStyle = { fontSize: 14, color: 'var(--da-color-muted)', marginBottom: 24 };
  const summaryCardsStyle = { display: 'flex', gap: 16, marginBottom: 24, flexWrap: 'wrap' };
  const heatmapContainerStyle = { border: '1px solid var(--da-color-section-border)', borderRadius: 8, overflow: 'auto', marginBottom: 24 };
  const tableStyle = { width: '100%', borderCollapse: 'collapse' };
  const tableHeaderRowStyle = { background: 'var(--da-color-surface-hover)' };
  const metricHeaderStyle = { padding: '8px 12px', textAlign: 'left', fontSize: 12, color: 'var(--da-color-muted)', borderBottom: '2px solid var(--da-color-section-border)' };
  const tenantHeaderStyle = { padding: '8px 12px', textAlign: 'center', fontSize: 12, color: 'var(--da-color-muted)', borderBottom: '2px solid var(--da-color-section-border)' };
  const statsHeaderStyle = { padding: '8px 12px', textAlign: 'center', fontSize: 12, color: 'var(--da-color-muted)', borderBottom: '2px solid var(--da-color-section-border)' };
  const drilldownContainerStyle = { display: 'flex', gap: 24, marginBottom: 24, flexWrap: 'wrap' };
  const drilldownLeftStyle = { flex: 1, minWidth: 300 };
  const drilldownRightStyle = { flex: 1, minWidth: 300 };
  const drilldownTitleStyle = { fontSize: 16, fontWeight: 600, color: 'var(--da-color-fg)', marginBottom: 12 };
  const controlsStyle = { display: 'flex', gap: 12, marginBottom: 12, alignItems: 'center' };
  const selectStyle = { padding: '6px 10px', borderRadius: 6, border: '1px solid var(--da-color-surface-border)', fontSize: 13, background: 'var(--da-color-surface)', color: 'var(--da-color-fg)' };
  const labelStyle = { fontSize: 12, color: 'var(--da-color-muted)' };
  const inputRangeStyle = { width: 80, marginLeft: 6 };
  const sigmaTextStyle = { marginLeft: 4 };
  const outlierBoxStyle = { marginTop: 8, padding: '8px 12px', background: 'var(--da-color-error-soft)', borderRadius: 6, border: '1px solid var(--da-color-error)' };
  const outlierLabelStyle = { fontSize: 12, fontWeight: 600, color: 'var(--da-color-error-text)' };
  const outlierValueStyle = { fontSize: 12, color: 'var(--da-color-error-text)', marginLeft: 8 };
  // Warning semantics, not error: the number is a starting reference that has a
  // measured counter-example, not a broken configuration. `-warning-text` is the
  // AA-on-white variant (the saturated stroke token fails as text).
  const counterexampleStyle = { marginTop: 6, padding: '6px 10px', background: 'var(--da-color-warning-soft)', borderRadius: 6, border: '1px solid var(--da-color-warning)', fontSize: 12, color: 'var(--da-color-warning-text)' };
  const divergenceBoxStyle = { border: '1px solid var(--da-color-section-border)', borderRadius: 8, overflow: 'hidden' };
  const commonSettingsBoxStyle = { padding: '8px 12px', background: 'var(--da-color-success-soft)', borderTop: '1px solid var(--da-color-section-border)' };
  const commonSettingsTextStyle = { fontSize: 12, color: 'var(--da-color-success)' };
  const recommendationsStyle = { border: '1px solid var(--da-color-section-border)', borderRadius: 8, padding: 16, background: 'var(--da-color-surface-hover)' };
  const recommendationsHeadingStyle = { fontSize: 16, fontWeight: 600, color: 'var(--da-color-fg)', marginBottom: 8 };
  const recommendationsListStyle = { margin: 0, paddingLeft: 20, fontSize: 13, color: 'var(--da-color-muted)', lineHeight: 1.8 };

  return (
    <div style={mainContainerStyle}>
      <h2 style={titleStyle}>
        {t('多租戶閾值比較', 'Multi-Tenant Threshold Comparison')}
      </h2>
      <p style={descriptionStyle}>
        {t(
          '橫向比較所有租戶的閾值設定，識別異常值和共同配置。',
          'Compare threshold settings across all tenants, identify outliers and common configurations.'
        )}
      </p>

      {/* Summary Cards */}
      <div style={summaryCardsStyle}>
        <MetricCard label={t('租戶數', 'Tenants')} value={totalTenants} />
        <MetricCard label={t('自定義', 'Custom')} value={customCount} sub={`/ ${totalTenants}`} />
        <MetricCard label={t('維護中', 'Maintenance')} value={maintenanceCount} />
        <MetricCard label={t('靜默模式', 'Silent Mode')} value={silentCount} />
        <MetricCard label={t('指標數', 'Metrics')} value={metrics.length} />
        <MetricCard label={t('共同設定', 'Common')} value={commonSettings.length} sub={`/ ${metrics.length}`} />
      </div>

      {/* Heatmap Table */}
      <div style={heatmapContainerStyle}>
        <table style={tableStyle}>
          <thead>
            <tr style={tableHeaderRowStyle}>
              <th style={metricHeaderStyle}>
                {t('指標', 'Metric')}
              </th>
              {tenants.map((tenant, i) => {
                // eslint-disable-next-line da/no-saturated-text-token -- decorative aria-hidden warning icon, not informative text
                const maintenanceIconStyle = { color: 'var(--da-color-warning)' };
                const silentIconStyle = { color: 'var(--da-color-mode-silent)' };
                return (
                <th key={i} style={tenantHeaderStyle}>
                  {tenant.name}
                  {tenant.maintenance && <span title="Maintenance" style={maintenanceIconStyle}> <span aria-hidden="true">⚠</span></span>}
                  {tenant.silentMode !== 'none' && <span title={`Silent: ${tenant.silentMode}`} style={silentIconStyle}> 🔇</span>}
                </th>
                );
              })}
              <th style={statsHeaderStyle}>
                {t('平均 ± 標準差', 'Mean ± StdDev')}
              </th>
            </tr>
          </thead>
          <tbody>
            {metrics.map(m => stats[m] && (
              <HeatmapRow key={m} metric={m} tenants={tenants} stats={stats[m]} />
            ))}
          </tbody>
        </table>
      </div>

      {/* Metric Drill-down */}
      <div style={drilldownContainerStyle}>
        <div style={drilldownLeftStyle}>
          <h3 style={drilldownTitleStyle}>
            {t('指標鑽探', 'Metric Drill-down')}
          </h3>
          <div style={controlsStyle}>
            <select
              value={selectedMetric}
              onChange={e => setSelectedMetric(e.target.value)}
              style={selectStyle}
              aria-label={t('選擇要比較的指標', 'Select metric to compare')}
            >
              {metrics.map(m => <option key={m} value={m}>{m}</option>)}
            </select>
            <label style={labelStyle}>
              {t('離群閾值', 'Outlier σ')}:
              <input
                type="range" min="1" max="3" step="0.1"
                value={outlierThreshold}
                onChange={e => setOutlierThreshold(parseFloat(e.target.value))}
                style={inputRangeStyle}
              />
              <span style={sigmaTextStyle}>{outlierThreshold}σ</span>
            </label>
          </div>
          <BarChart
            data={barData}
            maxVal={maxBarVal * 1.1}
            label={`${selectedMetric} (${t('預設', 'default')}: ${DEFAULTS[selectedMetric]})`}
          />
          {/* This view labels a number "default" and flags which tenants match
              it — which reads as "the value to align on". For the keys whose
              default has a measured counter-example (#1176) that framing is
              exactly backwards, so say so right here rather than only in the
              starter YAML next door. Derived, so a key with nothing measured
              renders nothing. */}
          {(() => {
            const ce = getValueCounterexample(selectedMetric);
            // ⛔ Imported, not restated. This block used to keep its own copy of
            // the direction→wording map — and the copy had ALREADY drifted from
            // the one in the starter-YAML renderer (full-width vs half-width
            // parentheses) before any review saw it. A null verdict means the
            // direction is unrecognised: render nothing rather than silently
            // showing the OPPOSITE direction's sentence (#1344).
            const verdict = ce ? counterexampleVerdict(ce) : null;
            if (!verdict) return null;
            // Label AND punctuation come from the shared module: the literal
            // `：（）` written here rendered CJK brackets inside an all-English
            // EN-locale sentence, and the mark was a second hand-copy of a
            // string the Python side deliberately exports from one place.
            const { mark, colon, open, close } = counterexampleLabel();
            return (
              <div style={counterexampleStyle} data-testid="counterexample-note">
                {/* Decorative: the sentence that follows carries the meaning on
                    its own, so the glyph must not be the only signal (1.4.1). */}
                <span aria-hidden="true">⚠</span>{' '}
                #{ce.issue} {mark}{colon}{counterexampleObserved(ce)}{open}{verdict}{close}
              </div>
            );
          })()}
          {outliers.length > 0 && (
            <div style={outlierBoxStyle}>
              <span style={outlierLabelStyle}>
                {t('離群值', 'Outliers')}:
              </span>
              {outliers.map((o, i) => (
                <span key={i} style={outlierValueStyle}>
                  {o.tenant} = {o.value} (z={o.zscore})
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Divergence Ranking */}
        <div style={drilldownRightStyle}>
          <h3 style={drilldownTitleStyle}>
            {t('差異排行', 'Divergence Ranking')}
          </h3>
          <div style={divergenceBoxStyle}>
            {divergent.map((item, i) => {
              const rowStyle = { display: 'flex', justifyContent: 'space-between', padding: '8px 12px', borderBottom: i < divergent.length - 1 ? '1px solid var(--da-color-tag-bg)' : 'none', background: i === 0 ? 'var(--da-color-error-soft)' : 'var(--da-color-surface)' };
              const itemLabelStyle = { fontSize: 13, fontWeight: i === 0 ? 600 : 400 };
              const itemStatsStyle = { fontSize: 12, color: 'var(--da-color-muted)' };
              return (
              <div key={i} style={rowStyle}>
                <span style={itemLabelStyle}>{item.metric}</span>
                <span style={itemStatsStyle}>
                  σ={item.stats.stddev} | {item.stats.min}–{item.stats.max}
                </span>
              </div>
              );
            })}
            {commonSettings.length > 0 && (
              <div style={commonSettingsBoxStyle}>
                <span style={commonSettingsTextStyle}>
                  {t('一致', 'Common')}: {commonSettings.join(', ')}
                </span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Recommendations */}
      <div style={recommendationsStyle}>
        <h3 style={recommendationsHeadingStyle}>
          {t('建議', 'Recommendations')}
        </h3>
        <ul style={recommendationsListStyle}>
          {divergent.length > 0 && divergent[0].stats.stddev > 10 && (
            <li>{t(
              `${divergent[0].metric} 差異最大（σ=${divergent[0].stats.stddev}），建議統一或確認是否為預期設定。`,
              `${divergent[0].metric} has the highest divergence (σ=${divergent[0].stats.stddev}). Consider standardizing or confirming intentional variation.`
            )}</li>
          )}
          {maintenanceCount > 0 && (
            <li>{t(
              `${maintenanceCount} 個租戶處於維護模式，確認是否需要恢復正常運營。`,
              maintenanceCount === 1
                ? '1 tenant is in maintenance mode. Verify whether it should return to normal operations.'
                : `${maintenanceCount} tenants are in maintenance mode. Verify whether they should return to normal operations.`
            )}</li>
          )}
          {silentCount > 0 && (
            <li>{t(
              `${silentCount} 個租戶啟用靜默模式，可能遺漏告警。`,
              silentCount === 1
                ? '1 tenant has silent mode on. Its alerts may be suppressed.'
                : `${silentCount} tenants have silent mode on. Their alerts may be suppressed.`
            )}</li>
          )}
          {commonSettings.length > metrics.length * 0.5 && (
            <li>{t(
              `${commonSettings.length}/${metrics.length} 個指標在所有租戶中一致，考慮將這些設為 Profile 預設值。`,
              `${commonSettings.length}/${metrics.length} metrics are identical across all tenants. Consider setting these as Profile defaults.`
            )}</li>
          )}
          {outliers.length > 0 && (
            <li>{t(
              `發現 ${outliers.length} 個離群值，請確認是否為有意設定或需要調整。`,
              outliers.length === 1
                ? 'Found 1 outlier. Verify whether it is intentional or needs adjusting.'
                : `Found ${outliers.length} outliers. Verify whether they are intentional or need adjusting.`
            )}</li>
          )}
        </ul>
      </div>
    </div>
  );
}

export default MultiTenantComparison;
