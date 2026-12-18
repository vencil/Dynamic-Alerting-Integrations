import { test, expect, Page } from './fixtures/portal-test';
import { loadPortalTool, runToolSmokeChecks } from './fixtures/portal-tool-smoke';
import { checkA11y, formatA11yViolations } from './fixtures/axe-helper';

/**
 * Operator Setup Wizard: three steps (environment → CRD configuration →
 * review). Next stays disabled until the step's choices are made; the review
 * step shows the da-tools command built from them.
 */

async function chooseEnvironment(page: Page) {
  await page.getByRole('button', { name: 'Yes', exact: true }).click();
  await page.getByRole('button', { name: /^v0\.65\+/ }).click();
  await page.getByRole('button', { name: /Kind \(Local\)/ }).click();
}

test.describe('Operator Setup Wizard @critical', () => {
  test.beforeEach(async ({ page }) => {
    await loadPortalTool(page, 'operator-setup-wizard');
  });

  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await runToolSmokeChecks(page, { expectedTitleMatch: /Operator|Setup|Wizard/i });
    await expect(page.getByRole('heading', { name: 'Operator Setup Wizard' })).toBeVisible();
  });

  test('shows the three steps, the first one current', async ({ page }) => {
    const nav = page.getByRole('navigation', { name: 'Operator setup steps' });
    await expect(nav.getByRole('button')).toHaveText([
      'Environment Detection', 'CRD Configuration', 'Review & Generate',
    ]);
    await expect(page.getByTestId('step-step-environment')).toHaveAttribute('aria-current', 'step');
  });

  test('Next stays disabled until every environment choice is made', async ({ page }) => {
    const next = page.getByTestId('step-next');
    await expect(next).toBeDisabled();
    await expect(page.getByRole('button', { name: /Back/ })).toBeDisabled();

    await page.getByRole('button', { name: 'Yes', exact: true }).click();
    await page.getByRole('button', { name: /^v0\.65\+/ }).click();
    await expect(next).toBeDisabled();
    await page.getByRole('button', { name: /Kind \(Local\)/ }).click();
    await expect(next).toBeEnabled();
  });

  test('the review step shows the operator-generate command for the namespace given', async ({ page }) => {
    await chooseEnvironment(page);
    await page.getByTestId('step-next').click();
    await expect(page.getByTestId('step-step-crd-config')).toHaveAttribute('aria-current', 'step');

    await page.getByPlaceholder('monitoring').fill('observability');
    await page.getByRole('button', { name: /Pure Operator/ }).click();
    await page.getByTestId('step-next').click();

    await expect(page.getByRole('heading', { name: 'Step 3: Review & Generate' })).toBeVisible();
    await expect(page.locator('pre').filter({ hasText: 'da-tools operator-generate' }))
      .toContainText('--namespace=observability');
  });

  // The namespace field shows "monitoring" (its stated default) but leaves
  // the wizard's namespace unset, and Next requires it: a user who keeps the
  // default cannot leave the step.
  test.fixme('keeping the default namespace lets Next leave the CRD step', {
    annotation: { type: 'issue', description: '#4970' },
  }, async ({ page }) => {
    await chooseEnvironment(page);
    await page.getByTestId('step-next').click();
    await expect(page.getByPlaceholder('monitoring')).toHaveValue('monitoring');
    await page.getByRole('button', { name: /Pure Operator/ }).click();
    await expect(page.getByTestId('step-next')).toBeEnabled();
  });

  test('Back returns to the previous step with its choices kept', async ({ page }) => {
    await chooseEnvironment(page);
    await page.getByTestId('step-next').click();
    await page.getByRole('button', { name: /Back/ }).click();
    await expect(page.getByTestId('step-step-environment')).toHaveAttribute('aria-current', 'step');
    await expect(page.getByTestId('step-next')).toBeEnabled();
  });

  test('passes WCAG 2.1 AA accessibility checks on the CRD step', async ({ page }) => {
    await chooseEnvironment(page);
    await page.getByTestId('step-next').click();
    await expect(page.getByTestId('step-step-crd-config')).toHaveAttribute('aria-current', 'step');
    // The step pills animate their colours (transition-colors); axe must read
    // the final colours, not a mid-transition blend.
    await page.waitForFunction(() => document.getAnimations().every((a) => a.playState !== 'running'));

    const results = await checkA11y(page);
    if (results.violations.length > 0) {
      console.error(`Operator setup wizard a11y violations:\n${formatA11yViolations(results.violations)}`);
    }
    expect(results.violations.length).toBe(0);
  });

  for (const [width, height] of [[1280, 720], [768, 1024], [375, 667]]) {
    test(`${width}px wide: the wizard is on screen and nothing scrolls sideways`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await expect(page.getByRole('heading', { name: 'Operator Setup Wizard' })).toBeVisible();
      const { scrollWidth, clientWidth } = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      }));
      expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
    });
  }
});
