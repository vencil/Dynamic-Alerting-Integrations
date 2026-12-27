/**
 * Drift gate for the facts the glossary states in prose.
 *
 * The text comes from docs/glossary{,.en}.md (generate_portal_reference.py
 * copies it into glossary.json and refuses a dangling related term or tool),
 * so what is left to rot is a number or a list inside a sentence: it once said
 * "limit of 500 metrics" as if fixed (it is a default). Each check below reads
 * the source of truth from disk instead of restating it.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import GLOSSARY from '../src/interactive/tools/_common/data/glossary.json';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(__dirname, '../../../');
const read = (rel: string) => readFileSync(resolve(REPO, rel), 'utf8');

const defOf = (term: string) => {
  const e = GLOSSARY.terms.find(x => x.term === term);
  expect(e, `no glossary entry "${term}"`).toBeTruthy();
  return e!.def;
};

describe('glossary facts', () => {
  it('Receiver lists exactly the receiver types the tenant schema accepts', () => {
    const schema = JSON.parse(read('docs/schemas/tenant-config.schema.json'));
    const fromSchema = schema.definitions.receiver.oneOf
      .map((o: { $ref: string }) => schema.definitions[o.$ref.split('/').pop()!].properties.type.const)
      .sort();
    expect(fromSchema.length).toBeGreaterThan(0);
    const { en, zh } = defOf('Receiver');
    expect(/Supported types: ([^.]+)\./.exec(en)![1].split(', ').sort()).toEqual(fromSchema);
    expect(/支援 ([^，]+)，/.exec(zh)![1].split('、').sort()).toEqual(fromSchema);
  });

  it('Cardinality Guard states the Go default cap', () => {
    const m = /const DefaultMaxMetricsPerTenant = (\d+)/.exec(
      read('components/threshold-exporter/app/pkg/config/types.go'));
    expect(m, 'DefaultMaxMetricsPerTenant not found').toBeTruthy();
    expect(defOf('Cardinality Guard').en).toContain(`${m![1]} by default`);
    expect(defOf('Cardinality Guard').zh).toContain(`預設 ${m![1]}`);
  });
});
