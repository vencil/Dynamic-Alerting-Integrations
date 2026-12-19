import { test, expect, Page } from './fixtures/portal-test';

/**
 * A page file that did not load (#4984). The Hub and jsx-loader load their
 * code and styles as separate files (dist/page-*.js, page-*.css and the
 * shared stylesheets). During a rolling update one of those requests can
 * reach a pod of the other version and 404. The page must then say the
 * portal may have been updated and offer a reload, never reload by itself
 * (owner ruling 2026-12-15, #4868), and must not overwrite the stored theme
 * with a value it assumed.
 *
 * The 404 is made with page.route, the way the mixed-version server answers.
 * The notice is static markup (#da-asset-notice); the page's asset guard
 * (tools/portal/src/pages/*-asset-guard.js) shows it or hides it, and
 * design-tokens.css reveals it after a delay when no script ran at all.
 */

const HUB = './';
const LOADER = '../assets/jsx-loader.html?component=glossary';

async function notFound(page: Page, glob: string): Promise<string[]> {
  const hits: string[] = [];
  await page.route(glob, async (route) => {
    hits.push(route.request().url());
    await route.fulfill({ status: 404, contentType: 'text/plain', body: 'Not Found' });
  });
  return hits;
}

/**
 * Count the documents the page requests from here on: an automatic reload is
 * one more. Not framenavigated, which also fires for the Hub's own
 * history.replaceState.
 */
function countDocumentRequests(page: Page): () => number {
  let n = 0;
  page.on('request', (r) => { if (r.isNavigationRequest() && r.frame() === page.mainFrame()) n += 1; });
  return () => n;
}

async function storeTheme(page: Page, pref: string) {
  await page.addInitScript((p) => {
    // Only on the first load of the test: a later reload must see what the
    // page stored, not this value again.
    if (sessionStorage.getItem('__asset_notice_seeded')) return;
    sessionStorage.setItem('__asset_notice_seeded', '1');
    localStorage.setItem('__da_theme_pref', p);
  }, pref);
}

test.describe('every page file loaded', () => {
  for (const [name, url] of [['the Hub', HUB], ['jsx-loader', LOADER]] as const) {
    test(`${name}: the notice is hidden`, async ({ page }) => {
      await page.goto(url);
      await page.waitForLoadState('load');
      await expect(page.locator('#da-asset-notice')).toBeHidden();
      await expect(page.locator('#da-asset-notice')).toHaveClass(/\bis-loaded\b/);
    });
  }

  test('showing the page does not store a theme the reader never picked', async ({ page }) => {
    await page.goto(HUB);
    await page.waitForLoadState('load');
    expect(await page.evaluate(() => localStorage.getItem('__da_theme_pref'))).toBeNull();
    await page.goto(LOADER);
    await page.getByTestId('tool-shell-header').waitFor();
    expect(await page.evaluate(() => localStorage.getItem('__da_theme_pref'))).toBeNull();
  });
});

test.describe('a page file 404s (#4984)', () => {
  for (const [name, url, glob] of [
    ['the Hub, a page script', HUB, '**/assets/dist/page-hub-render.js'],
    ['the Hub, its stylesheet', HUB, '**/assets/dist/page-hub.css'],
    ['the Hub, design-tokens.css', HUB, '**/assets/design-tokens.css'],
    ['jsx-loader, its main script', LOADER, '**/assets/dist/page-loader.js'],
    ['jsx-loader, tailwind.css', LOADER, '**/assets/dist/tailwind.css'],
  ] as const) {
    test(`${name}: the notice offers a reload and the page does not reload`, async ({ page }) => {
      const hits = await notFound(page, glob);
      const documents = countDocumentRequests(page);
      await page.goto(url);
      await page.waitForLoadState('load');

      const notice = page.locator('#da-asset-notice');
      await expect(notice).toBeVisible();
      await expect(notice).toContainText('The portal may have just been updated');
      await expect(notice.getByRole('link', { name: 'Reload' })).toBeVisible();
      expect(hits.length).toBeGreaterThan(0);
      expect(documents()).toBe(1); // the goto itself
    });
  }

  test('the reload link loads the same address again', async ({ page }) => {
    await notFound(page, '**/assets/dist/page-loader.js');
    await page.goto(LOADER);
    await page.waitForLoadState('load');
    const before = page.url();
    await page.unroute('**/assets/dist/page-loader.js');
    await page.locator('#da-asset-notice').getByRole('link', { name: 'Reload' }).click();
    await page.getByTestId('tool-shell-header').waitFor();
    expect(page.url()).toBe(before);
    await expect(page.locator('#da-asset-notice')).toBeHidden();
  });

  test('the guard itself 404s: the stylesheet still reveals the notice', async ({ page }) => {
    await notFound(page, '**/assets/dist/page-hub-asset-guard.js');
    await page.goto(HUB);
    const notice = page.locator('#da-asset-notice');
    // Hidden at first (design-tokens.css), revealed by its delay.
    await expect(notice).toBeHidden();
    await expect(notice).toBeVisible({ timeout: 15000 });
  });

  for (const [name, url, glob, ready] of [
    ['the Hub', HUB, '**/assets/dist/page-hub-head.js', '#theme-toggle'],
    ['jsx-loader', LOADER, '**/assets/dist/page-loader-theme.js', '[data-testid="tool-shell-header"]'],
  ] as const) {
    test(`${name}: the theme script 404s and the stored theme stays`, async ({ page }) => {
      await storeTheme(page, 'dark');
      await notFound(page, glob);
      await page.goto(url);
      await page.locator(ready).first().waitFor();
      await page.waitForLoadState('load');
      expect(await page.evaluate(() => localStorage.getItem('__da_theme_pref'))).toBe('dark');
      expect(await page.evaluate(() => document.documentElement.getAttribute('data-theme'))).toBe('dark');
    });
  }
});
