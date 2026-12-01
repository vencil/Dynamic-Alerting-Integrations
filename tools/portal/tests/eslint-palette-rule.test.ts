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
import { readFileSync } from 'node:fs';
// @ts-expect-error — plain JS module without types
import { noTailwindPalette, paletteRegExp, loadPalette, checkPalette } from '../eslint-rules/no-tailwind-palette.js';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');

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

  it('lints what build.mjs bundles: src and entries, all four suffixes', async () => {
    const build = readFileSync(resolve(PORTAL, 'build.mjs'), 'utf8');
    expect(build).toContain('filter: /\\.(jsx|js|ts|tsx)$/');
    for (const dir of ['src', 'entries']) {
      for (const ext of ['js', 'jsx', 'ts', 'tsx']) {
        const file = resolve(PORTAL, dir, `x/__probe__.${ext}`);
        expect(await eslint.isPathIgnored(file), file).toBe(false);
        const cfg = await eslint.calculateConfigForFile(file);
        expect(cfg.rules['da/no-tailwind-palette'], file).toEqual([2]);
      }
    }
  });
});
