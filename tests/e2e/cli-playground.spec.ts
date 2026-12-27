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
      allowedNonCriticalViolations: 2,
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

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'cli-playground');
    await assertNoAbsoluteRootHrefs(page);
  });
});
