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
    // Digits only and not styling: an issue number (#4476) in prose, a
    // description property, a template of help text, a bare parenthesis
    // after a CSS-looking `word:` (a function's parenthesis would be CSS).
    "const r = { desc: 'busiest instance (#3778)' };",
    "const r = { desc: 'Nichter tiers: busy 10-30, high 30-50 (#944)' };",
    'const t = `see PR #4473 and issue #1302 for the history`;',
    'const el = <p>Fixed in #123</p>;',
    'const el = <Note title="see #1302" />;',
    "const a = ['#1302 note', 'tracked in #944'];",
    "const s = 'Fixed: #123';",
    // Not color slots: names that only start with a color word, link
    // targets, JSX text shown to the reader, a markdown link label.
    "const r = { backgroundJob: 'job #123', fillRate: 'see #456' };",
    'const a = <a href="#303">x</a>;',
    'const a = <Link to={on ? "#303" : "#304"} />;',
    "const html = '<a href=\"#303\">see</a>';",
    'const el = <p>#304</p>;',
    "const t = 'see [#4404](https://example.invalid)';",
    'const a = <Link to="/a#303" />;',
    "const a = <a href={'#' + id}>x</a>;",
    'const u = <use xlink:href="#303" />;',
    // Pinned as-is: inside a data URI a markup `href` stays an anchor when a
    // `;param` cuts the declaration scan (its invalid twin has none).
    "const u = 'data:image/svg+xml;utf8,<use href=\"#333\"/>';",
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
    // Digits-only hex is a color where the text is styling (#4476): the hex
    // alone, a CSS declaration, a markup attribute, a color-named slot.
    { code: "const a = ['#333', '#666'];", errors: hex('#333', '#666') },
    // A Tailwind arbitrary value, a CSS function, a style assignment, a call
    // argument under a color property.
    { code: 'const el = <div className="bg-[#333] hover:text-[color:#444]" />;', errors: hex('#333', '#444') },
    { code: 'const el = <div className="[background:#333] hover:[border-color:#444]" />;', errors: hex('#333', '#444') },
    // The link exemption is for JSX attributes and markup `href` only: an
    // object property named `to` / `id` is not a link, and a `data:` URI is
    // the resource itself, whatever attribute holds it.
    { code: "const g = { from: '#111', to: '#222' }; const h = { id: '#333' };", errors: hex('#111', '#222', '#333') },
    { code: 'const el = <img src={`data:image/svg+xml,<svg><rect fill="#333"/></svg>`} />;', errors: hex('#333') },
    // The whole template is the data URI its first chunk opens, in any case.
    { code: 'const el = <img src={`data:image/svg+xml,<svg>${a}<rect fill="#333"/></svg>`} />;', errors: hex('#333') },
    { code: 'const el = <a href={`data:text/html,${x}<b style="color:#333">`}>x</a>;', errors: hex('#333') },
    { code: 'const el = <img src={`DATA:image/svg+xml,<rect fill="#333"/>`} />;', errors: hex('#333') },
    // Pinned as-is: with no `;param`, `data:` reads as a CSS declaration, so
    // the markup `href` in the URI is reported (its valid twin has `;utf8`).
    { code: "const u = 'data:image/svg+xml,<use href=\"#333\"/>';", errors: hex('#333') },
    // An SVG animation element's `to` is the animated value, not a link.
    { code: 'const el = <svg><animate to="#333" /><set to="#444" /></svg>;', errors: hex('#333', '#444') },
    // In a markup string only `href` / `xlink:href` are links: SVG `to` is a value.
    { code: "const svg = '<animate attributeName=\"fill\" to=\"#333\" />';", errors: hex('#333') },
    // A bare number in a non-link attribute has a color's shape: reported,
    // and one suppression is the cost of the false positive.
    { code: 'const el = <span title="#305" aria-label="#304" />;', errors: hex('#305', '#304') },
    { code: "const g = 'linear-gradient(#111, #222)';", errors: hex('#111', '#222') },
    { code: "el.style.border = '1px solid #333'; el.style.backgroundColor = on ? '#1234' : x;", errors: hex('#333', '#1234') },
    { code: "const s = { boxShadow: fmt('0 0 4px #123') };", errors: hex('#123') },
    { code: "const css = 'border: 1px solid #333; color:#444';", errors: hex('#333', '#444') },
    { code: 'const css = `.x{box-shadow:0 0 0 1px #555}`;', errors: hex('#555') },
    { code: "const css = 'background: linear-gradient(#111, #222)';", errors: hex('#111', '#222') },
    { code: 'const svg = `<rect fill="#999" stroke=#888 />`;', errors: hex('#999', '#888') },
    { code: "const s = { border: '1px solid #333', boxShadow: on ? '0 0 4px #123456' : 'none' };", errors: hex('#333', '#123456') },
    { code: 'const s = { borderColor: `${w} #777` };', errors: hex('#777') },
    { code: 'const el = <rect fill="#1234" stopColor={dark ? "#2345" : x} />;', errors: hex('#1234', '#2345') },
    // A letter a–f makes it a color whatever the context.
    { code: "const r = { desc: 'tracked in (#12ab)' };", errors: hex('#12ab') },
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
    "const el = <Chart data={{ padding: '12px' }} />;",
    // Names that cannot be followed in this file: a parameter, an import, a
    // reassigned variable, a computed member (known limit).
    'const C = ({ s }) => <div style={s} />;',
    "import s from './s.js'; const el = <div style={s.td} />;",
    "let s = { padding: '12px' }; s = {}; const el = <div style={s} />;",
    "const t = { a: { padding: '12px' } }; const el = <div style={t[k]} />;",
    // A stylesheet's plain (non-object) entry is not a style object.
    "const styles = { gap: '12px' };",
    // px() of a non-literal, and a call not named px.
    'const el = <div style={{ padding: px(n), margin: rem(12) }} />;',
    // A JS / JSON object written into a string is not a CSS block.
    'const code = \'{"padding": "12px"}\';',
    "const code = 'function f() { return x; }';",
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
    // A stylesheet: every entry of `styles` / `…Styles` is a style object (#4476).
    { code: "const styles = { td: { padding: '12px' }, th: { fontSize: 14 } };", errors: px(['12px', 'padding'], ['14px', 'fontSize']) },
    { code: 'const cardStyles = { badge: (c) => ({ marginTop: 6 }) };', errors: px(['6px', 'marginTop']) },
    // A style object reached through a name declared in this file, counted once.
    { code: "const s = { padding: '12px' }; const el = <div style={s} />;", errors: px(['12px', 'padding']) },
    { code: "const t = { td: { width: '80px' } }; const el = <td style={t.td} />;", errors: px(['80px', 'width']) },
    { code: 'const base = { margin: 8 }; const el = <div style={{ ...base, top: 4 }} />;', errors: px(['8px', 'margin'], ['4px', 'top']) },
    { code: "const styles = { td: { padding: '12px' } }; const a = <td style={styles.td} />; const b = <td style={{ ...styles.td }} />;", errors: px(['12px', 'padding']) },
    { code: 'const boxStyle = { gap: 10 }; const el = <div style={on ? boxStyle : null} />;', errors: px(['10px', 'gap']) },
    // `px(12)`: a call named px with a number.
    { code: 'const el = <div style={{ padding: px(12), margin: px(-8), top: px(1) }} />;', errors: px(['12px', 'padding'], ['8px', 'margin']) },
    // A CSS block in a string: a <style> element, textContent, generated CSS.
    { code: 'const el = <style>{`.x { padding: 12px; margin: 0 }\\n.y{top:9px}`}</style>;', errors: px(['12px', 'padding'], ['9px', 'top']) },
    { code: "el.textContent = 'input::-webkit-slider-thumb { width: 18px; height: 18px; }';", errors: px(['18px', 'width'], ['18px', 'height']) },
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
    // Names are followed (#1075), but only to what reaches the foreground:
    // a name used as a background, the -text variant, a parameter (a JSX
    // prop handed down by another component; known limit), a reassigned
    // variable, an object picked whole.
    "const c = 'var(--da-color-error)'; const s = { background: c, borderColor: c };",
    "const c = 'var(--da-color-error-text)'; const s = { color: c };",
    'function Tag({ accent }) { return { color: accent }; }',
    "let c = 'var(--da-color-error)'; c = 'var(--da-color-fg)'; const s = { color: c };",
    "const SEV = { crit: { fg: 'var(--da-color-error-text)', bg: 'var(--da-color-error)' } }; const s = { color: SEV.crit.fg };",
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
    // Through a name this file declares (#1075): a const, a chain of them,
    // a ternary of names, a member of an object literal, a `${…}`.
    { code: "const c = 'var(--da-color-error)'; const s = { color: c };", errors: tok('error') },
    { code: "const a = 'var(--da-color-warning)'; const b = a; const el = <i style={{ color: b }} />;", errors: tok('warning') },
    { code: "const bad = 'var(--da-color-error)'; const ok = 'var(--da-color-fg)'; const s = { color: x ? bad : ok };", errors: tok('error') },
    { code: "const SEV = { crit: { fg: 'var(--da-color-error)' } }; const s = { color: SEV.crit.fg };", errors: tok('error') },
    { code: "const c = x ? 'var(--da-color-warning)' : 'var(--da-color-fg)'; const s = { textColor: `${c}` };", errors: tok('warning') },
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

  it("runbook-viewer.jsx: the line after `cmd: 'du -sh …/data/* | …'` is checked", async () => {
    const rel = 'src/interactive/tools/runbook-viewer.jsx';
    const text = readFileSync(resolve(PORTAL, rel), 'utf8');
    // Found by content, not by a line number, so an edit above it (#4449 dropped a
    // frontmatter line) moves the probe with it instead of breaking the test.
    const at = text.split('\n').findIndex((l) => l.includes("cmd: 'du -sh /usr/share/elasticsearch/data/* |"));
    expect(at).toBeGreaterThanOrEqual(0);
    const probe = "      { step: '#abcdef', cmd: 'x', color: 'var(--da-color-error)' },";
    const n = at + 2;
    expect(await lint(insertAfter(text, at + 1, probe), rel)).toEqual([
      `${n}:da/no-hardcoded-hex`, `${n}:da/no-saturated-text-token`,
    ]);
  });

  it('issue numbers in the real help text are not colors (#4476)', async () => {
    // The four hex reports the rule was introduced with were all issue
    // numbers: `(#3778)` / `(#944)` in calc.js descriptions, `#1302` in the
    // deployment wizard's bilingual help template.
    for (const [rel, needle] of [
      ['src/interactive/tools/threshold-calculator/calc.js', '(#3778)'],
      ['src/interactive/tools/threshold-calculator/calc.js', '(#944)'],
      ['src/interactive/tools/deployment-wizard/utils/generators.js', '#1302'],
    ]) {
      const text = readFileSync(resolve(PORTAL, rel), 'utf8');
      expect(text, `${rel} still holds ${needle}`).toContain(needle);
      expect((await lint(text, rel)).filter((m) => m.endsWith('da/no-hardcoded-hex')), rel).toEqual([]);
    }
  });

  it('cicd-setup-wizard generators.js: code after the `${t}/**` template is checked', async () => {
    const rel = 'src/interactive/tools/cicd-setup-wizard/utils/generators.js';
    const text = readFileSync(resolve(PORTAL, rel), 'utf8');
    // Found, not pinned to a line number: the generator's text above it moves.
    const at = text.split('\n').findIndex((l) => l.includes("'${t}/**'"));
    expect(at).toBeGreaterThan(0);
    // The old scan blanked from that line to the end of the file.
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
