/**
 * Master Onboarding — E2E smoke test (S#90 / C-3 PR-1 MVP)
 *
 * Validates:
 *   - jsx-loader loads master-onboarding without 404 / JS error
 *   - Page title matches expected pattern
 *   - Step 0 dual-entry choice: both Import + Wizard journey cards visible
 *   - Click Import card → 5-step Import path renders (parser / migrate /
 *     conf.d placement / guard CTAs)
 *   - Click Wizard card → 5-step Wizard path renders (cicd / deploy CTAs;
 *     alert-builder + routing-trace marked "Planned")
 *   - Back button returns to choice screen
 *   - No TRK-104-style hardcoded portal-absolute hrefs
 *   - axe-core WCAG 2.1 AA: 0 Critical violations
 */
import { test, expect } from '@playwright/test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Master Onboarding @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'master-onboarding');

    await runToolSmokeChecks(page, {
      expectedTitleMatch: /Onboarding|Dual Entry|入門/i,
      allowedNonCriticalViolations: 0,
    });
  });

  test('step 0 shows both journey cards', async ({ page }) => {
    await loadPortalTool(page, 'master-onboarding');

    const importCard = page.getByTestId('onboarding-card-import');
    const wizardCard = page.getByTestId('onboarding-card-wizard');
    await expect(importCard).toBeVisible({ timeout: 10000 });
    await expect(wizardCard).toBeVisible();
  });

  test('Import journey lists 5 steps with key CTAs', async ({ page }) => {
    await loadPortalTool(page, 'master-onboarding');

    await page.getByTestId('onboarding-card-import').click();

    // 5 steps numbered 1/5..5/5
    await expect(page.getByText('1 / 5')).toBeVisible();
    await expect(page.getByText('5 / 5')).toBeVisible();

    // Key CTAs — match by the actual rendered LINK text (not desc prose
    // that may mention the same token). Step 1 link: "View installation
    // guide" (en) / "查看安裝指南" (zh). Step 2: "CLI Reference" (both
    // langs). Step 4: "ADR-018" (both langs). getByRole('link', name)
    // avoids strict-mode collision with description prose (e.g. step 4
    // desc text references ADR-018 AND the CTA link is "ADR-018 →").
    await expect(
      page.getByRole('link', { name: /installation guide|安裝指南/i })
    ).toBeVisible();
    await expect(
      page.getByRole('link', { name: /CLI Reference/i })
    ).toBeVisible();
    await expect(
      page.getByRole('link', { name: /ADR-018/ })
    ).toBeVisible();
  });

  test('Wizard journey has all 5 real wizards (no Planned badges; C-3 軌道完結 S#92)', async ({ page }) => {
    await loadPortalTool(page, 'master-onboarding');

    await page.getByTestId('onboarding-card-wizard').click();

    // C-3 PR-3 (S#92) shipped routing-trace, retiring the last
    // "Planned v2.8.x" badge. Wizard Journey now has 5/5 real wizards:
    // cicd-setup → deployment → alert-builder → routing-trace → tenant-manager.
    // Assert ZERO Planned badges visible — Wizard Journey is complete.
    // Wait for the page to settle past the dispatcher transition.
    await expect(
      page.getByTestId('onboarding-back')
    ).toBeVisible({ timeout: 10000 });
    const planned = page.getByText(/Planned|規劃中/);
    await expect(await planned.count()).toBe(0);
  });

  test('Back button returns to journey choice', async ({ page }) => {
    await loadPortalTool(page, 'master-onboarding');

    await page.getByTestId('onboarding-card-import').click();
    await expect(page.getByTestId('onboarding-back')).toBeVisible();
    await page.getByTestId('onboarding-back').click();

    // Back at choice — both cards visible again
    await expect(page.getByTestId('onboarding-card-import')).toBeVisible();
    await expect(page.getByTestId('onboarding-card-wizard')).toBeVisible();
  });

  // A `<tool>.html` href renders as a working link, and da-portal's nginx
  // answers it with the Hub page (tools/portal/CLAUDE.md). Only following
  // the link shows where it lands: each Wizard CTA must open its own tool.
  for (const [cta, key] of [
    [/Open CI\/CD Setup Wizard/, 'cicd-setup-wizard'],
    [/Open Deployment Wizard/, 'deployment-wizard'],
    [/Open Alert Builder/, 'alert-builder'],
    [/Open Routing Trace/, 'routing-trace'],
    [/^Open Tenant Manager →/, 'tenant-manager'],
  ] as const) {
    test(`Wizard CTA opens ${key} (click path)`, async ({ page }) => {
      await loadPortalTool(page, 'master-onboarding');
      await page.getByTestId('onboarding-card-wizard').click();
      await page.getByRole('link', { name: cta }).click();
      await page.waitForURL(new RegExp(`jsx-loader\\.html\\?component=${key}$`));
      await expect(page).toHaveTitle(new RegExp(key.replace(/-/g, ' '), 'i'));
      await expect(page.locator('#root')).not.toBeEmpty({ timeout: 15000 });
    });
  }

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'master-onboarding');
    await assertNoAbsoluteRootHrefs(page);
  });
});
