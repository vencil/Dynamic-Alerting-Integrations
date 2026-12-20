---
title: "Capacity Planner"
version: v2.9.0
lang: en
---

import React, { useState, useMemo } from 'react';

// PR-portal-15: sizing math extracted from the inline useMemo to a pure,
// unit-testable function. Orchestrator filters RULE_PACKS and passes packs in.
import { computeCapacityEstimates } from './capacity-planner/calc.js';
import { RULE_PACK_DATA, PACK_ORDER, DEFAULT_ON_PACKS, REQUIRED_PACKS } from './_common/data/rule-packs.js';
import { TabBar, TabPanel, useTabParam } from './_common/components/TabBar.jsx';
import { CostTab } from './capacity-planner/CostTab.jsx';

const t = window.__t || ((zh, en) => en);

// Estimated series per instance for capacity planning (heuristic: ~3x metric count)
const SERIES_ESTIMATE = {
  mariadb: 80, postgresql: 65, redis: 45, mongodb: 55, kafka: 70,
  elasticsearch: 60, kubernetes: 40, jvm: 35, nginx: 30, rabbitmq: 40,
  oracle: 60, db2: 55, clickhouse: 55, operational: 10, platform: 15,
  node: 50, etcd: 30, coredns: 20, blackbox: 15, custom: 25,
};

// Rule Pack sizing rows from the canonical accessor (canonicalize PR-3). Online
// this resolves to window.__PLATFORM_DATA.rulePacks; offline to the baked-in
// mirror in _common/data/rule-packs.js — one catalog, drift-gated against
// platform-data.json. This file used to bake its own count table, which had
// drifted to a v2.7.0 snapshot and so under-sized every offline estimate.
const RULE_PACKS = PACK_ORDER
  .filter(key => RULE_PACK_DATA[key])
  .map(key => {
    const p = RULE_PACK_DATA[key];
    return {
      id: key,
      label: p.label,
      recording: p.recordingRules,
      alerts: p.alertRules,
      metrics: (p.metrics || []).length,
      seriesPerInstance: SERIES_ESTIMATE[key] || 30,
    };
  });

function GaugeBar({ value, max, label, unit, color }) {
  const pct = Math.min((value / max) * 100, 100);
  const barColor = pct > 80 ? 'bg-red-500' : pct > 60 ? 'bg-amber-500' : color || 'bg-blue-500';
  const barStyle = { width: pct + '%' };
  return (
    <div>
      <div className="flex justify-between text-xs text-[color:var(--da-color-muted)] mb-1">
        <span>{label}</span>
        <span className="font-mono">{typeof value === 'number' ? value.toLocaleString() : value}{unit}</span>
      </div>
      <div className="h-3 bg-[color:var(--da-color-surface-hover)] rounded-full overflow-hidden">
        <div className={'h-full rounded-full transition-all duration-500 ' + barColor} style={barStyle}></div>
      </div>
    </div>
  );
}

const TABS = [
  { id: 'capacity', label: t('容量', 'Capacity') },
  { id: 'cost', label: t('成本', 'Cost') },
];

export default function CapacityPlanner() {
  const [tab, setTab] = useTabParam(TABS.map((x) => x.id), 'capacity');
  const [tenantCount, setTenantCount] = useState(5);
  const [instancesPerTenant, setInstancesPerTenant] = useState(3);
  const [scrapeInterval, setScrapeInterval] = useState(15);
  const [retentionDays, setRetentionDays] = useState(15);
  // Initialize from flow state if available (e.g., packs selected in Rule Pack Selector step)
  const flowPacks = (window.__FLOW_STATE && window.__FLOW_STATE.selectedPacks)
    ? new Set(window.__FLOW_STATE.selectedPacks) : null;
  // Default: what a new tenant deploys — the catalog's default_on packs and
  // the always-deployed required ones (#4989: was a typed
  // ['mariadb', 'kubernetes', 'node'], and `node` is no Rule Pack row here).
  const [selectedPacks, setSelectedPacks] = useState(
    flowPacks || new Set([...DEFAULT_ON_PACKS, ...REQUIRED_PACKS]));

  const togglePack = (id) => {
    setSelectedPacks(prev => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  };

  const estimates = useMemo(() => {
    const packs = RULE_PACKS.filter(rp => selectedPacks.has(rp.id));
    return computeCapacityEstimates({ packs, tenantCount, instancesPerTenant, scrapeInterval, retentionDays });
  }, [tenantCount, instancesPerTenant, scrapeInterval, retentionDays, selectedPacks]);

  return (
    <div className="min-h-screen bg-[color:var(--da-color-bg)] p-8">
      <div className="max-w-5xl mx-auto">
        <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('容量規劃器', 'Capacity Planner')}</h1>
        <p className="text-[color:var(--da-color-muted)] mb-6">{t('輸入叢集參數，預估 TSDB 大小、記憶體、Alertmanager 路由數量與每月成本', 'Input cluster parameters to estimate TSDB size, memory, Alertmanager route counts and monthly cost')}</p>

        <TabBar tabs={TABS} active={tab} onSelect={setTab} label={t('檢視', 'View')} />

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Input panel */}
          <div className="lg:col-span-1 space-y-6">
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-4">{t('叢集參數', 'Cluster Parameters')}</h2>

              <label className="block mb-4">
                <span className="text-xs text-[color:var(--da-color-muted)]">{t('Tenant 數量', 'Number of Tenants')}</span>
                <input type="range" min={1} max={500} value={tenantCount} onChange={(e) => setTenantCount(parseInt(e.target.value))}
                  className="w-full mt-1" />
                <div className="text-right text-sm font-mono font-bold text-[color:var(--da-color-accent)]">{tenantCount}</div>
              </label>

              <label className="block mb-4">
                <span className="text-xs text-[color:var(--da-color-muted)]">{t('每 Tenant 實例數', 'Instances per Tenant')}</span>
                <input type="range" min={1} max={20} value={instancesPerTenant} onChange={(e) => setInstancesPerTenant(parseInt(e.target.value))}
                  className="w-full mt-1" />
                <div className="text-right text-sm font-mono font-bold text-[color:var(--da-color-accent)]">{instancesPerTenant}</div>
              </label>

              <label className="block mb-4">
                <span className="text-xs text-[color:var(--da-color-muted)]">{t('Scrape Interval（秒）', 'Scrape Interval (seconds)')}</span>
                <select value={scrapeInterval} onChange={(e) => setScrapeInterval(parseInt(e.target.value))}
                  className="w-full mt-1 px-3 py-2 border border-[color:var(--da-color-surface-border)] rounded-lg text-sm text-[color:var(--da-color-fg)] bg-[color:var(--da-color-surface)]">
                  <option value={10}>10s</option>
                  <option value={15}>15s ({t('預設', 'default')})</option>
                  <option value={30}>30s</option>
                  <option value={60}>60s</option>
                </select>
              </label>

              <label className="block">
                <span className="text-xs text-[color:var(--da-color-muted)]">{t('Retention（天）', 'Retention (days)')}</span>
                <input type="range" min={1} max={90} value={retentionDays} onChange={(e) => setRetentionDays(parseInt(e.target.value))}
                  className="w-full mt-1" />
                <div className="text-right text-sm font-mono font-bold text-[color:var(--da-color-accent)]">{retentionDays}d</div>
              </label>
            </div>

            {/* Rule Pack selection */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('啟用的 Rule Pack', 'Enabled Rule Packs')}</h2>
              <div className="space-y-1">
                {RULE_PACKS.map(rp => (
                  <label key={rp.id} className="flex items-center gap-2 py-1 cursor-pointer">
                    <input type="checkbox" checked={selectedPacks.has(rp.id)} onChange={() => togglePack(rp.id)}
                      className="w-3.5 h-3.5 rounded accent-[color:var(--da-color-accent)]" />
                    <span className="text-sm text-[color:var(--da-color-fg)]">{rp.label}</span>
                    <span className="text-xs text-[color:var(--da-color-muted)] ml-auto">{rp.alerts}a/{rp.recording}r</span>
                  </label>
                ))}
              </div>
              <div className="mt-3 text-xs text-[color:var(--da-color-muted)]">
                {t(`已選 ${selectedPacks.size} 個 Rule Pack`, `${selectedPacks.size} Rule Packs selected`)}
              </div>
            </div>
          </div>

          {/* Results panel */}
          {tab === 'cost' ? (
            <div className="lg:col-span-2">
              <TabPanel id="cost">
                <CostTab estimates={estimates} tenantCount={tenantCount} />
              </TabPanel>
            </div>
          ) : (
          <div className="lg:col-span-2">
          <TabPanel id="capacity">
          <div className="space-y-6">
            {/* Key metrics */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
              {[
                { label: t('時間序列', 'Time Series'), value: estimates.totalSeries.toLocaleString(), color: 'text-[color:var(--da-color-accent)]' },
                { label: t('TSDB 大小', 'TSDB Size'), value: `${estimates.tsdbGB.toFixed(1)} GB`, color: 'text-[color:var(--da-color-semantic-other)]' },
                { label: t('Exporter 記憶體', 'Exporter Memory'), value: `${Math.round(estimates.exporterMB)} MB`, color: 'text-[color:var(--da-color-success-text)]' },
                { label: t('Prom 記憶體', 'Prom Memory'), value: `${Math.round(estimates.promMemMB)} MB`, color: 'text-[color:var(--da-color-warning-text)]' },
              ].map((m, i) => (
                <div key={i} className="bg-[color:var(--da-color-surface)] rounded-xl border border-[color:var(--da-color-surface-border)] p-4 text-center">
                  <div className={`text-xl font-bold ${m.color}`}>{m.value}</div>
                  <div className="text-xs text-[color:var(--da-color-muted)] mt-1">{m.label}</div>
                </div>
              ))}
            </div>

            {/* Detailed gauges */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 space-y-5">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)]">{t('資源預估明細', 'Resource Estimation Details')}</h2>

              <GaugeBar label={t('活躍時間序列', 'Active Time Series')} value={estimates.totalSeries} max={500 * tenantCount} unit="" color="bg-blue-500" />
              <GaugeBar label={t('TSDB 磁碟（GB）', 'TSDB Disk (GB)')} value={parseFloat(estimates.tsdbGB.toFixed(1))} max={Math.max(estimates.tsdbGB * 2, 10)} unit=" GB" color="bg-purple-500" />
              <GaugeBar label={t('Exporter 記憶體（MB）', 'Exporter Memory (MB)')} value={Math.round(estimates.exporterMB)} max={512} unit=" MB" color="bg-green-500" />
              <GaugeBar label={t('Prometheus 記憶體（MB）', 'Prometheus Memory (MB)')} value={Math.round(estimates.promMemMB)} max={4096} unit=" MB" color="bg-amber-500" />
              <GaugeBar label={t('Alertmanager Routes', 'Alertmanager Routes')} value={estimates.amRoutes} max={500} unit="" color="bg-pink-500" />
              <GaugeBar label={t('Alertmanager Inhibit Rules（固定，不隨租戶數成長）', 'Alertmanager Inhibit Rules (fixed, not per tenant)')} value={estimates.amInhibits} max={10} unit="" color="bg-indigo-500" />
              <GaugeBar label={t('Config Reload 預估（ms）', 'Config Reload Estimate (ms)')} value={Math.round(estimates.reloadMs)} max={5000} unit=" ms" color="bg-teal-500" />
            </div>

            {/* Summary table */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('計算摘要', 'Calculation Summary')}</h2>
              <div className="grid grid-cols-2 gap-x-8 gap-y-2 text-sm">
                {[
                  [t('Tenants', 'Tenants'), tenantCount],
                  [t('總實例數', 'Total Instances'), estimates.totalInstances],
                  [t('Rule Pack 數', 'Rule Packs'), estimates.packs],
                  [t('Recording Rules', 'Recording Rules'), estimates.totalRecording],
                  [t('Alert Rules', 'Alert Rules'), estimates.totalAlerts],
                  [t('每日樣本數', 'Samples/day'), estimates.samplesPerDay.toLocaleString()],
                ].map(([label, val], i) => (
                  <div key={i} className="flex justify-between py-1 border-b border-[color:var(--da-color-surface-border)]">
                    <span className="text-[color:var(--da-color-muted)]">{label}</span>
                    <span className="font-mono font-bold text-[color:var(--da-color-fg)]">{val}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Recommendations */}
            <div className="bg-[color:var(--da-color-info-soft)] border border-[color:var(--da-color-info)] rounded-xl p-4 text-sm text-[color:var(--da-color-info-text)]">
              <h3 className="font-semibold mb-2">{t('建議', 'Recommendations')}</h3>
              <ul className="space-y-1 text-xs">
                {estimates.totalSeries > 100000 && <li><span aria-hidden="true">⚠</span>️ {t('時間序列超過 100K，考慮啟用 cardinality guard', 'Series > 100K — consider enabling cardinality guard')}</li>}
                {estimates.tsdbGB > 50 && <li><span aria-hidden="true">⚠</span>️ {t('TSDB > 50 GB，考慮縮短 retention 或使用遠端儲存', 'TSDB > 50 GB — consider shorter retention or remote storage')}</li>}
                {estimates.promMemMB > 2048 && <li><span aria-hidden="true">⚠</span>️ {t('Prometheus 記憶體 > 2 GB，考慮 sharding 或 federation', 'Prometheus memory > 2 GB — consider sharding or federation')}</li>}
                {estimates.reloadMs > 2000 && <li><span aria-hidden="true">⚠</span>️ {t('Reload 時間 > 2s，考慮 incremental reload', 'Reload time > 2s — consider incremental reload')}</li>}
                {estimates.totalSeries <= 100000 && estimates.tsdbGB <= 50 && estimates.promMemMB <= 2048 && (
                  <li>✅ {t('所有指標在健康範圍內', 'All metrics within healthy range')}</li>
                )}
              </ul>
            </div>
          </div>
          </TabPanel>
          </div>
          )}
        </div>
      </div>
    </div>
  );
}
