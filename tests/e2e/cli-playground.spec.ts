/**
 * da-tools CLI Playground — smoke spec (TRK-232c).
 *
 * Minimum gate: tool loads via jsx-loader (dist bundle resolves),
 * page body has no "Failed to load" / 404, axe sees 0 critical
 * accessibility violations, hrefs are portal-safe (TRK-104).
 *
 * Add interaction tests inside this describe as the tool's flow
 * stabilizes — don't open a second spec file per tool.
 */
import { expect, test } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('CLI Playground @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'cli-playground');
    await runToolSmokeChecks(page, {
      allowedNonCriticalViolations: 0,
      expectedTitleMatch: /CLI Playground|CLI 互動場/i,
    });
  });

  test('a #cmd= link opens that command, and filling it in enables copy', async ({ page }) => {
    await loadPortalTool(page, 'cli-playground');
    await page.evaluate(() => { window.location.hash = '#cmd=diagnose'; });
    await page.reload();
    const line = page.getByTestId('built-command');
    await expect(line).toContainText('diagnose');
    const copy = page.getByRole('button', { name: /Copy command|複製指令/ });
    await expect(copy).toBeDisabled();
    await page.getByRole('textbox', { name: 'tenant' }).fill('db-a');
    await expect(line).toContainText('diagnose db-a --prometheus http://localhost:9090');
    await expect(copy).toBeEnabled();
  });

  test('migrate-credentials: Docker offers the plan only, the bare line the apply too', async ({ page }) => {
    await loadPortalTool(page, 'cli-playground');
    await page.evaluate(() => { window.location.hash = '#cmd=migrate-credentials'; });
    await page.reload();
    const write = page.getByRole('checkbox', { name: '--write' });
    const note = page.getByTestId('plan-only-note');
    await expect(note.getByRole('link')).toHaveAttribute('href', /cli-reference(\.en)?\.md#migrate-credentials$/);
    await expect(write).toHaveCount(0);
    await page.locator('input[name="cli-run-mode"]').nth(1).check();
    await expect(write).toBeVisible();
    await expect(note).toHaveCount(0);
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'cli-playground');
    await assertNoAbsoluteRootHrefs(page);
  });
});
