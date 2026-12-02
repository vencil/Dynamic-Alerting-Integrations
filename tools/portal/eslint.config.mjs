/**
 * ESLint for the portal source — only the design-token ratchet rules
 * (ADR-013): da/no-tailwind-palette (#4292), da/no-hardcoded-hex,
 * da/no-hardcoded-px, da/no-saturated-text-token (#4404). Which rules are
 * on is eslint-rules/ratchet-rules.json, read below.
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

const ratchet = Object.fromEntries(Object.keys(loadRatchetRules()).map((r) => [r, 'error']));

const shared = {
  plugins: { da, 'eslint-comments': eslintComments },
  processor: 'da/frontmatter',
  linterOptions: {
    reportUnusedDisableDirectives: 'error',
    reportUnusedInlineConfigs: 'error',
  },
  rules: {
    ...ratchet,
    'eslint-comments/require-description': 'error',
    'eslint-comments/no-unlimited-disable': 'error',
    // Disabling any other rule is already an error: none is enabled, so its
    // directive is unused (or names an unknown rule). This keeps the policy
    // rules themselves from being disabled.
    'eslint-comments/no-restricted-disable': ['error', 'eslint-comments/*'],
    'eslint-comments/no-use': ['error', { allow: ['eslint-disable-next-line'] }],
  },
};

export default [
  { ignores: ['!**/node_modules/', 'node_modules/', 'tests/'] },
  {
    ...shared,
    files: ['**/*.{js,jsx,mjs}'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
  },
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
];
