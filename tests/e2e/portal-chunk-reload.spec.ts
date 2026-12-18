import { test, expect, Page } from './fixtures/portal-test';

/**
 * A chunk the server no longer has (#4868 P5): during a rolling update the
 * two pods hold different chunk names, and a tab opened before a deploy asks
 * for the old ones. Either way the request 404s. The page must say the
 * portal was updated and offer a reload, and must not reload by itself
 * (owner ruling 2026-12-15: an automatic reload drops unsaved input).
 *
 * Two places a chunk is fetched, two tests:
 *   - a part of a tool loaded on demand (lazyChunk): the tool stays, the
 *     part that failed shows the prompt (tenant-manager's dialogs);
 *   - a chunk the tool's entry imports statically: the entry script fails,
 *     and jsx-loader's error panel says so.
 * The 404 is made with page.route, the way the mixed-version server answers.
 */

const TENANTS = {
  items: [
    { id: 'api-tenant-alpha', environment: 'production', tier: 'tier-1', domain: 'finance', expected_exporters: ['mariadb'], owner: 'alice', tags: [], groups: [] },
  ],
  total_matched: 1,
  page_size: 500,
  next_offset: null,
};

async function notFound(page: Page, glob: string): Promise<string[]> {
  const hits: string[] = [];
  await page.route(glob, async (route) => {
    hits.push(route.request().url());
    await route.fulfill({ status: 404, contentType: 'text/plain', body: 'Not Found' });
  });
  return hits;
}

/**
 * Count the page's own navigations from here on: an automatic reload (in a
 * script's onerror, before goto even returns) is one more. A marker set
 * after goto could not see a reload that already happened.
 */
function countNavigations(page: Page): () => number {
  let n = 0;
  page.on('framenavigated', (frame) => { if (frame === page.mainFrame()) n += 1; });
  return () => n;
}

test.describe('chunk missing after a deploy (#4868)', () => {
  test('a dialog whose chunk 404s shows the reload prompt and keeps the tool', async ({ page }) => {
    await page.route('**/api/v1/tenants/search**', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(TENANTS) }));
    const hits = await notFound(page, '**/assets/dist/OperationalModeModal-*.js');

    await page.goto('../assets/jsx-loader.html?component=tenant-manager');
    await expect(page.locator('#loading')).toBeHidden({ timeout: 15000 });
    await page.getByRole('checkbox', { name: 'Select api-tenant-alpha' }).check();
    const navigations = countNavigations(page);
    await page.getByRole('button', { name: 'Maintenance YAML' }).click();

    const prompt = page.getByTestId('chunk-load-failed');
    await expect(prompt).toBeVisible({ timeout: 15000 });
    await expect(prompt).toContainText('The portal may have been updated');
    await expect(prompt.getByRole('button', { name: 'Reload' })).toBeVisible();
    expect(hits.length).toBeGreaterThan(0);
    // The tool is still there (not replaced by its ErrorBoundary) and the
    // page did not reload.
    await expect(page.getByTestId('error-boundary-fallback')).toHaveCount(0);
    await expect(page.getByRole('checkbox', { name: 'Select api-tenant-alpha' })).toBeChecked();
    expect(navigations()).toBe(0);

    await prompt.getByRole('button', { name: 'Close' }).click();
    await expect(prompt).toHaveCount(0);
    expect(navigations()).toBe(0);
  });

  test('the group panel prompt, once closed, comes back for the next group', async ({ page }) => {
    // The panel is keyed by group: without the key, closing the prompt
    // for one group left the next group with neither its panel nor the
    // prompt.
    await page.route('**/api/v1/tenants/search**', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(TENANTS) }));
    await page.route('**/api/v1/groups', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          { id: 'grp-one', label: 'Group One', members: ['api-tenant-alpha'] },
          { id: 'grp-two', label: 'Group Two', members: [] },
        ]),
      }));
    const hits = await notFound(page, '**/assets/dist/GroupDetailPanel-*.js');

    await page.goto('../assets/jsx-loader.html?component=tenant-manager');
    await expect(page.locator('#loading')).toBeHidden({ timeout: 15000 });
    const prompt = page.getByTestId('chunk-load-failed');

    await page.getByRole('button', { name: /Select group: Group One/ }).click();
    await expect(prompt).toBeVisible({ timeout: 15000 });
    expect(hits.length).toBeGreaterThan(0);
    await prompt.getByRole('button', { name: 'Close' }).click();
    await expect(prompt).toHaveCount(0);

    await page.getByRole('button', { name: /Select group: Group Two/ }).click();
    await expect(prompt).toBeVisible({ timeout: 15000 });
  });

  test('a chunk the entry imports 404s: the loader says the portal may have been updated', async ({ page }) => {
    const hits = await notFound(page, '**/assets/dist/chunk-*.js');
    const navigations = countNavigations(page);

    await page.goto('../assets/jsx-loader.html?component=tenant-manager');
    const errorEl = page.locator('#error');
    await expect(errorEl).toBeVisible({ timeout: 15000 });
    await expect(errorEl).toContainText('Could not load the tool "tenant-manager"');
    await expect(errorEl).toContainText('the portal may have just been updated');
    await expect(errorEl).toContainText('Reload to try again');
    expect(hits.length).toBeGreaterThan(0);
    await page.waitForTimeout(500);
    expect(navigations()).toBe(1); // the goto itself, no reload after it
  });
});
