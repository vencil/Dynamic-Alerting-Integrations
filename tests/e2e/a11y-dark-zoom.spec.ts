/**
 * WCAG 2.1 AA in the dark theme and at 200% zoom (#4828 F6).
 *
 * The other axe checks run the light theme at 1280×720. Here the Hub and a
 * set of tools are scanned again:
 *
 * - dark: `<html data-theme="dark">` (ADR-500), set the way a user sets it —
 *   the stored preference `__da_theme_pref` the page reads before it
 *   renders — with the OS in dark mode too;
 * - 200% zoom: the viewport is halved (640×360 CSS px) with a device scale
 *   factor of 2. That is what a browser zoomed to 200% on a 1280×720 window
 *   lays out: media queries and the available width are in CSS px, and
 *   1280 / 2 = 640 of them. Playwright has no page-zoom call, and the CSS
 *   `zoom` property is not the same thing: it scales after layout, does not
 *   change which media queries match, and axe reads its sizes unscaled.
 *   At that size nothing may scroll sideways (WCAG 1.4.10 asks it at
 *   400%, 320 px; 200% is the 1.4.4 resize case).
 *
 * The pages: the Hub (a first visit, every tool, and a two-role view), and tools that each
 * stand for a kind — a guided flow (wizard), the live/demo tenant manager,
 * a calculator, an editor, an animated replay. Each is scanned in a state
 * with its results on screen, not only its first paint. Then the tools
 * #4838 brought in: the capacity planner (its estimates, and the Cost tab),
 * config-lint (the sample's findings), the deployment wizard (its first
 * step, and the values it generates at the end of a Tier 2 run, two
 * different screens), the glossary (a term opened), the multi-tenant
 * comparison (heatmap and ranking), the PromQL tester (its recording rules
 * expanded), the rule-pack selector (a pack chosen and its YAML copied) and
 * the self-service portal (each of its three tabs with a result: a
 * validation run, a simulation, a routing trace).
 * Last, the other ten pages that were drawn in a fixed light palette until they
 * moved to the --da-color-* tokens (the
 * rule-pack selector above was the eleventh), each as it first renders, and
 * those with colours that show only after a click once more in that state.
 * What this does not see: most of these pages have a gradient behind them,
 * and axe files text directly on a gradient as incomplete, not as a
 * violation. Text on a card, a badge or a button is measured.
 */
import { test, expect, Locator, Page } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, shortTextContrastFailures, waitForPageReady } from './fixtures/axe-helper';
import { loadPortalTool } from './fixtures/portal-tool-smoke';

type Target = { name: string; open: (page: Page) => Promise<void> };

// loadPortalTool() waits for the loader's title, which it sets before the
// tool's bundle arrives: a tool that failed to load would leave the loader's
// error page to be scanned in its place, and one that threw while rendering
// leaves its ErrorBoundary fallback in #root; and #root holds the shared
// shell (a loading screen, say) before the tool's own content. So: neither
// error is on screen, and *ready*, a part only that tool has, is visible.
async function openTool(page: Page, key: string, ready?: (page: Page) => Locator) {
  await loadPortalTool(page, key);
  if (ready) await expect(ready(page), `${key}: its own content is not on screen`).toBeVisible({ timeout: 10000 });
  await expect(page.locator('#root > *').first(), `${key}: nothing rendered into #root`).toBeAttached();
  await expect(page.locator('#error'), `${key}: the loader's error banner is shown`).toBeHidden();
  await expect(page.getByTestId('error-boundary-fallback'), `${key}: the tool crashed into its ErrorBoundary`).toHaveCount(0);
}

// The state is the one meant only if *box* has more in it than it shows.
async function expectScrolls(box: Locator) {
  await expect.poll(() => box.evaluate((el) => el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1)).toBe(true);
}

const TARGETS: Target[] = [
  {
    name: 'Hub, first visit',
    open: async (page) => {
      await page.goto('./');
      // The cards are rendered, and folded until a role is chosen.
      await expect(page.locator('.cards a.card').first()).toBeAttached({ timeout: 10000 });
      await expect(page.locator('.cards a.card').first()).toBeHidden();
    },
  },
  {
    name: 'Hub, every tool',
    open: async (page) => {
      await page.goto('./?role=all');
      await expect(page.locator('.cards a.card').first()).toBeVisible({ timeout: 10000 });
    },
  },
  {
    name: 'Hub, two roles chosen',
    open: async (page) => {
      await page.goto('./?role=tenant,domain');
      await expect(page.locator('#task-cards a.task-card').first()).toBeVisible({ timeout: 10000 });
    },
  },
  { name: 'wizard', open: (page) => openTool(page, 'wizard', (p) => p.getByTestId('gs-role-platform')) },
  { name: 'tenant-manager', open: (page) => openTool(page, 'tenant-manager', (p) => p.getByTestId('stat-card').first()) },
  {
    name: 'threshold-calculator',
    open: async (page) => {
      await openTool(page, 'threshold-calculator');
      await page.getByRole('button', { name: /Add to Config/ }).click();
      await expect(page.locator('pre')).toBeVisible();
    },
  },
  { name: 'playground', open: (page) => openTool(page, 'playground', (p) => p.getByRole('textbox', { name: /YAML/i })) },
  {
    name: 'alert-timeline',
    open: async (page) => {
      await openTool(page, 'alert-timeline');
      await page.getByRole('button', { name: /Play/ }).click();
      await expect(page.getByRole('button', { name: /Pause/ })).toBeVisible();
    },
  },
  {
    name: 'capacity-planner',
    open: (page) => openTool(page, 'capacity-planner', (p) => p.getByRole('heading', { name: 'Resource Estimation Details' })),
  },
  {
    // The Cost tab: the deployment choices, the resource summary and the monthly cost.
    name: 'capacity-planner, cost',
    open: async (page) => {
      await openTool(page, 'capacity-planner', (p) => p.getByRole('tab', { name: 'Cost' }));
      await page.getByRole('tab', { name: 'Cost' }).click();
      await expect(page.getByTestId('cost-total')).toBeVisible();
    },
  },
  {
    name: 'config-lint',
    // The sample YAML is linted on load: a finding card is the result.
    open: (page) => openTool(page, 'config-lint', (p) => p.getByRole('alert', { name: 'Lint findings' }).locator('> div').first()),
  },
  {
    name: 'deployment-wizard',
    open: (page) => openTool(page, 'deployment-wizard', (p) => p.getByRole('heading', { name: 'Choose Deployment Tier' })),
  },
  {
    name: 'deployment-wizard, values generated',
    // Through every step of Tier 2 (it adds the auth step and a second
    // chart) to the generated values: the steps and the result are
    // different screens, so each is scanned.
    open: async (page) => {
      await openTool(page, 'deployment-wizard', (p) => p.getByRole('heading', { name: 'Choose Deployment Tier' }));
      await page.getByRole('button', { name: /Tier 2/ }).click();
      const next = page.getByTestId('deployment-next');
      for (const heading of ['Choose Environment', 'Choose Tenant Count', 'Choose OAuth2 Provider', 'Select Rule Packs']) {
        await next.click();
        await expect(page.getByRole('heading', { name: heading })).toBeVisible();
      }
      await page.getByRole('button', { name: /MariaDB/ }).click();
      await next.click();
      await expect(page.getByRole('heading', { name: 'Review Summary' })).toBeVisible();
      await page.getByRole('button', { name: /Generate Output/ }).click();
      await expect(page.getByRole('heading', { name: 'Generated Helm Values' })).toBeVisible();
    },
  },
  {
    name: 'glossary',
    // One term opened: its definition, related links and "Try it" link.
    open: async (page) => {
      await openTool(page, 'glossary', (p) => p.getByRole('combobox', { name: 'Filter by category' }));
      await page.getByRole('button', { name: /^Core\s*Rule Pack/ }).click();
      await expect(page.getByRole('link', { name: /Try it/ })).toBeVisible();
    },
  },
  // #4838: the heatmap, drill-down and divergence ranking render from the
  // sample tenants on first paint; the metric picker is this tool's own.
  {
    name: 'multi-tenant-comparison',
    open: (page) => openTool(page, 'multi-tenant-comparison', (p) => p.getByRole('combobox', { name: /Select metric to compare/ })),
  },
  {
    name: 'promql-tester',
    open: async (page) => {
      await openTool(page, 'promql-tester', (p) => p.getByRole('heading', { name: /Matched Recording Rules/ }));
      // the full recording-rule list too, not only the analysis of the sample query
      await page.getByRole('button', { name: 'Expand' }).click();
      await expect(page.getByRole('button', { name: 'Collapse' })).toBeVisible();
    },
  },
  {
    name: 'rule-pack-selector',
    open: async (page) => {
      // Copying needs the clipboard permission: the note shows only after a
      // write succeeds.
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
      await openTool(page, 'rule-pack-selector', (p) => p.getByRole('checkbox', { name: /MariaDB/ }));
      // a chosen pack: the summary, the YAML and the suggested-pack hint update
      await page.getByRole('checkbox', { name: /MariaDB/ }).check();
      await expect(page.getByRole('region', { name: 'YAML configuration' })).toContainText(/mariadb/i);
      // and the YAML copied: the note that says so. It goes away 2 s after
      // the copy (useCopyToClipboard's timeout), sooner than a scan may end,
      // so that one timer is dropped. Not page.clock: with the clock paused,
      // axe's own timers never fire and the scan hangs.
      await page.evaluate(() => {
        const w = window as any;
        const real = w.setTimeout;
        w.setTimeout = (fn: unknown, ms?: number, ...args: unknown[]) => (ms === 2000 ? 0 : real(fn, ms, ...args));
      });
      await page.getByTitle('Copy to clipboard').click();
      await expect(page.getByText('Copied to clipboard')).toBeVisible();
    },
  },
  {
    // Runs in the browser, no tenant-api: the validator tab with a result.
    name: 'self-service-portal',
    open: async (page) => {
      await openTool(page, 'self-service-portal', (p) => p.getByRole('tab', { name: /YAML Validation/ }));
      await page.locator('#ssp-panel-validate').getByRole('button', { name: 'Validate', exact: true }).click();
      await expect(page.locator('#ssp-panel-validate').getByText(/\d+ errors, \d+ warnings, \d+ info/)).toBeVisible();
    },
  },
  {
    // The Alert Preview tab after a simulation: the summary and a table per pack.
    name: 'self-service-portal, alert preview',
    open: async (page) => {
      await openTool(page, 'self-service-portal', (p) => p.getByRole('tab', { name: /Alert Preview/ }));
      await page.getByRole('tab', { name: /Alert Preview/ }).click();
      const panel = page.locator('#ssp-panel-alerts');
      await panel.getByRole('button', { name: 'Simulate All Alerts' }).click();
      await expect(panel.getByRole('progressbar').first()).toBeVisible();
    },
  },
  {
    // The Routing Trace tab after a trace: the inhibit check and the four layers.
    name: 'self-service-portal, routing trace',
    open: async (page) => {
      await openTool(page, 'self-service-portal', (p) => p.getByRole('tab', { name: /Routing Trace/ }));
      await page.getByRole('tab', { name: /Routing Trace/ }).click();
      const panel = page.locator('#ssp-panel-routing');
      await panel.getByRole('button', { name: 'Trace Alert Path' }).click();
      await expect(panel.getByText('Inhibit Rule Check')).toBeVisible();
    },
  },
  ...[
    'access-report-dryrun', 'alert-noise-analyzer', 'config-diff', 'health-dashboard', 'migration-simulator',
    'platform-demo', 'rule-pack-detail', 'rule-pack-matrix', 'schema-explorer', 'template-gallery',
  ].map((key) => ({ name: key, open: (page: Page) => openTool(page, key, (p) => p.getByRole('heading').first()) })),
  {
    // The tenant in silent mode, with a suppressed alert and its reason.
    name: 'health-dashboard, suppressed alert',
    open: async (page) => {
      await openTool(page, 'health-dashboard', (p) => p.getByRole('button', { name: 'cache' }));
      await page.getByRole('button', { name: 'cache' }).click();
      await expect(page.getByText('Maintenance mode').first()).toBeVisible();
    },
  },
  {
    name: 'migration-simulator, converted',
    open: async (page) => {
      await openTool(page, 'migration-simulator', (p) => p.getByRole('button', { name: 'Simulate Conversion' }));
      await page.getByRole('button', { name: 'Simulate Conversion' }).click();
      await expect(page.getByRole('region', { name: 'Generated YAML' })).toBeVisible();
    },
  },
  {
    name: 'template-gallery, a template opened',
    open: async (page) => {
      await openTool(page, 'template-gallery', (p) => p.getByRole('heading', { level: 3 }).first());
      await page.getByRole('heading', { level: 3 }).first().click();
      await expect(page.getByRole('region', { name: 'Template YAML' })).toBeVisible();
    },
  },
  {
    name: 'playground, diff open',
    open: async (page) => {
      await openTool(page, 'playground', (p) => p.getByRole('textbox', { name: /YAML/i }));
      await page.getByRole('textbox', { name: /YAML/i }).fill(Array.from({ length: 40 }, (_, i) => `key_${i}: ${i}`).join('\n'));
      await page.getByRole('button', { name: /^Diff/ }).click();
      await expect(page.getByRole('region', { name: 'Changes vs. template' })).toBeVisible();
    },
  },
  // Output long enough to scroll inside its own box (#5457).
  {
    name: 'notification-previewer',
    open: async (page) => {
      await openTool(page, 'notification-previewer', (p) => p.getByRole('region', { name: 'Exported YAML' }));
      await expectScrolls(page.getByRole('region', { name: 'Exported YAML' }));
    },
  },
  {
    name: 'alert-builder, YAML generated',
    open: async (page) => {
      await openTool(page, 'alert-builder', (p) => p.getByTestId('alert-builder-name'));
      const next = page.getByTestId('alert-builder-next');
      await page.getByTestId('alert-builder-name').fill('HighCPUUsage');
      await page.getByPlaceholder('CPU usage above 80%').fill('CPU usage above 80%');
      await next.click();
      await page.getByTestId('alert-builder-expr').fill(`sum by (tenant) (rate(node_cpu_seconds_total{mode!="idle"}[5m])) / ${'sum by (tenant) (rate(node_cpu_seconds_total[5m]))'.repeat(2)}`);
      await page.getByTestId('alert-builder-threshold').fill('0.8');
      await next.click();
      await page.getByTestId('alert-builder-severity-warning').click();
      await next.click();
      await expectScrolls(page.getByRole('region', { name: 'Generated YAML' }));
    },
  },
  {
    name: 'simulate-preview, a long result',
    open: async (page) => {
      await page.route('**/api/v1/tenants/simulate', (route) => route.fulfill({
        json: {
          tenant_id: 'example-tenant',
          source_hash: 'a'.repeat(16),
          merged_hash: 'b'.repeat(16),
          defaults_chain: ['_defaults.yaml'],
          effective_config: Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`metric_${i}`, i])),
        },
      }));
      await openTool(page, 'simulate-preview', (p) => p.getByRole('region', { name: 'effective_config' }));
      await expectScrolls(page.getByRole('region', { name: 'effective_config' }));
    },
  },
  {
    name: 'operator-setup-wizard, version check opened',
    open: async (page) => {
      await openTool(page, 'operator-setup-wizard', (p) => p.getByText('How to check my version?'));
      await page.getByText('How to check my version?').click();
      await expect(page.getByRole('region', { name: 'Version check command' })).toBeVisible();
    },
  },
  // Both had text below 4.5:1 that their smoke test let through (#5466, #5467).
  {
    name: 'dependency-graph',
    open: (page) => openTool(page, 'dependency-graph', (p) => p.getByText('Click a node to see details')),
  },
  {
    name: 'dependency-graph, a pack selected',
    open: async (page) => {
      await openTool(page, 'dependency-graph', (p) => p.getByText('Click a node to see details'));
      // Kubernetes has both kinds of connection, required and suggested.
      await page.locator('svg').getByText('Kubernetes', { exact: true }).click();
      await expect(page.getByRole('heading', { name: 'Connections' })).toBeVisible();
      await expect(page.getByText('requires', { exact: true }).first()).toBeVisible();
    },
  },
  {
    name: 'threshold-heatmap',
    open: (page) => openTool(page, 'threshold-heatmap', (p) => p.getByRole('gridcell', { name: /outlier/i }).first()),
  },
];

// A failing contrast on text of one visible character (a count of "5", say)
// is not in axe's violations: axe files it as incomplete. It is the same
// failure, and the colour rules in ESLint cannot see a token that reaches a
// text colour through a prop (#4683), so it is checked here too. Only that
// case: the rest of `incomplete` is contrast axe could not measure.
async function scan(page: Page, what: string) {
  await waitForPageReady(page);
  // A button that fades to its next colour has, on the way, colours that are
  // in neither state: measure once the transitions are over.
  await page.evaluate(() => Promise.allSettled(
    document.getAnimations().filter((a) => a instanceof CSSTransition).map((a) => a.finished),
  ));
  const results = await checkA11y(page);
  const { violations } = results;
  if (violations.length > 0) console.error(`${what}:\n${formatA11yViolations(violations)}`);
  expect(violations, `${what}: axe violations`).toEqual([]);
  const shortText = shortTextContrastFailures(results);
  if (shortText.length > 0) console.error(`${what}, single-character text:\n${formatA11yViolations(shortText)}`);
  expect(
    shortText.flatMap((rule) => rule.nodes.map((node: any) => node.html)),
    `${what}: contrast too low on single-character text (axe: incomplete, shortTextContent)`,
  ).toEqual([]);
}

test.describe('dark theme: WCAG 2.1 AA (#4828) @critical', () => {
  test.use({ colorScheme: 'dark' });
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('__da_theme_pref', 'dark'));
  });
  for (const target of TARGETS) {
    test(target.name, async ({ page }) => {
      await target.open(page);
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await scan(page, `${target.name} (dark)`);
    });
  }
});

test.describe('200% zoom: WCAG 2.1 AA, no sideways scrolling (#4828) @critical', () => {
  test.use({ viewport: { width: 640, height: 360 }, deviceScaleFactor: 2 });
  for (const target of TARGETS) {
    test(target.name, async ({ page }) => {
      await target.open(page);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, `${target.name}: scrolls sideways by ${overflow}px at 200%`).toBeLessThanOrEqual(1);
      await scan(page, `${target.name} (200%)`);
    });
  }
});
