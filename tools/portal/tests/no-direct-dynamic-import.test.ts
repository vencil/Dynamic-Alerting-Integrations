/**
 * import() lives only in files named lazy-parts.js, and each of those only
 * wraps import() in the lazyChunk helper (#4868 P5): a chunk a deploy renamed
 * must render lazyChunk's reload prompt, not throw into the tool's
 * ErrorBoundary.
 *
 *   - ESLint (eslint.config.mjs) refuses every import() outside LAZY_PARTS
 *     and IMPORT_ALLOWED. import() is syntax, so no alias or shadowing gets
 *     around it; code in strings (eval, new Function, a string timer) is
 *     refused too, so an import() cannot hide in one.
 *   - The shape check below parses every lazy-parts.js: the helper's import,
 *     then `export const X = lazyChunk(() => import('./...'), 'X')` lines,
 *     and nothing else, so nothing in the file can stand in for the helper.
 */
import { describe, it, expect } from 'vitest';
import { ESLint } from 'eslint';
import { parse } from '@typescript-eslint/parser';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';
import { IMPORT_ALLOWED } from '../eslint.config.mjs';
import { bundleInputs } from './helpers/bundle-inputs';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const SRC = join(PORTAL, 'src');
const FILE = join(SRC, 'interactive/tools/_probe.jsx');
const PARTS = join(SRC, 'interactive/tools/_probe/lazy-parts.js');
const HELPER = join(SRC, 'interactive/tools/_common/components/lazy-chunk.jsx');
const RULE = 'no-restricted-syntax';

async function reports(code: string, filePath = FILE) {
  const eslint = new ESLint({ cwd: PORTAL });
  const [r] = await eslint.lintText(code, { filePath });
  return r.messages.map((m) => m.ruleId);
}

/** Every lazy-parts.js under src/. */
function lazyPartsFiles(dir = SRC): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    if (e.isDirectory()) return lazyPartsFiles(p);
    return e.name === 'lazy-parts.js' ? [p] : [];
  });
}

/** What is wrong with a lazy-parts.js, or [] when it has the one shape. */
function shapeProblems(file: string, code = readFileSync(file, 'utf8')): string[] {
  const body = parse(code, { ecmaVersion: 'latest', sourceType: 'module', range: true }).body;
  const problems: string[] = [];
  const [first, ...rest] = body;
  const imp = first?.type === 'ImportDeclaration' ? first : null;
  const spec = imp?.specifiers.length === 1 ? imp.specifiers[0] : null;
  if (!imp || imp.importKind === 'type' || spec?.type !== 'ImportSpecifier'
      || spec.importKind === 'type' || spec.local.name !== 'lazyChunk'
      || spec.imported.type !== 'Identifier' || spec.imported.name !== 'lazyChunk'
      || !String(imp.source.value).startsWith('.')
      || resolve(dirname(file), String(imp.source.value)) !== HELPER) {
    problems.push('the first statement must be `import { lazyChunk } from` the helper');
  }
  if (rest.length === 0) problems.push('no part is exported');
  for (const st of rest) {
    const text = code.slice(st.range[0], st.range[1]);
    const decl = st.type === 'ExportNamedDeclaration' ? st.declaration : null;
    const d = decl?.type === 'VariableDeclaration' && decl.kind === 'const' && decl.declarations.length === 1
      ? decl.declarations[0] : null;
    // `lazyChunk?.(...)` parses as a ChainExpression, so it is not a call here.
    const call = d?.init?.type === 'CallExpression' ? d.init : null;
    const [arrow, name] = call?.arguments ?? [];
    const ok = d?.id.type === 'Identifier'
      && call?.callee.type === 'Identifier' && call.callee.name === 'lazyChunk'
      && call.arguments.length === 2
      && arrow?.type === 'ArrowFunctionExpression' && arrow.params.length === 0 && !arrow.async
      && arrow.body.type === 'ImportExpression' && !arrow.body.options
      && arrow.body.source.type === 'Literal' && typeof arrow.body.source.value === 'string'
      && arrow.body.source.value.startsWith('.')
      && name?.type === 'Literal' && name.value === d.id.name;
    if (!ok) problems.push(`not \`export const X = lazyChunk(() => import('./...'), 'X')\`: ${text}`);
  }
  return problems;
}

const IMP = "import { lazyChunk } from '../_common/components/lazy-chunk.jsx';\n";
const PART = "export const X = lazyChunk(() => import('./X.jsx'), 'X');\n";

describe('import() only in lazy-parts.js', () => {
  it.each([
    ['a bare import()', "const m = import('./x.jsx');"],
    ['React.lazy', "const X = lazy(() => import('./x.jsx'));"],
    ['lazyChunk outside lazy-parts.js', "const X = lazyChunk(() => import('./x.jsx'), 'X');"],
  ])('refuses %s', async (_name, code) => {
    expect(await reports(code)).toContain(RULE);
  });

  it('refuses import() in a TypeScript file, and in the helper itself', async () => {
    expect(await reports("const m = import('./x');", FILE.replace(/\.jsx$/, '.ts'))).toContain(RULE);
    expect(await reports("const m = import('./x.jsx');", HELPER)).toContain(RULE);
  });

  it('refuses import() in a file only named like it', async () => {
    expect(await reports(IMP + PART, PARTS.replace('lazy-parts.js', 'lazy-parts.jsx'))).toContain(RULE);
    expect(await reports(IMP + PART, PARTS.replace('lazy-parts.js', 'my-lazy-parts.js'))).toContain(RULE);
  });

  it('refuses a lazy-parts.js outside src/', async () => {
    expect(await reports(IMP + PART, join(PORTAL, 'entries/lazy-parts.js'))).toContain(RULE);
  });

  it.each([
    ['eval', "eval(\"import('./x.jsx')\");", 'no-eval'],
    ['new Function', "new Function(\"return import('./x.jsx')\")();", 'no-new-func'],
    ['a string timer', "setTimeout(\"import('./x.jsx')\", 0);", 'no-implied-eval'],
    ['a string timer on window', "window.setTimeout(\"import('./x.jsx')\", 0);", 'no-implied-eval'],
  ])('refuses code in a string (%s), where an import() could hide', async (_name, code, rule) => {
    expect(await reports(code)).toContain(rule);
  });

  it('allows import() in a lazy-parts.js (control)', async () => {
    expect(await reports(IMP + PART, PARTS)).toEqual([]);
  });

  it('cannot be switched off inline', async () => {
    const code = `// eslint-disable-next-line ${RULE} -- because\nconst m = import('./x.jsx');`;
    expect(await reports(code)).toContain('eslint-comments/no-restricted-disable');
  });

  it('allows import() in no file the bundle reads but a lazy-parts.js', () => {
    const allowed = new Set(IMPORT_ALLOWED.map((f) => resolve(PORTAL, f)));
    const inputs = bundleInputs();
    expect(inputs.filter((f) => allowed.has(f))).toEqual([]);
    // Every lazy-parts.js is bundled, so the shape check below reads real
    // inputs; and the helper is bundled, so this read a real bundle.
    for (const f of lazyPartsFiles()) expect(inputs).toContain(f);
    expect(inputs).toContain(HELPER);
  }, 120_000);
});

describe('every lazy-parts.js has the one shape', () => {
  it('finds at least one (tenant-manager), and each has the shape', () => {
    const files = lazyPartsFiles();
    expect(files.map((f) => relative(SRC, f))).toContain('interactive/tools/tenant-manager/lazy-parts.js');
    for (const f of files) expect(shapeProblems(f), relative(PORTAL, f)).toEqual([]);
  });

  it('accepts the shape (control)', () => {
    expect(shapeProblems(PARTS, IMP + PART)).toEqual([]);
  });

  it.each([
    ['no helper import', PART],
    ['the helper under another name', "import { lazyChunk as l } from '../_common/components/lazy-chunk.jsx';\n" + PART],
    ['another export as lazyChunk', "import { lazy as lazyChunk } from '../_common/components/lazy-chunk.jsx';\n" + PART],
    ['an import from elsewhere', "import { lazyChunk } from './lazy-chunk.jsx';\n" + PART],
    ['a type-only import', "import type { lazyChunk } from '../_common/components/lazy-chunk.jsx';\n" + PART],
    ['no part', IMP],
    ['another statement', IMP + "function f() {}\n" + PART],
    ['a bare import()', IMP + "export const X = import('./X.jsx');\n"],
    ['a chained import()', IMP + "export const X = lazyChunk(() => import('./X.jsx').then((m) => m), 'X');\n"],
    ['a block body', IMP + "export const X = lazyChunk(() => { return import('./X.jsx'); }, 'X');\n"],
    ['an async arrow', IMP + "export const X = lazyChunk(async () => import('./X.jsx'), 'X');\n"],
    ['a computed path', IMP + "export const X = lazyChunk(() => import(window.u), 'X');\n"],
    ['a package path', IMP + "export const X = lazyChunk(() => import('react'), 'X');\n"],
    ['a name that is not the binding', IMP + "export const X = lazyChunk(() => import('./X.jsx'), 'Y');\n"],
    ['no export name', IMP + "export const X = lazyChunk(() => import('./X.jsx'));\n"],
    ['let instead of const', IMP + "export let X = lazyChunk(() => import('./X.jsx'), 'X');\n"],
    ['an unexported part', IMP + "const X = lazyChunk(() => import('./X.jsx'), 'X');\n"],
    ['a second import', IMP + "import { y } from './y.js';\n" + PART],
    ['a second declarator', IMP + "export const X = lazyChunk(() => import('./X.jsx'), 'X'), Y = import('./y.jsx');\n"],
    ['an optional call', IMP + "export const X = lazyChunk?.(() => import('./X.jsx'), 'X');\n"],
    ['import options', IMP + "export const X = lazyChunk(() => import('./X.jsx', { with: {} }), 'X');\n"],
    ['an inline type specifier', "import { type lazyChunk } from '../_common/components/lazy-chunk.jsx';\n" + PART],
    ['an arrow with a parameter', IMP + "export const X = lazyChunk((a) => import('./X.jsx'), 'X');\n"],
  ])('refuses %s', (_name, code) => {
    expect(shapeProblems(PARTS, code)).not.toEqual([]);
  });
});
