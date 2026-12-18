/**
 * Threshold Calculator — smoke spec (TRK-232e).
 *
 * See tests/e2e/README.md for the smoke-spec template + rationale.
 * The tool is held to zero axe violations (#4828: its colours are design
 * tokens now; the dark theme is scanned by a11y-dark-zoom.spec.ts).
 */
import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations } from './fixtures/axe-helper';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Threshold Calculator @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'threshold-calculator');
    await runToolSmokeChecks(page);
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'threshold-calculator');
    await assertNoAbsoluteRootHrefs(page);
  });

  // #4828 F5: at a phone's width (390 px) nothing scrolls sideways, and with
  // a result in the config preview every text passes AA contrast.
  test('390 px wide: no sideways scrolling, no axe violation', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loadPortalTool(page, 'threshold-calculator');
    await page.getByRole('button', { name: /Add to Config/ }).click();
    await expect(page.locator('pre')).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `scrolls sideways by ${overflow}px`).toBeLessThanOrEqual(1);
    const { violations } = await checkA11y(page);
    expect(violations, formatA11yViolations(violations)).toEqual([]);
  });
});
