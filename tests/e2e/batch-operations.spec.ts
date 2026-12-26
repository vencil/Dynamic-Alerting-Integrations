import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';
import { fulfillApi, loadTenantManager, mockTenantApi, tenantSummary, WRITER_ME } from './fixtures/tenant-api';

/**
 * tenant-manager batch operations: select tenants → the batch bar →
 * maintenance / silent mode for exactly the selected tenants, sent as one
 * batch request.
 */

const TENANTS = [
  tenantSummary('batch-tenant-a'),
  tenantSummary('batch-tenant-b'),
  tenantSummary('batch-tenant-c', { environment: 'staging' }),
];

test.describe('Batch Operations @critical', () => {
  test.beforeEach(async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS, me: WRITER_ME });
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

  test('silent mode is sent for the selected tenants and no other', async ({ page }) => {
    let operations: Record<string, unknown>[] = [];
    await page.route('**/api/v1/tenants/batch', async (route) => {
      operations = route.request().postDataJSON().operations;
      await fulfillApi(route, 'BatchResponse', {
        body: {
          status: 'completed',
          summary: '2 succeeded',
          results: operations.map((op) => ({ tenant_id: op.tenant_id, status: 'ok' })),
        },
      });
    });
    await page.getByRole('checkbox', { name: 'Select batch-tenant-a' }).check();
    await page.getByRole('checkbox', { name: 'Select batch-tenant-c' }).check();
    await page.getByRole('button', { name: 'Silent mode' }).click();
    await expect(page.getByTestId('mode-action-start')).toHaveAttribute('aria-pressed', 'true');
    await page.getByTestId('mode-submit').click();
    await expect(page.getByTestId('written')).toBeVisible();

    expect(operations.map((op) => op.tenant_id)).toEqual(['batch-tenant-a', 'batch-tenant-c']);
    const silent = operations[0].silent as Record<string, string>;
    expect(silent.action).toBe('start');
    expect(Date.parse(silent.expires)).toBeGreaterThan(Date.now());

    await page.getByRole('button', { name: 'Close' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
  });

  test('passes WCAG 2.1 AA accessibility checks with the batch bar and the mode dialog open', async ({ page }) => {
    await page.getByRole('checkbox', { name: 'Select batch-tenant-a' }).check();
    await page.getByRole('button', { name: 'Silent mode' }).click();
    await expect(page.getByTestId('mode-submit')).toBeEnabled();
    await waitForPageReady(page);

    const results = await checkA11y(page);
    if (results.violations.length > 0) {
      console.error(`Batch operations a11y violations:\n${formatA11yViolations(results.violations)}`);
    }
    expect(results.violations.length).toBe(0);
  });
});
