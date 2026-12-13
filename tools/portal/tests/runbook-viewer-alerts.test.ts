/**
 * runbook-viewer — each runbook names an alert a reader will search for in
 * Alertmanager. Six of them named alerts no rule pack fires
 * (MariaDBConnectionsHigh, RedisMemoryUsageHigh, a `node` pack that does not
 * exist, …). This pins every runbook to a real alert: `alert` must be an
 * alert of rule-packs/rule-pack-<pack>.yaml, with that `severity` label.
 */
import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import yaml from 'js-yaml';
import { RUNBOOKS } from '../src/interactive/tools/runbook-viewer.jsx';

const __dirname = dirname(fileURLToPath(import.meta.url));
const RULE_PACKS = resolve(__dirname, '../../../rule-packs');

/** alert name → severity label, for every alert rule in one pack file. */
function packAlerts(pack: string): Map<string, string> | null {
  const file = resolve(RULE_PACKS, `rule-pack-${pack}.yaml`);
  if (!existsSync(file)) return null;
  const out = new Map<string, string>();
  const walk = (x: unknown): void => {
    if (Array.isArray(x)) x.forEach(walk);
    else if (x && typeof x === 'object') {
      const o = x as Record<string, any>;
      if (typeof o.alert === 'string') out.set(o.alert, o.labels?.severity);
      Object.values(o).forEach(walk);
    }
  };
  // A pack file may carry several YAML documents.
  yaml.loadAll(readFileSync(file, 'utf8'), walk);
  return out;
}

describe('runbook-viewer RUNBOOKS name real alerts', () => {
  it('has runbooks to check', () => {
    expect(RUNBOOKS.length).toBeGreaterThan(0);
  });

  it('reads a pack file (guard the reader)', () => {
    const m = packAlerts('mariadb');
    expect(m?.get('MariaDBHighConnections')).toBe('warning');
  });

  it.each(RUNBOOKS.map((r: any) => [r.alert, r.pack, r.severity]))(
    '%s is an alert of the %s pack at severity %s',
    (alert, pack, severity) => {
      const alerts = packAlerts(pack as string);
      expect(alerts, `rule-pack-${pack}.yaml`).not.toBeNull();
      expect(alerts!.has(alert as string), `${alert} in rule-pack-${pack}.yaml`).toBe(true);
      expect(alerts!.get(alert as string)).toBe(severity);
    },
  );
});
