import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';
import { errorReply, loadTenantManager, mockTenantApi, tenantSummary } from './fixtures/tenant-api';

/**
 * Who the caller is (GET /api/v1/me) as tenant-manager shows it: the
 * identity strip, the access-scope panel, and the read-only state.
 * The Hub (`./`) is the public static face and never asks /me, so every
 * test here runs on tenant-manager.
 */

test.describe('Authentication Flow @critical', () => {
  test('should display authenticated user email in UI when available', async ({ page }) => {
    // LD-6 P7 (#962): the mock carries the new caller-relative org fields
    // (`org_claim_keys` × `claims`) so this smoke also proves the strip
    // renders them as a neutral org badge.
    const mockUser = {
      email: 'authenticated@example.com',
      user: 'authenticated',
      groups: ['production-dba'],
      accessible_tenants: ['prod-mariadb-01'],
      accessible_environments: ['*'],
      accessible_domains: ['finance'],
      permissions: { 'production-dba': ['read', 'write', 'admin'] },
      claims: { 'x-auth-request-team': 'payments-squad' },
      org_claim_keys: ['x-auth-request-team'],
    };

    // Mock the identity endpoint
    await mockTenantApi(page, { me: mockUser });

    // The IdentityStrip lives on the tenant-manager surface — the Hub
    // (`./`) is the public static face and never fetches /api/v1/me, so
    // navigate to the component page via jsx-loader (same URL shape as
    // tenant-manager.spec.ts). Tenant-data fetches stay unmocked → the
    // component falls back to its offline DEMO fixtures, while authUser
    // is populated from the mocked /me.
    await loadTenantManager(page);

    // LD-7 (#962): the IdentityStrip surfaces the authed email on-screen.
    // It renders only when authUser is populated (non-demo), so this both
    // proves the strip mounted and that the email is legible.
    const strip = page.getByTestId('identity-strip');
    await expect(strip).toContainText('authenticated@example.com');
    // With access (non-empty permissions) the empty-state notice is absent.
    await expect(page.getByTestId('identity-no-access')).toHaveCount(0);
    // LD-6 P7: the surfaced org axis renders as a neutral「org: <value>」
    // badge next to the identity.
    await expect(page.getByTestId('org-badge-x-auth-request-team')).toHaveText('org: payments-squad');
  });

  test('LD-6 P7: first-visit callout + access-scope panel render the /me scope', async ({ page }) => {
    const mockUser = {
      email: 'orgster@example.com',
      user: 'orgster',
      groups: ['production-dba'],
      accessible_tenants: ['prod-mariadb-01'],
      accessible_environments: ['*'],
      accessible_domains: ['finance'],
      permissions: { 'production-dba': ['read', 'write'] },
      claims: { 'x-auth-request-team': 'payments-squad' },
      org_claim_keys: ['x-auth-request-team'],
    };

    await mockTenantApi(page, { me: mockUser });

    // Same tenant-manager surface as the tests above; tenant data falls
    // back to the offline DEMO fixtures while authUser comes from the mock.
    await loadTenantManager(page);

    // Fresh browser context → no dismissal flag → the first-visit callout
    // (role=status advisory) points at the access-scope panel.
    await expect(page.getByTestId('scope-callout')).toBeVisible();

    // The callout's CTA opens the panel and dismisses the callout. The
    // panel renders entirely from the /me body fetched on mount — no
    // further request needs mocking.
    await page.getByTestId('scope-callout-open').click();
    const panel = page.getByTestId('access-scope-panel');
    await expect(panel).toBeVisible();
    await expect(page.getByTestId('scope-callout')).toHaveCount(0);
    // permissions + tenant patterns (labelled as patterns, not an expanded
    // list) + the org-axis pill in the claims table. (CI headless Chromium
    // reports `navigator.language` = en-US → English copy.)
    await expect(page.getByTestId('scope-permissions')).toContainText('production-dba');
    await expect(page.getByTestId('scope-tenants')).toHaveText('prod-mariadb-01');
    await expect(panel).toContainText('rule patterns, not an expanded tenant list');
    await expect(page.getByTestId('scope-org-key-x-auth-request-team')).toBeVisible();

    // With the new P7 surfaces on screen (badge + open panel), run the
    // WCAG 2.1 AA scan — spec §PR-B requires axe 0 Critical for them.
    await waitForPageReady(page);
    const results = await checkA11y(page);
    if (results.violations.length > 0) {
      console.error(`LD-6 P7 access-scope a11y violations:\n${formatA11yViolations(results.violations)}`);
    }
    expect(results.violations.length).toBe(0);

    // Close and we're back on the grid; reload keeps the callout dismissed
    // (localStorage persistence within the same context).
    await page.getByTestId('scope-close').click();
    await expect(panel).toHaveCount(0);
    await page.reload();
    await expect(page.getByTestId('identity-strip')).toBeVisible();
    await expect(page.getByTestId('scope-callout')).toHaveCount(0);
  });

  test('LD-7: empty permissions surfaces a soft no-access notice (real-bug guard)', async ({ page }) => {
    // Real-bug shape: a mistyped group in _rbac.yaml yields a non-empty
    // `groups` but an empty `permissions` map → the user maps to no visible
    // tenants. Before LD-7 they only saw the generic "no tenants matched"
    // empty state, with nothing pointing at the RBAC config as the cause.
    const mockUser = {
      email: 'orphan@example.com',
      user: 'orphan',
      groups: ['dba-typoo'],
      accessible_tenants: [],
      accessible_environments: [],
      accessible_domains: [],
      permissions: {},
    };

    await mockTenantApi(page, { me: mockUser });

    // Same tenant-manager surface as the test above — the Hub never
    // renders the strip.
    await loadTenantManager(page);

    // The advisory (role="status") notice is visible and names the user.
    const notice = page.getByTestId('identity-no-access');
    await expect(notice).toBeVisible();
    await expect(notice).toContainText('orphan@example.com');
    // SOFT: nothing is hard-hidden — the search box is still on screen.
    // (CI headless Chromium reports `navigator.language` = en-US, so the
    // jsx-loader i18n helper renders the English label.)
    await expect(page.getByLabel('Search')).toBeVisible();
  });

  test('/me refused with 403 leaves the live list read-only and says why', async ({ page }) => {
    await mockTenantApi(page, {
      tenants: [tenantSummary('auth-tenant-a')],
      me: errorReply(403, 'FORBIDDEN', 'forbidden'),
    });
    await loadTenantManager(page);
    await expect(page.getByText('auth-tenant-a', { exact: true })).toBeVisible();

    await expect(page.getByText('You are signed in, but you do not have access to any tenant.')).toBeAttached();
    await expect(page.getByTestId('identity-strip')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Create new group' })).toHaveCount(0);
  });
});
