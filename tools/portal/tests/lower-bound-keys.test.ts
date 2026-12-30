/**
 * Keys whose shipped alert fires BELOW the threshold (#5370). The list is
 * generated from the alert expressions; top level in platform-data.json, like
 * keyTiers, so this file is its drift gate too.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const MOD = '../src/interactive/tools/_common/data/rule-packs.js';
const ENGINE = '../src/interactive/tools/_common/sim/alert-engine.js';
const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const PD = JSON.parse(readFileSync(resolve(REPO, 'docs/assets/platform-data.json'), 'utf8'));
const KEYS: string[] = PD.lowerBoundKeys;

describe('lower-bound keys', () => {
  beforeEach(() => { vi.resetModules(); delete (window as any).__PLATFORM_DATA; });
  afterEach(() => { delete (window as any).__PLATFORM_DATA; });

  it('the generated list names known lower-bound keys and no upper-bound one', () => {
    expect(KEYS).toEqual(expect.arrayContaining(['kafka_broker_count', 'redis_hit_ratio']));
    expect(KEYS).not.toContain('kafka_consumer_lag');
  });

  it('offline answers as platform-data.json does, for every key the portal lists', async () => {
    const { PACK_ORDER, getPackThresholds, isLowerBoundKey } = await import(MOD);
    const all: string[] = PACK_ORDER.flatMap((p: string) => Object.keys(getPackThresholds(p)));
    expect(all.filter((k) => isLowerBoundKey(k)).sort()).toEqual(KEYS);
  });

  it('online reads window.__PLATFORM_DATA', async () => {
    (window as any).__PLATFORM_DATA = { lowerBoundKeys: ['some_key'] };
    const { isLowerBoundKey } = await import(MOD);
    expect(isLowerBoundKey('some_key')).toBe(true);
    expect(isLowerBoundKey('kafka_broker_count')).toBe(false);
  });

  it.each(KEYS)('%s fires below its threshold, not at it or above', async (key) => {
    const { simulateAlerts } = await import(ENGINE);
    const at = (current: number) => simulateAlerts(
      { [key]: '3' }, { [key]: { current, unit: '', packLabel: '' } }, {},
    )[0];
    expect([2, 3, 4].map((c) => at(c).severity)).toEqual(['warning', 'ok', 'ok']);
    expect(at(2)).toMatchObject({ firing: true, lower_bound: true });
  });

  it('the critical tier and the platform value use the same direction', async () => {
    const { simulateAlerts } = await import(ENGINE);
    const read = (current: number) => ({ kafka_broker_count: { current, unit: '', packLabel: '' } });
    const cfg = { kafka_broker_count: '3', kafka_broker_count_critical: '2' };
    expect(simulateAlerts(cfg, read(1), {})[0].severity).toBe('critical');
    expect(simulateAlerts(cfg, read(2), {})[0].severity).toBe('warning');
    expect(simulateAlerts({}, read(2), { kafka_broker_count: 3 })[0].severity).toBe('warning');
    expect(simulateAlerts({}, read(4), { kafka_broker_count: 3 })[0].severity).toBe('ok');
  });

  it('an upper-bound key still fires above its threshold', async () => {
    const { simulateAlerts } = await import(ENGINE);
    const row = simulateAlerts({ kafka_consumer_lag: '3' }, { kafka_consumer_lag: { current: 4, unit: '', packLabel: '' } }, {})[0];
    expect(row.severity).toBe('warning');
    expect(row.lower_bound).toBeUndefined();
  });
});
