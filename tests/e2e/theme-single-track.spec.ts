/**
 * Dark mode is one mechanism: <html data-theme> (ADR-500, #4290, #4372).
 *
 * The loader sets only `data-theme` — never the class `dark` — and the page
 * follows `[data-theme="dark"]`: the loader's body and the ToolShell header's
 * back link (design tokens) are checked here (a rule left on `html.dark` stays
 * light on the dark page); one that set the class again fails the class check.
 * The theme button is the ToolShell header's; it runs the loader's
 * `window.__daChrome.cycleTheme`, so a tool is loaded to have the button.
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
 * The tool loaded is the glossary: static, no API.
 */
import { test, expect, Page } from './fixtures/portal-test';
import { tailwindGeneratedRules } from './fixtures/portal-tool-smoke';

// --da-color-bg in each theme (design-tokens.css).
const DARK_BODY = 'rgb(11, 15, 26)';
const LIGHT_BODY = 'rgb(250, 251, 252)';
// --da-color-accent in each theme (design-tokens.css).
const BACK_LINK = { dark: 'rgb(216, 180, 254)', light: 'rgb(107, 33, 168)' };

async function openLoader(page: Page, pref: string) {
  await page.addInitScript((p) => {
    try {
      localStorage.setItem('__da_theme_pref', p);
    } catch {
      /* storage blocked: the tests below then fail on the theme */
    }
  }, pref);
  await page.goto('../assets/jsx-loader.html?component=glossary');
  await page.getByTestId('tool-shell-header').waitFor();
}

async function themeState(page: Page) {
  return page.evaluate(() => ({
    theme: document.documentElement.getAttribute('data-theme'),
    darkClass: document.documentElement.classList.contains('dark'),
    body: getComputedStyle(document.body).backgroundColor,
    backLink: getComputedStyle(document.querySelector('[data-testid="tool-shell-header"] nav[aria-label="Breadcrumb"] a') as Element).color,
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
      // Poll until the new theme has been applied.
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
    expect(neverMatching, 'a `dark:` class reached the page (ADR-500)').toEqual([]);
  });
});
