import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';
import { loadTenantManager, mockTenantApi, tenantSummary } from './fixtures/tenant-api';

/**
 * tenant-manager batch operations: select tenants → the batch bar → a
 * maintenance / silent-mode YAML fragment for exactly the selected tenants.
 * The fragment is copied, not sent: no request leaves the page.
 */

const TENANTS = [
  tenantSummary('batch-tenant-a'),
  tenantSummary('batch-tenant-b'),
  tenantSummary('batch-tenant-c', { environment: 'staging' }),
];

test.describe('Batch Operations @critical', () => {
  test.beforeEach(async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS });
    await loadTenantManager(page);
    await expect(page.getByText('batch-tenant-a', { exact: true })).toBeVisible();
  });

  test('selecting tenants opens the batch bar with the count', async ({ page }) => {
    const bar = page.getByRole('region', { name: 'Batch operations' });
    await expect(bar).toHaveCount(0);

    await page.getByRole('checkbox', { name: 'Select batch-tenant-a' }).check();
    await expect(bar.getByRole('status')).toHaveText('Selected: 1 tenant');
    await page.getByRole('checkbox', { name: 'Select batch-tenant-b' }).check();
    await expect(bar.getByRole('status')).toHaveText('Selected: 2 tenants');

    await bar.getByRole('button', { name: 'Deselect All' }).click();
    await expect(bar).toHaveCount(0);
  });

  test('"Select All Filtered" selects only the tenants the filter shows', async ({ page }) => {
    await page.getByLabel('Environment').selectOption('staging');
    await expect(page.getByText('batch-tenant-a', { exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Select All Filtered' }).click();
    await expect(page.getByRole('region', { name: 'Batch operations' }).getByRole('status'))
      .toHaveText('Selected: 1 tenant');
  });

  test('silent-mode YAML holds a block per selected tenant and none for the rest', async ({ page }) => {
    await page.getByRole('checkbox', { name: 'Select batch-tenant-a' }).check();
    await page.getByRole('checkbox', { name: 'Select batch-tenant-c' }).check();
    await page.getByRole('button', { name: 'Silent Mode YAML' }).click();

    const yaml = page.getByTestId('mode-yaml');
    await expect(yaml).toContainText('# batch-tenant-a');
    await expect(yaml).toContainText('# batch-tenant-c');
    await expect(yaml).not.toContainText('batch-tenant-b');
    await expect(page.getByTestId('mode-action-start')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('expiry-note')).toBeVisible();
  });

  test('switching to "end early" changes the fragment', async ({ page }) => {
    await page.getByRole('checkbox', { name: 'Select batch-tenant-a' }).check();
    await page.getByRole('button', { name: 'Maintenance YAML' }).click();
    const yaml = page.getByTestId('mode-yaml');
    const start = await yaml.textContent();

    await page.getByTestId('mode-action-end').click();
    await expect(page.getByTestId('mode-action-end')).toHaveAttribute('aria-pressed', 'true');
    await expect(yaml).not.toHaveText(start ?? '');
    await expect(yaml).toContainText('# batch-tenant-a');

    await page.getByRole('button', { name: 'Close' }).click();
    await expect(yaml).toHaveCount(0);
  });

  test('passes WCAG 2.1 AA accessibility checks with the batch bar and the YAML dialog open', async ({ page }) => {
    await page.getByRole('checkbox', { name: 'Select batch-tenant-a' }).check();
    await page.getByRole('button', { name: 'Silent Mode YAML' }).click();
    await expect(page.getByTestId('mode-yaml')).toContainText('# batch-tenant-a');
    await waitForPageReady(page);

    const results = await checkA11y(page);
    if (results.violations.length > 0) {
      console.error(`Batch operations a11y violations:\n${formatA11yViolations(results.violations)}`);
    }
    expect(results.violations.length).toBe(0);
  });
});
