/**
 * The guided flow's Next and Done buttons (#4984).
 *
 * The loader writes the flow's navigation bar with innerHTML and wires both
 * buttons with addEventListener; until #4984 they carried onclick="…", which
 * the CSP blocks: its script-src has no 'unsafe-inline'. A static check of
 * the pages cannot see markup a script builds at run time
 * (tests/shared/test_portal_no_inline_script.py says so), so the two paths
 * are walked here, under the shipped CSP like every spec.
 *
 * - Next, when the next step has `validation`: refused (a toast, the step
 *   stays) until the state it requires is there, then it navigates.
 * - Done, on the last step: records the flow as completed for the Hub
 *   (sessionStorage `__da_flow_completed_<flow>`) and goes to the Hub.
 */
import { test, expect } from './fixtures/portal-test';

const LOADER = '../assets/jsx-loader.html';

test.describe('Guided flow navigation (#4984)', () => {
  test('Next is refused until the state the next step requires is there', async ({ page }) => {
    // onboarding step 1 requires `role` (docs/assets/flows.json).
    await page.goto(`${LOADER}?flow=onboarding&step=0&lang=en`);
    const next = page.locator('.flow-nav-next');
    await expect(next).toBeVisible({ timeout: 15000 });
    await expect(next).toHaveAttribute('data-validation', /"role"/);

    await next.click();
    await expect(page.locator('#flow-gate-toast')).toBeVisible();
    await expect(page).toHaveURL(/[?&]step=0(&|$)/);

    await page.evaluate(() => (window as unknown as { __flowSave: (d: object) => void }).__flowSave({ role: 'platform' }));
    await next.click();
    await expect(page).toHaveURL(/[?&]step=1(&|$)/);
  });

  test('Done records the completed flow and returns to the Hub', async ({ page }) => {
    await page.goto(`${LOADER}?flow=tenant-setup&step=3&lang=en`);
    const done = page.locator('.flow-nav-done');
    await expect(done).toBeVisible({ timeout: 15000 });

    await done.click();
    await expect(page).toHaveURL(/\/interactive\/index\.html$/);
    expect(await page.evaluate(() => sessionStorage.getItem('__da_flow_completed_tenant-setup')))
      .toMatch(/^\d+$/);
  });

  // ?flow= names a flows.json key: an inherited name must not resolve to
  // Object.prototype (whose `steps` the loader would then write) or to a
  // function, but read as an unknown flow.
  for (const name of ['__proto__', 'constructor']) {
    test(`?flow=${name} is an unknown flow and leaves Object.prototype alone`, async ({ page }) => {
      await page.goto(`${LOADER}?flow=${name}&lang=en`);
      await expect(page.locator('#error')).toContainText(`Unknown flow: ${name}`, { timeout: 15000 });
      expect(await page.evaluate(() => 'steps' in Object.prototype)).toBe(false);
    });
  }
});
