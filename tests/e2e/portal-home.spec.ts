import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';
import { loadPortalTool } from './fixtures/portal-tool-smoke';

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
    await page.goto('./?role=all');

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
    await page.goto('./?role=all');

    // Assert phase section headers exist: Deploy, Configure, Monitor, Troubleshoot
    const phases = ['Deploy', 'Configure', 'Monitor', 'Troubleshoot'];

    for (const phase of phases) {
      // Each phase has a section header with emoji + phase name + badge
      await expect(page.locator(`.section-title:has-text("${phase}")`).first()).toBeVisible();
    }
  });

  test('should load tool via bare key (jsx-loader component resolution)', async ({ page }) => {
    // Regression guard: a bare key like ?component=cicd-setup-wizard loads
    // dist/<key>.js.
    // Relative to baseURL: page.url() before the first goto is about:blank,
    // which is where this test used to load (and pass, on an empty page).
    await page.goto('../assets/jsx-loader.html?component=cicd-setup-wizard');

    await expect(page.locator('body')).not.toContainText('Failed to load component', { timeout: 10000 });
    await expect(page.locator('#root > *').first()).toBeAttached({ timeout: 10000 });
    await expect(page.locator('#error')).toBeHidden();
  });

  test('should have responsive layout', async ({ page }) => {
    // Set viewport to desktop
    await page.setViewportSize({ width: 1280, height: 720 });
    await page.goto('./');

    await expect(page.getByRole('main')).toBeVisible();

    // Page should not have horizontal scroll
    const bodyWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    const viewportWidth = await page.evaluate(() => window.innerWidth);
    expect(bodyWidth).toBeLessThanOrEqual(viewportWidth + 1); // +1 for rounding
  });

  test('passes WCAG 2.1 AA accessibility checks', async ({ page }) => {
    // Navigate to portal home
    await page.goto('./?role=all');
    await expect(page.locator('.cards a.card').first()).toBeVisible();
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

  test('no role: every role entry, no tasks, the full list folded and complete', async ({ page }) => {
    await page.goto('./');
    await waitForCards(page);
    const reg = await registry(page);
    await expect(page.locator('#role-cards a.role-card')).toHaveCount(reg.roles.length);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).not.toHaveAttribute('open', '');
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
    await expect(page.locator('#all-tools')).not.toHaveAttribute('open', '');
  });

  test('a shared ?role= link opens on that role; "Change role" goes to ?role=all', async ({ page }) => {
    await page.goto('./?role=platform');
    await waitForCards(page);
    const reg = await registry(page);
    const platform = reg.roles.find((r) => r.role === 'platform')!;
    await expect(page.locator('#task-cards a.task-card')).toHaveCount(3);
    await expect(page.locator('#task-cards a.task-card').first()).toContainText(platform.tasks[0].label.en);
    await page.locator('#role-clear').click();
    await expect(page).toHaveURL(/[?&]role=all$/);
    await expect(page.locator('#role-tasks')).toBeHidden();
    // The link is gone: the focus goes to the role choice, not to <body> (#4898).
    await expect(page.locator('#roles-title')).toBeFocused();
  });

  test('an unknown ?role= is the no-role page', async ({ page }) => {
    await page.goto('./?role=nobody');
    await waitForCards(page);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).not.toHaveAttribute('open', '');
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
    // The registry may hold no internal tool, so mark one: shown before, gone after.
    await page.goto('./?role=all');
    await waitForCards(page);
    const reg = await registry(page);
    const key = reg.tools.find((t) => t.journey_phase !== 'internal')!.key;
    const card = page.locator(`.cards a.card[href*="component=${key}"]`);
    expect(await card.count()).toBeGreaterThan(0);

    const marked = { ...reg, tools: reg.tools.map((t) => (t.key === key ? { ...t, journey_phase: 'internal' } : t)) };
    await page.route('**/dist/tool-registry.json', (route) => route.fulfill({ json: marked }));
    await page.reload();
    await waitForCards(page);
    await expect(page.locator(`a[href*="component=${key}"]`)).toHaveCount(0);
  });

  test('Chinese Hub: the badge is Chinese, and the copy says 你, not 您', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('__da_lang_pref', 'zh'));
    await page.goto('./');
    await waitForCards(page);
    await expect(page.locator('#hub-badge')).toHaveText('互動工具中心');
    await expect(page.locator('#flows-desc')).toContainText('追蹤你在平台上的進度');
    await expect(page.locator('#analytics-label')).toHaveText('你的進度');
  });

  // The docs site links here with ?lang=; the browser of this run is English.
  test('?lang= sets the Hub language, is saved, and the toggle still changes it', async ({ page }) => {
    await page.goto('./?lang=zh&role=tenant');
    await expect(page.locator('html')).toHaveAttribute('lang', 'zh-Hant');
    await expect(page.locator('#hub-badge')).toHaveText('互動工具中心');
    expect(await page.evaluate(() => localStorage.getItem('__da_lang_pref'))).toBe('zh');

    await page.locator('#lang-toggle').click();
    await expect(page).toHaveURL(/\?lang=en&role=tenant$/);
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect(page.locator('#lang-toggle')).toHaveText('中文');

    // An unknown value is ignored: the saved choice stays.
    await page.goto('./?lang=xx');
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    expect(await page.evaluate(() => localStorage.getItem('__da_lang_pref'))).toBe('en');
  });

  test('a tool page carries its language on <html> (zh-Hant / en), and the toggle changes it', async ({ page }) => {
    await loadPortalTool(page, 'glossary', 'lang=zh');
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

// The view state (#4828 F1, owner ruling D5): a view is a set of roles;
// on arrival it comes from the URL, else the choice saved on this page,
// else (deferred) an identity default, else none. Each test names the #962
// decision it guards. Expectations are read from dist/tool-registry.json.
test.describe('Portal Home — view state (#962) @critical', () => {
  // An arrival is a new history entry. A navigation to the URL already
  // shown is a reload to the browser (history.state survives it), and the
  // Hub shows a reloaded entry as it was, so each arrival leaves first.
  async function arrive(page, url: string) {
    await page.goto('about:blank');
    await page.goto(url);
  }
  const VIEW_KEY = '__da_hub_view';
  async function registry(page): Promise<Registry> {
    return (await page.request.get(new URL('../assets/dist/tool-registry.json', page.url()).href)).json();
  }
  async function waitForView(page) {
    await expect(page.locator('#role-cards a.role-card').first()).toBeVisible({ timeout: 10000 });
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', /.+/);
  }
  const roleCard = (page, role: string) => page.locator(`#role-cards a.role-card[data-role="${role}"]`);
  const saved = (page) => page.evaluate((k) => localStorage.getItem(k), VIEW_KEY);

  // #962 LD-1: a role set shows the union of its audiences, and the tasks
  // of every chosen role, each tool once.
  test('LD-1: ?role=a,b shows the union and merges the tasks, each tool once', async ({ page }) => {
    await arrive(page, './?role=tenant,domain');
    await waitForView(page);
    const reg = await registry(page);
    const chosen = reg.roles.filter((r) => r.role === 'tenant' || r.role === 'domain');
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'true');
    await expect(roleCard(page, 'domain')).toHaveAttribute('aria-current', 'true');
    await expect(roleCard(page, 'platform')).toHaveAttribute('aria-current', 'false');

    const merged: string[] = [];
    for (const r of chosen) for (const t of r.tasks) if (!merged.includes(t.tool)) merged.push(t.tool);
    // The two roles share a task (threshold-calculator), so merging must drop one.
    expect(merged.length).toBeLessThan(chosen.reduce((n, r) => n + r.tasks.length, 0));
    const tasks = page.locator('#task-cards a.task-card');
    await expect(tasks).toHaveCount(merged.length);
    for (const [i, tool] of merged.entries()) {
      await expect(tasks.nth(i)).toHaveAttribute('data-key', tool);
    }

    const audience = chosen.flatMap((r) => r.audience);
    const tools = reg.tools.filter((t) => t.journey_phase !== 'internal');
    // Some tool is outside the union, or this test proves nothing.
    expect(tools.some((t) => !t.audience.some((a) => audience.includes(a)))).toBe(true);
    for (const tool of tools) {
      await expect(page.locator(`.cards a.card[data-key="${tool.key}"]`))
        .toHaveAttribute('data-hidden', tool.audience.some((a) => audience.includes(a)) ? 'false' : 'true');
    }
  });

  // #962 LD-1: roles are added to and taken out of the view one at a time.
  test('LD-1: picking a second role adds it; picking a chosen role takes it out', async ({ page }) => {
    await arrive(page, './?role=tenant');
    await waitForView(page);
    await roleCard(page, 'domain').click();
    await expect(page).toHaveURL(/[?&]role=tenant,domain$/);
    await expect(page.locator('#role-combine-hint')).toBeVisible();
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'true');
    await expect(roleCard(page, 'domain')).toHaveAttribute('aria-current', 'true');
    await roleCard(page, 'tenant').click();
    await expect(page).toHaveURL(/[?&]role=domain$/);
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'false');
    // Taking out the last role is every tool, and the URL says so (#4839).
    await roleCard(page, 'domain').click();
    await expect(page).toHaveURL(/[?&]role=all$/);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).toHaveAttribute('open', '');
  });

  // #962 option-2: the choice is remembered; a later visit lands on it,
  // and the URL then says so.
  test('option-2: a chosen view is remembered on the next visit', async ({ page }) => {
    await arrive(page, './');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'none');
    await roleCard(page, 'platform').click();
    await roleCard(page, 'domain').click();
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'roles', roles: ['platform', 'domain'] });

    await arrive(page, './');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'saved');
    await expect(page).toHaveURL(/[?&]role=platform,domain$/);
    await expect(roleCard(page, 'platform')).toHaveAttribute('aria-current', 'true');
    await expect(roleCard(page, 'domain')).toHaveAttribute('aria-current', 'true');
    await expect(page.locator('#role-tasks')).toBeVisible();
  });

  // #962 option-2 + the LD-5 ruling's dead end: "every tool" is saved as a
  // value of its own, so it is not mistaken for "never chose" (where an
  // identity default may one day apply).
  test('option-2: "every tool" is saved as a choice, apart from "never chose"', async ({ page }) => {
    await arrive(page, './?role=tenant');
    await waitForView(page);
    await page.locator('#role-clear').click();
    await expect(page).toHaveURL(/[?&]role=all$/);
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'all' });
    // Arriving on the saved "every tool" writes it into the URL like saved
    // roles are (#4839), so the address bar shared from here says "all".
    await arrive(page, './');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'saved');
    await expect(page).toHaveURL(/[?&]role=all$/);
    await expect(page.locator('#role-tasks')).toBeHidden();

    // "Show every role's tools" saves the same, and writes ?role=all.
    await roleCard(page, 'domain').click();
    await page.locator('#all-tools > summary').click();
    await page.locator('#filter-show-all').click();
    await expect(page).toHaveURL(/[?&]role=all$/);
    await expect(page.locator('#all-tools > summary')).toBeFocused();
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'all' });
  });

  // #962 option-2 + the URL-first order (owner ruling D5), #4839: "every
  // tool" is a URL value of its own (?role=all), so a link to it shows
  // every tool to whoever opens it, whatever they saved, and does not
  // overwrite what they saved.
  test('option-2 + order: a shared ?role=all shows every tool over the reader\'s saved roles', async ({ page }) => {
    await arrive(page, './');
    await waitForView(page);
    await page.evaluate((k) => localStorage.setItem(k, '{"v":1,"view":"roles","roles":["tenant","domain"]}'), VIEW_KEY);
    await arrive(page, './?role=all');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'url');
    await expect(page).toHaveURL(/[?&]role=all$/);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(page.locator('#all-tools')).toHaveAttribute('open', '');
    await expect(page.locator('.cards a.card[data-hidden="true"]')).toHaveCount(0);
    await expect(page.locator('#role-cards a.role-card[aria-current="true"]')).toHaveCount(0);
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'roles', roles: ['tenant', 'domain'] });
    // Control: without ?role= the same reader lands on their saved roles.
    await arrive(page, './');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'saved');
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'true');
  });

  // #962 option-2: what is stored can be damaged or stale; anything that is
  // not a choice of known roles reads as "never chose".
  test('option-2: a damaged or stale saved choice reads as never chose', async ({ page }) => {
    await arrive(page, './');
    await waitForView(page);
    const none = [
      'not json',
      '[]',                                              // the old LD-1 shape
      '{"v":2,"view":"all"}',
      '{"v":1,"view":"roles","roles":["nobody"]}',
      '{"v":1,"view":"roles","roles":"tenant"}',
      'null',
    ];
    for (const value of none) {
      await page.evaluate(([k, v]) => localStorage.setItem(k, v), [VIEW_KEY, value]);
      await arrive(page, './');
      await waitForView(page);
      await expect(page.locator('#roles'), value).toHaveAttribute('data-view-source', 'none');
      await expect(page.locator('#role-tasks'), value).toBeHidden();
    }
    // Unknown roles next to known ones are dropped.
    await page.evaluate((k) => localStorage.setItem(k, '{"v":1,"view":"roles","roles":["nobody","domain"]}'), VIEW_KEY);
    await arrive(page, './');
    await waitForView(page);
    await expect(page).toHaveURL(/[?&]role=domain$/);
    // The old key is not read.
    await page.evaluate(() => { localStorage.clear(); localStorage.setItem('__da_hub_roles', '["platform"]'); });
    await arrive(page, './');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'none');
  });

  // The order of sources (owner ruling D5): URL > saved choice > identity
  // default > none. A link does not overwrite the saved choice.
  test('order: the URL beats the saved choice and does not overwrite it', async ({ page }) => {
    await arrive(page, './?role=platform');
    await waitForView(page);
    await roleCard(page, 'platform').click();   // take it out: every tool
    await roleCard(page, 'platform').click();   // and back: saved platform
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'roles', roles: ['platform'] });

    await arrive(page, './?role=domain');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'url');
    await expect(roleCard(page, 'domain')).toHaveAttribute('aria-current', 'true');
    await expect(roleCard(page, 'platform')).toHaveAttribute('aria-current', 'false');
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'roles', roles: ['platform'] });

    // A ?role= naming no known role is no URL view: the saved one applies.
    await arrive(page, './?role=nobody');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'saved');
    await expect(roleCard(page, 'platform')).toHaveAttribute('aria-current', 'true');
  });

  // After arrival each history entry is its URL: Back shows what that
  // entry showed, whatever was saved since.
  test('order: Back returns to the previous view, not to the saved one', async ({ page }) => {
    await arrive(page, './');
    await waitForView(page);
    await roleCard(page, 'tenant').click();
    await expect(page.locator('#role-tasks')).toBeVisible();
    await page.goBack();
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'false');
  });

  // Switching the language reloads the page. A reload of an entry the page
  // already showed is not an arrival: the saved choice must not replace the
  // view the user went Back to, nor rewrite its URL.
  test('order: a reload keeps the entry\'s view, not the saved one', async ({ page }) => {
    await arrive(page, './');
    await waitForView(page);
    await roleCard(page, 'tenant').click();
    await expect(page.locator('#role-tasks')).toBeVisible();
    await page.goBack();
    await expect(page.locator('#role-tasks')).toBeHidden();

    await page.locator('#lang-toggle').click();
    await waitForView(page);
    expect(new URL(page.url()).searchParams.has('role')).toBe(false);
    await expect(page.locator('#role-tasks')).toBeHidden();
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'false');
    expect(JSON.parse((await saved(page))!)).toEqual({ v: 1, view: 'roles', roles: ['tenant'] });

    // A new arrival (no history entry yet) still takes the saved choice.
    await arrive(page, './');
    await waitForView(page);
    await expect(page.locator('#roles')).toHaveAttribute('data-view-source', 'saved');
    await expect(roleCard(page, 'tenant')).toHaveAttribute('aria-current', 'true');
  });
});

// #4828 F5: Hub controls left over from #4822's audit.
test.describe('Portal Home — control names and targets (#4828) @critical', () => {
  // WCAG 2.5.3 (label in name): the language button's name starts with the
  // text it shows; the theme button is named in the page's language, not by
  // its emoji.
  test('language and theme buttons: named, the name holds the visible text', async ({ page }) => {
    await page.goto('./');
    const langBtn = page.locator('#lang-toggle');
    await expect(langBtn).toHaveText('中文');
    await expect(langBtn).toHaveAccessibleName(/^中文 /);
    await expect(langBtn).toHaveAttribute('lang', 'zh');
    await expect(page.locator('#theme-toggle')).toHaveAccessibleName(/^Theme: (light|dark|system)/);

    await page.evaluate(() => localStorage.setItem('__da_lang_pref', 'zh'));
    await page.reload();
    await expect(langBtn).toHaveText('EN');
    await expect(langBtn).toHaveAccessibleName(/^EN /);
    await expect(page.locator('#theme-toggle')).toHaveAccessibleName(/^主題：/);
  });

  test('the header links the docs site in the page\'s language', async ({ page }) => {
    const docs = page.locator('#area-docs');
    await page.goto('./?lang=en');
    await expect(docs).toHaveText('Docs');
    await expect(docs).toHaveAttribute('href', /\/Dynamic-Alerting-Integrations\/en\/$/);
    await expect(page.locator('#area-tools')).toHaveAttribute('aria-current', 'page');
    await page.goto('./?lang=zh');
    await expect(docs).toHaveText('文件');
    await expect(docs).toHaveAttribute('href', /\/Dynamic-Alerting-Integrations\/$/);
  });

  async function openBuilder(page) {
    await page.goto('./');
    await page.locator('#custom-flow-builder > summary').click();
    const first = page.locator('#builder-tools button.builder-tool').first();
    await expect(first).toBeVisible({ timeout: 10000 });
    return page.locator('#builder-tools button.builder-tool');
  }

  // A toggle says whether it is on (WCAG 4.1.2), and is big enough to hit
  // (WCAG 2.5.8: 24×24).
  test('custom flow tools are toggles with aria-pressed and at least 24×24', async ({ page }) => {
    const tools = await openBuilder(page);
    await expect(tools.first()).toHaveAttribute('aria-pressed', 'false');
    await tools.nth(0).click();
    await tools.nth(1).click();
    await expect(tools.nth(0)).toHaveAttribute('aria-pressed', 'true');
    await expect(tools.nth(1)).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('#builder-selected')).toContainText('2 tools selected');
    await tools.nth(0).click();
    await expect(tools.nth(0)).toHaveAttribute('aria-pressed', 'false');
    for (const box of await tools.evaluateAll((els) => els.map((e) => e.getBoundingClientRect()))) {
      expect(box.height).toBeGreaterThanOrEqual(24);
      expect(box.width).toBeGreaterThanOrEqual(24);
    }
  });

  // #4669: the Hub requests the loader with the keys URL-encoded (the comma
  // as %2C); the loader's URLSearchParams decodes them, so the flow has both
  // steps. The request, not page.url(): the loader rewrites its own URL
  // through URLSearchParams, which encodes the comma either way.
  test('launching a custom flow opens the loader with the chosen tools as steps', async ({ page }) => {
    const tools = await openBuilder(page);
    await tools.nth(0).click();
    await tools.nth(1).click();
    const loader = page.waitForRequest(/jsx-loader\.html\?flow=custom/);
    await page.locator('#builder-launch').click();
    expect((await loader).url()).toMatch(/\?flow=custom&tools=[^&,]+%2C[^&,]+&lang=[a-z]+$/);
    await expect(page.locator('.flow-step-label')).toHaveCount(2);
  });
});

test.describe('Portal Home — touch targets on a touch screen (#4828) @critical', () => {
  test.use({ hasTouch: true });
  test('custom flow tools are at least 44px tall where the pointer is coarse', async ({ page }) => {
    await page.goto('./');
    expect(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)).toBe(true);
    await page.locator('#custom-flow-builder > summary').click();
    const tools = page.locator('#builder-tools button.builder-tool');
    await expect(tools.first()).toBeVisible({ timeout: 10000 });
    for (const h of await tools.evaluateAll((els) => els.map((e) => e.getBoundingClientRect().height))) {
      expect(h).toBeGreaterThanOrEqual(44);
    }
  });
});
