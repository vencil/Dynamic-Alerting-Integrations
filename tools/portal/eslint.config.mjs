/**
 * ESLint for the portal source — only the palette ratchet (#4292, ADR-013).
 *
 *   make lint-palette            lint; fails on a new palette class and on
 *                                suppressions left over after a removal
 *   make palette-suppressions    rewrite eslint-suppressions.json after
 *                                removing palette classes (prune) or after a
 *                                rename (re-suppress); the diff check
 *                                (scripts/tools/lint/check_palette_suppressions.py)
 *                                refuses any per-file rise against the diff base
 *
 * Scope = what build.mjs bundles: .js / .jsx / .ts / .tsx under src/ and
 * entries/ (tests/eslint-palette-rule.test.ts binds the two).
 *
 * The only inline directive allowed is
 *   // eslint-disable-next-line da/no-tailwind-palette -- <reason>
 * (eslint-comments: a reason is required, no blanket disable, no other
 * directive form, no inline config); a directive that suppresses nothing, or
 * names another rule (none is enabled), is an error
 * (reportUnusedDisableDirectives).
 */
import tsParser from '@typescript-eslint/parser';
import eslintComments from '@eslint-community/eslint-plugin-eslint-comments';
import da from './eslint-rules/index.js';

const shared = {
  plugins: { da, 'eslint-comments': eslintComments },
  processor: 'da/frontmatter',
  linterOptions: {
    reportUnusedDisableDirectives: 'error',
    reportUnusedInlineConfigs: 'error',
  },
  rules: {
    'da/no-tailwind-palette': 'error',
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
  { ignores: ['**/node_modules/**'] },
  {
    ...shared,
    files: ['src/**/*.{js,jsx}', 'entries/**/*.{js,jsx}'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
  },
  {
    ...shared,
    files: ['src/**/*.{ts,tsx}', 'entries/**/*.{ts,tsx}'],
    languageOptions: {
      parser: tsParser,
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
  },
];
