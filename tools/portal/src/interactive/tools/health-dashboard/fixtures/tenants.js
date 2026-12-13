---
title: "Health Dashboard — tenant view fixture"
purpose: |
  Simulated tenants for the Health Dashboard's tenant view. Only the CURRENT
  readings are made up; every gauge's threshold key, value and unit is read
  from the platform's own catalog (getPackThresholds over platform-data.json),
  and every alert name is one a shipped Rule Pack defines. An earlier copy
  typed its own keys and thresholds (pg_cache_hit_ratio, redis_evictions, a
  MariaDB connection threshold of 70 against the platform's 80), so the demo
  taught values the platform does not have.

  Public API:
    TENANT_HEALTH        { [tenantId]: tenant } — `pack` names the Rule Pack
                         whose thresholds the gauges read; `current` holds a
                         reading per threshold key, in that key's unit
    tenantGauges(tenant) [{ key, current, threshold, unit, declared }] —
                         `declared` marks a key the platform recognises but
                         gives no value (the number is a reference a tenant
                         must set themselves)
---

import { getPackThresholds } from '../../_common/data/rule-packs.js';

const GiB = 1024 * 1024 * 1024;

const TENANT_HEALTH = {
  'db-a': {
    name: 'db-a',
    mode: 'normal',
    pack: 'mariadb',
    rulePacks: ['mariadb', 'kubernetes'],
    routing: { type: 'webhook', target: 'https://webhook.example.com/alerts' },
    current: {
      mysql_connection_usage_percent: 52,
      mysql_replication_lag: 2,
      mysql_threads_running: 18,
    },
    alerts: [
      { name: 'MariaDBHighConnections', state: 'ok', severity: 'warning' },
      { name: 'MariaDBHighConnectionsCritical', state: 'ok', severity: 'critical' },
      { name: 'MariaDBReplicationLag', state: 'ok', severity: 'warning' },
      { name: 'MariaDBHighThreadsRunning', state: 'ok', severity: 'warning' },
    ],
    maintenanceExpires: null,
  },
  'db-b': {
    name: 'db-b',
    mode: 'normal',
    pack: 'postgresql',
    rulePacks: ['postgresql', 'kubernetes'],
    routing: { type: 'slack', target: '#db-b-alerts' },
    current: {
      pg_connections: 84,
      pg_replication_lag: 4,
    },
    alerts: [
      { name: 'PostgreSQLHighConnections', state: 'firing', severity: 'warning', since: '8m ago', value: '84% > 80%' },
      { name: 'PostgreSQLHighConnectionsCritical', state: 'ok', severity: 'critical' },
      { name: 'PostgreSQLHighReplicationLag', state: 'ok', severity: 'warning' },
    ],
    maintenanceExpires: null,
  },
  'cache': {
    name: 'cache',
    mode: 'maintenance',
    pack: 'redis',
    rulePacks: ['redis', 'kubernetes'],
    routing: { type: 'email', target: 'ops@example.com' },
    current: {
      redis_memory_used_bytes: 3.8 * GiB,
      redis_connected_clients: 120,
      redis_evicted_keys_rate: 140,
    },
    alerts: [
      { name: 'RedisHighMemory', state: 'suppressed', severity: 'warning', reason: 'Maintenance mode' },
      { name: 'RedisHighKeyEvictions', state: 'suppressed', severity: 'warning', reason: 'Maintenance mode' },
      { name: 'RedisHighConnections', state: 'ok', severity: 'warning' },
    ],
    maintenanceExpires: '2026-03-20T06:00:00Z',
  },
};

function tenantGauges(tenant) {
  const thresholds = getPackThresholds(tenant.pack);
  return Object.entries(tenant.current).map(([key, current]) => {
    const meta = thresholds[key];
    return {
      key,
      current,
      threshold: meta ? meta.value : undefined,
      unit: meta ? meta.unit : '',
      declared: !!(meta && meta.declared),
    };
  });
}

export { TENANT_HEALTH, tenantGauges };
