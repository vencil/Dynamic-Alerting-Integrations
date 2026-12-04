/**
 * Build-time Tailwind CSS (ADR-015): tailwind-build.mjs's checks on their own,
 * the pinned Tailwind's darkMode behaviour, and the real bundle end to end —
 * including that dropping one bundled file from the content makes the check
 * fail, which is what keeps "no class silently lost" true without committing
 * the CSS.
 */
import { describe, it, expect, afterAll } from 'vitest';
import { mkdtempSync, writeFileSync, rmSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { bundleInputs, PORTAL } from './helpers/bundle-inputs';
import {
  checkCss, classAttributeTokens, contentFiles, cssClasses, generateTailwindCss,
  htmlStyleText, readSources,
// @ts-expect-error — plain JS module without types
} from '../tailwind-build.mjs';

const REPO = resolve(PORTAL, '..', '..');
const tmp = mkdtempSync(join(tmpdir(), 'tw-build-'));
afterAll(() => rmSync(tmp, { recursive: true, force: true }));

const src = (name: string, text: string) => {
  const path = join(tmp, name);
  writeFileSync(path, text);
  return { path, text };
};
const none = { nonStyleClasses: {}, knownUngenerated: new Set<string>() };

describe('classAttributeTokens', () => {
  const tokensOf = (code: string) => classAttributeTokens('/x.jsx', code);

  it('reads string, template and conditional className values', () => {
    const { tokens, fragments } = tokensOf(
      'const A = () => <div className={`p-3 ${on ? "bg-white" : \'bg-black\'} rounded`}><i className="m-1 mt-2" /></div>;'
    );
    expect(tokens.map((t: { token: string }) => t.token).sort()).toEqual(
      ['bg-black', 'bg-white', 'm-1', 'mt-2', 'p-3', 'rounded']);
    expect(fragments).toEqual([]);
  });

  it('reports a class cut by a runtime value, in a template and in a +', () => {
    const { fragments } = tokensOf(
      'const A = () => <><b className={`p-2 bg-${tone}-100`} /><i className={"text-" + size} /></>;'
    );
    expect(fragments.map((f: { text: string }) => f.text)).toEqual(['bg-', '-100', 'text-']);
  });

  it('does not read map keys, call arguments or comparisons as classes', () => {
    const { tokens } = tokensOf(
      'const A = () => <b className={MAP["primary"] || t("中文", "English") || (tab === "list" && "font-bold")} />;'
    );
    expect(tokens.map((t: { token: string }) => t.token)).toEqual(['font-bold']);
  });

  it('reads props that pass a className down', () => {
    const { tokens } = tokensOf('const A = () => <Icon iconClassName="w-4 h-4" />;');
    expect(tokens.map((t: { token: string }) => t.token)).toEqual(['w-4', 'h-4']);
  });
});

describe('checkCss', () => {
  const css = '.p-3{padding:.75rem}.bg-white{--tw-bg-opacity:1}.sm\\:py-12{padding:3rem 0}';

  it('passes when every used class has CSS, and names the one that has none', () => {
    const ok = src('ok.jsx', 'const A = () => <div className="p-3 sm:py-12 bg-white" />;');
    expect(checkCss(css, [ok], none)).toEqual([]);
    const bad = src('bad.jsx', 'const A = () => <div className="p-3 text-gray-650" />;');
    const errors = checkCss(css, [bad], none);
    expect(errors).toHaveLength(1);
    expect(errors[0]).toMatch(/"text-gray-650" is used but no CSS defines it/);
  });

  it('accepts a class the shell stylesheet or the file\'s own <style> defines', () => {
    const a = src('shell.jsx', 'const A = () => <><div className="back-home" /><style>{`.spin{}`}</style><i className="spin" /></>;');
    expect(checkCss(css, [a], { ...none, shellCss: htmlStyleText('<style>.back-home{color:red}</style>') })).toEqual([]);
  });

  it('fails on a :not(*) rule (a dark: class) and on a class assembled at runtime', () => {
    const a = src('frag.jsx', 'const A = () => <div className={`bg-${tone}-100`} />;');
    const errors = checkCss(`${css}.dark\\:bg-black:not(*){--tw-bg-opacity:1}`, [a], none);
    expect(errors.some((e: string) => e.includes(':not(*) rule'))).toBe(true);
    expect(errors.some((e: string) => e.includes('assembled at runtime'))).toBe(true);
  });

  it('fails on a list entry no source uses any more, or one Tailwind now generates', () => {
    const a = src('lists.jsx', 'const A = () => <div className="p-3" />;');
    expect(checkCss(css, [a], { nonStyleClasses: { hook: 'x' }, knownUngenerated: new Set(['gone', 'p-3']) }))
      .toEqual([
        'NON_STYLE_CLASSES lists "hook", which no className uses any more: remove it',
        'KNOWN_UNGENERATED lists "gone", which no className uses any more: remove it',
        'KNOWN_UNGENERATED lists "p-3", which Tailwind now generates: remove it',
      ]);
  });
});

describe('the pinned Tailwind with tailwind.config.mjs', () => {
  it('turns dark: into a never-matching rule, never into a media query or .dark', async () => {
    const f = src('dark.jsx', 'const A = () => <div className="p-3 dark:bg-black" />;');
    const css: string = await generateTailwindCss([f.path]);
    const rules = css.split('}').filter((r) => r.includes('dark\\:bg-black'));
    expect(rules.length).toBeGreaterThan(0);
    expect(rules.every((r) => r.includes(':not(*)'))).toBe(true);
    expect(css).not.toMatch(/prefers-color-scheme|\.dark\s/);
  });

  it('cssClasses unescapes selectors back to the class as written', async () => {
    const f = src('esc.jsx', 'const A = () => <div className="sm:py-12 w-1/2 bg-[color:var(--x)] 2xl:p-4" />;');
    const got = cssClasses(await generateTailwindCss([f.path]));
    for (const c of ['sm:py-12', 'w-1/2', 'bg-[color:var(--x)]', '2xl:p-4']) expect(got.has(c)).toBe(true);
  });
});

describe('the real bundle', () => {
  const shellCss = readFileSync(resolve(REPO, 'docs/assets/design-tokens.css'), 'utf8')
    + htmlStyleText(readFileSync(resolve(REPO, 'docs/assets/jsx-loader.html'), 'utf8'));
  const files: string[] = contentFiles(bundleInputs());

  it('passes the check', async () => {
    const css = await generateTailwindCss(files);
    expect(checkCss(css, await readSources(files), { shellCss })).toEqual([]);
  }, 120_000);

  it('fails it when one bundled file is left out of the content', async () => {
    // The file whose classes no other file repeats, so dropping it must lose some.
    const target = files.find((f) => f.endsWith('/tools/rbac-setup-wizard.jsx'));
    expect(target).toBeDefined();
    const css = await generateTailwindCss(files.filter((f) => f !== target));
    const errors: string[] = checkCss(css, await readSources(files), { shellCss });
    expect(errors.length).toBeGreaterThan(0);
    expect(errors.every((e) => e.includes('no CSS defines it'))).toBe(true);
  }, 120_000);

});
