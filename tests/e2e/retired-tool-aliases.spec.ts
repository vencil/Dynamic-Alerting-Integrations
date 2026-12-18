/**
 * Retired / merged portal tool keys (#4783): jsx-loader's TOOL_ALIASES sends a
 * bookmark to an old key to the tool that replaced it, rewriting the address
 * bar, and says in words when a key was retired with no replacement. The table
 * is pinned to live keys by tests/lint/test_jsx_loader_tool_aliases.py; this
 * spec proves the redirect itself runs in a browser.
 */
import { test, expect } from './fixtures/portal-test';
import { loadPortalTool, runToolSmokeChecks } from './fixtures/portal-tool-smoke';

test.describe('Retired tool aliases @critical', () => {
  test('an old key opens its replacement and rewrites the URL', async ({ page }) => {
    await loadPortalTool(page, 'alert-simulator');
    await expect(page).toHaveURL(/component=self-service-portal/);
    await runToolSmokeChecks(page, { allowedNonCriticalViolations: 1 });
  });

  test('the old path form of a link is redirected too', async ({ page }) => {
    await loadPortalTool(page, '../interactive/tools/alert-simulator.jsx');
    await expect(page).toHaveURL(/component=self-service-portal/);
  });

  test('a merged tool opens on the tab that now holds it', async ({ page }) => {
    await loadPortalTool(page, 'cost-estimator');
    await expect(page).toHaveURL(/component=capacity-planner/);
    await expect(page).toHaveURL(/tab=cost/);
    await expect(page.getByRole('tab', { name: /Cost|成本/ })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('cost-total')).toBeVisible();
  });

  test('the old Migration ROI key opens the ROI Calculator on its Migration tab', async ({ page }) => {
    await loadPortalTool(page, 'migration-roi-calculator');
    await expect(page).toHaveURL(/component=roi-calculator/);
    await expect(page).toHaveURL(/tab=migration/);
    await expect(page.getByRole('tab', { name: /Migration|遷移效益/ })).toHaveAttribute('aria-selected', 'true');
  });

  test('the old Platform Health key opens the Health Dashboard on its Platform view', async ({ page }) => {
    await loadPortalTool(page, 'platform-health');
    await expect(page).toHaveURL(/component=health-dashboard/);
    await expect(page).toHaveURL(/tab=platform/);
    await expect(page.getByRole('tab', { name: /Platform view|平台檢視/ })).toHaveAttribute('aria-selected', 'true');
  });

  // The three onboarding tools merged into the getting-started wizard: the
  // platform-only ones open it on the goal step with the role chosen.
  for (const old of ['master-onboarding', 'architecture-quiz']) {
    test(`the old ${old} key opens the wizard on the platform goals`, async ({ page }) => {
      await loadPortalTool(page, old);
      await expect(page).toHaveURL(/component=wizard/);
      await expect(page).toHaveURL(/role=platform/);
      await expect(page.getByTestId('gs-goal-import')).toBeVisible();
    });
  }

  test('the old onboarding-checklist key opens the wizard on the role choice', async ({ page }) => {
    await loadPortalTool(page, 'onboarding-checklist');
    await expect(page).toHaveURL(/component=wizard/);
    await expect(page.getByTestId('gs-role-tenant')).toBeVisible();
  });

  // A deployment may replace flows.json (helm customData), so a flow step can
  // still name an old key: the step resolves through the same table.
  const customFlows = (component: string) => JSON.stringify({
    flows: { legacy: { title: { en: 'Legacy', zh: 'Legacy' }, steps: [
      { title: { en: 'Step', zh: 'Step' }, component },
    ] } },
  });

  test('a flow step naming a merged tool opens the replacement on its tab', async ({ page }) => {
    await page.route('**/assets/flows.json', (route) =>
      route.fulfill({ contentType: 'application/json', body: customFlows('../interactive/tools/cost-estimator.jsx') }));
    await page.goto('../assets/jsx-loader.html?flow=legacy');
    await expect(page).toHaveURL(/tab=cost/);
    await expect(page.getByTestId('cost-total')).toBeVisible();
  });

  test('a flow step naming a key retired without replacement says so', async ({ page }) => {
    await page.route('**/assets/flows.json', (route) =>
      route.fulfill({ contentType: 'application/json', body: customFlows('../interactive/tools/component-health.jsx') }));
    await page.goto('../assets/jsx-loader.html?flow=legacy');
    await expect(page.locator('body')).toContainText('was retired and has no replacement');
  });

  // A custom flow keeps only the keys the registry lists (old keys through
  // the alias table) and titles each step as the registry does.
  test('a custom flow takes its steps and titles from the registry', async ({ page }) => {
    await page.goto('../assets/jsx-loader.html?flow=custom&tools=playground,cost-estimator,not-a-tool,component-health&lang=en');
    const steps = page.locator('.flow-step-label');
    await expect(steps).toHaveText(['Tenant YAML Syntax Checker', 'Capacity Planner']);
  });

  test('a key retired without replacement says so', async ({ page }) => {
    await page.goto('../assets/jsx-loader.html?component=component-health');
    await expect(page.locator('body')).toContainText('was retired and has no replacement');
  });
});
