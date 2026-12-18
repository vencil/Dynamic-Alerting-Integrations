/**
 * ROI Calculator — smoke spec (TRK-232d).
 *
 * See tests/e2e/README.md for the smoke-spec template + rationale.
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('ROI Calculator @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'roi-calculator');
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 1 });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'roi-calculator');
    await assertNoAbsoluteRootHrefs(page);
  });

  test('the Migration tab (the former Migration ROI Calculator) opens and stays in the URL', async ({ page }) => {
    await loadPortalTool(page, 'roi-calculator');
    const tab = page.getByRole('tab', { name: /Migration|遷移效益/ });
    await tab.click();
    await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(page).toHaveURL(/tab=migration/);
    await expect(page.getByRole('heading', { name: /Migration ROI Calculator|遷移效益試算器/ })).toBeVisible();
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 1 });
    await assertNoAbsoluteRootHrefs(page);
  });
});
