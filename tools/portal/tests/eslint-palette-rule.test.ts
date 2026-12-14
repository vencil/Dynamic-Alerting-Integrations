/**
 * da/no-tailwind-palette (#4292, ADR-013) — the rule on its own (RuleTester)
 * and through the portal's real eslint.config.mjs (ESLint.lintText): the
 * front matter processor, the TypeScript parser, and the directive policy
 * (reason required, redundant directive fails, no blanket disable).
 */
import { describe, it, expect, afterAll } from 'vitest';
import { ESLint, RuleTester } from 'eslint';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, rmSync, readdirSync } from 'node:fs';
// Fail-closed: a build error throws, and no inputs is a failure.
import { bundleInputs } from './helpers/bundle-inputs';
import { ENTRY_NS, loadRegistry, ROLES_INPUT, rolesModuleSource } from '../registry-entries.mjs';
// @ts-expect-error — plain JS module without types
import { noTailwindPalette, paletteRegExp, loadPalette, checkPalette } from '../eslint-rules/no-tailwind-palette.js';
// @ts-expect-error — plain JS module without types
import { loadRatchetRules } from '../eslint-rules/index.js';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');

/**
 * Palette classes in a JSON document: every key and string value, decoded
 * (JSON.parse), so an escaped `\u0074ext-red-500` counts as the bundle's
 * `text-red-500` does. ESLint does not lint JSON, so bundled JSON is held
 * to zero by this.
 */
const jsonPaletteCount = (text: string): number => {
  const re = paletteRegExp();
  let n = 0;
  const walk = (v: unknown) => {
    if (typeof v === 'string') n += (v.match(re) || []).length;
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === 'object') {
      for (const [k, x] of Object.entries(v)) {
        walk(k);
        walk(x);
      }
    }
  };
  walk(JSON.parse(text));
  return n;
};

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.afterAll = afterAll;

const ruleTester = new RuleTester({
  languageOptions: {
    ecmaVersion: 'latest',
    sourceType: 'module',
    parserOptions: { ecmaFeatures: { jsx: true } },
  },
});

const errs = (...classes: string[]) =>
  classes.map((cls) => ({ messageId: 'raw', data: { cls } }));

ruleTester.run('da/no-tailwind-palette', noTailwindPalette, {
  valid: [
    // Comments are not code: ESLint's parser decides, not a scan of the text.
    '// text-red-500\nconst a = 1;',
    '/* bg-white text-gray-600 */ const a = 1;',
    '/** JSDoc: text-red-500 */\nfunction f() {}',
    // A palette word that continues a longer token is not a class.
    'const a = "text-red-5000 bg-white-ish border-ss-red-500 xtext-red-500";',
    'const a = "translate-x-4 select-none";',
    // Tokens are fine.
    'const a = "text-[color:var(--da-color-fg)]";',
    // A class assembled at runtime is not seen (known limit).
    'const a = "bg-" + color + "-500";',
    // A regex literal is not a string the DOM gets.
    'const re = /text-red-500/;',
  ],
  invalid: [
    // Deleting the /* */ around a class makes it code: it counts.
    { code: 'const a = "text-red-500";', errors: errs('text-red-500') },
    // JSDoc turned into a template literal counts.
    { code: 'const doc = `JSDoc: text-red-500`;', errors: errs('text-red-500') },
    // Code after a lone \r or U+2028 line break is code.
    { code: '// c\rconst a = "text-red-500";', errors: errs('text-red-500') },
    { code: '// c const a = "text-red-500";', errors: errs('text-red-500') },
    // A `/*` inside a string opens no comment.
    {
      code: 'const s = "a /* b"; const a = "text-red-500"; const t = "*/";',
      errors: errs('text-red-500'),
    },
    // Template literal chunks and JSX attribute / text all count.
    { code: 'const a = `p-2 ${x} bg-white`;', errors: errs('bg-white') },
    { code: 'const el = <div className="text-gray-600 md:hover:bg-slate-50/50" />;', errors: errs('text-gray-600', 'bg-slate-50') },
    { code: 'const el = <code>text-blue-700</code>;', errors: errs('text-blue-700') },
    // Logical properties: border-s / border-e are color utilities.
    { code: 'const a = "border-s-red-500 border-e-black";', errors: errs('border-s-red-500', 'border-e-black') },
    // One report per class, so the count matches the old per-class baseline.
    { code: 'const a = "text-red-500 text-red-500 ring-offset-white";', errors: errs('text-red-500', 'text-red-500', 'ring-offset-white') },
    // The cooked value is what reaches the DOM: an escape still counts.
    { code: 'const a = "\\u0074ext-red-500";', errors: errs('text-red-500') },
    // Same in a template literal, where cooked and raw differ: raw would
    // read `\x74ext-red-600` and miss it.
    { code: 'const a = `p-2 \\x74ext-red-600`;', errors: errs('text-red-600') },
  ],
});

describe('palette-rule.json is the one definition', () => {
  it('covers 22 families, white/black and the logical border utilities', () => {
    const palette = loadPalette();
    expect(palette.families).toHaveLength(22);
    expect(palette.singletons).toEqual(['white', 'black']);
    expect(palette.utilities).toEqual(expect.arrayContaining(['border-s', 'border-e', 'ring-offset']));
  });

  it('builds the pattern from the JSON', () => {
    const re = paletteRegExp({ utilities: ['bg'], families: ['red'], shades: ['500'], singletons: ['white'] });
    expect('bg-red-500 text-red-500 bg-white bg-red-600'.match(re)).toEqual(['bg-red-500', 'bg-white']);
  });

  it('rejects a malformed definition', () => {
    expect(() => checkPalette({ utilities: [], families: ['red'], shades: ['5'], singletons: ['white'] })).toThrow(/utilities/);
    expect(() => checkPalette({ utilities: ['bg'], families: ['Red!'], shades: ['5'], singletons: ['white'] })).toThrow(/families/);
  });
});

describe('through tools/portal/eslint.config.mjs', () => {
  const eslint = new ESLint({ cwd: PORTAL });
  const lint = async (text: string, filePath = 'src/__probe__.jsx') => {
    const [r] = await eslint.lintText(text, { filePath: resolve(PORTAL, filePath) });
    return {
      messages: r.messages.map((m) => `${m.line}:${m.ruleId ?? 'directive'}`),
      suppressed: r.suppressedMessages.map((m) => `${m.line}:${m.suppressions[0].justification}`),
    };
  };

  it('blanks YAML front matter and keeps line numbers', async () => {
    const r = await lint('---\ntitle: "bg-white"\n---\nconst a = "text-red-500";\n');
    expect(r.messages).toEqual(['4:da/no-tailwind-palette']);
  });

  it('parses .tsx with the TypeScript parser', async () => {
    const r = await lint('const a: string = "text-red-500";\nconst el = <div className={a as string} />;\n', 'src/__probe__.tsx');
    expect(r.messages).toEqual(['1:da/no-tailwind-palette']);
  });

  it('accepts a disable-next-line directive with a reason', async () => {
    const r = await lint('// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\nconst a = "bg-slate-900";\n');
    expect(r.messages).toEqual([]);
    expect(r.suppressed).toEqual(['2:dark code preview']);
  });

  it('fails a directive without a reason', async () => {
    const r = await lint('// eslint-disable-next-line da/no-tailwind-palette\nconst a = "bg-slate-900";\n');
    expect(r.messages).toContain('1:eslint-comments/require-description');
  });

  it('fails a redundant directive', async () => {
    const r = await lint('// eslint-disable-next-line da/no-tailwind-palette -- stale\nconst a = "p-2";\n');
    expect(r.messages).toEqual(['1:directive']);
  });

  it('fails a blanket disable, another form, inline config and other rules', async () => {
    for (const text of [
      '/* eslint-disable -- legacy */\nconst a = "bg-white";\n',
      '/* eslint-disable da/no-tailwind-palette -- legacy */\nconst a = "bg-white";\n',
      'const a = "bg-white"; // eslint-disable-line da/no-tailwind-palette -- legacy\n',
      '/* eslint da/no-tailwind-palette: off -- legacy */\nconst a = "bg-white";\n',
      '// eslint-disable-next-line no-console -- debug\nconsole.log(1);\n',
    ]) {
      const r = await lint(text);
      expect(r.messages.length, text).toBeGreaterThan(0);
    }
  });

  // Palette classes in a bundled JSON file would reach the page too, but
  // ESLint does not lint JSON: those inputs must hold none at all.
  const entryKeys = new Set(loadRegistry().map((t: { key: string }) => `${ENTRY_NS}:${t.key}`));
  const unlinted = async (inputs: string[]) => {
    const out: string[] = [];
    for (const p of inputs) {
      if (/^[\w-]+:/.test(p)) {
        // A registry tool's generated entry is imports and a mountTool call
        // (registry-entries.mjs's entrySource): no className. Any other
        // virtual module would be text no linted file holds. The wizard's
        // roles (#4839) are registry data, held like a bundled JSON file.
        if (p === ROLES_INPUT) {
          const n = jsonPaletteCount(rolesModuleSource().replace(/^export default /, '').replace(/;\n$/, ''));
          if (n) out.push(`${p}: registry roles with ${n} palette class(es)`);
        } else if (!entryKeys.has(p)) out.push(`${p}: unknown virtual module`);
        continue;
      }
      if (p.startsWith(resolve(PORTAL, 'node_modules') + '/')) continue;
      if (!p.startsWith(PORTAL + '/')) {
        out.push(`${p}: outside tools/portal, never linted`);
        continue;
      }
      if (p.endsWith('.json')) {
        const n = jsonPaletteCount(readFileSync(p, 'utf8'));
        if (n) out.push(`${p}: bundled JSON with ${n} palette class(es)`);
        continue;
      }
      if (await eslint.isPathIgnored(p)) {
        out.push(`${p}: ignored by eslint.config.mjs`);
        continue;
      }
      const cfg = await eslint.calculateConfigForFile(p);
      // The scope is every ratcheted rule's (#4404), not only the palette's.
      for (const rule of Object.keys(loadRatchetRules())) {
        if (JSON.stringify(cfg?.rules?.[rule]) !== '[2]') out.push(`${p}: ${rule} is not on`);
      }
    }
    return out;
  };
  it('lints every repo file the real build bundles (esbuild metafile)', async () => {
    const inputs = bundleInputs();
    expect(inputs).toContain(resolve(PORTAL, 'entries', 'mount-tool.jsx'));
    expect(await unlinted(inputs)).toEqual([]);
  }, 180_000);

  it('lints a file imported from anywhere in tools/portal, any JS suffix', async () => {
    const dir = mkdtempSync(resolve(PORTAL, '__parity_probe_'));
    try {
      const files = ['shared/a.mjs', 'shared/b.cjs', 'shared/c.mts', 'shared/d.cts', 'shared/e.ts',
        'nested/node_modules/pkg/index.js'];
      for (const f of files) {
        mkdirSync(dirname(resolve(dir, f)), { recursive: true });
        writeFileSync(resolve(dir, f), f.endsWith('.cjs') || f.endsWith('.cts')
          ? 'module.exports = "p-2";\n' : 'export default "p-2";\n');
      }
      writeFileSync(resolve(dir, 'entry.jsx'),
        files.map((f, i) => `import m${i} from './${f}';`).join('\n') + '\nexport default [' +
        files.map((_, i) => `m${i}`).join(', ') + '];\n');
      const inputs = bundleInputs(resolve(dir, 'entry.jsx'));
      for (const f of files) expect(inputs, f).toContain(resolve(dir, f));
      expect(await unlinted(inputs)).toEqual([]);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }, 180_000);

  it('counts palette classes in bundled JSON after decoding, keys included', () => {
    expect(jsonPaletteCount('{"cls": "\\u0074ext-red-500", "text-blue-500": [1, "bg-white p-2"]}')).toBe(3);
    expect(jsonPaletteCount('{"note": "p-2", "n": 5}')).toBe(0);
  });

  it('has no nested eslint.config.* (ESLint 10 would read it for its subtree)', () => {
    const found: string[] = [];
    const walk = (d: string) => {
      for (const e of readdirSync(d, { withFileTypes: true })) {
        const p = resolve(d, e.name);
        if (e.isDirectory()) {
          if (p !== resolve(PORTAL, 'node_modules')) walk(p);
        } else if (/^eslint\.config\.[cm]?[jt]s$/.test(e.name) && d !== PORTAL) {
          found.push(p);
        }
      }
    };
    walk(PORTAL);
    expect(found).toEqual([]);
  });
});
