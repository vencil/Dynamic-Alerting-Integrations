/**
 * The `eslint-disable-next-line da/<rule> -- <reason>` directives that
 * suppress a report of a ratcheted rule (ratchet-rules.json), per source
 * text, as ESLint itself sees them (`suppressedMessages`), not found by
 * scanning the text (#4292, #4404).
 *
 * Driven by scripts/tools/lint/check_eslint_suppressions.py through
 * _lib_engine (proof `("node", "eslint-directives")`).
 *
 * stdin:  [{key, filePath, text}]  filePath under tools/portal (picks the
 *                                  config block: parser, processor, rules);
 *                                  text null = the file is not UTF-8
 * stdout: [{key, skipped, directives: [{rule, line, reason, count, messages}],
 *          reports: [{rule, message}], fatal}]
 *         one per input; skipped = ESLint lints that path with none of the
 *         ratcheted rules (ignored, or no config block turns one on), which
 *         is the scope's one definition; count = how many reports of that
 *         rule the directive suppressed on that line, messages = their
 *         texts; reports = every report of a ratcheted rule that no
 *         directive suppressed (the ones bulk suppressions hold), by its
 *         message, which names the value (`'bg-red-50'`, `'#3b82f6'`,
 *         `'12px' in padding`) and not the position (#4476: the diff check
 *         compares these per file and rule, so a report removed in one place
 *         does not pay for a different one added in another); fatal is
 *         ESLint's parse error for that text (or "not UTF-8" for an in-scope
 *         file), or null
 * exit 3 when ESLint is not installed under tools/portal (make portal-deps).
 */
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadRatchetRules } from './index.js';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const RULES = new Set(Object.keys(loadRatchetRules()));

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
  const abs = resolve(PORTAL, filePath);
  const config = (await eslint.isPathIgnored(abs)) ? undefined : await eslint.calculateConfigForFile(abs);
  if (![...RULES].some((r) => config?.rules?.[r]?.[0] === 2)) {
    out.push({ key, skipped: true, directives: [], reports: [], fatal: null });
    continue;
  }
  if (text === null) {
    out.push({ key, skipped: false, directives: [], reports: [], fatal: 'not UTF-8' });
    continue;
  }
  const [result] = await eslint.lintText(text, { filePath: abs, warnIgnored: false });
  if (!result) {
    out.push({ key, skipped: false, directives: [], reports: [], fatal: `${filePath}: ESLint returned no result` });
    continue;
  }
  const fatal = result.messages.find((m) => m.fatal);
  // One entry per rule, suppressed line and reason, with how many reports it
  // suppressed: a line with three classes is three suppressed reports, and
  // the count is what tells "one more on an exempted line" apart.
  const seen = new Map();
  for (const m of result.suppressedMessages) {
    if (!RULES.has(m.ruleId)) continue;
    const directive = m.suppressions.find((s) => s.kind === 'directive');
    if (!directive) continue;
    const id = `${m.ruleId}\0${m.line}\0${directive.justification}`;
    const entry = seen.get(id)
      ?? { rule: m.ruleId, line: m.line, reason: directive.justification, count: 0, messages: [] };
    entry.count += 1;
    entry.messages.push(m.message);
    seen.set(id, entry);
  }
  const directives = [...seen.values()];
  const reports = result.messages
    .filter((m) => RULES.has(m.ruleId))
    .map((m) => ({ rule: m.ruleId, message: m.message }));
  out.push({
    key, skipped: false, directives, reports,
    fatal: fatal ? `${fatal.line}:${fatal.column} ${fatal.message}` : null,
  });
}
process.stdout.write(JSON.stringify(out));
