/**
 * da/no-hardcoded-hex, da/no-hardcoded-px, da/no-saturated-text-token
 * (#4404, ADR-013) — each rule on its own (RuleTester), the real files the
 * old line-based scan went blind on (a `/*` inside a string blanked the rest),
 * and ratchet-rules.json as the one list of ratcheted rules.
 *
 * The scope (every file the bundle reads) and the directive policy are the
 * same config blocks as the palette rule: eslint-palette-rule.test.ts checks
 * them for every rule in ratchet-rules.json.
 */
import { describe, it, expect, afterAll } from 'vitest';
import { ESLint, RuleTester } from 'eslint';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { readFileSync } from 'node:fs';
// @ts-expect-error — plain JS module without types
import { noHardcodedHex, noHardcodedPx, noSaturatedTextToken } from '../eslint-rules/design-tokens.js';
// @ts-expect-error — plain JS module without types
import plugin, { loadRatchetRules } from '../eslint-rules/index.js';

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

const hex = (...values: string[]) => values.map((h) => ({ messageId: 'hex', data: { hex: h } }));
const px = (...pairs: [string, string][]) =>
  pairs.map(([v, prop]) => ({ messageId: 'px', data: { px: v, prop } }));
const tok = (...tokens: string[]) => tokens.map((token) => ({ messageId: 'token', data: { token } }));

ruleTester.run('da/no-hardcoded-hex', noHardcodedHex, {
  valid: [
    // Comments are not code.
    '// color: #abcdef\nconst a = 1;',
    '/* #abcdef (PR #153) */ const a = 1;',
    '/** JSDoc #ef4444 */\nfunction f() {}',
    // White / black are allowed, any case.
    'const a = "#fff #000 #FFFFFF #000000";',
    // Not a color: an entity, a hex run continued by a word or `-`, too few digits.
    'const a = "&#8987; #dba-alerts #abcdefg #ab #12345";',
    // A JSX entity decodes to a character, not to `#…`.
    'const el = <span title="&#9888;">&#8987;</span>;',
    // Tokens are fine.
    'const a = { color: "var(--da-color-fg)" };',
    // A regex literal is not a string the DOM gets.
    'const re = /#abcdef/;',
    // Code, not a string.
    'class A { #abc = 1; }',
  ],
  invalid: [
    { code: 'const a = "#abcdef";', errors: hex('#abcdef') },
    { code: 'const a = { color: "#ABC", bg: "#11223344", b: "#1234" };', errors: hex('#ABC', '#11223344', '#1234') },
    { code: 'const a = `border: 1px solid #ef4444; ${x} #f59e0b`;', errors: hex('#ef4444', '#f59e0b') },
    { code: 'const el = <div style={{ color: "#3b82f6" }}>#22c55e</div>;', errors: hex('#3b82f6', '#22c55e') },
    // The cooked value is what reaches the DOM.
    { code: 'const a = "\\u0023abcdef";', errors: hex('#abcdef') },
    // A `/*` or `//` inside a string opens no comment: the code after it is checked.
    { code: "const s = 'du -sh /* | sort';\nconst a = '#abcdef';", errors: hex('#abcdef') },
    { code: "const s = 'a // b';\nconst a = '#abcdef';", errors: hex('#abcdef') },
    { code: 'const s = `- \'${t}/**\'`;\nconst a = "#abcdef";', errors: hex('#abcdef') },
    // Code after a lone \r or U+2028 line break is code.
    { code: '// c\rconst a = "#abcdef";', errors: hex('#abcdef') },
    { code: '// c const a = "#abcdef";', errors: hex('#abcdef') },
    // A trailing comment does not hide the value on its line.
    { code: "const a = { color: '#abcdef' /* note */ };", errors: hex('#abcdef') },
  ],
});

ruleTester.run('da/no-hardcoded-px', noHardcodedPx, {
  valid: [
    // Hairlines and borders.
    "const el = <div style={{ border: '1px solid var(--da-color-border)', borderWidth: 2, outline: '0px' }} />;",
    "const el = <div style={{ borderTop: '0.5px solid', margin: 0, top: '1.5px' }} />;",
    // Not px.
    "const el = <div style={{ width: '100%', height: '50vh', fontSize: '1.2em', gap: '1rem', gridTemplateColumns: '1fr 2fr', transition: 'all 300ms' }} />;",
    // React does not append px to these numbers, nor to their vendor-prefixed forms.
    'const el = <div style={{ WebkitLineClamp: 3, MozOrder: 5, OFlex: 4, msFlexGrow: 6, WebkitBoxFlex: 9 }} />;',
    'const el = <div style={{ zIndex: 10, opacity: 0.5, flex: 1, fontWeight: 600, lineHeight: 1.5, order: 3, flexGrow: 4 }} />;',
    // A string number is not px either (and fontWeight '600' is a weight).
    "const el = <div style={{ fontWeight: '600' }} />;",
    // CSS custom properties keep their number.
    "const el = <div style={{ '--cols': 12 }} />;",
    // Tokens and computed lengths.
    "const el = <div style={{ padding: 'var(--da-space-3)', height: `${h}px`, width: n }} />;",
    // Not a style object: another attribute, a variable not named as a style.
    "const s = { padding: '12px' };",
    "const styles = { td: { padding: '12px' } };",
    "const el = <Chart data={{ padding: '12px' }} />;",
    // A style object passed through a variable is not followed (known limit).
    "const s = { padding: '12px' }; const el = <div style={s} />;",
    // HTML-ish text that is not a style attribute, and a style attribute without px.
    "const html = '<div data-style=\"padding: 12px\">';",
    "const html = '<div x-style=\"padding: 12px\" ng:style=\"top: 9px\">';",
    "const html = '<div data-style=\"x\">12px</div>';",
    "const html = '<div style=\"margin: 0 auto; width: 100%\">';",
    // A comment in the style object is not a value.
    "const el = <div style={{ /* padding: '12px' */ margin: 0 }} />;",
  ],
  invalid: [
    { code: "const el = <div style={{ padding: '12px' }} />;", errors: px(['12px', 'padding']) },
    { code: 'const el = <div style={{ fontSize: 14, marginTop: -8 }} />;', errors: px(['14px', 'fontSize'], ['8px', 'marginTop']) },
    // Every px number in a value, not only the first.
    { code: "const el = <div style={{ padding: '2px 8px', margin: '0 12px 4px' }} />;", errors: px(['8px', 'padding'], ['12px', 'margin'], ['4px', 'margin']) },
    { code: "const el = <div style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }} />;", errors: px(['200px', 'gridTemplateColumns']) },
    // A multi-line style object: each line is in it.
    { code: "const el = <div style={{\n  display: 'flex',\n  maxWidth: '900px',\n}} />;", errors: px(['900px', 'maxWidth']) },
    // Every branch of a ternary, and a style that is itself a ternary.
    { code: "const el = <div style={{ padding: compact ? '4px' : '12px' }} />;", errors: px(['4px', 'padding'], ['12px', 'padding']) },
    { code: "const el = <div style={on ? { width: '16px' } : { width: '24px' }} />;", errors: px(['16px', 'width'], ['24px', 'width']) },
    // A template chunk, and a quoted key.
    { code: "const el = <div style={{ borderLeft: `4px solid ${c}`, 'min-width': '120px' }} />;", errors: px(['4px', 'borderLeft'], ['120px', 'min-width']) },
    // Spread siblings still count.
    { code: "const el = <td style={{ ...styles.td, minWidth: '120px' }} />;", errors: px(['120px', 'minWidth']) },
    // A spread of a conditional object literal.
    { code: 'const el = <div style={{ ...(open && { padding: 12 }) }} />;', errors: px(['12px', 'padding']) },
    { code: "const el = <div style={{ margin: 0, ...(wide ? { width: '640px' } : { width: '320px' }) }} />;", errors: px(['640px', 'width'], ['320px', 'width']) },
    // An object literal passed to a call inside the style attribute.
    { code: 'const el = <div style={merge(base, { padding: 12 })} />;', errors: px(['12px', 'padding']) },
    { code: "const el = <div style={Object.assign({}, { top: '24px' })} />;", errors: px(['24px', 'top']) },
    // A variable named `style` or ending in `Style`.
    { code: "const style = { padding: '12px' };", errors: px(['12px', 'padding']) },
    { code: 'const badgeStyle = cond ? { fontSize: 11 } : {};', errors: px(['11px', 'fontSize']) },
    // A prefix is not a unitless property on its own: `WebkitPadding` is px.
    { code: 'const el = <div style={{ WebkitPaddingStart: 12 }} />;', errors: px(['12px', 'WebkitPaddingStart']) },
    // An HTML style attribute in generated markup (string or template); the
    // value runs to the quote that opened it, past the other kind of quote.
    { code: 'const html = `<div style="font-family: \'Arial\'; padding: 12px">`;', errors: px(['12px', 'padding']) },
    { code: 'const html = `<div style=\'font-family: "Inter"; margin: 16px\'>`;', errors: px(['16px', 'margin']) },
    { code: 'const html = \'<div style="padding: 12px; margin: 0">\';', errors: px(['12px', 'padding']) },
    { code: 'const html = `<td style="width: ${w}px; min-width: 120px">`;', errors: px(['120px', 'min-width']) },
  ],
});

ruleTester.run('da/no-saturated-text-token', noSaturatedTextToken, {
  valid: [
    // The AA text variants and the soft backgrounds.
    'const a = "text-[color:var(--da-color-error-text)] bg-[color:var(--da-color-error-soft)]";',
    "const s = { color: 'var(--da-color-warning-text)' };",
    // Saturated is right for strokes, borders, backgrounds and SVG paint.
    "const s = { borderColor: 'var(--da-color-error)', background: 'var(--da-color-error)', fill: 'var(--da-color-warning)', stroke: 'var(--da-color-error)' };",
    'const a = "border-[color:var(--da-color-error)] bg-[color:var(--da-color-warning)]";',
    // info / success pass AA as text.
    "const s = { color: 'var(--da-color-info)', text: 'var(--da-color-success)' };",
    // A sibling background on the same line is not the foreground.
    "const s = { color: 'var(--da-color-tag-fg)', background: 'var(--da-color-error)' };",
    "const css = 'color: var(--da-color-fg); background: var(--da-color-error)';",
    // Hyphenated CSS keys are not `color`.
    "const css = 'background-color: var(--da-color-error); border-color: var(--da-color-warning)';",
    // Indirection is not followed (known limit).
    "const c = 'var(--da-color-error)'; const s = { color: c };",
    // Comments are not code.
    "// color: 'var(--da-color-error)'\nconst a = 1;",
    "/* text-[color:var(--da-color-error)] */ const a = 1;",
  ],
  invalid: [
    // (c1) the Tailwind class, in a className and in a colors-map class string.
    { code: 'const el = <span className="text-[color:var(--da-color-error)]" />;', errors: tok('error') },
    { code: "const m = { text: 'text-[color:var(--da-color-warning)] font-bold' };", errors: tok('warning') },
    { code: 'const a = `p-2 ${x} text-[color:var(--da-color-error)]`;', errors: tok('error') },
    // (c2) a foreground key with the bare token, any ternary / logical branch.
    { code: "const s = { color: 'var(--da-color-error)' };", errors: tok('error') },
    { code: "const s = { textColor: 'var(--da-color-warning)', 'color': 'var(--da-color-error)' };", errors: tok('warning', 'error') },
    { code: "const s = { color: over ? 'var(--da-color-error)' : near ? 'var(--da-color-warning)' : 'var(--da-color-success)' };", errors: tok('error', 'warning') },
    { code: "const s = { color: bad && 'var(--da-color-error)' };", errors: tok('error') },
    { code: "const s = { color: isOutlier ? 'var(--da-color-error)' : 'var(--da-color-error-text)' };", errors: tok('error') },
    { code: 'const s = { color: `var(--da-color-warning)` };', errors: tok('warning') },
    { code: "const el = <span style={{ color: 'var(--da-color-error)' }} />;", errors: tok('error') },
    // (c2) a CSS declaration inside a string, spaced or not.
    { code: "const css = '.x{color:var(--da-color-error)}';", errors: tok('error') },
    { code: "const s = { text: 'color:var(--da-color-warning)' };", errors: tok('warning') },
    { code: "const css = '.x { color: var(--da-color-error); }';", errors: tok('error') },
    { code: 'const html = `<span style="color: var(--da-color-warning)">!</span>`;', errors: tok('warning') },
    // Counted once: a class string under a foreground key is (c1) only.
    { code: "const m = { color: 'text-[color:var(--da-color-error)]' };", errors: tok('error') },
    // A `/*` inside a string opens no comment.
    { code: "const s = 'rm -rf /tmp/*';\nconst t = { color: 'var(--da-color-error)' };", errors: tok('error') },
    // The whole value counts: a call's arguments, a template interpolation.
    { code: "const s = { color: pick('x', 'var(--da-color-error)') };", errors: tok('error') },
    { code: "const s = { color: `${bad ? 'var(--da-color-error)' : ''}` };", errors: tok('error') },
    { code: "const s = { textColor: fmt(`${lvl > 2 ? 'var(--da-color-warning)' : 'var(--da-color-fg)'}`) };", errors: tok('warning') },
    // Counted once under nested foreground keys.
    { code: "const s = { color: { text: 'var(--da-color-error)' } };", errors: tok('error') },
  ],
});

describe('ratchet-rules.json is the one list of ratcheted rules', () => {
  const rules = loadRatchetRules();

  it('names every da/* rule of the plugin, and nothing else', () => {
    expect(Object.keys(rules).sort()).toEqual(Object.keys(plugin.rules).map((r: string) => `da/${r}`).sort());
  });

  it('gives each rule its own bypass lint-name', () => {
    const names = Object.values(rules).map((e) => (e as { bypass: string }).bypass);
    expect(new Set(names).size).toBe(names.length);
  });

  it('turns every listed rule on in every config block', async () => {
    const eslint = new ESLint({ cwd: PORTAL });
    for (const f of ['src/__probe__.jsx', 'src/__probe__.cjs', 'src/__probe__.tsx', 'x/__probe__.mjs']) {
      const cfg = await eslint.calculateConfigForFile(resolve(PORTAL, f));
      for (const r of Object.keys(rules)) expect(JSON.stringify(cfg?.rules?.[r]), `${f} ${r}`).toBe('[2]');
    }
  });
});

describe('through tools/portal/eslint.config.mjs, on the files the old scan went blind in', () => {
  const eslint = new ESLint({ cwd: PORTAL });
  // lintText applies no bulk suppressions, so the real files' palette
  // reports come back too: only these three rules (and directives) are kept.
  const ours = new Set([null, 'da/no-hardcoded-hex', 'da/no-hardcoded-px', 'da/no-saturated-text-token']);
  const lint = async (text: string, filePath: string) => {
    const [r] = await eslint.lintText(text, { filePath: resolve(PORTAL, filePath) });
    return r.messages.filter((m) => ours.has(m.ruleId)).map((m) => `${m.line}:${m.ruleId ?? 'directive'}`);
  };
  const insertAfter = (text: string, line: number, add: string) => {
    const lines = text.split('\n');
    lines.splice(line, 0, add);
    return lines.join('\n');
  };

  it("runbook-viewer.jsx: the line after `cmd: 'du -sh /* | …'` is checked", async () => {
    const rel = 'src/interactive/tools/runbook-viewer.jsx';
    const text = readFileSync(resolve(PORTAL, rel), 'utf8');
    // Found by content, not by a line number, so an edit above it (#4449 dropped a
    // frontmatter line) moves the probe with it instead of breaking the test.
    const at = text.split('\n').findIndex((l) => l.includes("cmd: 'du -sh /* |"));
    expect(at).toBeGreaterThanOrEqual(0);
    const probe = "      { step: '#abcdef', cmd: 'x', color: 'var(--da-color-error)' },";
    const n = at + 2;
    expect(await lint(insertAfter(text, at + 1, probe), rel)).toEqual([
      `${n}:da/no-hardcoded-hex`, `${n}:da/no-saturated-text-token`,
    ]);
  });

  it('cicd-setup-wizard generators.js: code after the `${t}/**` template is checked', async () => {
    const rel = 'src/interactive/tools/cicd-setup-wizard/utils/generators.js';
    const text = readFileSync(resolve(PORTAL, rel), 'utf8');
    expect(text.split('\n')[406]).toContain("'${t}/**'");
    // The old scan blanked from line 407 to the end of the file.
    const appended = `${text.replace(/\n$/, '')}\nexport const __probe = '#abcdef';\n`;
    const n = appended.split('\n').length - 1;
    expect(await lint(appended, rel)).toEqual([`${n}:da/no-hardcoded-hex`]);
  });

  it('accepts a disable-next-line directive for each rule, in JSX too', async () => {
    const r = await lint(
      'const el = (\n  <div>\n'
      + '    {/* eslint-disable-next-line da/no-hardcoded-px -- page content max width */}\n'
      + "    <div style={{ maxWidth: '900px' }} />\n"
      + '  </div>\n);\n'
      + '// eslint-disable-next-line da/no-hardcoded-hex -- brand color of a third party\n'
      + 'const a = "#1da1f2";\n'
      + '// eslint-disable-next-line da/no-saturated-text-token -- decorative icon\n'
      + "const s = { color: 'var(--da-color-warning)' };\n",
      'src/__probe__.jsx',
    );
    expect(r).toEqual([]);
  });

  it('no longer honours the old /* token-exempt */ marker', async () => {
    const r = await lint("const s = { color: '#abcdef' /* token-exempt */ };\n", 'src/__probe__.jsx');
    expect(r).toEqual(['1:da/no-hardcoded-hex']);
  });
});
