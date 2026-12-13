---
title: "Tenant Manager — StatsBar"
purpose: |
  Counts over every loaded tenant: the total, one card per environment and
  per mode present, and the rows whose config file is unusable (#2068).
  A degraded row's environment / mode are placeholders, so it is counted
  on its own, not in those cards.

  Every card has a label. A value the data does not hold (no environment
  in the tenant's config; a mode tenant-api could not derive, or the
  offline copy, which holds none) is never shown as "unknown": when no
  tenant has it the card shows "—" and says why, otherwise the tenants
  without it get their own labelled card.
---

import { useMemo } from 'react';
import { styles } from '../styles.js';

const t = window.__t || ((zh, en) => en);
const errorValue = { ...styles.statValue, color: 'var(--da-color-error-text)' };
const noteStyle = { ...styles.statLabel, fontWeight: 'var(--da-font-weight-normal)', marginTop: 'var(--da-space-1)' };

const MODE_LABELS = {
  normal: () => t('正常模式', 'Normal mode'),
  silent: () => t('靜默模式', 'Silent mode'),
  maintenance: () => t('維護模式', 'Maintenance mode'),
};

// environment '' (offline copy) and 'unknown' (the API row's placeholder) both mean "not set".
const hasEnv = (env) => Boolean(env) && env !== 'unknown';

function countTenants(tenants) {
  const envCounts = {};
  const modeCounts = {};
  let noEnv = 0;
  let noMode = 0;
  let configErrorCount = 0;
  for (const tenant of Object.values(tenants)) {
    if (tenant.config_error) {
      configErrorCount += 1;
      continue;
    }
    if (hasEnv(tenant.environment)) envCounts[tenant.environment] = (envCounts[tenant.environment] || 0) + 1;
    else noEnv += 1;
    if (MODE_LABELS[tenant.operational_mode]) modeCounts[tenant.operational_mode] = (modeCounts[tenant.operational_mode] || 0) + 1;
    else noMode += 1;
  }
  return { total: Object.keys(tenants).length, envCounts, modeCounts, noEnv, noMode, configErrorCount };
}

function StatCard({ value, label, note, valueStyle = styles.statValue }) {
  return (
    <div style={styles.statCard} data-testid="stat-card">
      <div style={valueStyle}>{value}</div>
      <div style={styles.statLabel}>{label}</div>
      {note && <div style={noteStyle}>{note}</div>}
    </div>
  );
}

function modeReason(dataSource) {
  return dataSource === 'api'
    ? t('tenant-api 讀不到這些租戶的設定，無法推算模式。', 'tenant-api could not read their config, so their mode was not derived.')
    : t('離線資料不含運作模式；連上 tenant-api 後才會依設定推算。', 'The offline copy holds no mode; it is derived from config once tenant-api answers.');
}
const envReason = () => t('租戶設定沒有 environment 欄位。', 'Their config sets no environment.');

function StatsBar({ tenants, dataSource }) {
  const stats = useMemo(() => countTenants(tenants), [tenants]);
  const readable = stats.total - stats.configErrorCount;
  const envCards = Object.entries(stats.envCounts);
  const modeCards = Object.entries(stats.modeCounts);
  return (
    <div style={styles.statsBar}>
      <StatCard value={stats.total} label={t('總租戶數', 'Total Tenants')} />
      {envCards.map(([env, count]) => (
        <StatCard key={`env-${env}`} value={count} label={t(`${env} 環境`, `${env} environment`)} />
      ))}
      {readable > 0 && stats.noEnv > 0 && (envCards.length === 0
        ? <StatCard value="—" label={t('環境', 'Environment')} note={envReason()} />
        : <StatCard value={stats.noEnv} label={t('未設定環境', 'No environment set')} note={envReason()} />)}
      {modeCards.map(([mode, count]) => (
        <StatCard key={`mode-${mode}`} value={count} label={MODE_LABELS[mode]()} />
      ))}
      {readable > 0 && stats.noMode > 0 && (modeCards.length === 0
        ? <StatCard value="—" label={t('運作模式', 'Mode')} note={modeReason(dataSource)} />
        : <StatCard value={stats.noMode} label={t('模式未推算', 'Mode not derived')} note={modeReason(dataSource)} />)}
      {stats.configErrorCount > 0 && (
        <StatCard value={stats.configErrorCount} label={t('設定錯誤', 'Config errors')} valueStyle={errorValue} />
      )}
    </div>
  );
}

export { StatsBar };
