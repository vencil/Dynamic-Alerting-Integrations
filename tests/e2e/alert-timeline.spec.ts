/**
 * Alert Timeline Replay — smoke spec (TRK-232c).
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

test.describe('Alert Timeline Replay @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'alert-timeline');
    await runToolSmokeChecks(page, {
      allowedNonCriticalViolations: 0,
      expectedTitleMatch: /Alert Timeline|告警時間軸/i,
    });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'alert-timeline');
    await assertNoAbsoluteRootHrefs(page);
  });

  test('event log follows new events, but not while the reader has scrolled up', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 }); // wrapped lines make the log overflow
    await loadPortalTool(page, 'alert-timeline');
    const log = page.getByRole('region', { name: /Event log|事件紀錄/ });
    const entries = log.locator(':scope > div.flex');
    const fromBottom = () => log.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
    const scrollTop = () => log.evaluate((el) => el.scrollTop);
    await page.clock.install();
    const playUntil = async (count: number) => {
      for (let i = 0; i < 25 && (await entries.count()) < count; i++) await page.clock.runFor(800);
      expect(await entries.count()).toBeGreaterThanOrEqual(count);
    };

    await page.getByRole('button', { name: /Play/ }).click();
    await playUntil(4);
    expect(await scrollTop()).toBeGreaterThan(0);
    expect(await fromBottom()).toBeLessThan(2);

    await log.press('Home');
    await expect.poll(scrollTop).toBe(0);
    await playUntil(5);
    expect(await scrollTop()).toBe(0);

    await log.press('End');
    await expect.poll(fromBottom).toBeLessThan(2);
    await playUntil(6);
    expect(await fromBottom()).toBeLessThan(2);

    // Starting over from a scrolled-up log follows again.
    await log.press('Home');
    await expect.poll(scrollTop).toBe(0);
    await page.getByRole('button', { name: /Reset|重置|重設/ }).click();
    await page.getByRole('button', { name: /Play/ }).click();
    await playUntil(4);
    expect(await fromBottom()).toBeLessThan(2);
  });
});
