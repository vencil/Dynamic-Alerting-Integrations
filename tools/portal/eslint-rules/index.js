/**
 * Local ESLint plugin `da` for the portal source (ADR-015).
 *
 *   da/no-tailwind-palette       no-tailwind-palette.js (#4292)
 *   da/no-hardcoded-hex          design-tokens.js (#4404)
 *   da/no-hardcoded-px           design-tokens.js (#4404)
 *   da/no-saturated-text-token   design-tokens.js (#4404)
 *   processors.frontmatter       blanks a leading YAML front matter block (as
 *                                the portal build does) so the file parses as JS.
 *
 * The ratchet itself is ESLint's bulk suppressions
 * (tools/portal/eslint-suppressions.json): the per-file count of each rule
 * listed in ratchet-rules.json may only go down.
 * scripts/tools/lint/check_eslint_suppressions.py compares that file with
 * the diff base, so `--suppress-rule` cannot absorb new reports, and holds
 * every directive exemption to eslint-directive-baseline.json (#4887).
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { stripFrontmatter } from '../esbuild-shared.mjs';
import { RULE_NAME, noTailwindPalette } from './no-tailwind-palette.js';
import { DESIGN_TOKEN_RULES } from './design-tokens.js';

export const RATCHET_JSON = join(dirname(fileURLToPath(import.meta.url)), 'ratchet-rules.json');

/**
 * The rule names (`['da/<rule>', ...]`) from ratchet-rules.json; a
 * malformed file throws (ESLint exits 2).
 */
export function loadRatchetRules(path = RATCHET_JSON) {
  const rules = JSON.parse(readFileSync(path, 'utf8'))?.rules;
  if (!Array.isArray(rules) || rules.length === 0) {
    throw new Error('ratchet-rules.json: "rules" must be a non-empty list of da/<name>');
  }
  for (const rule of rules) {
    if (typeof rule !== 'string' || !/^da\/[a-z0-9-]+$/.test(rule)) {
      throw new Error(`ratchet-rules.json: ${JSON.stringify(rule)} is not a da/<name> rule`);
    }
  }
  if (new Set(rules).size !== rules.length) {
    throw new Error('ratchet-rules.json: a rule is listed twice');
  }
  return rules;
}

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
  rules: { [RULE_NAME]: noTailwindPalette, ...DESIGN_TOKEN_RULES },
  processors: { frontmatter },
};
