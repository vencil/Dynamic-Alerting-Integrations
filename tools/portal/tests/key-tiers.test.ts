/**
 * KEY_TIERS — what a tenant may add beside a base key (#5196). Top level in
 * platform-data.json, like declaredKeys, so this file is its drift gate:
 * online and offline both carry what the generator wrote.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const MOD = '../src/interactive/tools/_common/data/rule-packs.js';
const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const PD = JSON.parse(readFileSync(resolve(REPO, 'docs/assets/platform-data.json'), 'utf8')).keyTiers;

describe('KEY_TIERS', () => {
  beforeEach(() => { vi.resetModules(); delete (window as any).__PLATFORM_DATA; });
  afterEach(() => { delete (window as any).__PLATFORM_DATA; });

  it('the generated data has critical tiers and version-split keys', () => {
    const tiers = Object.values(PD) as any[];
    expect(tiers.filter((v) => v.critical).length).toBeGreaterThan(0);
    expect(tiers.filter((v) => v.dimensions?.includes('version')).length).toBeGreaterThan(0);
  });

  it('offline carries exactly what platform-data.json has', async () => {
    expect((await import(MOD)).KEY_TIERS).toEqual(PD);
  });

  it('online reads window.__PLATFORM_DATA', async () => {
    const keyTiers = { some_key: { critical: { key: 'some_key_critical', value: 1 } } };
    (window as any).__PLATFORM_DATA = { keyTiers };
    expect((await import(MOD)).KEY_TIERS).toEqual(keyTiers);
  });

  it('every base is a key the portal lists', async () => {
    const { PACK_ORDER, getPackThresholds } = await import(MOD);
    const known = new Set(PACK_ORDER.flatMap((p: string) => Object.keys(getPackThresholds(p))));
    expect(Object.keys(PD).filter((k) => !known.has(k))).toEqual([]);
  });

  it('the version guide the threshold editor links to exists', () => {
    const src = readFileSync(resolve(REPO, 'tools/portal/src/interactive/tools/tenant-manager/components/ThresholdAdd.jsx'), 'utf8');
    const guides = src.match(/docs\/scenarios\/[\w.-]+\.md/g) || [];
    expect(guides.length).toBe(2);
    expect(guides.filter((g) => !existsSync(resolve(REPO, g)))).toEqual([]);
  });
});
