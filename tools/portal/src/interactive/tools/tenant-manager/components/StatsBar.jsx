---
title: "Tenant Manager — StatsBar"
purpose: |
  Counts over every loaded tenant: the total, one card per environment and
  per mode present, and the rows whose config file is unusable (#2068).
  A degraded row's environment / mode are placeholders, so it is counted
  on its own, not in those cards.
---

import { useMemo } from 'react';
import { styles } from '../styles.js';

const t = window.__t || ((zh, en) => en);
const errorValue = { ...styles.statValue, color: 'var(--da-color-error-text)' };

function countTenants(tenants) {
  const envCounts = {};
  const modeCounts = {};
  let configErrorCount = 0;
  for (const tenant of Object.values(tenants)) {
    if (tenant.config_error) {
      configErrorCount += 1;
      continue;
    }
    envCounts[tenant.environment] = (envCounts[tenant.environment] || 0) + 1;
    modeCounts[tenant.operational_mode] = (modeCounts[tenant.operational_mode] || 0) + 1;
  }
  return { total: Object.keys(tenants).length, envCounts, modeCounts, configErrorCount };
}

function StatCard({ value, label, valueStyle = styles.statValue }) {
  return (
    <div style={styles.statCard}>
      <div style={valueStyle}>{value}</div>
      <div style={styles.statLabel}>{label}</div>
    </div>
  );
}

function StatsBar({ tenants }) {
  const stats = useMemo(() => countTenants(tenants), [tenants]);
  return (
    <div style={styles.statsBar}>
      <StatCard value={stats.total} label={t('總租戶數', 'Total Tenants')} />
      {Object.entries(stats.envCounts).map(([env, count]) => <StatCard key={`env-${env}`} value={count} label={env} />)}
      {Object.entries(stats.modeCounts).map(([mode, count]) => <StatCard key={`mode-${mode}`} value={count} label={mode} />)}
      {stats.configErrorCount > 0 && (
        <StatCard value={stats.configErrorCount} label={t('設定錯誤', 'Config errors')} valueStyle={errorValue} />
      )}
    </div>
  );
}

export { StatsBar };
