import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';
import { WRITER_ME, fulfillApi, loadTenantManager, mockTenantApi, tenantSummary } from './fixtures/tenant-api';

/**
 * tenant-manager group sidebar: groups from GET /api/v1/groups, a group's
 * members, and creating a group with the selected tenants (one PUT).
 */

const TENANTS = [
  tenantSummary('grp-tenant-a', { groups: ['dba'] }),
  tenantSummary('grp-tenant-b', { groups: ['dba'] }),
  tenantSummary('grp-tenant-c'),
];
const GROUPS = [
  { id: 'dba', label: 'Database admins', description: '', members: ['grp-tenant-a', 'grp-tenant-b'] },
];

test.describe('Group Management @critical', () => {
  test('the sidebar lists the groups tenant-api returns', async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS, groups: GROUPS });
    await loadTenantManager(page);

    const sidebar = page.getByRole('complementary', { name: 'Group management sidebar' });
    await expect(sidebar).toContainText('Groups (1)');
    await expect(sidebar.getByRole('button', { name: 'Select group: Database admins' })).toBeVisible();
    await expect(sidebar.getByRole('button', { name: 'All Tenants' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('selecting a group shows its members', async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS, groups: GROUPS });
    await loadTenantManager(page);

    const select = page.getByRole('button', { name: 'Select group: Database admins' });
    await select.click();
    await expect(select).toHaveAttribute('aria-pressed', 'true');
    const detail = page.getByTestId('group-detail');
    await expect(detail).toContainText('2 members');
    await expect(detail.getByTestId('group-member-grp-tenant-a')).toBeVisible();
    await expect(detail.getByTestId('group-member-grp-tenant-b')).toBeVisible();
    await expect(detail.getByTestId('group-member-grp-tenant-c')).toHaveCount(0);
  });

  test('a read-only caller sees no create or member controls', async ({ page }) => {
    await mockTenantApi(page, {
      tenants: TENANTS,
      groups: GROUPS,
      me: { ...WRITER_ME, permissions: { 'platform-admins': ['read'] } },
    });
    await loadTenantManager(page);
    await expect(page.getByTestId('identity-strip')).toContainText('writer@example.com');

    await expect(page.getByRole('button', { name: 'Create new group' })).toHaveCount(0);
    await page.getByRole('button', { name: 'Select group: Database admins' }).click();
    await expect(page.getByTestId('group-detail')).toBeVisible();
    await expect(page.getByTestId('group-add-selected')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Remove from group:/ })).toHaveCount(0);
  });

  test('creating a group PUTs the selected tenants and selects the new group', async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS, groups: GROUPS, me: WRITER_ME });
    const puts: { url: string; body: unknown }[] = [];
    await page.route('**/api/v1/groups/*', async (route) => {
      if (route.request().method() !== 'PUT') return route.fallback();
      puts.push({ url: route.request().url(), body: route.request().postDataJSON() });
      await fulfillApi(route, 'PutGroupResponse', { body: { status: 'ok', group_id: 'on-call', source_hash: 'h1' } });
    });
    await loadTenantManager(page);

    await page.getByRole('button', { name: 'Create new group' }).click();
    // No tenant selected yet: the form says so and refuses to create.
    await expect(page.getByTestId('new-group-no-members')).toBeVisible();
    await page.getByLabel('Group ID').fill('on-call');
    await page.getByLabel('Display Label').fill('On call');
    await expect(page.getByRole('button', { name: 'Create Group', exact: true })).toBeDisabled();

    await page.getByRole('checkbox', { name: 'Select grp-tenant-c' }).check();
    await page.getByRole('button', { name: 'Create Group', exact: true }).click();

    await expect(page.getByTestId('group-detail').getByTestId('group-member-grp-tenant-c')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Select group: On call' })).toHaveAttribute('aria-pressed', 'true');
    expect(puts).toHaveLength(1);
    expect(new URL(puts[0].url).pathname).toBe('/api/v1/groups/on-call');
    expect(puts[0].body).toEqual({ label: 'On call', description: '', members: ['grp-tenant-c'] });
  });

  test('an id already listed is refused before any request', async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS, groups: GROUPS, me: WRITER_ME });
    await loadTenantManager(page);

    await page.getByRole('checkbox', { name: 'Select grp-tenant-c' }).check();
    await page.getByRole('button', { name: 'Create new group' }).click();
    await page.getByLabel('Group ID').fill('dba');
    await expect(page.getByTestId('new-group-id-taken')).toContainText('Group "dba" already exists');
    await expect(page.getByRole('button', { name: 'Create Group', exact: true })).toBeDisabled();
  });

  test('passes WCAG 2.1 AA accessibility checks with a group open', async ({ page }) => {
    await mockTenantApi(page, { tenants: TENANTS, groups: GROUPS, me: WRITER_ME });
    await loadTenantManager(page);
    await page.getByRole('button', { name: 'Select group: Database admins' }).click();
    await expect(page.getByTestId('group-detail')).toBeVisible();
    await waitForPageReady(page);

    const results = await checkA11y(page);
    if (results.violations.length > 0) {
      console.error(`Group management a11y violations:\n${formatA11yViolations(results.violations)}`);
    }
    expect(results.violations.length).toBe(0);
  });
});
