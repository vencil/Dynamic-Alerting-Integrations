/**
 * import() is refused in the portal source except as the whole body of the
 * arrow passed first to lazyChunk(..., 'Name'), where lazyChunk resolves by
 * scope analysis to the helper's import (portal/import-via-lazy-chunk,
 * eslint-rules/import-via-lazy-chunk.js; #4868 P5): a chunk a
 * deploy renamed must render lazyChunk's reload prompt, not throw into the
 * tool's ErrorBoundary. Linted as a file under src/ with the portal's own
 * config, so the scope is the real one.
 */
import { describe, it, expect } from 'vitest';
import { ESLint } from 'eslint';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';
import { mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { IMPORT_ALLOWED } from '../eslint.config.mjs';
import { bundleInputs } from './helpers/bundle-inputs';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const FILE = resolve(PORTAL, 'src/interactive/tools/_probe.jsx');
const HELPER = resolve(PORTAL, 'src/interactive/tools/_common/components/lazy-chunk.jsx');
const RULE = 'portal/import-via-lazy-chunk';
const IMP = "import { lazyChunk } from './_common/components/lazy-chunk.jsx';\n";

async function reports(code: string, filePath = FILE, cwd = PORTAL) {
  const eslint = new ESLint({ cwd });
  const [r] = await eslint.lintText(code, { filePath });
  return r.messages.map((m) => m.ruleId);
}

describe('import() only through lazyChunk()', () => {
  it.each([
    ['a bare import()', "const m = import('./x.jsx');"],
    ['React.lazy', "const X = lazy(() => import('./x.jsx'));"],
    ['inside lazyChunk but chained', IMP + "const X = lazyChunk(() => import('./x.jsx').then((m) => m), 'X');"],
    ['in a block body', IMP + "const X = lazyChunk(() => { return import('./x.jsx'); }, 'X');"],
    ['not the first argument', IMP + "const X = lazyChunk('X', () => import('./x.jsx'));"],
    ['another function named like it', "const X = obj.lazyChunk(() => import('./x.jsx'), 'X');"],
    ['in a TypeScript file', "const m = import('./x');"],
    ['in a lazyChunk call with no export name', IMP + "const X = lazyChunk(() => import('./x.jsx'));"],
  ])('refuses %s', async (name, code) => {
    const file = name === 'in a TypeScript file' ? FILE.replace(/\.jsx$/, '.ts') : FILE;
    expect(await reports(code, file)).toContain(RULE);
  });

  it('allows lazyChunk(() => import(...), name) (control)', async () => {
    expect(await reports(IMP + "const X = lazyChunk(() => import('./x.jsx'), 'X');")).toEqual([]);
  });

  it('cannot be switched off inline', async () => {
    const code = "// eslint-disable-next-line portal/import-via-lazy-chunk -- because\nconst m = import('./x.jsx');";
    expect(await reports(code)).toContain('eslint-comments/no-restricted-disable');
  });

  it('allows import() in no file the bundle reads', () => {
    const allowed = new Set(IMPORT_ALLOWED.map((f) => resolve(PORTAL, f)));
    const inputs = bundleInputs();
    expect(inputs.filter((f) => allowed.has(f))).toEqual([]);
    // The helper is bundled (tenant-manager uses it), so the check above
    // read a real bundle, not an empty one.
    expect(inputs).toContain(HELPER);
  }, 120_000);
});

describe('lazyChunk is the helper, by scope analysis', () => {
  const CALL = "const X = lazyChunk(() => import('./x.jsx'), 'X');";
  it.each([
    ['no import (a global of that name)', CALL],
    ['a local function of that name', "function lazyChunk(f) { return f(); }\n" + CALL],
    ['a local variable of that name', "const lazyChunk = (f) => f();\n" + CALL],
    ['a parameter of that name', IMP + "function f(lazyChunk) { return lazyChunk(() => import('./x.jsx'), 'X'); }"],
    ['an import of that name from another module', "import { lazyChunk } from './other.jsx';\n" + CALL],
    ['a path that only ends like the helper', "import { lazyChunk } from './evil/_common/components/lazy-chunk.jsx';\n" + CALL],
    ['a string export name from another module', "import { 'lazyChunk' as lazyChunk } from './evil/lazy-chunk.jsx';\n" + CALL],
    ['another export imported as that name', "import { lazy as lazyChunk } from './_common/components/lazy-chunk.jsx';\n" + CALL],
    ['an export name that is not a string literal', IMP + "const n = 'X';\nconst X = lazyChunk(() => import('./x.jsx'), n);"],
    ['a spread for the export name', IMP + "const X = lazyChunk(() => import('./x.jsx'), ...a);"],
    ['an export name that is not a string', IMP + "const X = lazyChunk(() => import('./x.jsx'), 1);"],
    ['an optional call', IMP + "const X = lazyChunk?.(() => import('./x.jsx'), 'X');"],
    ['a default import of that name', "import lazyChunk from './_common/components/lazy-chunk.jsx';\n" + CALL],
    // a bare specifier is a package to the bundler, even when it reads like
    // the helper's relative path
    ['an import that is not a relative path', "import { lazyChunk } from '_common/components/lazy-chunk.jsx';\n" + CALL],
  ])('refuses import() with %s', async (_name, code) => {
    expect(await reports(code)).toContain(RULE);
  });

  it.each([
    ['import type', "import type { lazyChunk } from './_common/components/lazy-chunk.jsx';\n"],
    ['an inline type specifier', "import { type lazyChunk } from './_common/components/lazy-chunk.jsx';\n"],
  ])('refuses a TypeScript %s (erased at runtime)', async (_name, imp) => {
    const code = imp + "const X = lazyChunk(() => import('./x'), 'X');";
    expect(await reports(code, FILE.replace(/\.jsx$/, '.ts'))).toContain(RULE);
  });

  it('allows the helper imported by its name and called (control)', async () => {
    expect(await reports(IMP + CALL)).toEqual([]);
    expect(await reports(IMP + CALL.replace("'./x.jsx'", "'./x'"), FILE.replace(/\.jsx$/, '.tsx'))).toEqual([]);
  });

  it('allows the helper reached through a symlinked directory (control)', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'portal-link-'));
    const link = join(dir, 'portal');
    symlinkSync(PORTAL, link, 'dir');
    try {
      expect(await reports(IMP + CALL, join(link, 'src/interactive/tools/_probe.jsx'), link)).toEqual([]);
    } finally {
      rmSync(dir, { recursive: true, force: true }); // removes the link, not what it points to
    }
  });

  it('refuses import() in the helper itself, even through a local lazyChunk', async () => {
    expect(await reports("const m = import('./x.jsx');", HELPER)).toContain(RULE);
    expect(await reports("function lazyChunk(l, n) { return l; }\n" + CALL, HELPER)).toContain(RULE);
    // The only way the helper's own file could pass the scope check: it imports itself.
    expect(await reports("import { lazyChunk } from './lazy-chunk.jsx';\n" + CALL, HELPER)).toContain(RULE);
  });
});
