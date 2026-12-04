/**
 * Dark mode is one mechanism: <html data-theme> (ADR-015, #4290, #4372).
 *
 * The loader sets only `data-theme` — never the class `dark` — and its own
 * chrome follows `[data-theme="dark"]`: the body and the back link are checked
 * here (a rule left on `html.dark` stays light on the dark page); one that set
 * the class again fails the class check.
 *
 * Tailwind's CSS is generated at build time (tools/portal/tailwind-build.mjs)
 * with a `darkMode` variant that never matches, so a `dark:` class has no
 * effect; the build fails on any `:not(*)` rule, and
 * tools/portal/tests/tailwind-build.test.ts checks that the pinned Tailwind
 * turns `dark:bg-black` into exactly such a rule (never a
 * `prefers-color-scheme` media query). Here the CSS the page actually loads is
 * scanned, with the OS in dark mode and the theme on Light: it must hold no
 * `:not(*)` rule, and it must have loaded at all (`--tw-` declarations), or
 * the scan measured nothing. The per-tool smoke checks run the same scan on
 * every tool they load.
 *
 * No component is loaded: this is the loader's own behaviour.
 */
import { test, expect, Page } from '@playwright/test';
import { tailwindGeneratedRules } from './fixtures/portal-tool-smoke';

const DARK_BODY = 'rgb(15, 23, 42)'; // #0f172a
const LIGHT_BODY = 'rgb(248, 250, 252)'; // #f8fafc
const BACK_LINK = { dark: 'rgb(148, 163, 184)', light: 'rgb(100, 116, 139)' }; // #94a3b8 / #64748b

async function openLoader(page: Page, pref: string) {
  await page.addInitScript((p) => {
    try {
      localStorage.setItem('__da_theme_pref', p);
    } catch {
      /* storage blocked: the tests below then fail on the theme */
    }
  }, pref);
  await page.goto('../assets/jsx-loader.html');
}

async function themeState(page: Page) {
  return page.evaluate(() => ({
    theme: document.documentElement.getAttribute('data-theme'),
    darkClass: document.documentElement.classList.contains('dark'),
    body: getComputedStyle(document.body).backgroundColor,
    backLink: getComputedStyle(document.querySelector('.back-home') as Element).color,
  }));
}

test.describe('the theme toggle', () => {
  test.use({ colorScheme: 'light' }); // "system" then reads as light

  for (const [pref, theme, body, afterClick, bodyAfter] of [
    // The cycle is light → dark → system.
    ['dark', 'dark', DARK_BODY, 'light', LIGHT_BODY],
    ['light', 'light', LIGHT_BODY, 'dark', DARK_BODY],
  ] as const) {
    test(`stored "${pref}": data-theme alone, and the toggle switches it`, async ({ page }) => {
      await openLoader(page, pref);

      expect(await themeState(page)).toEqual({
        theme,
        darkClass: false,
        body,
        backLink: BACK_LINK[theme],
      });

      await page.locator('#theme-toggle').click();
      // The back link's colour has a 0.15s transition: wait for it to settle.
      await expect
        .poll(() => themeState(page))
        .toEqual({
          theme: afterClick,
          darkClass: false,
          body: bodyAfter,
          backLink: BACK_LINK[afterClick],
        });
    });
  }
});

test.describe('Tailwind CSS on the page (OS dark, theme Light)', () => {
  test.use({ colorScheme: 'dark' });

  test('the generated CSS holds no never-matching rule', async ({ page }) => {
    await openLoader(page, 'light');
    await expect.poll(async () => (await tailwindGeneratedRules(page)).tailwindRan).toBe(true);
    const { neverMatching } = await tailwindGeneratedRules(page);
    expect(neverMatching, 'a `dark:` class reached the page (ADR-015)').toEqual([]);
  });
});
