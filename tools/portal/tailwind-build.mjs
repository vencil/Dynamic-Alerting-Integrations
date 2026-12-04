/**
 * Build-time Tailwind CSS for the portal (ADR-015).
 *
 * The CSS is generated from exactly the files esbuild bundled (the metafile
 * inputs), then checked before it is written:
 *
 *   1. No `:not(*)` rule. darkMode is a variant that never matches, so such a
 *      rule means a `dark:` class reached the source.
 *   2. Every class written in a `className` / `class` attribute of a bundled
 *      file is a class selector of the generated CSS, or of a stylesheet the
 *      portal shell loads (design-tokens.css, jsx-loader.html's <style>), or of
 *      a <style> block the source writes itself. The attribute values are read
 *      with the TypeScript parser, independently of Tailwind's own content
 *      scan, so the check measures Tailwind's output instead of repeating it:
 *      a bundled file left out of `content`, a config change that makes a
 *      class stop compiling, or a Tailwind upgrade that drops one all fail it.
 *   3. No class assembled at runtime: a class token that touches a `${…}` or a
 *      `+` operand (`bg-${tone}-100`) is not in the source as a whole word, so
 *      Tailwind never sees it. Write the whole class in each branch instead.
 *
 * Classes that are not Tailwind and are defined by no stylesheet (hooks for
 * tests or scripts) are listed in NON_STYLE_CLASSES with a reason, and
 * classes Tailwind cannot generate that the source already uses are listed in
 * KNOWN_UNGENERATED. An entry of either list that no source uses any more is an
 * error too, so neither list can rot.
 */

import { readFile } from 'node:fs/promises';
import { relative, resolve } from 'node:path';
import postcss from 'postcss';
import tailwindcss from 'tailwindcss';
import ts from 'typescript';
import tailwindConfig from './tailwind.config.mjs';
import { stripFrontmatter } from './esbuild-shared.mjs';

export const TAILWIND_INPUT = '@tailwind base;\n@tailwind components;\n@tailwind utilities;\n';

/**
 * Classes used in the source that no stylesheet defines, on purpose. Each one
 * needs a reason; an unused entry fails the build.
 */
export const NON_STYLE_CLASSES = {
  wizard: 'selector hook of tests/e2e/operator-setup-wizard.spec.ts; styled inline',
  'wizard-step': 'selector hook of tests/e2e/operator-setup-wizard.spec.ts; styled inline',
};

/**
 * Classes Tailwind v3 does not generate, which the source uses anyway: an
 * opacity modifier on an arbitrary `color:var(…)` value has no alpha channel
 * to write into, so no rule comes out (the Play CDN build behaved the same).
 * They render as if the class were absent. Fixing one changes how it looks,
 * so it is its own change; this list may only shrink.
 */
export const KNOWN_UNGENERATED = new Set([
  'bg-[color:var(--da-color-success)]/15',
  'border-[color:var(--da-color-error)]/30',
  'border-[color:var(--da-color-info)]/30',
  'border-[color:var(--da-color-warning)]/30',
  'ring-[color:var(--da-color-accent)]/40',
]);

/** The bundle's own source files: metafile inputs minus node_modules and virtual modules. */
export function contentFiles(metafileInputs) {
  return metafileInputs.filter((p) => p.startsWith('/') && !p.split(/[\\/]/).includes('node_modules'));
}

/** Tailwind's CSS for *files*, unminified. */
export async function generateTailwindCss(files, config = tailwindConfig) {
  if (files.length === 0) throw new Error('no content files: the CSS would be empty');
  const result = await postcss([tailwindcss({ ...config, content: files })])
    .process(TAILWIND_INPUT, { from: undefined });
  return result.css;
}

function unescapeCss(ident) {
  return ident.replace(/\\([0-9a-fA-F]{1,6}) ?|\\(.)/g, (_, hex, ch) =>
    (hex ? String.fromCodePoint(parseInt(hex, 16)) : ch));
}

/** Every class named by a selector in *css*. */
export function cssClasses(css) {
  const out = new Set();
  postcss.parse(css).walkRules((rule) => {
    for (const m of rule.selector.matchAll(/\.((?:\\[0-9a-fA-F]{1,6} ?|\\.|[\w-])+)/g)) {
      out.add(unescapeCss(m[1]));
    }
  });
  return out;
}

/** The text of every <style> element in an HTML document. */
export function htmlStyleText(html) {
  return [...html.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/gi)].map((m) => m[1]).join('\n');
}

// `className`, `class`, and props that pass one down (`iconClassName`).
const isClassAttr = (name) => name === 'class' || /(^c|C)lassName$/.test(name);

function scriptKind(path) {
  if (path.endsWith('.tsx')) return ts.ScriptKind.TSX;
  if (path.endsWith('.ts')) return ts.ScriptKind.TS;
  return ts.ScriptKind.JSX; // .js files carry JSX too
}

/**
 * Class tokens written in `className` / `class` attributes of one source file.
 *
 * Returns `{ tokens: [{ token, line }], fragments: [{ text, line }], styles }`:
 * a fragment is a token cut by a runtime value, and `styles` is the text of
 * the file's own JSX <style> elements.
 */
export function classAttributeTokens(path, text) {
  const sf = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, scriptKind(path));
  const tokens = [];
  const fragments = [];
  const styles = [];
  const lineOf = (node) => sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1;

  // A literal piece of a class string. `openLeft` / `openRight`: a runtime
  // value is glued on that side, so an edge word without whitespace is cut.
  const piece = (str, node, openLeft, openRight) => {
    const words = str.split(/\s+/);
    words.forEach((w, i) => {
      if (!w) return;
      const cutLeft = openLeft && i === 0;
      const cutRight = openRight && i === words.length - 1;
      if (cutLeft || cutRight) fragments.push({ text: w, line: lineOf(node) });
      else tokens.push({ token: w, line: lineOf(node) });
    });
  };

  const isStringy = (n) => ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n);

  const visitValue = (node) => {
    if (isStringy(node)) { piece(node.text, node, false, false); return; }
    if (ts.isTemplateExpression(node)) {
      piece(node.head.text, node, false, true);
      node.templateSpans.forEach((span, i) => {
        visitValue(span.expression);
        piece(span.literal.text, span, true, i < node.templateSpans.length - 1);
      });
      return;
    }
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
      const parts = [];
      const flatten = (n) => {
        if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.PlusToken) {
          flatten(n.left); flatten(n.right);
        } else parts.push(n);
      };
      flatten(node);
      parts.forEach((p, i) => {
        if (isStringy(p)) {
          piece(p.text, p, i > 0 && !isStringy(parts[i - 1]), i < parts.length - 1 && !isStringy(parts[i + 1]));
        } else visitValue(p);
      });
      return;
    }
    // `cond && 'cls'` yields its right side; `a || 'cls'` and `a ?? 'cls'`
    // either side; a comparison (`tab === 'x'`) yields no class text.
    if (ts.isBinaryExpression(node)) {
      const op = node.operatorToken.kind;
      if (op === ts.SyntaxKind.AmpersandAmpersandToken) visitValue(node.right);
      else if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken) {
        visitValue(node.left); visitValue(node.right);
      }
      return;
    }
    // Element access keys and call arguments other than string-joining helpers
    // are not class text: `MAP[key]`, `t('中', 'en')`.
    if (ts.isElementAccessExpression(node)) { visitValue(node.expression); return; }
    if (ts.isCallExpression(node)) {
      const callee = node.expression.getText(sf);
      if (/(^|\.)join$/.test(callee)) { visitValue(node.expression); return; }
      if (/^(cx|clsx|classNames|cn)$/.test(callee)) { node.arguments.forEach(visitValue); return; }
      return;
    }
    if (ts.isArrayLiteralExpression(node)) { node.elements.forEach(visitValue); return; }
    if (ts.isConditionalExpression(node)) { visitValue(node.whenTrue); visitValue(node.whenFalse); return; }
    ts.forEachChild(node, visitValue);
  };

  const visit = (node) => {
    if (ts.isJsxAttribute(node) && isClassAttr(node.name.getText(sf)) && node.initializer) {
      const init = node.initializer;
      if (ts.isStringLiteral(init)) piece(init.text, init, false, false);
      else if (ts.isJsxExpression(init) && init.expression) visitValue(init.expression);
    }
    if (ts.isJsxElement(node) && node.openingElement.tagName.getText(sf) === 'style') {
      styles.push(node.children.map((c) => c.getText(sf)).join('\n'));
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return { tokens, fragments, styles };
}

/**
 * The checks. *sources* is `[{ path, text }]` of the bundled files; *shellCss*
 * the stylesheets the shell loads. Returns a list of error lines (empty = ok).
 */
export function checkCss(css, sources, {
  shellCss = '', nonStyleClasses = NON_STYLE_CLASSES, knownUngenerated = KNOWN_UNGENERATED, root = '',
} = {}) {
  const errors = [];
  if (css.includes(':not(*)')) {
    const rules = [];
    postcss.parse(css).walkRules((r) => { if (r.selector.includes(':not(*)')) rules.push(r.selector); });
    errors.push(`the CSS has ${rules.length} :not(*) rule(s): a dark: class reached the source (ADR-015): ${rules.slice(0, 5).join(', ')}`);
  }
  const generated = cssClasses(css);
  if (generated.size === 0) errors.push('the generated CSS defines no class at all');

  const perFile = sources.map((s) => ({ ...s, ...classAttributeTokens(s.path, s.text) }));
  let local = shellCss;
  for (const f of perFile) local += '\n' + f.styles.join('\n');
  let defined;
  try { defined = cssClasses(local); } catch { defined = new Set(); }
  for (const m of local.matchAll(/\.([A-Za-z_][\w-]*)/g)) defined.add(m[1]);

  const used = new Set();
  for (const f of perFile) {
    const where = (line) => `${root ? relative(root, f.path) : f.path}:${line}`;
    for (const { text, line } of f.fragments) {
      errors.push(`${where(line)}: class assembled at runtime ("${text}" touches a runtime value); Tailwind only sees whole words, write the full class in each branch`);
    }
    for (const { token, line } of f.tokens) {
      used.add(token);
      if (generated.has(token) || defined.has(token) || Object.hasOwn(nonStyleClasses, token)) continue;
      if (knownUngenerated.has(token)) continue;
      errors.push(`${where(line)}: class "${token}" is used but no CSS defines it (not generated by Tailwind, not in the shell's stylesheets)`);
    }
  }
  for (const name of Object.keys(nonStyleClasses)) {
    if (!used.has(name)) errors.push(`NON_STYLE_CLASSES lists "${name}", which no className uses any more: remove it`);
  }
  for (const name of knownUngenerated) {
    if (!used.has(name)) errors.push(`KNOWN_UNGENERATED lists "${name}", which no className uses any more: remove it`);
    else if (generated.has(name)) errors.push(`KNOWN_UNGENERATED lists "${name}", which Tailwind now generates: remove it`);
  }
  return errors;
}

/**
 * The bundled JS sources the check reads, from the metafile inputs. Its own
 * filter on purpose, not contentFiles(): the check's scope must not follow
 * whatever Tailwind was told to scan, or narrowing the content would narrow
 * the check with it and nothing would fail.
 */
export async function readSources(metafileInputs) {
  const files = metafileInputs.filter((p) => p.startsWith('/') && /\.(jsx?|tsx?|mjs)$/.test(p)
    && !p.split(/[\\/]/).includes('node_modules'));
  if (files.length === 0) throw new Error('no bundled sources to check');
  return Promise.all(files.map(async (path) =>
    ({ path, text: stripFrontmatter(await readFile(path, 'utf8')) })));
}

/**
 * Generate, check and minify the CSS for a build whose metafile inputs are
 * *metafileInputs*. Throws with every failed check listed; returns the CSS.
 */
export async function buildTailwindCss(metafileInputs, { repoRoot, minify = true, transform }) {
  const files = contentFiles(metafileInputs);
  const css = await generateTailwindCss(files);
  const shellCss = (await readFile(resolve(repoRoot, 'docs/assets/design-tokens.css'), 'utf8'))
    + htmlStyleText(await readFile(resolve(repoRoot, 'docs/assets/jsx-loader.html'), 'utf8'));
  const errors = checkCss(css, await readSources(metafileInputs), { shellCss, root: repoRoot });
  if (errors.length) {
    throw new Error(`Tailwind CSS check failed (${errors.length}):\n  ${errors.join('\n  ')}`);
  }
  return minify ? (await transform(css, { loader: 'css', minify: true })).code : css;
}
