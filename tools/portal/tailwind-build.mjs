/**
 * Build-time Tailwind CSS for the portal (ADR-500).
 *
 * The CSS is generated from exactly the files esbuild bundled (the metafile
 * inputs), run through autoprefixer, and checked before it is written:
 *
 *   1. No `:not(*)` rule. darkMode is a variant that never matches, so such a
 *      rule means a `dark:` class reached the source.
 *   2. Every class a bundled file passes to a `className` / `class` /
 *      `*ClassName` attribute has a class selector in the generated CSS, in a
 *      stylesheet the portal shell loads (what jsx-loader.html's
 *      `<link rel="stylesheet">` tags name: design-tokens.css and
 *      src/pages/loader.css today; see shellCssOf). The generated CSS includes each bundled file's
 *      sibling .css (`Loading.jsx` → `Loading.css`). The values are read
 *      with the TypeScript parser, independently of Tailwind's own content
 *      scan, so the check measures Tailwind's output instead of repeating it:
 *      a bundled file left out of `content`, a config change that makes a
 *      class stop compiling, or a Tailwind upgrade that drops one all fail it.
 *      Identifiers are followed to their `const`/`let` initialisers in the same
 *      file, through object and array literals and member / element access
 *      into them (`SEVERITY_COLORS[sev].badge`).
 *   3. No class assembled at runtime: a class word that touches a `${…}` or a
 *      `+` operand (`bg-${tone}-100`) is not in the source as a whole word, so
 *      Tailwind never sees it — in the attribute or in a constant it reads.
 *   4. No <style> made at runtime: a JSX <style> or a createElement('style')
 *      in a bundled file fails, and so does a .css under src/ that is no
 *      bundled file's sibling (it would ship nowhere). The portal CSP's
 *      style-src has no 'unsafe-inline' (#4984); a sibling .css is the place.
 *
 * What the reading cannot follow (a prop, an import, a function's result) is
 * counted per file as "unresolved", and classes with no CSS are counted per
 * file and class, in tailwind-baseline.json. A count above the baseline fails
 * (something new escaped the check); a count below it fails too until the
 * baseline is lowered (`node build.mjs --tailwind-baseline`), so it only
 * shrinks. Every class with no CSS needs a reason in noCssReason().
 */

import { readdir, readFile } from 'node:fs/promises';
import { posix, relative, resolve, sep, win32 } from 'node:path';
import autoprefixer from 'autoprefixer';
import postcss from 'postcss';
import tailwindcss from 'tailwindcss';
import ts from 'typescript';
import tailwindConfig from './tailwind.config.mjs';
import { stripFrontmatter } from './esbuild-shared.mjs';

// `@tailwind variants` written out (Tailwind otherwise puts hover:, md:, …
// at the very end), so the component CSS appended after it comes last, as the
// <style> elements it replaces did (#4984).
export const TAILWIND_INPUT = '@tailwind base;\n@tailwind components;\n@tailwind utilities;\n@tailwind variants;\n';
export const BASELINE_FILE = new URL('./tailwind-baseline.json', import.meta.url);

/** Why a class with no CSS is allowed to be in the source at all; null = no reason. */
export function noCssReason(cls) {
  if (cls === 'wizard' || cls === 'wizard-step') {
    return 'selector hook of tests/e2e/operator-setup-wizard.spec.ts; styled inline';
  }
  // Deliberately no reason for an opacity modifier on an arbitrary var()
  // colour (`border-[color:var(--da-color-info)]/30`): Tailwind v3 has no
  // alpha channel to write into, so no rule comes out and the class renders as
  // if absent. Write the alpha into the colour instead:
  // `border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]`
  // (#4531). Without a reason, such a class fails the build even after the
  // baseline is regenerated -- where classAttributeTokens() reads it: a class
  // attribute's literal or a variable it follows. It does not read
  // createElement props, spread props, DOM writes or other-named props
  // (ADR-500, known limits).
  return null;
}

const isAbsolutePath = (p) => posix.isAbsolute(p) || win32.isAbsolute(p);
const toSlash = (p) => p.replace(/\\/g, '/');
const inNodeModules = (p) => p.split(/[\\/]/).includes('node_modules');

/**
 * The bundle's own source files: metafile inputs minus node_modules and
 * virtual modules, with forward slashes (Tailwind's globber reads `\` as an
 * escape, and on Windows the inputs are `C:\…`).
 */
export function contentFiles(metafileInputs) {
  return metafileInputs.filter((p) => isAbsolutePath(p) && !inNodeModules(p)).map(toSlash);
}

/** Tailwind's CSS for *files*, autoprefixed, unminified. */
export async function generateTailwindCss(files, config = tailwindConfig, componentCss = '') {
  if (files.length === 0) throw new Error('no content files: the CSS would be empty');
  const result = await postcss([tailwindcss({ ...config, content: files }), autoprefixer()])
    .process(TAILWIND_INPUT + componentCss, { from: undefined });
  return result.css;
}

function unescapeCss(ident) {
  return ident.replace(/\\([0-9a-fA-F]{1,6}) ?|\\(.)/g, (_, hex, ch) =>
    (hex ? String.fromCodePoint(parseInt(hex, 16)) : ch));
}

/**
 * *selector* with its quoted strings removed. A backslash is matched only as
 * an escape (`\\.`), never as a plain character too: with both, an
 * unterminated string of many backslashes backtracks exponentially (ReDoS).
 */
export function stripSelectorStrings(selector) {
  return selector.replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/g, '');
}

/**
 * Every class named by a selector in *css*. Only rule selectors are read
 * (postcss), so comments and declarations (`url(x.css)`) contribute nothing;
 * strings and attribute selectors inside a selector are dropped first.
 */
export function cssClasses(css) {
  const out = new Set();
  postcss.parse(css).walkRules((rule) => {
    const sel = stripSelectorStrings(rule.selector).replace(/\[[^\]]*\]/g, (m) =>
      (m.includes('\\') ? m : ''));
    for (const m of sel.matchAll(/\.((?:\\[0-9a-fA-F]{1,6} ?|\\.|[\w-])+)/g)) {
      out.add(unescapeCss(m[1]));
    }
  });
  return out;
}

// `className`, `class`, and props that pass one down (`iconClassName`).
const isClassAttr = (name) => name === 'class' || /(^c|C)lassName$/.test(name);

function scriptKind(path) {
  if (path.endsWith('.tsx')) return ts.ScriptKind.TSX;
  if (path.endsWith('.ts')) return ts.ScriptKind.TS;
  return ts.ScriptKind.JSX; // .js files carry JSX too
}

const unwrap = (n) => {
  while (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isNonNullExpression(n)
    || (ts.isSatisfiesExpression && ts.isSatisfiesExpression(n))) n = n.expression;
  return n;
};
const isStringy = (n) => ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n);
const isFunctionLike = (n) => ts.isArrowFunction(n) || ts.isFunctionExpression(n);
const propName = (p) => (p.name && (ts.isIdentifier(p.name) || ts.isStringLiteral(p.name)
  || ts.isNumericLiteral(p.name)) ? p.name.text : null);
// Operators whose result is a boolean: no class text to read.
const NO_CLASS_TEXT_OPS = new Set([
  ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken,
  ts.SyntaxKind.LessThanToken, ts.SyntaxKind.GreaterThanToken,
  ts.SyntaxKind.LessThanEqualsToken, ts.SyntaxKind.GreaterThanEqualsToken,
  ts.SyntaxKind.InstanceOfKeyword, ts.SyntaxKind.InKeyword,
]);
const ASSIGNMENT_OPS = new Set([
  ts.SyntaxKind.EqualsToken, ts.SyntaxKind.PlusEqualsToken, ts.SyntaxKind.BarBarEqualsToken,
  ts.SyntaxKind.QuestionQuestionEqualsToken, ts.SyntaxKind.AmpersandAmpersandEqualsToken,
]);
// Array / string methods whose result carries the receiver's class text.
const PASS_THROUGH = new Set(['join', 'filter', 'trim', 'concat', 'flat']);

/**
 * Class words a source file passes to class attributes.
 *
 * Returns `{ tokens, fragments, unresolved, styleElements }`: `tokens` are whole
 * class words, `fragments` words cut by a runtime value, `unresolved` the
 * expressions the reading could not follow (each `{ text, line }`), and
 * `styleElements` the lines of each <style> the file would make at runtime
 * (a JSX <style>, a createElement('style')).
 */
export function classAttributeTokens(path, text) {
  const sf = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, scriptKind(path));
  const tokens = [];
  const fragments = [];
  const unresolved = [];
  const styleElements = [];
  const lineOf = (node) => sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1;

  // Variable initialisers by name, in the whole file (by name, not by scope:
  // a same-named variable elsewhere is read too, which only checks more),
  // and the values later assigned to those names (`x = …`, `x += …`, …).
  const decls = new Map();
  const assigns = new Map();
  const collect = (node) => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      if (!decls.has(node.name.text)) decls.set(node.name.text, []);
      decls.get(node.name.text).push(node.initializer);
    }
    if (ts.isBinaryExpression(node) && ASSIGNMENT_OPS.has(node.operatorToken.kind)) {
      const target = unwrap(node.left);
      if (ts.isIdentifier(target)) {
        if (!assigns.has(target.text)) assigns.set(target.text, []);
        assigns.get(target.text).push(node.right);
      }
    }
    ts.forEachChild(node, collect);
  };
  collect(sf);
  // Every value a name can hold, or undefined when it has no initialiser in
  // this file (a parameter, an import, `let x;`): then it cannot be followed,
  // whatever is assigned to it later.
  const valuesOf = (name) => (decls.has(name) ? [...decls.get(name), ...(assigns.get(name) ?? [])] : undefined);

  const piece = (str, node, openLeft, openRight) => {
    const words = str.split(/\s+/);
    words.forEach((w, i) => {
      if (!w) return;
      const cut = (openLeft && i === 0) || (openRight && i === words.length - 1);
      (cut ? fragments : tokens).push(cut ? { text: w, line: lineOf(node) } : { token: w, line: lineOf(node) });
    });
  };
  const cannot = (node) => unresolved.push({ text: node.getText(sf).slice(0, 80), line: lineOf(node) });

  /** The object / array literals *expr* can evaluate to, or null. */
  const literalsOf = (expr, seen) => {
    const n = unwrap(expr);
    if (ts.isObjectLiteralExpression(n) || ts.isArrayLiteralExpression(n)) return [n];
    if (ts.isIdentifier(n)) {
      const inits = valuesOf(n.text);
      if (!inits || seen.has(n.text)) return null;
      const s = new Set(seen).add(n.text);
      const all = inits.map((i) => literalsOf(i, s));
      return all.includes(null) ? null : all.flat();
    }
    if (ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n)) {
      const vals = memberValues(n, seen);
      if (!vals) return null;
      const all = vals.map((v) => literalsOf(v, seen));
      return all.includes(null) ? null : all.flat();
    }
    if (ts.isConditionalExpression(n)) {
      const a = literalsOf(n.whenTrue, seen);
      const b = literalsOf(n.whenFalse, seen);
      return a && b ? [...a, ...b] : null;
    }
    return null;
  };

  /** The value nodes `obj.key` / `obj[key]` can be, or null. */
  const memberValues = (n, seen) => {
    let key = null;
    if (ts.isPropertyAccessExpression(n)) key = n.name.text;
    else {
      const arg = unwrap(n.argumentExpression);
      if (isStringy(arg) || ts.isNumericLiteral(arg)) key = arg.text;
    }
    const lits = literalsOf(n.expression, seen);
    if (!lits) return null;
    const out = [];
    for (const lit of lits) {
      if (ts.isArrayLiteralExpression(lit)) {
        if (key !== null && !/^\d+$/.test(key)) return null;
        for (const e of lit.elements) {
          if (ts.isSpreadElement(e)) return null;
          out.push(e);
        }
        continue;
      }
      for (const p of lit.properties) {
        if (ts.isSpreadAssignment(p)) return null;
        if (key !== null && propName(p) !== key) continue;
        if (ts.isPropertyAssignment(p)) out.push(p.initializer);
        else if (ts.isShorthandPropertyAssignment(p)) out.push(p.name);
        else return null; // method / accessor
      }
    }
    return key !== null && out.length === 0 ? null : out;
  };

  const visitValue = (node, seen = new Set()) => {
    const n = unwrap(node);
    if (isStringy(n)) { piece(n.text, n, false, false); return; }
    if (ts.isTemplateExpression(n)) {
      piece(n.head.text, n, false, true);
      n.templateSpans.forEach((span, i) => {
        visitValue(span.expression, seen);
        piece(span.literal.text, span, true, i < n.templateSpans.length - 1);
      });
      return;
    }
    if (ts.isBinaryExpression(n)) {
      const op = n.operatorToken.kind;
      if (op === ts.SyntaxKind.PlusToken) {
        const parts = [];
        const flatten = (x) => {
          const u = unwrap(x);
          if (ts.isBinaryExpression(u) && u.operatorToken.kind === ts.SyntaxKind.PlusToken) {
            flatten(u.left); flatten(u.right);
          } else parts.push(u);
        };
        flatten(n);
        parts.forEach((p, i) => {
          if (isStringy(p)) {
            piece(p.text, p, i > 0 && !isStringy(parts[i - 1]), i < parts.length - 1 && !isStringy(parts[i + 1]));
          } else visitValue(p, seen);
        });
      } else if (op === ts.SyntaxKind.AmpersandAmpersandToken) {
        visitValue(n.right, seen); // `cond && 'cls'`
      } else if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken) {
        visitValue(n.left, seen); visitValue(n.right, seen);
      } else if (op === ts.SyntaxKind.CommaToken || ASSIGNMENT_OPS.has(op)) {
        visitValue(n.right, seen); // `(a, 'cls')`, `(x = 'cls')`: the right side is the value
      } else if (!NO_CLASS_TEXT_OPS.has(op)) {
        cannot(n);
      }
      return; // a comparison (`tab === 'x'`) yields no class text
    }
    if (ts.isConditionalExpression(n)) { visitValue(n.whenTrue, seen); visitValue(n.whenFalse, seen); return; }
    if (ts.isArrayLiteralExpression(n)) {
      n.elements.forEach((e) => (ts.isSpreadElement(e) ? visitValue(e.expression, seen) : visitValue(e, seen)));
      return;
    }
    if (ts.isIdentifier(n)) {
      if (n.text === 'undefined') return;
      const inits = valuesOf(n.text);
      if (!inits) { cannot(n); return; }
      if (seen.has(n.text)) return;
      const s = new Set(seen).add(n.text);
      for (const i of inits) {
        if (isFunctionLike(unwrap(i))) cannot(n);
        else visitValue(i, s);
      }
      return;
    }
    if (ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n)) {
      const vals = memberValues(n, seen);
      if (!vals) { cannot(n); return; }
      vals.forEach((v) => visitValue(v, seen));
      return;
    }
    if (ts.isCallExpression(n)) {
      const callee = unwrap(n.expression);
      if (ts.isPropertyAccessExpression(callee) && PASS_THROUGH.has(callee.name.text)) {
        visitValue(callee.expression, seen);
        if (callee.name.text === 'concat') n.arguments.forEach((a) => visitValue(a, seen));
        return;
      }
      if (ts.isIdentifier(callee) && /^(cx|clsx|classNames|cn)$/.test(callee.text)) {
        n.arguments.forEach((a) => visitValue(a, seen));
        return;
      }
      cannot(n);
      return;
    }
    if (n.kind === ts.SyntaxKind.NullKeyword || n.kind === ts.SyntaxKind.FalseKeyword
      || n.kind === ts.SyntaxKind.TrueKeyword || ts.isNumericLiteral(n)) return;
    cannot(n);
  };

  const visit = (node) => {
    if (ts.isJsxAttribute(node) && isClassAttr(node.name.getText(sf)) && node.initializer) {
      const init = node.initializer;
      if (ts.isStringLiteral(init)) piece(init.text, init, false, false);
      else if (ts.isJsxExpression(init) && init.expression) visitValue(init.expression);
    }
    const tag = ts.isJsxElement(node) ? node.openingElement.tagName
      : (ts.isJsxSelfClosingElement(node) ? node.tagName : null);
    if (tag && tag.getText(sf) === 'style') styleElements.push({ line: lineOf(node) });
    if (ts.isCallExpression(node) && node.arguments.length
      && isStringy(unwrap(node.arguments[0])) && unwrap(node.arguments[0]).text.toLowerCase() === 'style') {
      const callee = unwrap(node.expression);
      const name = ts.isPropertyAccessExpression(callee) ? callee.name.text
        : (ts.isIdentifier(callee) ? callee.text : '');
      if (name === 'createElement') styleElements.push({ line: lineOf(node) });
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return { tokens, fragments, unresolved, styleElements };
}

/**
 * What the check measures per file: `noCss` (class → count) and `unresolved`
 * (count), keyed by the path relative to *root* with forward slashes; plus
 * the errors no baseline can excuse.
 */
export function measure(css, sources, { shellCss = '', root = '' } = {}) {
  const errors = [];
  if (css.includes(':not(*)')) {
    const rules = [];
    postcss.parse(css).walkRules((r) => { if (r.selector.includes(':not(*)')) rules.push(r.selector); });
    errors.push(`the CSS has ${rules.length} :not(*) rule(s): a dark: class reached the source (ADR-500): ${rules.slice(0, 5).join(', ')}`);
  }
  const generated = cssClasses(css);
  if (generated.size === 0) errors.push('the generated CSS defines no class at all');

  const rel = (p) => toSlash(root ? relative(root, p) : p);
  const perFile = sources.map((s) => ({ ...s, rel: rel(s.path), ...classAttributeTokens(s.path, s.text) }));
  const defined = cssClasses(shellCss);
  for (const f of perFile) {
    for (const { line } of f.styleElements) {
      errors.push(`${f.rel}:${line}: a <style> made at runtime; the portal CSP's style-src has no 'unsafe-inline' (#4984), put the CSS in the file's sibling .css (it ships in dist/tailwind.css)`);
    }
  }

  const noCss = {};
  const unresolved = {};
  const where = {};
  for (const f of perFile) {
    for (const { text, line } of f.fragments) {
      errors.push(`${f.rel}:${line}: class assembled at runtime ("${text}" touches a runtime value); Tailwind only sees whole words, write the full class in each branch`);
    }
    for (const { token, line } of f.tokens) {
      if (generated.has(token) || defined.has(token)) continue;
      ((noCss[f.rel] ??= {})[token] ??= 0);
      noCss[f.rel][token] += 1;
      (where[`${f.rel}\0${token}`] ??= []).push(line);
    }
    if (f.unresolved.length) {
      unresolved[f.rel] = f.unresolved.length;
      where[`${f.rel}\0`] = f.unresolved;
    }
  }
  return { errors, noCss, unresolved, where, generated };
}

/** The measurement against the baseline: a list of error lines (empty = ok). */
export function compareBaseline(m, baseline) {
  const errors = [...m.errors];
  const base = { noCss: baseline.noCss ?? {}, unresolved: baseline.unresolved ?? {} };
  const lower = 'lower tailwind-baseline.json (node build.mjs --tailwind-baseline)';

  const files = new Set([...Object.keys(m.noCss), ...Object.keys(base.noCss)]);
  for (const file of [...files].sort()) {
    const got = m.noCss[file] ?? {};
    const was = base.noCss[file] ?? {};
    for (const cls of [...new Set([...Object.keys(got), ...Object.keys(was)])].sort()) {
      const g = got[cls] ?? 0;
      const w = was[cls] ?? 0;
      const lines = (m.where[`${file}\0${cls}`] ?? []).join(',');
      if (g > w) {
        errors.push(`${file}:${lines}: class "${cls}" has no CSS (not generated by Tailwind, not in the shell's stylesheets): ${g} use(s), baseline ${w}`);
      } else if (g < w) {
        errors.push(`${file}: class "${cls}" without CSS is used ${g} time(s), baseline ${w}: ${lower}`);
      }
      if (g > 0 && !noCssReason(cls)) {
        errors.push(`${file}:${lines}: class "${cls}" has no CSS and no reason in noCssReason()`);
      }
    }
  }
  const ufiles = new Set([...Object.keys(m.unresolved), ...Object.keys(base.unresolved)]);
  for (const file of [...ufiles].sort()) {
    const g = m.unresolved[file] ?? 0;
    const w = base.unresolved[file] ?? 0;
    if (g > w) {
      const sample = (m.where[`${file}\0`] ?? []).map((u) => `${u.line}:${u.text}`).join(' | ');
      errors.push(`${file}: ${g} className expression(s) the check cannot follow (a prop, import or call), baseline ${w}; write the classes as literals or constants in this file: ${sample}`);
    } else if (g < w) {
      errors.push(`${file}: ${g} className expression(s) the check cannot follow, baseline ${w}: ${lower}`);
    }
  }
  return errors;
}

/** The baseline that matches a measurement exactly. */
export function baselineOf(m) {
  const sortObj = (o) => Object.fromEntries(Object.keys(o).sort().map((k) => [k, o[k]]));
  return {
    _comment: 'Written by `node build.mjs --tailwind-baseline` (tools/portal). Per bundled file: classes in className with no CSS (each needs a reason in tailwind-build.mjs noCssReason()), and className expressions the check cannot follow. Counts may only go down. ADR-500.',
    noCss: sortObj(Object.fromEntries(Object.entries(m.noCss).map(([f, c]) => [f, sortObj(c)]))),
    unresolved: sortObj(m.unresolved),
  };
}

/**
 * The bundled JS sources the check reads, from the metafile inputs. Its own
 * filter on purpose, not contentFiles(): the check's scope must not follow
 * whatever Tailwind was told to scan, or narrowing the content would narrow
 * the check with it and nothing would fail.
 */
export async function readSources(metafileInputs) {
  const files = metafileInputs.filter((p) => isAbsolutePath(p) && /\.(jsx?|tsx?|mjs)$/.test(p) && !inNodeModules(p));
  if (files.length === 0) throw new Error('no bundled sources to check');
  return Promise.all(files.map(async (path) =>
    ({ path, text: stripFrontmatter(await readFile(path, 'utf8')) })));
}

/**
 * A <style> made at run time, as esbuild writes it, any case: the DOM's or
 * React's `createElement("style")`, an SVG `createElementNS(ns, "style")`,
 * the automatic JSX runtime's `jsx)("style", …`, and markup in a string
 * (`<style>`, or a `style=` attribute inside a tag, for innerHTML and the
 * like; a JS variable named `style` is not one). Read
 * on the build's outputs (build.mjs), where a dependency's shows up; the
 * portal's own sources are read by classAttributeTokens instead.
 */
const RUNTIME_STYLE = new RegExp([
  /\bcreateElement\)?\(\s*(["'`])style\1\s*[,)]/.source,
  /\bcreateElementNS\)?\([^,()]*,\s*(["'`])style\2\s*[,)]/.source,
  /\bjsxs?\)?\(\s*(["'`])style\3\s*,/.source,
  /<style[\s>/]/.source,
  /<[a-z][\w-]*(?:\s[^<>]*?)?\sstyle\s*=/.source,
].join('|'), 'i');

/** Where *text* (a built JS file) makes a <style> at run time, or -1. */
export function runtimeStyleAt(text) {
  const m = RUNTIME_STYLE.exec(text);
  return m ? m.index : -1;
}

const LOADER_HTML = 'docs/assets/jsx-loader.html';

/** *html* without its comments; an unclosed `<!--` runs to the end, as in a browser. */
function withoutComments(html) {
  let out = '';
  let at = 0;
  for (;;) {
    const open = html.indexOf('<!--', at);
    if (open < 0) return out + html.slice(at);
    out += html.slice(at, open);
    const close = html.indexOf('-->', open + 4);
    if (close < 0) return out;
    at = close + 3;
  }
}

/**
 * The stylesheets jsx-loader.html links besides tailwind.css, as one text:
 * read from its `<link rel="stylesheet">` tags, so a stylesheet the loader
 * stops linking stops counting (a page-X.css is read from its source,
 * src/pages/X.css). A link to anything else throws.
 */
export async function shellCssOf(repoRoot) {
  const html = withoutComments(await readFile(resolve(repoRoot, LOADER_HTML), 'utf8'));
  const dir = resolve(repoRoot, 'docs/assets');
  const dist = resolve(dir, 'dist');
  const texts = [];
  for (const [tag] of html.matchAll(/<link\b[^>]*>/gi)) {
    if (!/\brel\s*=\s*["']?stylesheet\b/i.test(tag)) continue;
    const href = /\bhref\s*=\s*["']([^"']+)["']/i.exec(tag)?.[1];
    const file = href && resolve(dir, href);
    if (file === resolve(dist, 'tailwind.css')) continue;
    const page = file && relative(dist, file).match(/^page-([\w-]+)\.css$/);
    const source = page ? resolve(repoRoot, 'tools/portal/src/pages', `${page[1]}.css`)
      : file && !relative(dir, file).includes(sep) && file.endsWith('.css') ? file : null;
    if (!source) throw new Error(`${LOADER_HTML}: links stylesheet ${JSON.stringify(href)}, which the Tailwind check cannot read`);
    texts.push(await readFile(source, 'utf8'));
  }
  return texts.join('');
}

/**
 * The sibling .css of each bundled source (`Loading.jsx` → `Loading.css`),
 * as `{ files, text }`, and the errors for a .css under src/ (outside
 * src/pages, which build.mjs copies) that is no bundled source's sibling.
 */
export async function componentCssOf(metafileInputs, { repoRoot }) {
  const srcDir = resolve(repoRoot, 'tools/portal/src');
  const pagesDir = resolve(srcDir, 'pages');
  const bundled = new Set(contentFiles(metafileInputs)
    .filter((p) => /\.(jsx?|tsx?|mjs)$/.test(p))
    .map((p) => resolve(p.replace(/\.(jsx?|tsx?|mjs)$/, '.css'))));
  const onDisk = (await readdir(srcDir, { recursive: true }))
    .filter((f) => f.endsWith('.css')).map((f) => resolve(srcDir, f))
    .filter((f) => !f.startsWith(pagesDir + sep)).sort();
  const files = onDisk.filter((f) => bundled.has(f));
  const errors = onDisk.filter((f) => !bundled.has(f)).map((f) =>
    `${toSlash(relative(repoRoot, f))}: no bundled source next to it (X.css ships only beside a bundled X.jsx), so it would ship nowhere`);
  const texts = await Promise.all(files.map((f) => readFile(f, 'utf8')));
  return { files, text: texts.map((t) => `\n${t}`).join(''), errors };
}

/** Generate the CSS for *metafileInputs* and measure it (no baseline applied). */
export async function measureBuild(metafileInputs, { repoRoot }) {
  const component = await componentCssOf(metafileInputs, { repoRoot });
  const css = await generateTailwindCss(contentFiles(metafileInputs), tailwindConfig, component.text);
  const m = measure(css, await readSources(metafileInputs), { shellCss: await shellCssOf(repoRoot), root: repoRoot });
  m.errors.push(...component.errors);
  return { css, m };
}

/**
 * Generate, check and minify the CSS for a build whose metafile inputs are
 * *metafileInputs*. Throws with every failed check listed; returns the CSS.
 */
export async function buildTailwindCss(metafileInputs, { repoRoot, minify = true, transform }) {
  const { css, m } = await measureBuild(metafileInputs, { repoRoot });
  const baseline = JSON.parse(await readFile(BASELINE_FILE, 'utf8'));
  const errors = compareBaseline(m, baseline);
  if (errors.length) {
    throw new Error(`Tailwind CSS check failed (${errors.length}):\n  ${errors.join('\n  ')}`);
  }
  return minify ? (await transform(css, { loader: 'css', minify: true })).code : css;
}
