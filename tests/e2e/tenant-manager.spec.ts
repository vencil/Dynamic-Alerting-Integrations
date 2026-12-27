import { test, expect } from './fixtures/portal-test';
import { checkA11y, formatA11yViolations, waitForPageReady } from './fixtures/axe-helper';
import { loadPortalTool } from './fixtures/portal-tool-smoke';
import {
  errorReply, fulfillApi, loadTenantManager, mockTenantApi, searchPage, tenantSummaries, tenantSummary, WRITER_ME,
} from './fixtures/tenant-api';

/**
 * Tenant Manager: data source, search and filters, grid layout.
 * Every test answers tenant-api through mockTenantApi, so the list on
 * screen comes from the mock (ids that exist nowhere else), never from the
 * offline platform-data.json / demo fallback.
 */

const THREE = [
  tenantSummary('api-tenant-alpha', { environment: 'production', domain: 'finance', owner: 'alice' }),
  tenantSummary('api-tenant-beta', { environment: 'staging', domain: 'ops', owner: 'bob' }),
  tenantSummary('api-tenant-gamma', { environment: 'staging', domain: 'ops', owner: 'carol' }),
];

/** A search that filters THREE by `q` the way tenant-api matches an id. */
function searchByQ(request: { url(): string }) {
  const q = new URL(request.url()).searchParams.get('q') ?? '';
  return { body: searchPage(THREE.filter((t) => String(t.id).includes(q))) };
}

test.describe('Tenant Manager @critical', () => {
  // C-2 PR-2: tenant-manager tries /api/v1/tenants/search first.
  test('renders tenants from /api/v1/tenants/search when API responds 200', async ({ page }) => {
    const api = await mockTenantApi(page, { tenants: THREE });
    await loadTenantManager(page);

    // Ids unique to the mock: a silent fallback to platform-data.json or
    // the demo tenants fails here.
    for (const t of THREE) {
      await expect(page.getByRole('article', { name: new RegExp(`^Tenant: ${t.id} `) })).toBeVisible();
    }
    expect(api.urls('tenants')[0].searchParams.get('page_size')).toBe('500');
  });

  test('search text narrows the list to the matching tenants', async ({ page }) => {
    await mockTenantApi(page, { tenants: searchByQ });
    await loadTenantManager(page);
    await expect(page.getByText('api-tenant-gamma', { exact: true })).toBeVisible();

    await page.getByLabel('Search').fill('beta');
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toHaveCount(0);
    await expect(page.getByText('api-tenant-gamma', { exact: true })).toHaveCount(0);
    await expect(page.getByText('api-tenant-beta', { exact: true })).toBeVisible();
  });

  test('the environment filter keeps only that environment', async ({ page }) => {
    await mockTenantApi(page, { tenants: THREE });
    await loadTenantManager(page);

    await page.getByLabel('Environment').selectOption('staging');
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toHaveCount(0);
    await expect(page.getByText('api-tenant-beta', { exact: true })).toBeVisible();
    await expect(page.getByText('api-tenant-gamma', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: /^Remove .*staging filter$/ })).toBeVisible();
  });

  test('a later search that fails keeps the previous list and says so', async ({ page }) => {
    await mockTenantApi(page, {
      tenants: (request, call) => (call === 1 ? searchByQ(request) : errorReply(500, 'INTERNAL_ERROR')),
    });
    await loadTenantManager(page);
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toBeVisible();

    await page.getByLabel('Search').fill('beta');
    await expect(page.getByTestId('search-error-notice')).toContainText('HTTP 500');
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toBeVisible();
  });

  test('shows overflow banner when total_matched > items.length', async ({ page }) => {
    // tenant-api claims 2000 matches but stops after one page of 500: the
    // banner names both numbers and asks to narrow the search.
    await mockTenantApi(page, {
      tenants: { body: searchPage(tenantSummaries('bulk-tenant', 500), { total_matched: 2000 }) },
    });
    await loadTenantManager(page);
    await expect(page.getByText(/Showing 500 of 2000 tenants\. Refine search or filters/)).toBeVisible();
  });

  test('retries the first load once on 429 with Retry-After', async ({ page }) => {
    // First request: 429 with Retry-After: 1 (the smallest meaningful
    // value — keeps the test fast). Second: 200 with one tenant.
    const api = await mockTenantApi(page, {
      tenants: (_request, call) => (call === 1
        ? errorReply(429, 'RATE_LIMITED', 'rate limit exceeded', { 'Retry-After': '1' })
        : { body: searchPage([tenantSummary('after-retry-tenant')]) }),
    });
    await loadTenantManager(page);

    await expect(page.getByText('after-retry-tenant', { exact: true })).toBeVisible({ timeout: 10_000 });
    expect(api.urls('tenants')).toHaveLength(2);
  });

  test('a later search hit by 429 shows the retry toast, then clears it', async ({ page }) => {
    await mockTenantApi(page, {
      tenants: (request, call) => (call === 2
        ? errorReply(429, 'RATE_LIMITED', 'rate limit exceeded', { 'Retry-After': '2' })
        : searchByQ(request)),
    });
    await loadTenantManager(page);
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toBeVisible();

    await page.getByLabel('Search').fill('beta');
    await expect(page.getByRole('alert').filter({ hasText: 'retrying in 2s' })).toBeVisible();
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toHaveCount(0, { timeout: 10_000 });
    await expect(page.getByText(/retrying in/)).toHaveCount(0);
  });

  // The first load shows only the loading screen; the rate-limit toast must
  // be on it while the page waits (#4969).
  test('the first load hit by 429 shows the retry toast while it waits', {
    annotation: { type: 'issue', description: '#4969' },
  }, async ({ page }) => {
    await mockTenantApi(page, {
      tenants: (_request, call) => (call === 1
        ? errorReply(429, 'RATE_LIMITED', 'rate limit exceeded', { 'Retry-After': '3' })
        : { body: searchPage([tenantSummary('after-retry-tenant')]) }),
    });
    await loadPortalTool(page, 'tenant-manager');
    await expect(page.getByText('retrying in 3s')).toBeVisible();
  });

  // PR-2b: server-side `q` filter. The client-side filter still works in
  // static / demo modes, so "did the UI filter" alone would not catch a
  // server-side regression: pin the wire contract.
  test('debounces search-text into ?q= query param (PR-2b)', async ({ page }) => {
    const api = await mockTenantApi(page, { tenants: [tenantSummary('q-test-tenant')] });
    await loadTenantManager(page);
    await expect(page.getByText('q-test-tenant', { exact: true })).toBeVisible();

    // `q` is debounced 300ms: one request for the final value, none per keystroke.
    await page.getByLabel('Search').pressSequentially('mariadb');
    const qs = () => api.urls('tenants').map((u) => u.searchParams.get('q') ?? '');
    await expect.poll(qs).toContain('mariadb');
    expect(qs().filter((q) => q.length > 0 && q.length < 'mariadb'.length)).toEqual([]);
  });

  test('reads ?q= from URL on mount (PR-2b URL state)', async ({ page }) => {
    const api = await mockTenantApi(page, { tenants: [tenantSummary('url-state-tenant')] });
    await loadTenantManager(page, 'q=preset');
    await expect(page.getByText('url-state-tenant', { exact: true })).toBeVisible();

    // The very first API call already carries q=preset (state seeded from
    // the URL, not from an empty string).
    expect(api.urls('tenants')[0].searchParams.get('q')).toBe('preset');
  });

  test('virtualizes tenant grid for large sets (PR-2c)', async ({ page }) => {
    // Build 200 synthetic tenants — well above VIRTUAL_GRID_THRESHOLD (50)
    // — and intercept the API. We assert the virtualized container
    // engaged AND that only a subset of the 200 cards is in the DOM.
    const items = tenantSummaries('vg-tenant', 200);
    await mockTenantApi(page, { tenants: items });

    await loadTenantManager(page);

    // The virtualized container has data-testid="tenant-grid-virtual"
    // and is only rendered when `filtered.length > 50`. Its presence
    // is the contract: orchestrator picked the virtual branch.
    const virtual = page.locator('[data-testid="tenant-grid-virtual"]');
    await expect(virtual.getByText('vg-tenant-000', { exact: true })).toBeVisible();

    // Only a viewport-worth-plus-overscan of cards should be in the DOM.
    // The upper bound (60) absorbs viewport variance but fails loudly if
    // all 200 hit the DOM (= no virtualization).
    const cardsInDom = await virtual.locator('article').count();
    expect(cardsInDom).toBeGreaterThan(0);
    expect(cardsInDom).toBeLessThan(60);
    expect(cardsInDom).toBeLessThan(items.length);
  });

  test('virtualized grid renders the cards it is scrolled to', async ({ page }) => {
    // The grid container is absent from the first render (loading screen):
    // scroll tracking must bind when it mounts, or scrolling down shows
    // only empty space below the first window of cards.
    const items = tenantSummaries('vs-tenant', 200);
    await mockTenantApi(page, { tenants: items });

    await loadTenantManager(page);
    const virtual = page.locator('[data-testid="tenant-grid-virtual"]');
    await expect(virtual).toHaveCount(1);
    await expect(virtual.getByText('vs-tenant-000', { exact: true })).toBeVisible();

    // Scroll to the bottom: the last tenant's card must be rendered there.
    await virtual.evaluate((el) => {
      el.scrollTop = el.scrollHeight;
      el.dispatchEvent(new Event('scroll'));
    });
    await expect(virtual.getByText('vs-tenant-199', { exact: true })).toBeVisible();
    await expect(virtual.getByText('vs-tenant-000', { exact: true })).toHaveCount(0);
  });

  test('does NOT virtualize small tenant sets (PR-2c threshold)', async ({ page }) => {
    // 10 tenants, well below VIRTUAL_GRID_THRESHOLD (50). The plain
    // CSS-grid path should render — no virtualized container present.
    const items = tenantSummaries('small', 10);
    await mockTenantApi(page, { tenants: items });

    await loadTenantManager(page);

    // Below threshold → no virtual container; all 10 cards in the DOM.
    await expect(page.locator('article')).toHaveCount(items.length);
    await expect(page.locator('[data-testid="tenant-grid-virtual"]')).toHaveCount(0);
  });

  // Columns follow the grid's width, and every row is as tall as the
  // tallest card measured: a card with a long exporter list must not run
  // into the row below it.
  test('virtualized grid: columns follow the width, a tall card does not overlap the next row', async ({ page }) => {
    await page.setViewportSize({ width: 1400, height: 900 });
    const items = tenantSummaries('vh-tenant', 120);
    items[1].expected_exporters = Array.from({ length: 40 }, (_, k) => `exporter-kind-${k}@cluster-${k}`);
    await mockTenantApi(page, { tenants: items });
    await loadTenantManager(page);
    const virtual = page.locator('[data-testid="tenant-grid-virtual"]');
    await expect(virtual).toHaveCount(1);
    await expect(virtual.getByText('vh-tenant-001', { exact: true })).toBeVisible();

    const { width, columns } = await virtual.evaluate((el) => ({
      width: el.clientWidth,
      columns: Number(el.getAttribute('data-virtual-columns')),
    }));
    expect(columns).toBe(Math.max(1, Math.floor(width / 316)));

    // Every card ends above the top of every card in a lower row.
    await expect.poll(async () => virtual.evaluate((el) => {
      const boxes = Array.from(el.querySelectorAll('article')).map((a) => a.getBoundingClientRect());
      let overlaps = 0;
      for (const a of boxes) {
        for (const b of boxes) {
          if (b.top > a.top + 1 && b.top < a.bottom - 1) overlaps += 1;
        }
      }
      return overlaps;
    })).toBe(0);
  });

  // A phone-width screen (390 CSS px): nothing scrolls sideways, and the
  // virtualized grid shows one column.
  for (const count of [10, 120]) {
    test(`390px wide: no horizontal overflow (${count} tenants)`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      const items = tenantSummaries('narrow', count, { owner: 'team-with-a-rather-long-owner-name' });
      await mockTenantApi(page, { tenants: items });
      await loadTenantManager(page);
      await expect(page.getByText('narrow-000', { exact: true })).toBeVisible();
      const overflow = await page.evaluate(() => {
        const doc = document.documentElement;
        return { scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth };
      });
      expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth);
      if (count > 50) {
        await expect(page.locator('[data-testid="tenant-grid-virtual"]')).toHaveAttribute('data-virtual-columns', '1');
      }
    });
  }

  test('passes WCAG 2.1 AA accessibility checks', async ({ page }) => {
    // Scanned with tenants on screen: the page that used to be scanned here
    // was the portal Hub, never tenant-manager.
    await mockTenantApi(page, { tenants: THREE });
    await loadTenantManager(page);
    await expect(page.getByText('api-tenant-alpha', { exact: true })).toBeVisible();
    await waitForPageReady(page);

    // Run accessibility check
    const results = await checkA11y(page);

    // Log violations before asserting so CI output contains diagnostics
    if (results.violations.length > 0) {
      const violationDetails = formatA11yViolations(results.violations);
      console.error(`Tenant manager a11y violations:\n${violationDetails}`);
    }

    // Assert no violations
    expect(results.violations.length).toBe(0);
  });
});

// The threshold editor, from the card to the write tenant-api receives.
test.describe('Tenant Manager — alert thresholds @critical', () => {
  const ID = 'api-tenant-alpha';
  const KEY = 'mysql_connection_usage_percent';

  test('open, see what is not enabled, change one key, save', async ({ page }) => {
    let own = '';
    const writes: unknown[] = [];
    await mockTenantApi(page, { tenants: THREE, me: { body: WRITER_ME } });
    await page.route(`**/api/v1/tenants/${ID}`, (route) => fulfillApi(route, 'TenantDetail', { body: {
      id: ID, managed_by: 'api', source_hash: 'h', custom_alerts: [],
      raw_yaml: `tenants:\n  ${ID}:\n${own ? `    ${KEY}: "${own}"\n` : '    {}\n'}`,
    } }));
    await page.route(`**/api/v1/tenants/${ID}/effective`, (route) => fulfillApi(route, 'TenantEffectiveResponse', { body: {
      tenant_id: ID, effective_config: { _expected_exporters: ['mariadb'], [KEY]: own || 80 },
    } }));
    await page.route('**/api/v1/tenants/batch', async (route) => {
      const body = route.request().postDataJSON();
      writes.push(body);
      own = body.operations[0].patch[KEY];
      await fulfillApi(route, 'BatchResponse', { body: {
        status: 'completed', summary: '1 succeeded', results: [{ tenant_id: ID, status: 'ok' }],
      } });
    });
    await loadTenantManager(page);

    await page.getByTestId(`tenant-card-${ID}-thresholds`).click();
    const dialog = page.getByRole('dialog', { name: new RegExp(ID) });
    await expect(dialog.getByTestId('unprotected')).toBeVisible();
    await expect(dialog.getByLabel(KEY, { exact: true })).toHaveValue('80');
    const a11y = await checkA11y(page);
    expect(a11y.violations, formatA11yViolations(a11y.violations)).toEqual([]);

    await dialog.getByLabel(KEY, { exact: true }).fill('70');
    await dialog.getByRole('button', { name: /^Save/ }).click();
    await expect(dialog.getByTestId('message')).toHaveAttribute('data-tone', 'success');
    expect(writes).toEqual([{ operations: [{ tenant_id: ID, patch: { [KEY]: '70' }, unset: [] }] }]);
    await expect(dialog.getByLabel(KEY, { exact: true })).toHaveValue('70');
  });

  // #5196: a key the tenant has not written yet, from its button to the write.
  test('add a critical tier and one version\'s threshold', async ({ page }) => {
    const V2 = 'container_cpu{version="v2"}';
    const writes: any[] = [];
    await mockTenantApi(page, { tenants: THREE, me: { body: WRITER_ME } });
    await page.route(`**/api/v1/tenants/${ID}`, (route) => fulfillApi(route, 'TenantDetail', { body: {
      id: ID, managed_by: 'api', source_hash: 'h', custom_alerts: [], raw_yaml: `tenants:\n  ${ID}:\n    {}\n`,
    } }));
    await page.route(`**/api/v1/tenants/${ID}/effective`, (route) => fulfillApi(route, 'TenantEffectiveResponse', { body: {
      tenant_id: ID, effective_config: { _expected_exporters: ['kubernetes'], container_cpu: 80 },
    } }));
    await page.route(`**/api/v1/tenants/${ID}/versions`, (route) => fulfillApi(route, 'TenantVersionsResponse', { body: {
      metrics: [], declared: [], observed: ['v1', 'v2'], orphaned: [], missing: [], version_data: 'present', truncated: false,
    } }));
    await page.route('**/api/v1/tenants/batch', async (route) => {
      writes.push(route.request().postDataJSON());
      await fulfillApi(route, 'BatchResponse', { body: {
        status: 'completed', summary: '1 succeeded', results: [{ tenant_id: ID, status: 'ok' }],
      } });
    });
    await loadTenantManager(page);

    await page.getByTestId(`tenant-card-${ID}-thresholds`).click();
    const dialog = page.getByRole('dialog', { name: new RegExp(ID) });
    await dialog.getByRole('button', { name: 'Add critical for container_cpu', exact: true }).click();
    await expect(dialog.getByLabel('container_cpu_critical', { exact: true })).toBeFocused();
    await dialog.getByLabel('container_cpu_critical', { exact: true }).fill('95');

    await dialog.getByRole('button', { name: 'Add version threshold for container_cpu', exact: true }).click();
    await expect(dialog.getByTestId('version-status')).toContainText('v1, v2');
    await dialog.getByLabel(/^Version \(/).fill('v2');
    const a11y = await checkA11y(page);
    expect(a11y.violations, formatA11yViolations(a11y.violations)).toEqual([]);
    await dialog.getByRole('button', { name: 'Add', exact: true }).click();
    await dialog.getByLabel(V2, { exact: true }).fill('60');

    await dialog.getByRole('button', { name: /^Save/ }).click();
    await expect(dialog.getByTestId('message')).toHaveAttribute('data-tone', 'success');
    expect(writes).toEqual([{ operations: [{ tenant_id: ID, patch: { container_cpu_critical: '95', [V2]: '60' }, unset: [] }] }]);
  });
});

// The routing form, from the card to the write tenant-api receives. In a real
// browser: contrast, layout and focus are what the Vitest suite cannot see.
test.describe('Tenant Manager — notification routing @critical', () => {
  const ID = 'api-tenant-alpha';
  const PLATFORM = { receiver: { type: 'slack', api_url: '<masked>', channel: '#platform' }, group_wait: '30s' };

  test('see the platform\'s routing, send it to a webhook instead, save', async ({ page }) => {
    let own: Record<string, unknown> | null = null;
    const writes: unknown[] = [];
    await mockTenantApi(page, { tenants: THREE, me: { body: WRITER_ME } });
    await page.route(`**/api/v1/tenants/${ID}/routing`, async (route) => {
      if (route.request().method() === 'PUT') {
        writes.push(route.request().postDataJSON());
        own = { receiver: { type: 'webhook', url: { kept: '/receiver/url' } } };
        await fulfillApi(route, 'PartialWriteResponse', { body: { status: 'ok', tenant_id: ID } });
        return;
      }
      await fulfillApi(route, 'TenantRouting', { body: {
        tenant_id: ID, managed_by: 'api', source_hash: 'h', profile: null, routing: own,
        effective: { final: { ...PLATFORM, ...own }, inherited: PLATFORM, profiles: [] },
      } });
    });
    await loadTenantManager(page);

    await page.getByTestId(`tenant-card-${ID}-routing`).click();
    const dialog = page.getByRole('dialog', { name: new RegExp(ID) });
    await expect(dialog.getByTestId('merged')).toContainText('slack · #platform');
    await dialog.getByRole('radio', { name: 'Customize' }).check();
    const receiver = dialog.getByTestId('routing-receiver');
    await receiver.getByRole('button', { name: 'Customize Receiver' }).click();
    await receiver.getByLabel('Send to').selectOption('webhook');
    await receiver.getByLabel('URL *', { exact: true }).fill('https://hooks.example.com/alerts');
    const a11y = await checkA11y(page);
    expect(a11y.violations, formatA11yViolations(a11y.violations)).toEqual([]);

    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByTestId('saved')).toContainText('takes effect once');
    expect(writes).toEqual([{ profile: null, routing: { receiver: { type: 'webhook', url: 'https://hooks.example.com/alerts' } } }]);
    await expect(dialog.getByTestId('stored-url')).toContainText('not shown');
  });
});
