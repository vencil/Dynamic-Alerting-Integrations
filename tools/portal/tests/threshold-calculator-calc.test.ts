/**
 * threshold-calculator/calc.js — percentile → threshold suggestion engine.
 *
 * These functions were extracted from threshold-calculator.jsx (portal ROI
 * wave 6) where the suggestion math — the whole point of the tool — had 0%
 * coverage while buried in the JSX. Expected values below are hand-derived
 * from the documented heuristic (round(base×1.15)/round(base×1.4), capped at
 * 100 for a `%` unit) so the suite locks
 * behavior and catches an algorithm regression, not merely "returns a number".
 *
 * Rounding note: JS Math.round is round-half-UP (toward +∞), but IEEE-754
 * makes ×1.15 subtly non-exact. Two "looks like .5" cases are pinned to show
 * the real behavior: 50×1.15 is 57.4999… (NOT 57.5) → rounds DOWN to 57;
 * 70×1.15 lands at/above 80.5 → 81. So the effective headroom near the .5
 * boundary is float-dependent — see the wave-6 report's flagged suspicious point.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { criticalBases } from './helpers/critical-bases';
import {
  METRIC_PROFILES,
  PERCENTILES,
  suggestThreshold,
  generateYAML,
} from '../src/interactive/tools/threshold-calculator/calc.js';

describe('suggestThreshold — normal metric (mysql_connection_usage_percent)', () => {
  const p = METRIC_PROFILES.mysql_connection_usage_percent; // % of max_connections; typical p50:30 p90:50 p95:60 p99:70

  it('p50 base=30 → warning round(34.5)=35 (half-up), critical round(42)=42', () => {
    expect(suggestThreshold(p, 'p50', {})).toEqual({ warning: 35, critical: 42 });
  });
  it('p90 base=50 → warning 57 (50×1.15=57.4999… floors DOWN), critical round(70)=70', () => {
    expect(suggestThreshold(p, 'p90', {})).toEqual({ warning: 57, critical: 70 });
  });
  it('p95 base=60 → warning round(69)=69, critical round(84)=84', () => {
    expect(suggestThreshold(p, 'p95', {})).toEqual({ warning: 69, critical: 84 });
  });
  it('p99 base=70 → warning round(80.5)=81, critical round(98)=98 (half-up; still ≤ 100%)', () => {
    expect(suggestThreshold(p, 'p99', {})).toEqual({ warning: 81, critical: 98 });
  });
});

describe('suggestThreshold — normal metrics, other profiles', () => {
  it('redis_connected_clients p99 base=500 → 575 / 700', () => {
    expect(suggestThreshold(METRIC_PROFILES.redis_connected_clients, 'p99', {})).toEqual({
      warning: 575,
      critical: 700,
    });
  });
  it('kafka_consumer_lag p50 base=1000 → 1150 / 1400', () => {
    expect(suggestThreshold(METRIC_PROFILES.kafka_consumer_lag, 'p50', {})).toEqual({
      warning: 1150,
      critical: 1400,
    });
  });
  it('mysql_threads_running p50 base=25 → 29 / 35 (smallest base; warning still < critical)', () => {
    expect(suggestThreshold(METRIC_PROFILES.mysql_threads_running, 'p50', {})).toEqual({
      warning: 29,
      critical: 35,
    });
  });
});

describe('suggestThreshold — a % unit caps at 100', () => {
  it('pg_connections p99 base=80 → warning 92, critical 100 (not round(112))', () => {
    expect(suggestThreshold(METRIC_PROFILES.pg_connections, 'p99', {})).toEqual({ warning: 92, critical: 100 });
  });
  it('a custom base of 95 caps both tiers at 100', () => {
    expect(suggestThreshold(METRIC_PROFILES.mysql_connection_usage_percent, 'p99', { p99: 95 })).toEqual({
      warning: 100,
      critical: 100,
    });
  });
  it('a unit that is not a share is not capped', () => {
    const p = { unit: 'seconds', typical: { p99: 100 } } as any;
    expect(suggestThreshold(p, 'p99', {})).toEqual({ warning: 115, critical: 140 });
  });
  it('no % profile suggests more than 100 at any typical percentile', () => {
    for (const [key, m] of Object.entries(METRIC_PROFILES)) {
      if (!m.unit.startsWith('%')) continue;
      for (const pct of PERCENTILES) {
        const { warning, critical } = suggestThreshold(m, pct, {});
        expect(Math.max(warning, critical), `${key} ${pct}`).toBeLessThanOrEqual(100);
      }
    }
  });
});

describe('suggestThreshold — customValues override', () => {
  const p = METRIC_PROFILES.mysql_connection_usage_percent;

  it('customValues[percentile] overrides profile.typical for the selected percentile', () => {
    // base=40 (not typical 50) → warning round(46)=46, critical round(56)=56
    expect(suggestThreshold(p, 'p90', { p90: 40 })).toEqual({ warning: 46, critical: 56 });
  });

  it('only the SELECTED percentile custom value is read (others ignored)', () => {
    // selected p90; custom sets p50 only → base falls back to typical.p90 = 50
    expect(suggestThreshold(p, 'p90', { p50: 9999 })).toEqual({ warning: 57, critical: 70 });
  });

  it('a custom value of 0 is honored (!== undefined), NOT treated as missing', () => {
    // 0 !== undefined → base=0 → both round(0)=0. A falsy-but-defined override.
    expect(suggestThreshold(p, 'p50', { p50: 0 })).toEqual({ warning: 0, critical: 0 });
  });

  it('omitting customValues equals passing an empty object (cv = customValues || {})', () => {
    expect(suggestThreshold(p, 'p90')).toEqual(suggestThreshold(p, 'p90', {}));
    expect(suggestThreshold(p, 'p90', null)).toEqual(suggestThreshold(p, 'p90', {}));
  });
});

describe('suggestThreshold — edge cases (documents current, unguarded behavior)', () => {
  const p = METRIC_PROFILES.mysql_connection_usage_percent;

  it('unknown percentile → base undefined → NaN thresholds (no guard)', () => {
    const r = suggestThreshold(p, 'p999', {});
    expect(Number.isNaN(r.warning)).toBe(true);
    expect(Number.isNaN(r.critical)).toBe(true);
  });

  it('missing profile throws (reads profile.typical unguarded)', () => {
    expect(() => suggestThreshold(undefined, 'p90', {})).toThrow();
  });
});

describe('generateYAML', () => {
  it('emits only the two header lines for an empty basket', () => {
    expect(generateYAML([])).toBe('tenants:\n  my-app:');
  });

  it('emits <metric> + <metric>_critical as quoted strings for one selection', () => {
    const yaml = generateYAML([{ metric: 'mysql_connection_usage_percent', warning: 57, critical: 70 }]);
    expect(yaml).toBe(
      [
        'tenants:',
        '  my-app:',
        '    mysql_connection_usage_percent: "57"',
        '    mysql_connection_usage_percent_critical: "70"',
      ].join('\n'),
    );
  });

  it('preserves selection order and 2 lines per metric; label is not emitted', () => {
    const yaml = generateYAML([
      { metric: 'mysql_threads_running', label: 'MySQL CPU', warning: 69, critical: 84 },
      { metric: 'redis_connected_clients', label: 'Redis Clients', warning: 92, critical: 112 },
    ]);
    const lines = yaml.split('\n');
    expect(lines).toEqual([
      'tenants:',
      '  my-app:',
      '    mysql_threads_running: "69"',
      '    mysql_threads_running_critical: "84"',
      '    redis_connected_clients: "92"',
      '    redis_connected_clients_critical: "112"',
    ]);
    expect(yaml).not.toContain('MySQL CPU'); // label field ignored
    expect(lines.length).toBe(2 + 2 * 2);
  });

  it('round-trips suggestThreshold output into the YAML values', () => {
    const p = METRIC_PROFILES.mysql_connection_usage_percent;
    const { warning, critical } = suggestThreshold(p, 'p90', {}); // 57 / 70
    const yaml = generateYAML([{ metric: 'mysql_connection_usage_percent', warning, critical }]);
    expect(yaml).toContain('mysql_connection_usage_percent: "57"');
    expect(yaml).toContain('mysql_connection_usage_percent_critical: "70"');
  });
});

describe('METRIC_PROFILES — data integrity', () => {
  const entries = Object.entries(METRIC_PROFILES);

  it('PERCENTILES is the p50<p90<p95<p99 render order', () => {
    expect(PERCENTILES).toEqual(['p50', 'p90', 'p95', 'p99']);
  });

  it('every profile has label / unit / desc / typical with all 6 numeric keys', () => {
    for (const [key, m] of entries) {
      expect(typeof m.label, key).toBe('string');
      expect(typeof m.unit, key).toBe('string');
      expect(typeof m.desc, key).toBe('string');
      for (const field of ['min', 'max', ...PERCENTILES]) {
        expect(typeof m.typical[field], `${key}.${field}`).toBe('number');
      }
    }
  });

  it('percentiles are strictly monotonic p50 < p90 < p95 < p99', () => {
    for (const [key, m] of entries) {
      const { p50, p90, p95, p99 } = m.typical;
      expect(p50 < p90, `${key} p50<p90`).toBe(true);
      expect(p90 < p95, `${key} p90<p95`).toBe(true);
      expect(p95 < p99, `${key} p95<p99`).toBe(true);
    }
  });

  it('min <= p50 and p99 <= max and min < max for every profile', () => {
    for (const [key, m] of entries) {
      const { min, max, p50, p99 } = m.typical;
      expect(min <= p50, `${key} min<=p50`).toBe(true);
      expect(p99 <= max, `${key} p99<=max`).toBe(true);
      expect(min < max, `${key} min<max`).toBe(true);
    }
  });

  it('carries no inverted flag (no profile is a lower bound)', () => {
    for (const [key, m] of entries) expect((m as any).inverted, key).toBeUndefined();
  });
});

describe('suggestThreshold — structural invariant across all real profiles', () => {
  it('warning < critical at every typical percentile', () => {
    for (const [key, m] of Object.entries(METRIC_PROFILES)) {
      for (const pct of PERCENTILES) {
        const { warning, critical } = suggestThreshold(m, pct, {});
        expect(Number.isFinite(warning), `${key} ${pct} warning finite`).toBe(true);
        expect(Number.isFinite(critical), `${key} ${pct} critical finite`).toBe(true);
        expect(warning < critical, `${key} ${pct} warning<critical`).toBe(true);
      }
    }
  });
});

/*
 * The YAML the calculator hands out is pasted into conf.d, so every key it
 * writes must be one the platform reads. Base keys: platform-data.json's
 * rule-pack defaults plus declaredKeys (what the portal already ships).
 * `<key>_critical`: platform-data carries no critical tier, so it is read
 * from rule-packs/threshold-registry.yaml (the threshold contract SoT): a
 * `<base>_critical` key in its base's pack (the rule the reader derives
 * `critical_of` by; the file does not carry it).
 */
describe('METRIC_PROFILES — only real threshold keys', () => {
  const __dirname = dirname(fileURLToPath(import.meta.url));
  const repo = resolve(__dirname, '../../..');
  const pd = JSON.parse(readFileSync(resolve(repo, 'docs/assets/platform-data.json'), 'utf8'));
  const baseKeys = new Set<string>([
    ...Object.values(pd.rulePacks as Record<string, any>).flatMap((p) => Object.keys(p.defaults || {})),
    ...Object.values(pd.declaredKeys as Record<string, Array<{ key: string }>>).flat().map((r) => r.key),
  ]);
  const registry = readFileSync(resolve(repo, 'rule-packs/threshold-registry.yaml'), 'utf8');
  const criticalOf = criticalBases(registry);

  it('readers found the data', () => {
    expect(baseKeys.size).toBeGreaterThan(20);
    expect(baseKeys.has('pg_connections')).toBe(true);
    expect(criticalOf.has('pg_connections')).toBe(true);
  });

  it('every profile key is a platform threshold key', () => {
    expect(Object.keys(METRIC_PROFILES).filter((k) => !baseKeys.has(k))).toEqual([]);
  });

  it('every profile key has a <key>_critical tier, so the emitted _critical line is real too', () => {
    expect(Object.keys(METRIC_PROFILES).filter((k) => !criticalOf.has(k))).toEqual([]);
  });
});
