/**
 * The one quoting rule for string values written into generated YAML
 * (_common/format/yaml-scalar.js), used by the RBAC wizard's `_rbac.yaml`
 * and the recipe builder's `_custom_alerts` snippet.
 *
 * The goal is that every reader gets the same string back. js-yaml (YAML 1.2
 * core schema) is the round-trip oracle here; the YAML 1.1 cases PyYAML reads
 * as bool / null / int / float are listed by hand, since js-yaml reads most of
 * them as strings and so cannot catch a bare one.
 */
import { describe, it, expect } from 'vitest';
import { load } from 'js-yaml';
import { yamlQuoted, yamlScalar } from '../src/interactive/tools/_common/format/yaml-scalar.js';

// Plain scalars a YAML 1.1 reader (PyYAML) types as non-string.
const YAML11_NON_STRING = [
  'true', 'False', 'YES', 'no', 'On', 'off', 'y', 'N', 'null', 'Null', '~',
  '0.99', '95e-2', '42', '-1', '+7', '0x1F', '0o17', '1_000', '1_000.5',
  '.inf', '-.inf', '.nan', '.5',
];

// Values that break or retype the line when bare in any reader.
const STRUCTURAL = ['', ' ', 'platform:', '80:critical', '>', '|', '*', 'db-*', '&a', '!x', '#c', '- x', '-', '"q"', "it's", 'a b', 'a\\b', 'line\nbreak'];

const SAFE_BARE = ['cpu_usage', '5m', 'online', 'notes', 'platform-admins', 'acme.prod', 'Team_A', 'v1.2'];

describe('yamlScalar', () => {
  it('leaves safe identifiers bare', () => {
    for (const v of SAFE_BARE) expect(yamlScalar(v)).toBe(v);
  });

  it('quotes every YAML 1.1 bool/null/number form', () => {
    for (const v of YAML11_NON_STRING) expect(yamlScalar(v), v).toBe(JSON.stringify(v));
  });

  it('quotes values that would change the YAML structure, including the empty string', () => {
    for (const v of STRUCTURAL) expect(yamlScalar(v), JSON.stringify(v)).toBe(JSON.stringify(v));
  });

  it('every output reads back as the same string', () => {
    for (const v of [...SAFE_BARE, ...YAML11_NON_STRING, ...STRUCTURAL]) {
      const doc = load(`k: ${yamlScalar(v)}`) as { k: unknown };
      expect(doc.k, JSON.stringify(v)).toBe(v);
    }
  });

  it('treats null / undefined as the empty string', () => {
    expect(yamlScalar(null)).toBe('""');
    expect(yamlScalar(undefined)).toBe('""');
  });
});

describe('yamlQuoted', () => {
  it('always double-quotes and round-trips inside a flow list', () => {
    const values = ['acme-*', 'a"b', 'a\\b', 'yes', 'plain', ''];
    const doc = load(`k: [${values.map(yamlQuoted).join(', ')}]`) as { k: unknown };
    expect(doc.k).toEqual(values);
    expect(yamlQuoted('plain')).toBe('"plain"');
  });
});
