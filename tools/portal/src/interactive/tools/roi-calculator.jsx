---
title: "ROI Calculator"
version: v2.9.0
lang: en
---

import React, { useState, useMemo } from 'react';
import { MetricCard as MetricCardBase } from './_common/components/MetricCard.jsx';
import { RULE_PACK_DATA, PACK_ORDER } from './_common/data/rule-packs.js';
import { TabBar, TabPanel, useTabParam } from './_common/components/TabBar.jsx';
import { MigrationTab } from './roi-calculator/MigrationTab.jsx';

// PR-portal-13: savings/reduction math extracted to a unit-testable module.
import {
  calcRuleMaintenance,
  calcAlertStormReduction,
  calcTimeToMarket,
  calcAnnualSavings,
  calcOneTimeSavings,
} from './roi-calculator/calc.js';

const t = window.__t || ((zh, en) => en);

// Pack/rule totals from the canonical accessor (canonicalize PR-3) — one
// catalog for both the online and offline paths, drift-gated against
// platform-data.json. The old offline literal (301 = 155 rec + 146 alert) had
// gone stale against the shipped 319 and nothing caught it.
const PACK_COUNT = PACK_ORDER.length;
const TOTAL_RULES = PACK_ORDER.reduce((sum, key) => {
  const p = RULE_PACK_DATA[key];
  return sum + (p ? (p.recordingRules || 0) + (p.alertRules || 0) : 0);
}, 0);

// ── Styles using design tokens (--da-*) from design-tokens.css ──
const styles = {
  container: {
    maxWidth: '80rem',
    margin: '0 auto',
    padding: 'var(--da-space-8)',
    display: 'flex',
    flexDirection: 'column',
    gap: 'var(--da-space-8)',
  },
  header: {
    marginBottom: 'var(--da-space-2)',
  },
  title: {
    fontSize: 'var(--da-font-size-2xl)',
    fontWeight: 'var(--da-font-weight-bold)',
    color: 'var(--da-color-fg)',
  },
  subtitle: {
    fontSize: 'var(--da-font-size-sm)',
    color: 'var(--da-color-muted)',
    marginTop: 'var(--da-space-1)',
  },
  platformInfo: {
    fontSize: 'var(--da-font-size-xs)',
    color: 'var(--da-color-muted)',
    marginTop: 'var(--da-space-1)',
  },
  quickEstimateSection: {
    backgroundColor: 'var(--da-color-surface)',
    border: '1px solid var(--da-color-surface-border)',
    borderRadius: 'var(--da-radius-lg)',
    padding: 'var(--da-space-6)',
    boxShadow: 'var(--da-shadow-subtle)',
  },
  quickEstimateTitle: {
    fontSize: 'var(--da-font-size-md)',
    fontWeight: 'var(--da-font-weight-bold)',
    color: 'var(--da-color-fg)',
    marginBottom: 'var(--da-space-4)',
  },
  quickEstimateInputGroup: {
    display: 'grid',
    gridTemplateColumns: '1fr auto',
    gap: 'var(--da-space-3)',
    alignItems: 'flex-end',
    marginBottom: 'var(--da-space-6)',
  },
  quickEstimateResults: {
    display: 'grid',
    gridTemplateColumns: '1fr 1fr',
    gap: 'var(--da-space-4)',
  },
  inputLabel: {
    fontSize: 'var(--da-font-size-sm)',
    fontWeight: 'var(--da-font-weight-medium)',
    color: 'var(--da-color-fg)',
    marginBottom: 'var(--da-space-1)',
    display: 'block',
  },
  input: {
    width: '100%',
    padding: 'var(--da-space-2) var(--da-space-3)',
    fontSize: 'var(--da-font-size-base)',
    border: '1px solid var(--da-color-surface-border)',
    borderRadius: 'var(--da-radius-md)',
    backgroundColor: 'var(--da-color-surface)',
    color: 'var(--da-color-fg)',
    transition: 'border-color var(--da-transition-fast)',
  },
  inputFocus: {
    borderColor: 'var(--da-color-accent)',
    boxShadow: '0 0 0 3px var(--da-color-focus-ring)',
  },
  sliderContainer: {
    marginBottom: 'var(--da-space-4)',
  },
  sliderLabel: {
    display: 'flex',
    justifyContent: 'space-between',
    fontSize: 'var(--da-font-size-sm)',
    marginBottom: 'var(--da-space-1)',
  },
  sliderLabelKey: {
    color: 'var(--da-color-fg)',
    fontWeight: 'var(--da-font-weight-medium)',
  },
  sliderLabelValue: {
    fontFamily: 'var(--da-font-mono)',
    color: 'var(--da-color-accent)',
    fontWeight: 'var(--da-font-weight-medium)',
  },
  sliderInput: {
    width: '100%',
    height: '6px',
    borderRadius: 'var(--da-radius-full)',
    background: 'var(--da-color-surface-border)',
    outline: 'none',
    WebkitAppearance: 'none',
    appearance: 'none',
  },
  sliderRange: {
    fontSize: 'var(--da-font-size-xs)',
    color: 'var(--da-color-muted)',
    display: 'flex',
    justifyContent: 'space-between',
    marginTop: 'var(--da-space-1)',
  },
  inputSection: {
    display: 'grid',
    gridTemplateColumns: '1fr 1fr 1fr',
    gap: 'var(--da-space-6)',
  },
  inputCard: {
    backgroundColor: 'var(--da-color-surface)',
    border: '1px solid var(--da-color-surface-border)',
    borderRadius: 'var(--da-radius-lg)',
    padding: 'var(--da-space-5)',
    boxShadow: 'var(--da-shadow-subtle)',
  },
  cardTitle: {
    fontSize: 'var(--da-font-size-sm)',
    fontWeight: 'var(--da-font-weight-semibold)',
    color: 'var(--da-color-fg)',
    marginBottom: 'var(--da-space-4)',
  },
  resultsSection: {
    display: 'grid',
    gridTemplateColumns: '1fr 1fr 1fr 1fr',
    gap: 'var(--da-space-4)',
  },
  chartSection: {
    backgroundColor: 'var(--da-color-surface)',
    border: '1px solid var(--da-color-surface-border)',
    borderRadius: 'var(--da-radius-lg)',
    padding: 'var(--da-space-5)',
    boxShadow: 'var(--da-shadow-subtle)',
  },
  chartTitle: {
    fontSize: 'var(--da-font-size-sm)',
    fontWeight: 'var(--da-font-weight-semibold)',
    color: 'var(--da-color-fg)',
    marginBottom: 'var(--da-space-4)',
  },
  chartContainer: {
    display: 'flex',
    flexDirection: 'column',
    gap: 'var(--da-space-3)',
  },
  chartBar: {
    marginBottom: 'var(--da-space-2)',
  },
  chartBarLabel: {
    display: 'flex',
    justifyContent: 'space-between',
    fontSize: 'var(--da-font-size-xs)',
    color: 'var(--da-color-muted)',
    marginBottom: 'var(--da-space-1)',
  },
  chartBarLabelValue: {
    fontFamily: 'var(--da-font-mono)',
  },
  chartBarTrack: {
    height: '16px',
    backgroundColor: 'var(--da-color-surface-border)',
    borderRadius: 'var(--da-radius-full)',
    overflow: 'hidden',
  },
  chartBarFill: {
    height: '100%',
    borderRadius: 'var(--da-radius-full)',
    transition: 'width var(--da-transition-slow)',
  },
  chartBarBlue: {
    backgroundColor: 'var(--da-color-accent)',
  },
  chartBarAmber: {
    backgroundColor: 'var(--da-color-warning)',
  },
  chartBarPurple: {
    backgroundColor: 'var(--da-color-icon-rules)',
  },
  methodologySection: {
    fontSize: 'var(--da-font-size-xs)',
    color: 'var(--da-color-muted)',
    borderTop: '1px solid var(--da-color-surface-border)',
    paddingTop: 'var(--da-space-3)',
  },
  methodologyDetails: {
    marginTop: 'var(--da-space-2)',
    display: 'flex',
    flexDirection: 'column',
    gap: 'var(--da-space-1)',
  },
  methodologyP: {
    lineHeight: 'var(--da-line-height-relaxed)',
  },
  summaryTrigger: {
    cursor: 'pointer',
    fontWeight: 'var(--da-font-weight-medium)',
  },
  summaryTriggerHover: {
    color: 'var(--da-color-fg)',
  },
  '@media (max-width: 1024px)': {
    inputSection: {
      gridTemplateColumns: '1fr 1fr',
    },
    resultsSection: {
      gridTemplateColumns: '1fr 1fr',
    },
  },
  '@media (max-width: 640px)': {
    inputSection: {
      gridTemplateColumns: '1fr',
    },
    resultsSection: {
      gridTemplateColumns: '1fr',
    },
    quickEstimateInputGroup: {
      gridTemplateColumns: '1fr',
    },
    quickEstimateResults: {
      gridTemplateColumns: '1fr',
    },
  },
};

// ---------------------------------------------------------------------------
// UI Components
// ---------------------------------------------------------------------------

function Slider({ label, value, onChange, min, max, step = 1, unit = '' }) {
  return (
    <div style={styles.sliderContainer}>
      <div style={styles.sliderLabel}>
        <span style={styles.sliderLabelKey}>{label}</span>
        <span style={styles.sliderLabelValue}>{value.toLocaleString()}{unit}</span>
      </div>
      <input
        type="range" className="da-roi-range" min={min} max={max} step={step} value={value}
        onChange={e => onChange(Number(e.target.value))}
        style={{...styles.sliderInput}}
        aria-label={label}
      />
      <div style={styles.sliderRange}>
        <span>{min}{unit}</span><span>{max}{unit}</span>
      </div>
    </div>
  );
}

// Converged to the shared _common MetricCard (Phase B2). `title` maps to the
// shared card's `label`; the decorative 4-colour `color` axis (blue/green/amber/
// purple) is dropped for a uniform look; the 1-decimal thousands formatting is
// preserved.
function MetricCard({ title, value, color, ...rest }) {
  return <MetricCardBase label={title} value={typeof value === 'number' ? value.toLocaleString(undefined, { maximumFractionDigits: 1 }) : value} {...rest} />;
}

function BarChart({ data }) {
  const maxVal = Math.max(...data.map(d => d.value), 1);
  const colorMap = {
    blue: styles.chartBarBlue,
    amber: styles.chartBarAmber,
    purple: styles.chartBarPurple,
  };
  return (
    <div style={styles.chartContainer}>
      {data.map((d, i) => {
        const barWidth = Math.max((d.value / maxVal) * 100, 2);
        const fillColor = colorMap[d.color] || colorMap.blue;
        return (
          <div key={i} style={styles.chartBar}>
            <div style={styles.chartBarLabel}>
              <span>{d.label}</span>
              <span style={styles.chartBarLabelValue}>${d.value.toLocaleString(undefined, { maximumFractionDigits: 0 })}</span>
            </div>
            <div style={styles.chartBarTrack}>
              <div
                style={{...styles.chartBarFill, ...fillColor, width: `${barWidth}%`}}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main Component
// ---------------------------------------------------------------------------

function AdoptionTab() {
  // Quick Estimate mode state
  const [quickTenants, setQuickTenants] = useState(20);
  const [showDetails, setShowDetails] = useState(false);

  // Full calculator input parameters
  const [tenants, setTenants] = useState(20);
  const [packs, setPacks] = useState(PACK_COUNT);
  const [changeMinutes, setChangeMinutes] = useState(30);
  const [changesPerMonth, setChangesPerMonth] = useState(4);
  const [oncallStaff, setOncallStaff] = useState(3);
  const [hourlyRate, setHourlyRate] = useState(75);
  const [stormsPerMonth, setStormsPerMonth] = useState(8);
  const [avgAlertsPerStorm, setAvgAlertsPerStorm] = useState(15);
  const [manualOnboardMinutes, setManualOnboardMinutes] = useState(120);

  // Quick estimate calculations (with default assumptions)
  const quickResults = useMemo(() => {
    const rule = calcRuleMaintenance({
      tenants: quickTenants,
      packs: PACK_COUNT,
      changeMinutes: 30,
      changesPerMonth: 4
    });
    const storm = calcAlertStormReduction({ stormsPerMonth: 8, avgAlertsPerStorm: 15 });
    const ttm = calcTimeToMarket({ tenants: quickTenants, manualOnboardMinutes: 120 });
    const annual = calcAnnualSavings({
      ruleSavedHours: rule.savedHours,
      hourlyRate: 75,
      alertReduction: storm.reducedAlerts,
      oncallStaff: 3,
    });
    const oneTime = calcOneTimeSavings({ ttmSavedHours: ttm.totalSavedHours, hourlyRate: 75 });
    return { annual, oneTime, rule, ttm };
  }, [quickTenants]);

  // Full calculator calculations
  const fullResults = useMemo(() => {
    const rule = calcRuleMaintenance({ tenants, packs, changeMinutes, changesPerMonth });
    const storm = calcAlertStormReduction({ stormsPerMonth, avgAlertsPerStorm });
    const ttm = calcTimeToMarket({ tenants, manualOnboardMinutes });
    const annual = calcAnnualSavings({
      ruleSavedHours: rule.savedHours,
      hourlyRate,
      alertReduction: storm.reducedAlerts,
      oncallStaff,
    });
    const oneTime = calcOneTimeSavings({ ttmSavedHours: ttm.totalSavedHours, hourlyRate });
    return { rule, storm, ttm, annual, oneTime };
  }, [tenants, packs, changeMinutes, changesPerMonth, oncallStaff, hourlyRate,
      stormsPerMonth, avgAlertsPerStorm, manualOnboardMinutes]);

  const handleQuickEstimateChange = (val) => {
    const numVal = Number(val);
    setQuickTenants(numVal);
    setTenants(numVal);
  };

  return (
    <div style={styles.container}>
      {/* Header */}
      <div style={styles.header}>
        <h2 style={styles.title}>
          {t('採用效益試算器', 'ROI Calculator')}
        </h2>
        <p style={styles.subtitle}>
          {t(
            '調整下方參數，即時計算 Dynamic Alerting 平台的採用效益。',
            'Adjust parameters below to calculate adoption benefits in real-time.'
          )}
        </p>
        <div style={styles.platformInfo}>
          {t(
            `平台數據：${PACK_COUNT} 個 Rule Pack、${TOTAL_RULES} 條規則`,
            `Platform data: ${PACK_COUNT} Rule Packs, ${TOTAL_RULES} rules`
          )}
        </div>
      </div>

      {/* Quick Estimate Mode */}
      <div style={styles.quickEstimateSection}>
        <h3 style={styles.quickEstimateTitle}>
          {t('快速估算', 'Quick Estimate')}
        </h3>
        <div style={styles.quickEstimateInputGroup}>
          <div>
            <label htmlFor="roi-quick-tenants" style={styles.inputLabel}>
              {t('您管理多少個租戶？', 'How many tenants do you manage?')}
            </label>
            <input
              id="roi-quick-tenants"
              type="number"
              min="1"
              max="500"
              value={quickTenants}
              onChange={e => handleQuickEstimateChange(e.target.value)}
              style={styles.input}
            />
          </div>
        </div>
        <div style={styles.quickEstimateResults}>
          <MetricCard
            title={t('年度節省', 'Annual Savings')}
            value={quickResults.annual.total}
            unit="USD"
            color="green"
          />
          <MetricCard
            title={t('月度時間節省', 'Monthly Time Saved')}
            value={quickResults.rule.savedHours.toFixed(1)}
            unit={t('小時', 'hrs')}
            color="blue"
          />
          <MetricCard
            title={t('一次性 Onboard 節省', 'One-time Onboarding Saving')}
            value={quickResults.oneTime.onboarding}
            unit="USD"
            color="purple"
          />
        </div>
      </div>

      {/* Expand button for details */}
      <div style={{ paddingBottom: 'var(--da-space-2)' }}>
        <button
          onClick={() => setShowDetails(!showDetails)}
          style={{
            background: 'transparent',
            border: 'none',
            color: 'var(--da-color-accent)',
            cursor: 'pointer',
            fontSize: 'var(--da-font-size-sm)',
            fontWeight: 'var(--da-font-weight-medium)',
            padding: 0,
          }}
        >
          {showDetails ? '▼' : '▶'} {t('顯示詳細計算器', 'Show detailed calculator')}
        </button>
      </div>

      {showDetails && (
        <>
          {/* Input Section */}
          <div style={styles.inputSection}>
            <div style={styles.inputCard}>
              <h3 style={styles.cardTitle}>
                {t('組織規模', 'Organization Scale')}
              </h3>
              <Slider label={t('租戶數量', 'Tenant Count')} value={tenants} onChange={setTenants} min={1} max={500} />
              <Slider label={t('啟用 Rule Pack 數', 'Active Rule Packs')} value={packs} onChange={setPacks} min={1} max={20} />
              <Slider label={t('On-call 人員數', 'On-call Staff')} value={oncallStaff} onChange={setOncallStaff} min={1} max={20} />
              <Slider label={t('平均時薪 (USD)', 'Hourly Rate (USD)')} value={hourlyRate} onChange={setHourlyRate} min={20} max={200} unit="$" />
            </div>

            <div style={styles.inputCard}>
              <h3 style={styles.cardTitle}>
                {t('配置變更', 'Config Changes')}
              </h3>
              <Slider label={t('每次變更耗時 (分)', 'Minutes per Change')} value={changeMinutes} onChange={setChangeMinutes} min={5} max={120} unit={t('分', 'min')} />
              <Slider label={t('每月變更次數', 'Changes per Month')} value={changesPerMonth} onChange={setChangesPerMonth} min={1} max={30} />
              <Slider label={t('手動 Onboard 耗時 (分)', 'Manual Onboard (min)')} value={manualOnboardMinutes} onChange={setManualOnboardMinutes} min={15} max={480} unit={t('分', 'min')} />
            </div>

            <div style={styles.inputCard}>
              <h3 style={styles.cardTitle}>
                {t('告警風暴', 'Alert Storms')}
              </h3>
              <Slider label={t('每月風暴次數', 'Storms per Month')} value={stormsPerMonth} onChange={setStormsPerMonth} min={0} max={30} />
              <Slider label={t('每次平均告警數', 'Avg Alerts per Storm')} value={avgAlertsPerStorm} onChange={setAvgAlertsPerStorm} min={1} max={100} />
            </div>
          </div>

          {/* Results Section */}
          <div style={styles.resultsSection}>
            <MetricCard
              title={t('年度節省', 'Annual Savings')}
              value={fullResults.annual.total}
              unit="USD"
              subtitle={t('規則維護 + 告警分流，每年', 'Rule maintenance + alert triage, per year')}
              color="green"
            />
            <MetricCard
              title={t('規則維護節省', 'Rule Maintenance Saved')}
              value={fullResults.rule.savedHours}
              unit={t('小時/月', 'hrs/mo')}
              subtitle={`${fullResults.rule.reduction.toFixed(0)}% ${t('降幅', 'reduction')}`}
              color="blue"
            />
            <MetricCard
              title={t('告警降幅', 'Alert Reduction')}
              value={fullResults.storm.reducedAlerts}
              unit={t('則/月', '/mo')}
              subtitle={`${fullResults.storm.reductionPct.toFixed(0)}% ${t('壓制率', 'suppressed')}`}
              color="amber"
            />
            <MetricCard
              title={t('Onboard 加速', 'Onboard Speedup')}
              value={fullResults.ttm.reduction}
              unit="%"
              subtitle={`${fullResults.ttm.totalSavedHours.toFixed(1)} ${t('小時節省', 'hrs saved')}`}
              color="purple"
            />
            <MetricCard
              title={t('一次性 Onboard 節省', 'One-time Onboarding Saving')}
              value={fullResults.oneTime.onboarding}
              unit="USD"
              subtitle={t('只發生一次，不計入年度', 'Happens once; not in the annual total')}
              color="purple"
            />
          </div>

          {/* Annual Breakdown Chart */}
          <div style={styles.chartSection}>
            <h3 style={styles.chartTitle}>
              {t('年度節省明細', 'Annual Savings Breakdown')}
            </h3>
            <BarChart data={[
              {
                label: t('規則維護 O(N×M) → O(M)', 'Rule Maintenance O(N×M) → O(M)'),
                value: fullResults.annual.ruleAnnual,
                color: 'blue',
              },
              {
                label: t('告警風暴壓制（On-call 效率）', 'Alert Storm Suppression (On-call Efficiency)'),
                value: fullResults.annual.alertAnnual,
                color: 'amber',
              },
            ]} />
          </div>

          {/* Methodology Note */}
          <div style={styles.methodologySection}>
            <details>
              <summary style={styles.summaryTrigger}>
                {t('計算方法說明', 'Methodology')}
              </summary>
              <div style={styles.methodologyDetails}>
                <p style={styles.methodologyP}>{t(
                  '規則維護：傳統 O(N×M) 模型（N 租戶 × M Pack × 每次耗時 × 月次數）vs 平台 O(M) 模型（M Pack × 耗時 × 次數）。',
                  'Rule Maintenance: Traditional O(N×M) model (N tenants × M packs × time × monthly changes) vs Platform O(M) model (M packs × time × changes).'
                )}</p>
                <p style={styles.methodologyP}>{t(
                  '告警壓制：Severity Dedup ~40% + Maintenance Mode ~25% + Silent Mode ~15%，含遞減效果修正。',
                  'Alert Suppression: Severity Dedup ~40% + Maintenance Mode ~25% + Silent Mode ~15%, with diminishing returns adjustment.'
                )}</p>
                <p style={styles.methodologyP}>{t(
                  'Onboard：手動 YAML 撰寫 + 驗證 vs da-tools scaffold + validate-config + generate-routes（~5 分鐘）。',
                  'Onboard: Manual YAML authoring + validation vs da-tools scaffold + validate-config + generate-routes (~5 min).'
                )}</p>
                <p style={styles.methodologyP}>{t(
                  '年度節省：規則維護節省時數 ×12 月 + 每則被壓制的告警省下每位 On-call 人員 12 分鐘分流時間 ×12 月，再乘時薪。Onboard 節省只發生一次，另列、不計入年度。',
                  'Annual savings: rule-maintenance hours saved ×12 months + 12 minutes of triage per suppressed alert per on-call engineer ×12 months, times the hourly rate. The onboarding saving happens once, so it is shown separately and left out of the annual total.'
                )}</p>
              </div>
            </details>
          </div>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Tabs: adoption (per-tenant operating savings) and migration (moving an
// existing PromQL rule estate onto the platform). The migration tab was the
// stand-alone migration-roi-calculator page; its old key is an alias of
// ?tab=migration in jsx-loader.
// ---------------------------------------------------------------------------

const TABS = [
  { id: 'adoption', label: t('採用效益', 'Adoption') },
  { id: 'migration', label: t('遷移效益', 'Migration') },
];

export default function ROICalculator() {
  const [tab, setTab] = useTabParam(TABS.map((x) => x.id), 'adoption');
  return (
    <div>
      <TabBar tabs={TABS} active={tab} onSelect={setTab} label={t('試算類型', 'Estimate')} />
      <TabPanel id={tab}>
        {tab === 'migration' ? <MigrationTab /> : <AdoptionTab />}
      </TabPanel>
    </div>
  );
}
