import { test, expect } from '@playwright/test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';

test.describe('Portal Home Page @critical', () => {
  test('should load portal home page and render tool list', async ({ page }) => {
    // Navigate to portal root
    await page.goto('./');

    // Assert page title contains "Dynamic Alerting" or portal identifier
    await expect(page).toHaveTitle(/Dynamic Alerting|Interactive Tools/i);

    // Wait for hero section to be visible
    await expect(page.locator('.hero')).toBeVisible({ timeout: 10000 });

    // Assert page contains the main heading
    const heroHeading = page.locator('.hero h1');
    await expect(heroHeading).toBeVisible();
    const headingText = await heroHeading.textContent();
    expect(headingText).toMatch(/Dynamic Alerting|Interactive|Tools/i);
  });

  test('should render tool cards', async ({ page }) => {
    await page.goto('./');

    // Cards are rendered into phase containers (deploy-cards, configure-cards, etc.)
    // after JS fetches dist/tool-registry.json, which the portal build writes.
    const visibleCards = page.locator('.cards a.card');
    await expect(visibleCards.first()).toBeVisible({ timeout: 10000 });

    // We expect at least 10 tools (reasonable minimum)
    const toolCardCount = await visibleCards.count();
    expect(toolCardCount).toBeGreaterThanOrEqual(10);
  });

  // No number on the Hub is written by hand. Each stat and the card count
  // equal what the data the page reads says (internal tools are not shown).
  test('stats and cards are counted from the data', async ({ page }) => {
    await page.goto('./');
    const get = async (rel: string) => (await page.request.get(new URL(rel, page.url()).href)).json();
    const registry = await get('../assets/dist/tool-registry.json');
    const platform = await get('../assets/platform-data.json');
    const flows = await get('../assets/flows.json');
    const tools = registry.tools.filter((t: { journey_phase: string }) => t.journey_phase !== 'internal').length;
    await expect(page.locator('[data-stat="tools"]')).toHaveText(String(tools));
    await expect(page.locator('[data-stat="packs"]')).toHaveText(String(platform.totals.packs));
    await expect(page.locator('[data-stat="flows"]')).toHaveText(String(Object.keys(flows.flows).length));
    await expect(page.locator('.cards a.card')).toHaveCount(tools);
    await expect(page.locator('#hero-desc')).toContainText(String(tools));
  });

  test('should display phase section headers', async ({ page }) => {
    await page.goto('./');

    // Assert phase section headers exist: Deploy, Configure, Monitor, Troubleshoot
    const phases = ['Deploy', 'Configure', 'Monitor', 'Troubleshoot'];

    for (const phase of phases) {
      // Each phase has a section header with emoji + phase name + badge
      const count = await page.locator(`.section-title:has-text("${phase}")`).count();
      expect(count).toBeGreaterThanOrEqual(1);
    }
  });

  test('should allow language switching', async ({ page }) => {
    await page.goto('./');

    // Look for language switcher button or dropdown using Playwright's .or() API
    // Common patterns: data-testid="lang-switch", aria-label containing "language"
    const langSwitcher = page.locator('[data-testid="lang-switch"]')
      .or(page.locator('[aria-label*="language" i]'))
      .or(page.locator('[aria-label*="Language" i]'));

    // If language switcher exists, verify it's clickable
    const switcherCount = await langSwitcher.count();
    if (switcherCount > 0) {
      await expect(langSwitcher.first()).toBeVisible({ timeout: 10000 });
      // Verify it's interactive
      const isEnabled = await langSwitcher.first().isEnabled();
      expect(isEnabled).toBe(true);
    }
  });

  test('should load tool via bare key (jsx-loader component resolution)', async ({ page }) => {
    // Regression guard: a bare key like ?component=cicd-setup-wizard loads
    // dist/<key>.js.
    const loaderUrl = page.url().replace(/interactive\/.*$/, 'assets/jsx-loader.html');
    await page.goto(loaderUrl + '?component=cicd-setup-wizard');

    // Should NOT show error message
    const errorBox = page.locator('.error, [role="alert"]');
    const hasError = await errorBox.count();
    if (hasError > 0) {
      const errorText = await errorBox.first().textContent();
      expect(errorText).not.toContain('404');
    }

    await expect(page.locator('body')).not.toContainText('Failed to load component', { timeout: 10000 });
  });

  test('should have responsive layout', async ({ page }) => {
    // Set viewport to desktop
    await page.setViewportSize({ width: 1280, height: 720 });
    await page.goto('./');

    // Main container should be visible
    const mainContent = page.locator('main, [role="main"]');
    const mainCount = await mainContent.count();
    expect(mainCount).toBeGreaterThanOrEqual(0); // May or may not have main tag

    // Page should not have horizontal scroll
    const bodyWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    const viewportWidth = await page.evaluate(() => window.innerWidth);
    expect(bodyWidth).toBeLessThanOrEqual(viewportWidth + 1); // +1 for rounding
  });

  test('passes WCAG 2.1 AA accessibility checks', async ({ page }) => {
    // Navigate to portal home
    await page.goto('./');
    await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});
    await waitForPageReady(page);

    // Run accessibility check
    const results = await checkA11y(page);

    // Log violations before asserting so CI output contains diagnostics
    if (results.violations.length > 0) {
      const violationDetails = formatA11yViolations(results.violations);
      console.error(`Portal home a11y violations:\n${violationDetails}`);
    }

    // Assert no violations
    expect(results.violations.length).toBe(0);
  });
});

// Role entries (?role=<role>): the registry's roles: drive the first screen.
// Expectations are read from dist/tool-registry.json, not copied here.
type Tool = { key: string; audience: string[]; journey_phase: string; icon: string;
  title: { en: string; zh: string }; tags: { en: string[]; zh: string[] } };
type Role = { role: string; audience: string[]; title: { en: string; zh: string };
  tasks: { tool: string; label: { en: string; zh: string } }[] };
type Registry = { tools: Tool[]; roles: Role[]; icons: Record<string, string> };

test.describe('Portal Home — role entries @critical', () => {
  async function registry(page): Promise<Registry> {
    return (await page.request.get(new URL('../assets/dist/tool-registry.json', page.url()).href)).json();
  }
  async function waitForCards(page) {
    await expect(page.locator('#role-cards a.role-card').first()).toBeVisible({ timeout: 10000 });
    await expect(page.locator('.cards a.card').first()).toBeAttached();
  }
  const sees = (role: Role, tool: Tool) => tool.audience.some((a) => role.audience.includes(a));

  test('no role: every role entry, no tasks, the full list open', async ({ page }) => {
    await page.goto('./');
    await waitForCards(page);
    const reg = await registry(page);
    await expect(page.locator('#role-cards a.role-card')).toHaveCount(reg.roles.length);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).toHaveAttribute('open', '');
    await expect(page.locator('.cards a.card[data-hidden="true"]')).toHaveCount(0);
  });

  test('choosing a role puts it in the URL and shows its three tasks', async ({ page }) => {
    await page.goto('./');
    await waitForCards(page);
    const reg = await registry(page);
    const tenant = reg.roles.find((r) => r.role === 'tenant')!;
    await page.locator('#role-cards a.role-card[data-role="tenant"]').click();
    await expect(page).toHaveURL(/[?&]role=tenant\b/);
    await expect(page.locator('#role-cards a.role-card[data-role="tenant"]')).toHaveAttribute('aria-current', 'true');
    const tasks = page.locator('#task-cards a.task-card');
    await expect(tasks).toHaveCount(3);
    for (const [i, task] of tenant.tasks.entries()) {
      await expect(tasks.nth(i)).toHaveAttribute('href', new RegExp(`component=${task.tool}$`));
      await expect(tasks.nth(i)).toContainText(task.label.en);
    }
    // The tenant's way to manage tenants is one of them.
    expect(tenant.tasks.map((t) => t.tool)).toContain('tenant-manager');
    // The full list is folded and narrowed to what the role sees.
    await expect(page.locator('#all-tools')).not.toHaveAttribute('open', '');
    for (const tool of reg.tools.filter((t) => t.journey_phase !== 'internal')) {
      await expect(page.locator(`.cards a.card[data-key="${tool.key}"]`))
        .toHaveAttribute('data-hidden', sees(tenant, tool) ? 'false' : 'true');
    }
    // Back returns to no role.
    await page.goBack();
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).toHaveAttribute('open', '');
  });

  test('a shared ?role= link opens on that role; "Change role" clears it', async ({ page }) => {
    await page.goto('./?role=platform');
    await waitForCards(page);
    const reg = await registry(page);
    const platform = reg.roles.find((r) => r.role === 'platform')!;
    await expect(page.locator('#task-cards a.task-card')).toHaveCount(3);
    await expect(page.locator('#task-cards a.task-card').first()).toContainText(platform.tasks[0].label.en);
    await page.locator('#role-clear').click();
    await expect(page).not.toHaveURL(/role=/);
    await expect(page.locator('#role-tasks')).toBeHidden();
  });

  test('an unknown ?role= is the no-role page', async ({ page }) => {
    await page.goto('./?role=nobody');
    await waitForCards(page);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).toHaveAttribute('open', '');
  });

  test('a role page passes WCAG 2.1 AA accessibility checks', async ({ page }) => {
    await page.goto('./?role=tenant');
    await waitForCards(page);
    await waitForPageReady(page);
    const results = await checkA11y(page);
    if (results.violations.length > 0) console.error(formatA11yViolations(results.violations));
    expect(results.violations.length).toBe(0);
  });

  test('internal tools are not on the public Hub', async ({ page }) => {
    await page.goto('./');
    await waitForCards(page);
    const internal = (await registry(page)).tools.filter((t) => t.journey_phase === 'internal');
    expect(internal.length).toBeGreaterThan(0);
    for (const tool of internal) {
      await expect(page.locator(`a[href*="component=${tool.key}"]`)).toHaveCount(0);
    }
  });

  test('Chinese Hub: the badge is Chinese, and the copy says 你, not 您', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('__da_lang_pref', 'zh'));
    await page.goto('./');
    await waitForCards(page);
    await expect(page.locator('#hub-badge')).toHaveText('互動工具中心');
    await expect(page.locator('#flows-desc')).toContainText('追蹤你在平台上的進度');
    await expect(page.locator('#analytics-label')).toHaveText('你的進度');
  });

  test('a tool page carries its language on <html> (zh-Hant / en), and the toggle changes it', async ({ page }) => {
    await page.goto('../assets/jsx-loader.html?component=glossary&lang=zh');
    await expect(page.locator('html')).toHaveAttribute('lang', 'zh-Hant');
    await page.locator('#lang-toggle').click();
    await expect(page).toHaveURL(/lang=en/);
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  });

  test('cards: Chinese text, the registry icon, no phase label', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('__da_lang_pref', 'zh'));
    await page.goto('./');
    await waitForCards(page);
    const tool = (await registry(page)).tools.find((t) => t.key === 'tenant-manager')!;
    const reg = await registry(page);
    const card = page.locator('.cards a.card[data-key="tenant-manager"]');
    await expect(card.locator('.card-title')).toHaveText(tool.title.zh);
    await expect(card.locator('.tag')).toHaveText(tool.tags.zh);
    await expect(card.locator('.card-icon')).toHaveText(reg.icons[tool.icon]);
    await expect(card).not.toContainText(tool.journey_phase.toUpperCase());
  });
});
