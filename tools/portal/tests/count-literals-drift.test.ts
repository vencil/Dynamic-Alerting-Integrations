/**
 * Drift gate for the portal's count figures that are shown to readers.
 *
 *   PACK_COUNT   the self-service portal derives it from rule-packs.js; this
 *                gate keeps a hand-written `|| N` offline literal from coming
 *                back there.
 *   totals.tenantAlertRules  the alerts of every pack a tenant can select, as
 *                `make platform-data` writes it: must equal the row count of
 *                rule-packs/ALERT-REFERENCE.md.
 *
 * A hand-written count shipped a wrong customer-facing number three PRs in a
 * row before anything checked it; this file is the check.
 *
 * Sources of truth, read from disk here rather than restated:
 *   rule-packs/ALERT-REFERENCE.md    table rows
 *   docs/assets/platform-data.json   totals.tenantAlertRules, totals.alertRules
 */
import { describe, it, expect, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

// tools/portal/tests/ -> (../../../) -> repo root
const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(__dirname, '../../../');
const read = (rel: string) => readFileSync(resolve(REPO, rel), 'utf8');

const platformData = JSON.parse(read('docs/assets/platform-data.json'));

/**
 * Count data rows across every markdown table in ALERT-REFERENCE.md.
 *
 * Mirrors how a reader counts the doc: within a table, the header row precedes
 * the `|---|` separator and every row after it is an alert. Tracking the
 * separator is what distinguishes the two — a naive "lines starting with |"
 * count would over-report by one header per table.
 */
function countAlertReferenceRows(md: string): number {
  let rows = 0;
  let pastSeparator = false;
  for (const line of md.split(/\r?\n/)) {
    if (!line.startsWith('|')) {
      pastSeparator = false; // table ended
      continue;
    }
    const cells = line.replace(/^\||\|$/g, '').split('|');
    const isSeparator = cells.every((c) => /^[\s:-]+$/.test(c) && c.includes('-'));
    if (isSeparator) {
      pastSeparator = true;
      continue;
    }
    if (pastSeparator) rows++;
  }
  return rows;
}

const ALERT_COUNT_SSOT = countAlertReferenceRows(read('rule-packs/ALERT-REFERENCE.md'));

const PACK_COUNT_RE = /packOrder \|\| \[\]\)\.length \|\| (\d+)/;

describe('portal count literals — drift gate vs generated sources', () => {
  it('ALERT-REFERENCE.md row count is parsed sanely (non-zero, plausible)', () => {
    // Guard the gate itself: a parser that silently returns 0 would make the
    // ALERT_COUNT assertion below vacuous in the wrong direction.
    expect(ALERT_COUNT_SSOT).toBeGreaterThan(50);
    expect(ALERT_COUNT_SSOT).toBeLessThan(platformData.totals.alertRules);
  });

  it('self-service-portal PACK_COUNT is derived, not a hand-written literal', () => {
    const src = read('tools/portal/src/interactive/tools/self-service-portal.jsx');
    expect(src).not.toMatch(PACK_COUNT_RE);
    expect(src).toMatch(/const PACK_COUNT = PACK_ORDER\.length;/);
  });

  it('platform-data totals.tenantAlertRules is the ALERT-REFERENCE.md row count', () => {
    expect(platformData.totals.tenantAlertRules).toBe(ALERT_COUNT_SSOT);
  });

  it('ALERT_COUNT and platform-data totals differ by exactly the platform pack', () => {
    // Pins the documented relationship between the two figures so the next
    // person does not "simplify" ALERT_COUNT to totals.alertRules.
    expect(platformData.totals.alertRules - ALERT_COUNT_SSOT).toBe(
      platformData.rulePacks.platform.alertRules,
    );
  });
});
