/**
 * Drift gate for the catalogs derived from platform data
 * (_common/data/pack-catalog.js, _common/data/threshold-catalog.js).
 *
 * Both resolve at module-eval time from rule-packs.js: window.__PLATFORM_DATA
 * online, the generated rule-packs-fallback.json offline. Each case resets the
 * module registry and imports a fresh instance, once with no platform data
 * (offline) and once with platform-data.json installed (online), and compares
 * with what platform-data.json says.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { criticalBases } from './helpers/critical-bases';

const PACKS = '../src/interactive/tools/_common/data/pack-catalog.js';
const KEYS = '../src/interactive/tools/_common/data/threshold-catalog.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const PD = JSON.parse(readFileSync(resolve(__dirname, '../../../docs/assets/platform-data.json'), 'utf8'));

const wantSelectable = (PD.packOrder as string[]).filter((id) => PD.rulePacks[id] && !PD.rulePacks[id].required);
const wantKeys = new Set<string>([
  ...Object.values(PD.rulePacks as Record<string, any>).flatMap((p) => Object.keys(p.defaults || {})),
  ...Object.values(PD.declaredKeys as Record<string, Array<{ key: string }>>).flat().map((r) => r.key),
]);

describe.each([
  ['offline (generated fallback)', () => { delete (window as any).__PLATFORM_DATA; }],
  ['online (window.__PLATFORM_DATA)', () => { (window as any).__PLATFORM_DATA = PD; }],
])('data catalogs, %s', (_mode, install) => {
  beforeEach(() => { vi.resetModules(); install(); });
  afterEach(() => { delete (window as any).__PLATFORM_DATA; });

  it('the readers found the data (guard the guard)', () => {
    expect(wantSelectable.length).toBeGreaterThan(5);
    expect(wantKeys.size).toBeGreaterThan(20);
  });

  it('SELECTABLE_PACKS is every non-required pack, in pack order, with its label and category', async () => {
    const { SELECTABLE_PACKS, PACK_IDS } = await import(PACKS);
    expect(SELECTABLE_PACKS.map((p: any) => p.id)).toEqual(wantSelectable);
    expect(PACK_IDS).toEqual(PD.packOrder);
    for (const p of SELECTABLE_PACKS) {
      expect(p.label, p.id).toBe(PD.rulePacks[p.id].label);
      expect(p.category, p.id).toBe(PD.rulePacks[p.id].category);
      expect(typeof p.icon).toBe('string');
    }
  });

  it('THRESHOLD_KEYS is exactly the platform defaults plus the declared keys', async () => {
    const { THRESHOLD_KEYS } = await import(KEYS);
    const got = THRESHOLD_KEYS.map((r: any) => r.key);
    expect(new Set(got)).toEqual(wantKeys);
    expect(got.length).toBe(wantKeys.size);
  });
});

/*
 * The pages that show a tenant file teach its keys, so every threshold key in
 * them must be one the platform reads: a base key from platform-data.json
 * (defaults + declaredKeys), or `<key>_critical` where the threshold registry
 * gives `<key>` a critical tier (a `<key>_critical` key in the same pack: the
 * reader derives `critical_of` from exactly that). `_` keys are reserved keys,
 * judged by the tenant schema elsewhere.
 */
describe('example tenant files name only real threshold keys', () => {
  const registry = readFileSync(resolve(__dirname, '../../../rule-packs/threshold-registry.yaml'), 'utf8');
  const criticalOf = criticalBases(registry);
  const known = (k: string) => wantKeys.has(k) || (k.endsWith('_critical') && criticalOf.has(k.slice(0, -'_critical'.length)));
  const unknownIn = async (yamlText: string) => {
    const { load } = await import('js-yaml');
    const tenants = ((load(yamlText) as any) || {}).tenants || {};
    return Object.values(tenants).flatMap((body: any) => Object.keys(body || {}))
      .filter((k) => !k.startsWith('_') && !known(k));
  };

  it('the registry reader found the critical tiers (guard the guard)', () => {
    expect(criticalOf.has('pg_connections')).toBe(true);
    expect(known('pg_connections_critical')).toBe(true);
    expect(known('pg_cache_hit_ratio')).toBe(false);
  });

  it('config-diff: both example versions', async () => {
    const { EXAMPLE_OLD, EXAMPLE_NEW } = await import('../src/interactive/tools/config-diff/examples.js');
    expect(await unknownIn(EXAMPLE_OLD)).toEqual([]);
    expect(await unknownIn(EXAMPLE_NEW)).toEqual([]);
  });

  it('playground: every template', async () => {
    const { buildYamlTemplates } = await import('../src/interactive/tools/playground.jsx');
    for (const [name, text] of Object.entries(buildYamlTemplates(new Date('2026-12-01T00:00:00Z')))) {
      expect(await unknownIn(text as string), name).toEqual([]);
    }
  });

  it('schema-explorer: every threshold key under <tenant_name>', async () => {
    const { SCHEMA, TENANT_PLACEHOLDER } = await import('../src/interactive/tools/schema-explorer.jsx');
    const tenant = SCHEMA.find((n: any) => n.key === TENANT_PLACEHOLDER);
    const keys = tenant.children.map((c: any) => c.key).filter((k: string) => !k.startsWith('_'));
    expect(keys.length).toBeGreaterThan(20);
    expect(keys.filter((k: string) => !known(k))).toEqual([]);
  });
});
