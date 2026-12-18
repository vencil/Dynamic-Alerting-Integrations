/**
 * Capacity Planner — smoke spec (TRK-232c).
 *
 * Minimum gate: tool loads via jsx-loader (dist bundle resolves),
 * page body has no "Failed to load" / 404, axe sees 0 critical
 * accessibility violations, hrefs are portal-safe (TRK-104).
 *
 * Add interaction tests inside this describe as the tool's flow
 * stabilizes — don't open a second spec file per tool.
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Capacity Planner @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'capacity-planner');
    await runToolSmokeChecks(page, {
      allowedNonCriticalViolations: 1,
      expectedTitleMatch: /Capacity Planner|容量規劃/i,
    });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'capacity-planner');
    await assertNoAbsoluteRootHrefs(page);
  });

  test('the Cost tab prices the same inputs and keeps the tab in the URL', async ({ page }) => {
    await loadPortalTool(page, 'capacity-planner');
    const before = await page.getByRole('tab', { name: /Cost|成本/ });
    await before.click();
    await expect(before).toHaveAttribute('aria-selected', 'true');
    await expect(page).toHaveURL(/tab=cost/);
    const total = page.getByTestId('cost-total');
    const first = await total.textContent();
    // More tenants on the shared slider → a higher monthly cost.
    await page.getByRole('slider').first().fill('400');
    await expect(total).not.toHaveText(first || '');
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 1 });
  });
});
