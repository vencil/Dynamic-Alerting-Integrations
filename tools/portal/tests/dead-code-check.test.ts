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
  PORTAL_DIR, buildEntryFiles, compare, pageEntryFiles, findingsOf, mergePasses, parseAllowlist, scan,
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

describe('pageEntryFiles (the page scripts build.mjs copies)', () => {
  it('is every src/pages/*.js, so knip does not call them unused files', () => {
    const pages = pageEntryFiles();
    expect(pages).toContain('src/pages/loader.js');
    expect(pages).toContain('src/pages/hub-render.js');
    expect(pages.every((p) => /^src\/pages\/[^/]+\.js$/.test(p))).toBe(true);
  });
});

describe('buildEntryFiles (the registry is the entry list)', () => {
  it('is every registry tool file plus the mount module', () => {
    const entries = buildEntryFiles();
    expect(entries).toContain('entries/mount-tool.jsx');
    expect(entries).toContain('src/interactive/tools/tenant-manager.jsx');
    expect(entries.every((e) => e.startsWith('src/') || e === 'entries/mount-tool.jsx')).toBe(true);
  });

  it('a registry file: outside tools/portal/src/ is no verdict', () => {
    const repo = mkdtempSync(join(tmpdir(), 'portal-dead-code-registry-'));
    try {
      mkdirSync(join(repo, 'docs', 'assets'), { recursive: true });
      mkdirSync(join(repo, 'tools', 'portal', 'entries'), { recursive: true });
      writeFileSync(join(repo, 'tools', 'portal', 'entries', 'mount-tool.jsx'), '');
      writeFileSync(join(repo, 'docs', 'assets', 'tool-registry.yaml'),
        'tools:\n- key: a\n  file: interactive/tools/a.jsx\n');
      expect(() => buildEntryFiles(join(repo, 'tools', 'portal'))).toThrow(/no file under tools\/portal\/src/);
    } finally {
      rmSync(repo, { recursive: true, force: true });
    }
  });
});

describe('scan (mirror + knip, end to end)', () => {
  const repo = mkdtempSync(join(tmpdir(), 'portal-dead-code-fixture-'));
  const root = join(repo, 'tools', 'portal');
  afterAll(() => rmSync(repo, { recursive: true, force: true }));

  it('finds an unused export and a test-only export behind front matter', () => {
    const write = (rel: string, text: string, base = root) => {
      mkdirSync(join(base, rel, '..'), { recursive: true });
      writeFileSync(join(base, rel), text);
    };
    const fm = '---\ntitle: "fixture"\npurpose: |\n  front matter knip cannot parse\n---\n';
    // The build's entries: one generated entry per registry tool (importing its
    // default export) and entries/mount-tool.jsx.
    write('docs/assets/tool-registry.yaml',
      'tools:\n- key: tool\n  file: tools/portal/src/tool.jsx\n', repo);
    write('entries/mount-tool.jsx', 'export function mountTool() {}\n');
    write('src/tool.jsx', "import { used } from './lib.js';\nexport const shown = 1;\nexport default () => used();\n");
    write('src/lib.js', `${fm}export function used() { return seam(); }\n`
      + 'export function seam() { return 1; }\nexport const dead = 2;\n');
    write('src/orphan.js', `${fm}export const nobody = 3;\n`);
    write('test-setup.ts', '');
    write('tests/lib.test.ts', "import { seam } from '../src/lib.js';\nseam();\n");
    symlinkSync(join(PORTAL_DIR, 'node_modules'), join(root, 'node_modules'), 'dir');

    // `shown` is a named export of the tool file that nothing imports: the
    // build's entry imports only the default, so knip must report it.
    expect(scan(root)).toEqual([
      exp('src/lib.js', 'seam', 'test-only-export'),
      exp('src/lib.js', 'dead'),
      exp('src/tool.jsx', 'shown'),
      { kind: 'unused-file', file: 'src/orphan.js' },
    ]);
  }, 60_000);
});
