import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, it, expect } from 'vitest';
import FORM from '../src/interactive/tools/_common/data/routing-form.json';
import { LABELS, REFUSALS } from '../src/interactive/tools/tenant-manager/utils/routing-copy.js';
import { deriveRoutingForm } from './helpers/routing-form';

const here = dirname(fileURLToPath(import.meta.url));

describe('routing-form.json', () => {
  it('is what the tenant-config schema says (vitest -u rewrites it)', async () => {
    await expect(`${JSON.stringify(deriveRoutingForm(), null, 2)}\n`)
      .toMatchFileSnapshot('../src/interactive/tools/_common/data/routing-form.json');
  });

  it('every field the form draws has a label, and no label is left over', () => {
    const drawn = new Set([
      ...FORM.routingKeys, ...FORM.overrideKeys, ...FORM.routeKeys,
      ...Object.values(FORM.receivers).flatMap((r) => r.fields.map((f) => f.name)),
    ]);
    expect(Object.keys(LABELS).sort()).toEqual([...drawn].sort());
  });
});

describe('the words for a refusal', () => {
  it('each names a finding kind the route generator has', () => {
    const src = readFileSync(resolve(here, '../../../scripts/tools/ops/_grar_merge.py'), 'utf8');
    const kinds = new Set([...src.matchAll(/^ {4}"([a-z_]+)":$/gm)].map((m) => m[1]));
    expect(Object.keys(REFUSALS).filter((k) => !kinds.has(k))).toEqual([]);
  });
});
