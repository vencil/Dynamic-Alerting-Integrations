/**
 * Build-time Tailwind CSS (ADR-500): tailwind-build.mjs's reading of class
 * attributes, its checks and per-file baseline, the pinned Tailwind's darkMode
 * behaviour, and the real bundle end to end — including that dropping one
 * bundled file from the content makes the check fail, which is what keeps
 * "no class silently lost" true without committing the CSS.
 */
import { describe, it, expect, afterAll } from 'vitest';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { bundleInputs, PORTAL } from './helpers/bundle-inputs';
import {
  measure, compareBaseline, baselineOf, classAttributeTokens, contentFiles, cssClasses, stripSelectorStrings,
  generateTailwindCss, readSources, noCssReason, componentCssOf, shellCssOf, runtimeStyleAt,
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
type Tok = { token: string };
type Frag = { text: string };
const words = (code: string) => classAttributeTokens('/x.jsx', code);
const tokensOf = (code: string) => words(code).tokens.map((t: Tok) => t.token);
const empty = { noCss: {}, unresolved: {} };

describe('classAttributeTokens', () => {
  it('reads string, template and conditional className values', () => {
    const r = words(
      'const A = () => <div className={`p-3 ${on ? "bg-white" : \'bg-black\'} rounded`}><i className="m-1 mt-2" /></div>;'
    );
    expect(r.tokens.map((t: Tok) => t.token).sort()).toEqual(['bg-black', 'bg-white', 'm-1', 'mt-2', 'p-3', 'rounded']);
    expect(r.fragments).toEqual([]);
    expect(r.unresolved).toEqual([]);
  });

  it('reports a class cut by a runtime value, in a template and in a +', () => {
    const { fragments } = words(
      'const A = () => <><b className={`p-2 bg-${tone}-100`} /><i className={"text-" + size} /></>;'
    );
    expect(fragments.map((f: Frag) => f.text)).toEqual(['bg-', '-100', 'text-']);
  });

  it('does not read map keys, call arguments or comparisons as classes', () => {
    expect(tokensOf(
      'const A = () => <b className={MAP["primary"] || t("中文", "English") || (tab === "list" && "font-bold")} />;'
    )).toEqual(['font-bold']);
  });

  it('reads props that pass a className down', () => {
    expect(tokensOf('const A = () => <Icon iconClassName="w-4 h-4" />;')).toEqual(['w-4', 'h-4']);
  });

  it('follows identifiers into constants, nested maps and member / element access', () => {
    const r = words(`
      const SEV = { error: { badge: 'bg-red-50 text-red-700', bg: 'p-1' }, info: { badge: 'bg-blue-50' } };
      const base = 'rounded';
      const A = ({ sev }) => {
        const colors = SEV[sev];
        return <><b className={\`\${colors.badge} \${base}\`} /><i className={SEV.info.badge} /></>;
      };`);
    expect(r.tokens.map((t: Tok) => t.token).sort()).toEqual(
      ['bg-blue-50', 'bg-blue-50', 'bg-red-50', 'rounded', 'text-red-700']);
    expect(r.unresolved).toEqual([]);
  });

  it('catches a class assembled at runtime inside a constant', () => {
    const { fragments } = words('const c = `bg-${tone}-100`; const A = () => <div className={c} />;');
    expect(fragments.map((f: Frag) => f.text)).toEqual(['bg-', '-100']);
  });

  it('counts what it cannot follow: a prop, an import, a call', () => {
    const r = words(`import { cls } from './x';
      const A = ({ className }) => <><b className={className} /><i className={cls} /><u className={pick(1)} /></>;`);
    expect(r.unresolved.map((u: Frag) => u.text)).toEqual(['className', 'cls', 'pick(1)']);
  });

  it('reads the values later assigned to a declared variable, and what a comma or assignment yields', () => {
    const r = words(`
      const A = ({ on }) => {
        let bg = 'bg-slate-200';
        if (on) bg = 'bg-[color:var(--x)]/15';
        bg += ' ring-1';
        return <><b className={bg} /><i className={(on, 'p-2')} /><u className={(on = 'm-1')} /></>;
      };`);
    expect(r.tokens.map((t: Tok) => t.token).sort()).toEqual(
      ['bg-[color:var(--x)]/15', 'bg-slate-200', 'm-1', 'p-2', 'ring-1']);
    expect(r.unresolved).toEqual([]);
  });

  it('counts a variable with no initialiser, and an operator it does not know, as unresolved', () => {
    const r = words(`
      const A = ({ on }) => {
        let bg;
        bg = on ? 'bg-white' : 'bg-black';
        return <><b className={bg} /><i className={a - b} /><u className={a === b} /></>;
      };`);
    expect(r.unresolved.map((u: Frag) => u.text)).toEqual(['bg', 'a - b']);
  });
});

describe('contentFiles', () => {
  it('keeps Windows paths, with forward slashes, and drops node_modules and virtual modules', () => {
    expect(contentFiles([
      'C:\\repo\\tools\\portal\\src\\a.jsx', 'C:\\repo\\tools\\portal\\node_modules\\react\\index.js',
      '/repo/tools/portal/src/b.jsx', 'lucide-virtual:lucide-react', '<data:text/plain,x>',
    ])).toEqual(['C:/repo/tools/portal/src/a.jsx', '/repo/tools/portal/src/b.jsx']);
  });
});

describe('cssClasses', () => {
  it('reads selectors only: comments, url() and attribute values are not classes', () => {
    const got = cssClasses('/* see x.css and y.md */ .a{background:url(img.png)} [data-x=".b"] .c:not([hidden]){}');
    expect([...got].sort()).toEqual(['a', 'c']);
  });

  it('strips quoted strings, escapes included, in time linear in the input', () => {
    expect(stripSelectorStrings('a"x\\"y"b')).toBe('ab');
    expect(stripSelectorStrings("a'x\\'y'b")).toBe('ab');
    // An unterminated string of many escapes: an ambiguous pattern takes
    // seconds here (exponential); the unambiguous one, a few milliseconds.
    for (const q of ['"', "'"]) {
      const s = q + '\\!'.repeat(28);
      const t = performance.now();
      expect(stripSelectorStrings(s)).toBe(s);
      expect(performance.now() - t).toBeLessThan(500);
    }
  });
});

describe('measure + compareBaseline', () => {
  const css = '.p-3{padding:.75rem}.bg-white{--tw-bg-opacity:1}.sm\\:py-12{padding:3rem 0}';
  const run = (files: { path: string; text: string }[], baseline = empty, shellCss = '') =>
    compareBaseline(measure(css, files, { shellCss, root: tmp }), baseline);

  it('passes when every used class has CSS, and names the one that has none', () => {
    expect(run([src('ok.jsx', 'const A = () => <div className="p-3 sm:py-12 bg-white" />;')])).toEqual([]);
    const errors = run([src('bad.jsx', 'const A = () => <div className="p-3 text-gray-650" />;')]);
    expect(errors.some((e: string) => /bad\.jsx:1: class "text-gray-650" has no CSS.*1 use\(s\), baseline 0/.test(e))).toBe(true);
    expect(errors.some((e: string) => e.includes('no reason in noCssReason()'))).toBe(true);
  });

  it('accepts a class the shell stylesheet defines', () => {
    const a = src('shell.jsx', 'const A = () => <div className="back-home" />;');
    expect(run([a], empty, '.back-home{color:red}')).toEqual([]);
  });

  it('fails on a <style> made at runtime, whatever the baseline (CSP style-src, #4984)', () => {
    const cases = [
      'const A = () => <style>{`.spin{}`}</style>;',
      'const A = () => <style dangerouslySetInnerHTML={{ __html: ".x{}" }} />;',
      'const s = document.createElement("style");',
      "const e = React.createElement('style', null, '.x{}');",
    ];
    for (const [i, code] of cases.entries()) {
      const m = measure(css, [src(`style${i}.jsx`, code)], { root: tmp });
      expect(compareBaseline(m, baselineOf(m)), code).toEqual([expect.stringMatching(new RegExp(`style${i}\\.jsx:1: a <style> made at runtime`))]);
    }
    // A style *prop* goes through the CSSOM, which the CSP allows.
    const ok = measure(css, [src('prop.jsx', 'const A = () => <div style={{ width: 1 }} />; document.createElement("div");')], { root: tmp });
    expect(ok.errors).toEqual([]);
  });

  it('fails on a :not(*) rule and on a class assembled at runtime, whatever the baseline', () => {
    const a = src('frag.jsx', 'const A = () => <div className={`bg-${tone}-100`} />;');
    const m = measure(`${css}.dark\\:bg-black:not(*){--tw-bg-opacity:1}`, [a], { root: tmp });
    const errors = compareBaseline(m, baselineOf(m));
    expect(errors.some((e: string) => e.includes(':not(*) rule'))).toBe(true);
    expect(errors.some((e: string) => e.includes('assembled at runtime'))).toBe(true);
  });

  it('counts per file and class: a new use of a baselined class in another file fails', () => {
    const cls = 'wizard';
    expect(noCssReason(cls)).not.toBeNull();
    const a = src('a.jsx', `const A = () => <div className="p-3 ${cls}" />;`);
    const baseline = baselineOf(measure(css, [a], { root: tmp }));
    expect(compareBaseline(measure(css, [a], { root: tmp }), baseline)).toEqual([]);
    const b = src('b.jsx', `const B = () => <div className="${cls}" />;`);
    expect(run([a, b], baseline)).toEqual([
      `b.jsx:1: class "${cls}" has no CSS (not generated by Tailwind, not in the shell's stylesheets): 1 use(s), baseline 0`,
    ]);
    const a2 = src('a.jsx', `const A = () => <><div className="${cls}" /><i className="${cls}" /></>;`);
    expect(run([a2], baseline)[0]).toMatch(/2 use\(s\), baseline 1/);
  });

  it('fails when a count falls below the baseline, until the baseline is lowered', () => {
    const a = src('low.jsx', 'const A = ({ c }) => <div className={c} />;');
    const baseline = baselineOf(measure(css, [a], { root: tmp }));
    expect(baseline.unresolved).toEqual({ 'low.jsx': 1 });
    const fixed = src('low.jsx', 'const A = () => <div className="p-3" />;');
    expect(run([fixed], baseline)[0]).toMatch(/0 className expression\(s\).*baseline 1: lower/);
    const worse = src('low.jsx', 'const A = ({ c, d }) => <><div className={c} /><i className={d} /></>;');
    expect(run([worse], baseline)[0]).toMatch(/2 className expression\(s\) the check cannot follow.*baseline 1/);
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

  // #4531: an opacity modifier on a var() colour generates nothing; the alpha
  // goes into the colour with color-mix, which does generate a rule.
  it('fails an opacity modifier on a var() colour even when baselined; color-mix generates', async () => {
    const bad = 'ring-[color:var(--da-color-accent)]/40';
    const good = 'ring-[color:color-mix(in_srgb,var(--da-color-accent)_40%,transparent)]';
    expect(noCssReason(bad)).toBeNull();
    const f = src('alpha.jsx', `const A = () => <><i className="${bad}" /><b className="${good}" /></>;`);
    const css: string = await generateTailwindCss([f.path]);
    expect(css).toMatch(/--tw-ring-color:\s*color-mix\(in srgb,\s*var\(--da-color-accent\) 40%,\s*transparent\)/);
    const m = measure(css, [f], { root: tmp });
    expect(Object.keys(m.noCss['alpha.jsx'] ?? {})).toEqual([bad]);
    const errors: string[] = compareBaseline(m, baselineOf(m));
    expect(errors).toEqual([expect.stringMatching(/class "ring-\[color:var\(--da-color-accent\)\]\/40" has no CSS and no reason/)]);
  });

  it('autoprefixes, as the Play CDN did', async () => {
    // Tailwind writes no -moz- prefix for column-gap itself; autoprefixer does.
    const f = src('pfx.jsx', 'const A = () => <div className="gap-x-8" />;');
    expect(await generateTailwindCss([f.path])).toMatch(/-moz-column-gap:\s*2rem/);
  });
});

describe('runtimeStyleAt (the build outputs, #4984)', () => {
  it.each([
    'document.createElement("style")', "x.createElement('STYLE')", 'e.createElement(`style`,null)',
    'd.createElementNS(ns,"style")', '(0,b.jsx)("style",{children:a})', '(0,b.jsxs)("style",{})',
    '(0,p.createElement)("style",null)', '(0,p.createElementNS)(ns,"style")',
    'e.innerHTML="<style>a{}</style>"', "h.insertAdjacentHTML('beforeend','<STYLE media=x>')",
    'e.innerHTML=\'<div style="width:1px">\'', 'e.innerHTML="<b style=\\"x\\">"',
  ])('finds %s', (code) => {
    expect(runtimeStyleAt(`var a=1;${code};`)).toBeGreaterThan(0);
  });
  it.each([
    'createElement("div")', '(0,b.jsx)("div",{style:{width:1}})', 'e.style.width="1px"',
    'document.styleSheets', 't.push("style",n)', '"a style here"', 'el.dataset.style="x"',
    'let style="dark"', "var style = 'default'", 'e.innerHTML="<div data-style=1>"', 'a<b&&style="x"',
  ])('leaves %s', (code) => {
    expect(runtimeStyleAt(code)).toBe(-1);
  });
});

describe('shellCssOf (what jsx-loader.html links, #4984)', () => {
  const repo = (links: string) => {
    const root = mkdtempSync(join(tmp, 'shell-'));
    for (const [rel, text] of [
      ['docs/assets/jsx-loader.html', `<head>${links}</head>`],
      ['docs/assets/design-tokens.css', '.tok{}'],
      ['tools/portal/src/pages/loader.css', '.ldr{}'],
    ]) {
      const path = join(root, rel);
      mkdirSync(dirname(path), { recursive: true });
      writeFileSync(path, text);
    }
    return root;
  };
  const tokens = '<link rel="stylesheet" href="design-tokens.css">';
  const tw = '<link rel="stylesheet" href="../assets/dist/tailwind.css">';
  const loader = '<link rel="stylesheet" href="../assets/dist/page-loader.css">';

  it('reads each linked stylesheet, a page one from src/pages, and skips tailwind.css', async () => {
    expect(await shellCssOf(repo(tokens + tw + loader))).toBe('.tok{}.ldr{}');
  });
  it('does not credit a stylesheet the loader does not link, or links only in a comment', async () => {
    expect(await shellCssOf(repo(tokens + tw + `<!-- ${loader} -->`))).toBe('.tok{}');
    expect(await shellCssOf(repo(`${tokens}<!-- x --><!-- ${loader}`))).toBe('.tok{}');
    expect(await shellCssOf(repo(tokens + loader.replace('stylesheet', 'preload')))).toBe('.tok{}');
  });
  it('throws on a link it cannot read', async () => {
    await expect(shellCssOf(repo('<link rel="stylesheet" href="https://cdn.example/x.css">'))).rejects.toThrow(/cannot read/);
    await expect(shellCssOf(repo('<link rel="stylesheet" href="../assets/dist/page-gone.css">'))).rejects.toThrow(/ENOENT/);
  });
});

describe('the real bundle', () => {
  const baseline = JSON.parse(readFileSync(resolve(PORTAL, 'tailwind-baseline.json'), 'utf8'));
  const files: string[] = contentFiles(bundleInputs());

  it('matches the baseline exactly', async () => {
    const shellCss = await shellCssOf(REPO);
    const component = await componentCssOf(files, { repoRoot: REPO });
    expect(component.errors).toEqual([]);
    const css = await generateTailwindCss(files, undefined, component.text);
    expect(compareBaseline(measure(css, await readSources(files), { shellCss, root: REPO }), baseline)).toEqual([]);
  }, 120_000);

  it('ships each component .css in the generated CSS, and refuses one beside no bundled file', async () => {
    const component = await componentCssOf(files, { repoRoot: REPO });
    const names = component.files.map((f: string) => f.slice(PORTAL.length + 1).replace(/\\/g, '/'));
    expect(names).toEqual(expect.arrayContaining(['src/interactive/tools/_common/components/Loading.css']));
    const css = await generateTailwindCss(files, undefined, component.text);
    expect(css).toMatch(/@keyframes daSpin/);
    // Last, after every variant rule, as the <style> elements it replaces
    // were: a same-specificity hover:/md: class does not override it.
    const at = css.indexOf('@keyframes daSpin');
    expect(at).toBeGreaterThan(0);
    expect(css.slice(at)).not.toMatch(/\.(hover|focus|sm|md|lg)\\:/);
    expect(css.slice(0, at)).toMatch(/\.hover\\:/);
    const loading = files.find((f) => f.endsWith('/_common/components/Loading.jsx'));
    const without = await componentCssOf(files.filter((f) => f !== loading), { repoRoot: REPO });
    expect(without.errors).toEqual([expect.stringMatching(/Loading\.css: no bundled source next to it/)]);
  }, 120_000);

  it('fails it when one bundled file is left out of the content', async () => {
    const target = files.find((f) => f.endsWith('/tools/rbac-setup-wizard.jsx'));
    expect(target).toBeDefined();
    const component = await componentCssOf(files, { repoRoot: REPO });
    const css = await generateTailwindCss(files.filter((f) => f !== target), undefined, component.text);
    const errors: string[] = compareBaseline(measure(css, await readSources(files), { shellCss: await shellCssOf(REPO), root: REPO }), baseline);
    expect(errors.length).toBeGreaterThan(0);
    expect(errors.every((e) => e.includes('has no CSS'))).toBe(true);
  }, 120_000);
});
