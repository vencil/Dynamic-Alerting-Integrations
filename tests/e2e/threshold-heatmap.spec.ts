/**
 * Threshold Heatmap — E2E smoke test (Phase .a A-6, v2.7.0)
 *
 * Validates:
 *   - jsx-loader loads threshold-heatmap without 404 / JS error
 *   - Page title matches expected pattern
 *   - Core UI: heatmap grid/table renders
 *   - Colorblind accessibility: Unicode severity symbols present (WCAG 1.4.1)
 *   - No TRK-104-style hardcoded portal-absolute hrefs
 *   - axe-core WCAG 2.1 AA: 0 Critical violations
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Threshold Heatmap @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'threshold-heatmap');

    await runToolSmokeChecks(page, {
      expectedTitleMatch: /Heatmap|Threshold|Overview|Matrix/i,
      allowedNonCriticalViolations: 1,
    });
  });

  test('renders threshold distribution table', async ({ page }) => {
    // Calibrated against threshold-heatmap.jsx — renders <table role="table"
    // aria-label="Threshold distribution table">. getByRole lets us avoid the
    // generic `table` matcher that would also grab unrelated tables.
    await loadPortalTool(page, 'threshold-heatmap');

    const grid = page.getByRole('table', { name: /threshold distribution/i });
    await expect(grid).toBeVisible({ timeout: 10000 });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'threshold-heatmap');
    await assertNoAbsoluteRootHrefs(page);
  });

  test('colorblind-safe severity symbols are rendered (WCAG 1.4.1)', async ({ page }) => {
    // The heatmap emits `<span aria-hidden="true">✓</span>` (or ⚠ / ❌)
    // beside each colour cell (WCAG 1.4.1): the colour is never the only signal.
    await loadPortalTool(page, 'threshold-heatmap');
    await expect(
      page.locator('span[aria-hidden="true"]').filter({ hasText: /^[✓⚠❌]$/ }).first()
    ).toBeVisible();
  });
});
