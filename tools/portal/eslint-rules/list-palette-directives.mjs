/**
 * The `eslint-disable-next-line da/no-tailwind-palette -- <reason>` directives
 * that suppress a palette report, per source text, as ESLint itself sees them
 * (`suppressedMessages`), not found by scanning the text (#4292).
 *
 * Driven by scripts/tools/lint/check_palette_suppressions.py through
 * _lib_engine (proof `("node", "palette-directives")`).
 *
 * stdin:  [{key, filePath, text}]  filePath under tools/portal (picks the
 *                                  config block: parser, processor, rules)
 * stdout: [{key, directives: [{line, reason, count}], fatal}]  one per input;
 *         count = how many palette reports that directive suppressed on that line;
 *         fatal is ESLint's parse error for that text, or null
 * exit 3 when ESLint is not installed under tools/portal (make portal-deps).
 */
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const RULE = 'da/no-tailwind-palette';

let ESLint;
try {
  ({ ESLint } = await import('eslint'));
} catch (err) {
  process.stderr.write(
    `eslint is not installed under ${PORTAL} (run: make portal-deps): ${err.message}\n`);
  process.exit(3);
}

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const items = JSON.parse(Buffer.concat(chunks).toString('utf8'));

// Bulk suppressions are a CLI feature: lintText does not apply them, so
// suppressedMessages holds only what an inline directive suppressed.
const eslint = new ESLint({ cwd: PORTAL });
const out = [];
for (const { key, filePath, text } of items) {
  const [result] = await eslint.lintText(text, {
    filePath: resolve(PORTAL, filePath),
    warnIgnored: false,
  });
  if (!result) {
    out.push({ key, directives: [], fatal: `${filePath} is outside the lint scope` });
    continue;
  }
  const fatal = result.messages.find((m) => m.fatal);
  // One entry per suppressed line and reason, with how many reports it
  // suppressed: a line with three classes is three suppressed reports, and
  // the count is what tells "one more class on an exempted line" apart.
  const seen = new Map();
  for (const m of result.suppressedMessages) {
    if (m.ruleId !== RULE) continue;
    const directive = m.suppressions.find((s) => s.kind === 'directive');
    if (!directive) continue;
    const key = `${m.line}\0${directive.justification}`;
    const entry = seen.get(key) ?? { line: m.line, reason: directive.justification, count: 0 };
    entry.count += 1;
    seen.set(key, entry);
  }
  const directives = [...seen.values()];
  out.push({ key, directives, fatal: fatal ? `${fatal.line}:${fatal.column} ${fatal.message}` : null });
}
process.stdout.write(JSON.stringify(out));
