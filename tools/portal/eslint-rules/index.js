/**
 * Local ESLint plugin `da` for the portal source (#4292, ADR-013).
 *
 *   da/no-tailwind-palette  no-tailwind-palette.js
 *   processors.frontmatter  blanks a leading YAML front matter block (as the
 *                           portal build does) so the file parses as JS.
 *
 * The ratchet itself is ESLint's bulk suppressions
 * (tools/portal/eslint-suppressions.json): the per-file count may only go
 * down. scripts/tools/lint/check_palette_suppressions.py compares that file
 * with the diff base, so `--suppress-rule` cannot absorb new classes.
 */
import { stripFrontmatter } from '../esbuild-shared.mjs';
import { RULE_NAME, noTailwindPalette } from './no-tailwind-palette.js';

/**
 * Front matter replaced by as many newlines as it spanned (the build's own
 * stripFrontmatter), so every line number stays the file's. One block per
 * file, so messages pass through unchanged.
 */
const frontmatter = {
  meta: { name: 'da/frontmatter' },
  preprocess(text) {
    return [stripFrontmatter(text)];
  },
  postprocess(messages) {
    return messages[0];
  },
  supportsAutofix: false,
};

export default {
  meta: { name: 'da' },
  rules: { [RULE_NAME]: noTailwindPalette },
  processors: { frontmatter },
};
