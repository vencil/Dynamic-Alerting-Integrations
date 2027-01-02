/**
 * PromQL Tester — smoke spec (TRK-232d).
 *
 * See tests/e2e/README.md for the smoke-spec template + rationale.
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('PromQL Tester @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'promql-tester');
    await runToolSmokeChecks(page, {
      allowedNonCriticalViolations: 1,
      expectedTitleMatch: /PromQL|查詢測試/i,
    });
  });

  test('the simulated bars have a height', async ({ page }) => {
    await loadPortalTool(page, 'promql-tester');
    const bars = page.getByTestId('sim-bar');
    await expect(bars.first()).toBeAttached({ timeout: 10000 });
    const heights = await bars.evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
    // The tallest fills the chart; a zero sample still shows as a 2% sliver.
    expect(Math.max(...heights), `bar heights: ${heights}`).toBeGreaterThan(50);
    expect(Math.min(...heights), `bar heights: ${heights}`).toBeGreaterThan(0);
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'promql-tester');
    await assertNoAbsoluteRootHrefs(page);
  });
});
