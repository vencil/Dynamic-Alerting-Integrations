/**
 * da/no-tailwind-palette (#4292, ADR-013): one report per raw Tailwind palette
 * class (`text-red-600`, `bg-white`) in a string the code puts into the DOM —
 * string literals (JSX attribute values included), each static chunk of a
 * template literal, and JSX text. Comments are not visited: ESLint's own
 * parser decides what is a comment.
 *
 * What counts is defined once, in palette-rule.json.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const RULE_NAME = 'no-tailwind-palette';
export const PALETTE_JSON = join(dirname(fileURLToPath(import.meta.url)), 'palette-rule.json');

/** Check a parsed palette-rule.json; a malformed one throws (ESLint exits 2). */
export function checkPalette(data) {
  for (const key of ['utilities', 'families', 'shades', 'singletons']) {
    const list = data?.[key];
    if (!Array.isArray(list) || list.length === 0
        || !list.every((s) => typeof s === 'string' && /^[a-z0-9-]+$/.test(s))) {
      throw new Error(`palette-rule.json: "${key}" must be a non-empty list of [a-z0-9-] strings`);
    }
  }
  return data;
}

export function loadPalette(path = PALETTE_JSON) {
  return checkPalette(JSON.parse(readFileSync(path, 'utf8')));
}

/**
 * The palette class pattern. Longest utility first so `ring-offset-` wins
 * over `ring-`. The class must not continue a word on either side
 * (`translate`, `text-red-5000`, `border-ss-...`); `md:` / `hover:` prefixes
 * and a `/50` opacity suffix still match.
 */
export function paletteRegExp(palette = loadPalette()) {
  const utilities = [...palette.utilities].sort((a, b) => b.length - a.length);
  const word = '[\\p{L}\\p{N}\\p{M}_-]';
  return new RegExp(
    `(?<!${word})(?:${utilities.join('|')})-`
      + `(?:(?:${palette.families.join('|')})-(?:${palette.shades.join('|')})`
      + `|${palette.singletons.join('|')})(?!${word})`,
    'gu',
  );
}

const PALETTE_RE = paletteRegExp();

export const noTailwindPalette = {
  meta: {
    type: 'problem',
    docs: {
      description: 'Raw Tailwind palette classes do not flip under [data-theme="dark"]; use a --da-color-* token',
    },
    schema: [],
    messages: {
      raw: "raw Tailwind palette class '{{cls}}' does not re-theme in dark mode — use a --da-color-* token (ADR-013)",
    },
  },
  create(context) {
    const check = (node, text) => {
      if (typeof text !== 'string') return;
      for (const m of text.matchAll(PALETTE_RE)) {
        context.report({ node, messageId: 'raw', data: { cls: m[0] } });
      }
    };
    return {
      // String literals, including JSX attribute values (`className="..."`).
      // The cooked value: an escaped `text-red-500` is what reaches the DOM.
      Literal(node) {
        check(node, node.value);
      },
      // Each static chunk of a template literal (`${...}` parts are code).
      // A tagged template with an invalid escape has no cooked value.
      TemplateElement(node) {
        check(node, node.value.cooked ?? node.value.raw);
      },
      JSXText(node) {
        check(node, node.value);
      },
    };
  },
};

export default noTailwindPalette;
