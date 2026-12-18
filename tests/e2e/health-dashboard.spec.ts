/**
 * Health Dashboard — smoke spec (TRK-232e).
 *
 * See tests/e2e/README.md for the smoke-spec template + rationale.
 * skipA11y: defaulting on per TRK-232c/d a11y-debt pattern (revisit
 * if local verification shows this tool is clean).
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Health Dashboard @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'health-dashboard');
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 1 });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'health-dashboard');
    await assertNoAbsoluteRootHrefs(page);
  });

  test('the Platform view (the former Platform Health page) opens and stays in the URL', async ({ page }) => {
    await loadPortalTool(page, 'health-dashboard');
    const tab = page.getByRole('tab', { name: /Platform view|平台檢視/ });
    await tab.click();
    await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(page).toHaveURL(/tab=platform/);
    await expect(page.getByRole('heading', { name: /Platform Health Dashboard|平台健康儀表板/ })).toBeVisible();
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 1 });
    await assertNoAbsoluteRootHrefs(page);
  });
});
