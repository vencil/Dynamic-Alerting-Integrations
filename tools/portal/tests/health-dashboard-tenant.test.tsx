/**
 * Health Dashboard tenant view (#4783): the simulated tenants may invent their
 * readings, not the platform. Every gauge's key and threshold must be the
 * platform's own (docs/assets/platform-data.json), and every alert name one a
 * shipped Rule Pack defines — the copy this replaced showed keys that do not
 * exist (pg_cache_hit_ratio, redis_evictions) and a MariaDB connection
 * threshold of 70 against the platform's 80.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { TENANT_HEALTH, tenantGauges } from '../src/interactive/tools/health-dashboard/fixtures/tenants.js';
import HealthDashboard from '../src/interactive/tools/health-dashboard.jsx';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(__dirname, '../../../');
const read = (rel: string) => readFileSync(resolve(REPO, rel), 'utf8');
const PLATFORM = JSON.parse(read('docs/assets/platform-data.json'));

// threshold value the platform gives (defaults) or references (declared) for a key
function platformValue(pack: string, key: string) {
  const d = PLATFORM.rulePacks[pack]?.defaults?.[key];
  if (d) return { value: d.value, declared: false };
  const row = (PLATFORM.declaredKeys?.[pack] || []).find((r: { key: string }) => r.key === key);
  return row ? { value: row.value, declared: true } : undefined;
}

const tenants = Object.values(TENANT_HEALTH) as Array<{
  name: string; pack: string; alerts: Array<{ name: string }>;
}>;

describe('Health Dashboard tenant fixture', () => {
  it.each(tenants.map((t) => [t.name, t]))('%s: every gauge is a platform key at the platform value', (_n, tenant) => {
    const gauges = tenantGauges(tenant);
    expect(gauges.length).toBeGreaterThan(0);
    for (const g of gauges) {
      const expected = platformValue(tenant.pack, g.key);
      expect(expected, `${tenant.pack}.${g.key} is not a platform key`).toBeDefined();
      expect(g.threshold).toBe(expected!.value);
      expect(g.declared).toBe(expected!.declared);
    }
  });

  it('MariaDB connection usage uses the platform default of 80, not 70', () => {
    const g = tenantGauges(TENANT_HEALTH['db-a']).find((x) => x.key === 'mysql_connection_usage_percent');
    expect(g?.threshold).toBe(80);
  });

  it.each(tenants.map((t) => [t.name, t]))('%s: every alert is defined by its Rule Pack', (_n, tenant) => {
    const pack = read(`rule-packs/rule-pack-${tenant.pack}.yaml`);
    for (const a of tenant.alerts) {
      expect(pack, `${a.name} not in rule-pack-${tenant.pack}.yaml`).toMatch(new RegExp(`alert: ${a.name}\\s`));
    }
  });
});

describe('HealthDashboard', () => {
  it('opens on the tenant view and shows the platform threshold', () => {
    render(<HealthDashboard />);
    expect(screen.getByRole('tab', { name: 'Tenant view' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('mysql_connection_usage_percent')).toBeInTheDocument();
    expect(screen.getByText('52% / 80%')).toBeInTheDocument();
  });
});
