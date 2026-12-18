/**
 * Getting-started wizard: the one onboarding entry point (role → goal → next
 * steps). Smoke coverage plus the click path that proves its links reach a
 * tool: a `<tool>.html` link would land on the Hub without a word, so the
 * test follows a link and checks the tool that opens.
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Getting Started wizard @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'wizard');
    await runToolSmokeChecks(page, {
      expectedTitleMatch: /Wizard|Getting Started|Dynamic Alerting/i,
      allowedNonCriticalViolations: 0,
    });
    await assertNoAbsoluteRootHrefs(page);
  });

  test('role → goal → next steps, and a tool link opens that tool', async ({ page }) => {
    await loadPortalTool(page, 'wizard');
    await page.getByTestId('gs-role-platform').click();
    await page.getByTestId('gs-goal-greenfield').click();
    await expect(page).toHaveURL(/role=platform/);
    await expect(page).toHaveURL(/goal=greenfield/);
    await expect(page.getByRole('heading', { level: 2 })).toContainText(/Deploy the platform from scratch|從零部署平台/);
    // The step list passes axe too, not only the landing step. The step bar
    // animates its colours (transition-colors); wait until no transition is
    // running so axe reads the final colours, not a mid-transition blend.
    await page.waitForFunction(() => document.getAnimations().every((a) => a.playState !== 'running'));
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 0 });

    await page.getByTestId('gs-link-deployment-wizard').click();
    await expect(page).toHaveURL(/component=deployment-wizard/);
    await expect(page.locator('#root')).not.toBeEmpty();
  });

  test('a tick survives a reload', async ({ page }) => {
    await loadPortalTool(page, 'wizard', 'role=tenant&goal=routing');
    const box = page.getByRole('checkbox').first();
    await box.check();
    await page.reload();
    await expect(page.getByRole('checkbox').first()).toBeChecked();
  });
});
