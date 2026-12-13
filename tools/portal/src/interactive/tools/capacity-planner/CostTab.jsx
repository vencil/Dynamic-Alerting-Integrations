import React, { useState, useMemo } from 'react';
import { computeCostEstimates, PRICING } from './cost.js';

const t = window.__t || ((zh, en) => en);

const HA_REPLICAS = [1, 2, 3];
const MODES = [
  { id: 'configmap', label: 'ConfigMap' },
  { id: 'operator', label: 'Operator' },
];

const card = 'bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-card-border)] p-6';
const cell = 'py-2 px-3 text-sm text-[color:var(--da-color-fg)]';
const num = `${cell} font-mono text-right`;

function Choice({ legend, name, options, value, onChange }) {
  return (
    <fieldset className="mb-4">
      <legend className="text-xs text-[color:var(--da-color-muted)] mb-2">{legend}</legend>
      <div className="flex gap-4 flex-wrap">
        {options.map((o) => (
          <label key={o.id} className="flex items-center gap-2 text-sm text-[color:var(--da-color-fg)] cursor-pointer">
            <input type="radio" name={name} checked={value === o.id} onChange={() => onChange(o.id)}
              className="accent-[color:var(--da-color-accent)]" />
            {o.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

const gb = (mb) => `${(mb / 1024).toFixed(2)} GB`;
const cores = (c) => `${c.toFixed(2)} cores`;
const usd = (v) => `$${v.toFixed(2)}`;

/**
 * The cost view of the capacity planner: prices the estimates the sizing
 * model produced for the inputs on the left (tenants, instances, packs, scrape
 * interval, retention), so capacity and cost can never disagree.
 */
function CostTab({ estimates, tenantCount }) {
  const [replicas, setReplicas] = useState(2);
  const [mode, setMode] = useState('configmap');

  const result = useMemo(() => computeCostEstimates(estimates, { tenantCount, replicas, mode }),
    [estimates, tenantCount, replicas, mode]);
  const other = mode === 'configmap' ? 'operator' : 'configmap';
  const alt = useMemo(() => computeCostEstimates(estimates, { tenantCount, replicas, mode: other }),
    [estimates, tenantCount, replicas, other]);

  const { components, summary, costs } = result;
  const rows = [
    [`threshold-exporter (×${replicas})`, components.exporter],
    [`Prometheus (×${replicas})`, components.prometheus],
    [`Alertmanager (×${replicas})`, components.alertmanager],
  ];
  if (mode === 'operator') rows.push(['Prometheus Operator', components.operator]);

  return (
    <div className="space-y-6">
      <div className={card}>
        <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-4">{t('部署配置', 'Deployment')}</h2>
        <Choice legend={t('HA 副本數', 'HA replicas')} name="cost-replicas" value={replicas} onChange={setReplicas}
          options={HA_REPLICAS.map((r) => ({ id: r, label: `${r}×` }))} />
        <Choice legend={t('部署模式', 'Deployment mode')} name="cost-mode" value={mode} onChange={setMode} options={MODES} />
      </div>

      <div className={card}>
        <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('資源概觀', 'Resource summary')}</h2>
        <table className="w-full">
          <thead>
            <tr className="border-b border-[color:var(--da-color-surface-border)] text-xs text-[color:var(--da-color-muted)]">
              <th className="text-left py-2 px-3">{t('元件', 'Component')}</th>
              <th className="text-right py-2 px-3">CPU</th>
              <th className="text-right py-2 px-3">{t('記憶體', 'Memory')}</th>
              <th className="text-right py-2 px-3">{t('儲存', 'Storage')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, c]) => (
              <tr key={label} className="border-b border-[color:var(--da-color-surface-border)]">
                <td className={cell}>{label}</td>
                <td className={num}>{cores(c.cpuCores)}</td>
                <td className={num}>{gb(c.memoryMB)}</td>
                <td className={num}>{c.storageGB ? `${c.storageGB.toFixed(2)} GB` : '—'}</td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className={cell}>{t('合計', 'Total')}</td>
              <td className={num}>{cores(summary.totalCpuCores)}</td>
              <td className={num}>{gb(summary.totalMemoryMB)}</td>
              <td className={num}>{`${summary.storageGB.toFixed(2)} GB`}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4" role="region" aria-live="polite"
        aria-label={t('月度費用估算', 'Estimated monthly cost')}>
        <div className={`${card} text-center`}>
          <div className="text-2xl font-bold text-[color:var(--da-color-success-text)]" data-testid="cost-total">{usd(costs.totalMonthlyCost)}</div>
          <div className="text-xs text-[color:var(--da-color-muted)] mt-1">
            {t('每月（CPU＋記憶體）', 'per month (CPU + memory)')}
          </div>
        </div>
        <div className={`${card} text-center`}>
          <div className="text-xl font-bold text-[color:var(--da-color-fg)]">{usd(alt.costs.totalMonthlyCost)}</div>
          <div className="text-xs text-[color:var(--da-color-muted)] mt-1">
            {t(`改用 ${other === 'operator' ? 'Operator' : 'ConfigMap'} 模式`, `with ${other === 'operator' ? 'Operator' : 'ConfigMap'} mode`)}
          </div>
        </div>
        <div className={`${card} text-center`}>
          <div className="text-xl font-bold text-[color:var(--da-color-fg)]">
            {`CPU ${usd(costs.cpuCost)} · ${t('記憶體', 'Memory')} ${usd(costs.memoryCost)}`}
          </div>
          <div className="text-xs text-[color:var(--da-color-muted)] mt-1">{t('拆分', 'Breakdown')}</div>
        </div>
      </div>

      <details className={card}>
        <summary className="text-sm font-semibold text-[color:var(--da-color-fg)] cursor-pointer">
          {t('計算方法與假設', 'Method and assumptions')}
        </summary>
        <ul className="mt-3 space-y-2 text-xs text-[color:var(--da-color-muted)]">
          <li>{t('exporter 與 Prometheus 的記憶體、TSDB 大小取自「容量」分頁的同一套估算，乘以 HA 副本數（每個副本各自抓取、各有一份 TSDB）。',
            'Exporter and Prometheus memory and TSDB size come from the same estimate as the Capacity tab, times the HA replica count (each replica scrapes everything and keeps its own TSDB).')}</li>
          <li>{t('CPU（每副本）：exporter 0.1 cores＋每租戶 0.01；Prometheus 0.25；Alertmanager 0.05。Alertmanager 記憶體 64MB＋每 100 租戶 1MB。Operator 模式另加一份 128MB／0.1 cores。',
            'CPU per replica: exporter 0.1 cores + 0.01 per tenant; Prometheus 0.25; Alertmanager 0.05. Alertmanager memory 64MB + 1MB per 100 tenants. Operator mode adds one 128MB / 0.1-core instance.')}</li>
          <li>{t(`單價（AWS 預設）：$${PRICING.cpuPerHour}／core·小時、$${PRICING.memoryPerGBHour}／GB·小時，每月 730 小時。儲存只列出、不計價（取決於 storage class）。`,
            `Prices (AWS defaults): $${PRICING.cpuPerHour} per core-hour, $${PRICING.memoryPerGBHour} per GB-hour, 730 hours a month. Storage is shown, not priced (it depends on the storage class).`)}</li>
        </ul>
      </details>
    </div>
  );
}

export { CostTab };
