/**
 * The portal dead-code ratchet (scripts/dead-code-check.mjs, #4783 W0.1):
 * the comparison against the allowlist fails both ways (new finding, stale
 * entry), the allowlist's shape is enforced, and the whole pipeline (mirror
 * with front matter stripped -> knip, two passes) reports an unused export
 * and a test-only export in a tiny portal tree.
 */
import { mkdtempSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterAll, describe, expect, it } from 'vitest';

import {
  PORTAL_DIR, compare, findingsOf, mergePasses, parseAllowlist, scan,
} from '../scripts/dead-code-check.mjs';

const exp = (file: string, name: string, kind = 'unused-export') => ({ kind, file, name });
const allow = (f: object, reason = 'seam') => ({ ...f, reason });

describe('compare', () => {
  it('a finding the allowlist does not name is fresh', () => {
    const found = [exp('src/a.js', 'kept'), exp('src/a.js', 'added')];
    const { fresh, stale } = compare(found, [allow(exp('src/a.js', 'kept'))]);
    expect(fresh).toEqual([exp('src/a.js', 'added')]);
    expect(stale).toEqual([]);
  });

  it('an allowlist entry nothing reports any more is stale', () => {
    const { fresh, stale } = compare([], [allow(exp('src/a.js', 'gone'))]);
    expect(fresh).toEqual([]);
    expect(stale.map((e) => e.name)).toEqual(['gone']);
  });

  it('the kind is part of the identity: unused and test-only do not match', () => {
    const { fresh, stale } = compare(
      [exp('src/a.js', 'x', 'unused-export')],
      [allow(exp('src/a.js', 'x', 'test-only-export'))],
    );
    expect(fresh).toHaveLength(1);
    expect(stale).toHaveLength(1);
  });
});

describe('parseAllowlist', () => {
  it('accepts well-formed entries', () => {
    expect(parseAllowlist({ entries: [allow(exp('src/a.js', 'x'))] })).toHaveLength(1);
  });

  it.each([
    ['no reason', { kind: 'unused-export', file: 'src/a.js', name: 'x' }, /no reason/],
    ['blank reason', allow(exp('src/a.js', 'x'), '  '), /no reason/],
    ['unknown kind', allow({ kind: 'dead', file: 'src/a.js' }), /unknown kind/],
    ['export without a name', allow({ kind: 'unused-export', file: 'src/a.js' }), /needs a name/],
    ['file with a name', allow({ kind: 'unused-file', file: 'src/a.js', name: 'x' }), /takes no name/],
  ])('rejects %s', (_label, entry, msg) => {
    expect(() => parseAllowlist({ entries: [entry] })).toThrow(msg);
  });

  it('rejects the same entry twice', () => {
    const e = allow(exp('src/a.js', 'x'));
    expect(() => parseAllowlist({ entries: [e, { ...e, reason: 'other' }] })).toThrow(/duplicate/);
  });

  it('rejects a file without an entries array', () => {
    expect(() => parseAllowlist({})).toThrow(/entries/);
  });
});

describe('findingsOf / mergePasses', () => {
  it('reads files, exports and types; keeps only src/ and entries/', () => {
    const report = {
      issues: [
        { file: 'src/a.js', files: [{ name: 'src/a.js' }], exports: [{ name: 'x' }], types: [{ name: 'T' }] },
        { file: 'tests/helpers/h.ts', exports: [{ name: 'helper' }] },
      ],
    };
    expect(findingsOf(report)).toEqual([
      { kind: 'unused-file', file: 'src/a.js' },
      exp('src/a.js', 'x'),
      { kind: 'unused-type', file: 'src/a.js', name: 'T' },
    ]);
  });

  it('an unresolved import is no verdict, not a clean result', () => {
    expect(() => findingsOf({ issues: [{ file: 'tests/t.ts', unresolved: [{ name: '../gone.js' }] }] }))
      .toThrow(/unresolved/);
  });

  it('what only the production pass reports is test-only', () => {
    const merged = mergePasses([exp('src/a.js', 'dead')], [exp('src/a.js', 'dead'), exp('src/a.js', 'seam')]);
    expect(merged).toEqual([exp('src/a.js', 'seam', 'test-only-export'), exp('src/a.js', 'dead')]);
  });
});

describe('scan (mirror + knip, end to end)', () => {
  const root = mkdtempSync(join(tmpdir(), 'portal-dead-code-fixture-'));
  afterAll(() => rmSync(root, { recursive: true, force: true }));

  it('finds an unused export and a test-only export behind front matter', () => {
    const write = (rel: string, text: string) => {
      mkdirSync(join(root, rel, '..'), { recursive: true });
      writeFileSync(join(root, rel), text);
    };
    const fm = '---\ntitle: "fixture"\npurpose: |\n  front matter knip cannot parse\n---\n';
    write('manifest.json', JSON.stringify({ entries: ['tool'] }));
    write('entries/tool.entry.jsx', "import { used } from '../src/lib.js';\nused();\n");
    write('src/lib.js', `${fm}export function used() { return seam(); }\n`
      + 'export function seam() { return 1; }\nexport const dead = 2;\n');
    write('src/orphan.js', `${fm}export const nobody = 3;\n`);
    write('test-setup.ts', '');
    write('tests/lib.test.ts', "import { seam } from '../src/lib.js';\nseam();\n");
    symlinkSync(join(PORTAL_DIR, 'node_modules'), join(root, 'node_modules'), 'dir');

    expect(scan(root)).toEqual([
      exp('src/lib.js', 'seam', 'test-only-export'),
      exp('src/lib.js', 'dead'),
      { kind: 'unused-file', file: 'src/orphan.js' },
    ]);
  }, 60_000);
});
