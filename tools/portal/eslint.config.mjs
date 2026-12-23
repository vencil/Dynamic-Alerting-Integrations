/**
 * ESLint for the portal source — the design-token ratchet rules (ADR-500,
 * #4292, #4404; which ones is eslint-rules/ratchet-rules.json alone, read
 * below) and two plain bans, each with no suppression and no inline disable:
 *   - the browser's confirm() dialog. A question before an action goes
 *     through useConfirm() (src/interactive/tools/_common/shell/), which
 *     says what will happen and keeps focus and Esc right; `window.confirm`
 *     / `confirm(` is refused (tests/no-browser-confirm.test.ts);
 *   - import() outside a lazy-parts.js under src/ (and the Node build tooling in
 *     IMPORT_ALLOWED), and code in strings (eval, new Function, a string to
 *     setTimeout) that could hide one. Those files only wrap
 *     each import() in lazyChunk() (src/interactive/tools/_common/components/
 *     lazy-chunk.jsx), which shows a reload prompt when a deploy renamed the
 *     chunk (#4868); tests/no-direct-dynamic-import.test.ts checks their
 *     shape.
 *
 *   make lint-portal-eslint      lint; fails on a new report and on
 *                                suppressions left over after a removal
 *   make eslint-suppressions     rewrite eslint-suppressions.json after
 *                                removing reports (prune) or after a
 *                                rename (re-suppress); the diff check
 *                                (scripts/tools/lint/check_eslint_suppressions.py)
 *                                refuses any per-file, per-rule rise against
 *                                the diff base
 *
 * Scope = every JavaScript-family file under tools/portal (.js .jsx .mjs
 * .cjs .ts .tsx .mts .cts), not a list of source trees: esbuild bundles
 * whatever an entry imports, wherever it sits. Excluded, each for a reason:
 *   node_modules/   (this directory's only) npm dependencies, not our code;
 *                   a node_modules/ nested under src/ IS linted, so ESLint's
 *                   default ignore of every node_modules/ is undone below.
 *                   In CI this changes nothing (.gitignore keeps every
 *                   node_modules/ out of the repo); locally a stray nested
 *                   install could show up red, which is the safe side.
 *   tests/          Vitest specs, never imported by an entry
 * The build writes to docs/assets/dist/, outside this tree, so there is no
 * build-output directory to exclude. tests/eslint-palette-rule.test.ts
 * builds every entry with esbuild's metafile and fails when an input the
 * bundle reads is not linted here.

 * The only inline directive allowed is
 *   // eslint-disable-next-line da/<rule> -- <reason>
 * (eslint-comments: a reason is required, no blanket disable, no other
 * directive form, no inline config); a directive that suppresses nothing, or
 * names another rule (none is enabled), is an error
 * (reportUnusedDisableDirectives).
 */
import tsParser from '@typescript-eslint/parser';
import eslintComments from '@eslint-community/eslint-plugin-eslint-comments';
import da, { loadRatchetRules } from './eslint-rules/index.js';

const ratchet = Object.fromEntries(loadRatchetRules().map((r) => [r, 'error']));

const NO_CONFIRM = 'Use useConfirm() from _common/shell/shell-context.js, not the browser confirm() dialog.';

/**
 * The files that may call import(): build tooling that runs in Node and is
 * never bundled. Named one by one, so a new file is never allowed by a glob;
 * tests/no-direct-dynamic-import.test.ts fails when the bundle reads any of
 * them.
 */
export const IMPORT_ALLOWED = ['build.mjs', 'eslint-rules/list-suppressed-directives.mjs'];

/** Where import() may be written: the on-demand parts of each tool. */
export const LAZY_PARTS = 'src/**/lazy-parts.js';
const NO_IMPORT = 'Load code on demand from a lazy-parts.js next to the tool: export const X = '
  + "lazyChunk(() => import('./X.jsx'), 'X'). A chunk a deploy renamed must show the reload prompt (#4868).";

const shared = {
  plugins: { da, 'eslint-comments': eslintComments },
  processor: 'da/frontmatter',
  linterOptions: {
    reportUnusedDisableDirectives: 'error',
    reportUnusedInlineConfigs: 'error',
  },
  rules: {
    ...ratchet,
    'no-restricted-globals': ['error', { name: 'confirm', message: NO_CONFIRM }],
    'no-restricted-syntax': ['error', { selector: 'ImportExpression', message: NO_IMPORT }],
    // Code in a string could call import() unseen by the rule above.
    'no-eval': 'error',
    'no-implied-eval': 'error',
    'no-new-func': 'error',
    'no-restricted-properties': ['error',
      { object: 'window', property: 'confirm', message: NO_CONFIRM },
      { object: 'globalThis', property: 'confirm', message: NO_CONFIRM },
      { object: 'self', property: 'confirm', message: NO_CONFIRM }],
    'eslint-comments/require-description': 'error',
    'eslint-comments/no-unlimited-disable': 'error',
    // Disabling any other rule is already an error: none is enabled, so its
    // directive is unused (or names an unknown rule). This keeps the policy
    // rules themselves from being disabled.
    'eslint-comments/no-restricted-disable': ['error', 'eslint-comments/*', 'no-restricted-globals', 'no-restricted-properties',
      'no-restricted-syntax', 'no-eval', 'no-implied-eval', 'no-new-func'],
    'eslint-comments/no-use': ['error', { allow: ['eslint-disable-next-line'] }],
  },
};

export default [
  { ignores: ['!**/node_modules/', 'node_modules/', 'tests/'] },
  // no-implied-eval sees a string passed to these only when ESLint knows them
  // as globals; no other rule here reads globals.
  { languageOptions: { globals: { window: 'readonly', self: 'readonly', globalThis: 'readonly', setTimeout: 'readonly', setInterval: 'readonly', execScript: 'readonly' } } },
  {
    ...shared,
    files: ['**/*.{js,jsx,mjs}'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
  },
  // The page scripts run as classic scripts (<script src>, no type="module"):
  // an import/export there is a parse error, as it is in the browser (#4984).
  { files: ['src/pages/**/*.js'], languageOptions: { sourceType: 'script' } },
  {
    ...shared,
    files: ['**/*.cjs'],
    languageOptions: { ecmaVersion: 'latest', sourceType: 'commonjs' },
  },
  {
    ...shared,
    files: ['**/*.{ts,tsx,mts,cts}'],
    languageOptions: {
      parser: tsParser,
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
  },
  // no-restricted-syntax holds the import() ban alone, so 'off' lifts only it.
  { files: [...IMPORT_ALLOWED, LAZY_PARTS], rules: { 'no-restricted-syntax': 'off' } },
];
