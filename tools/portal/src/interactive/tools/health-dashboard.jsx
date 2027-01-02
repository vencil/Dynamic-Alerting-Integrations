---
title: "Health Dashboard"
lang: en
---

import React, { useState, useEffect } from 'react';
import { severityBadgeClass } from './_common/format/severity.js';
import { TabBar, TabPanel, useTabParam } from './_common/components/TabBar.jsx';
import { TENANT_HEALTH, tenantGauges } from './health-dashboard/fixtures/tenants.js';
import { PlatformTab } from './health-dashboard/PlatformTab.jsx';

const t = window.__t || ((zh, en) => en);

// A reading in its threshold key's catalog unit, shortened for a gauge label.
function formatReading(value, unit) {
  if (unit.startsWith('bytes')) return (value / (1024 * 1024 * 1024)).toFixed(1) + ' GB';
  if (unit.startsWith('%')) return value + '%';
  if (unit === 'seconds') return value + 's';
  return value + ' ' + unit;
}

function GaugeBar({ label, current, threshold, unit, declared }) {
  const pct = Math.min((current / threshold) * 100, 100);
  const danger = current >= threshold;
  const warn = current > threshold * 0.75;
  const color = danger ? 'bg-[color:var(--da-color-error)]' : warn ? 'bg-[color:var(--da-color-warning)]' : 'bg-[color:var(--da-color-success)]';

  const barStyle = { width: Math.min(pct, 100) + '%' };
  return (
    <div className="mb-3">
      <div className="flex justify-between text-xs mb-1">
        <span className="text-[color:var(--da-color-muted)] font-medium">
          {label}
          {declared && (
            <span className="ml-1 text-[color:var(--da-color-muted)]" title={t('平台只宣告此鍵、不給值；這是參考值，租戶須自行設定', 'The platform declares this key without a value; this is a reference a tenant sets themselves')}>
              {t('（參考值）', '(reference)')}
            </span>
          )}
        </span>
        <span className="font-mono text-[color:var(--da-color-muted)]">{formatReading(current, unit)} / {formatReading(threshold, unit)}</span>
      </div>
      <div className="h-2.5 bg-[color:var(--da-color-surface-hover)] rounded-full overflow-hidden">
        <div className={'h-full ' + color + ' rounded-full transition-all'} style={barStyle}></div>
      </div>
    </div>
  );
}

function Countdown({ expiresISO }) {
  const [remaining, setRemaining] = useState('');
  useEffect(() => {
    function update() {
      const diff = new Date(expiresISO) - new Date();
      if (diff <= 0) { setRemaining('Expired'); return; }
      const d = Math.floor(diff / 86400000);
      const h = Math.floor((diff % 86400000) / 3600000);
      const m = Math.floor((diff % 3600000) / 60000);
      setRemaining(`${d}d ${h}h ${m}m`);
    }
    update();
    const id = setInterval(update, 60000);
    return () => clearInterval(id);
  }, [expiresISO]);
  return <span className="font-mono text-sm font-semibold text-[color:var(--da-color-warning-text)]">{remaining}</span>;
}

function TenantTab() {
  const [selectedTenant, setSelectedTenant] = useState('db-a');
  const tenant = TENANT_HEALTH[selectedTenant];

  const firingCount = tenant.alerts.filter(a => a.state === 'firing').length;
  const suppressedCount = tenant.alerts.filter(a => a.state === 'suppressed').length;
  const okCount = tenant.alerts.filter(a => a.state === 'ok').length;

  const modeColors = { normal: 'bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)]', maintenance: 'bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]', silent: 'bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-tag-fg)]' };

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-5xl mx-auto">
        <div className="mb-6">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('租戶健康儀表板', 'Tenant Health Dashboard')}</h1>
          <p className="text-[color:var(--da-color-muted)]">{t('模擬即時健康視圖（展示用途）', 'Simulated real-time health view (demo purposes)')}</p>
        </div>

        {/* Tenant Selector */}
        <div className="flex gap-2 mb-6">
          {Object.keys(TENANT_HEALTH).map(key => (
            <button
              key={key}
              onClick={() => setSelectedTenant(key)}
              className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
                selectedTenant === key ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)]' : 'bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)]'
              }`}
            >
              {key}
              {TENANT_HEALTH[key].alerts.some(a => a.state === 'firing') && (
                <span className="ml-1.5 inline-block w-2 h-2 bg-[color:var(--da-color-error)] border border-[color:var(--da-color-card-bg)] rounded-full">
                  <span className="sr-only">{t('有告警觸發中', 'alerts firing')}</span>
                </span>
              )}
            </button>
          ))}
        </div>

        {/* Status Bar */}
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 mb-6">
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-surface-border)] p-4">
            <div className="text-xs text-[color:var(--da-color-muted)] mb-1">{t('模式', 'Mode')}</div>
            <span className={`text-sm font-semibold px-2 py-0.5 rounded ${modeColors[tenant.mode]}`}>{tenant.mode}</span>
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-surface-border)] p-4">
            <div className="text-xs text-[color:var(--da-color-muted)] mb-1">Rule Packs</div>
            <div className="text-sm font-semibold text-[color:var(--da-color-fg)]">{tenant.rulePacks.join(', ')}</div>
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-surface-border)] p-4">
            <div className="text-xs text-[color:var(--da-color-muted)] mb-1">{t('路由', 'Routing')}</div>
            <div className="text-sm font-semibold text-[color:var(--da-color-fg)]">{tenant.routing.type}</div>
            <div className="text-xs text-[color:var(--da-color-muted)] truncate">{tenant.routing.target}</div>
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-surface-border)] p-4">
            <div className="text-xs text-[color:var(--da-color-muted)] mb-1">{t('告警', 'Alerts')}</div>
            <div className="flex gap-2">
              <span className="text-[color:var(--da-color-error-text)] font-bold">{firingCount}</span>
              <span className="text-[color:var(--da-color-muted)]">/</span>
              <span className="text-[color:var(--da-color-semantic-other)] font-bold">{suppressedCount}</span>
              <span className="text-[color:var(--da-color-muted)]">/</span>
              <span className="text-[color:var(--da-color-success)] font-bold">{okCount}</span>
            </div>
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-surface-border)] p-4">
            <div className="text-xs text-[color:var(--da-color-muted)] mb-1">{t('維護到期', 'Maintenance')}</div>
            {tenant.maintenanceExpires ? (
              <Countdown expiresISO={tenant.maintenanceExpires} />
            ) : (
              <span className="text-sm text-[color:var(--da-color-muted)]">—</span>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Threshold Gauges */}
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-4">{t('閾值儀表', 'Threshold Gauges')}</h3>
            {tenantGauges(tenant).map((g) => (
              <GaugeBar key={g.key} label={g.key} current={g.current} threshold={g.threshold} unit={g.unit} declared={g.declared} />
            ))}
          </div>

          {/* Alert Status */}
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-4">{t('告警狀態', 'Alert Status')}</h3>
            <div className="space-y-2">
              {tenant.alerts.map(a => {
                const stateStyles = {
                  ok: 'border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]',
                  firing: 'border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]',
                  suppressed: 'border-[color:var(--da-color-semantic-other)] bg-[color:var(--da-color-surface-hover)]',
                };
                const stateIcons = { ok: '🟢', firing: '🔴', suppressed: '🟣' };
                return (
                  <div key={a.name} className={`p-3 rounded-lg border ${stateStyles[a.state]}`}>
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span>{stateIcons[a.state]}</span>
                        <span className="font-mono text-sm font-medium text-[color:var(--da-color-fg)]">{a.name}</span>
                      </div>
                      <span className={`text-xs font-semibold px-1.5 py-0.5 rounded ${
                        severityBadgeClass(a.severity)
                      }`}>{a.severity}</span>
                    </div>
                    {a.state === 'firing' && (
                      <div className="text-xs text-[color:var(--da-color-error-text)] mt-1">{t('已觸發', 'Firing')} {a.since} — {a.value}</div>
                    )}
                    {a.state === 'suppressed' && (
                      <div className="text-xs text-[color:var(--da-color-semantic-other)] mt-1">{a.reason}</div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

// Two views of one simulated platform: a single tenant's thresholds and
// alerts, and the platform-wide component / tenant / Rule Pack overview (the
// former platform-health page; its old key is an alias of ?tab=platform in
// jsx-loader).
const TABS = [
  { id: 'tenant', label: t('租戶檢視', 'Tenant view') },
  { id: 'platform', label: t('平台檢視', 'Platform view') },
];

export default function HealthDashboard() {
  const [tab, setTab] = useTabParam(TABS.map((x) => x.id), 'tenant');
  return (
    <div>
      <TabBar tabs={TABS} active={tab} onSelect={setTab} label={t('檢視', 'View')} />
      <TabPanel id={tab}>
        {tab === 'platform' ? <PlatformTab /> : <TenantTab />}
      </TabPanel>
    </div>
  );
}
