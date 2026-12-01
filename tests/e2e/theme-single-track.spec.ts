/**
 * Dark mode is one mechanism: <html data-theme> (ADR-015, #4290, #4372).
 *
 * The loader sets only `data-theme` — never the class `dark` — and its own
 * chrome follows `[data-theme="dark"]`: the body and the back link are checked
 * here (a rule left on `html.dark` stays light on the dark page); one that set
 * the class again fails the class check.
 *
 * Tailwind's `darkMode` is a variant that never matches, so a `dark:` class
 * has no effect. That is checked by behaviour, with the OS in dark mode and the
 * theme on Light — the case where the CDN's default (`media`) would turn it
 * on: an injected `dark:bg-black` must not paint black. And because the class
 * then fails silently, the generated CSS must hold no `:not(*)` rule at all;
 * that scan runs on its own page, before anything is injected, since the
 * injected element generates exactly such a rule. The per-tool smoke checks
 * run the same scan on every tool they load.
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

test.describe('Tailwind dark: has no effect (OS dark, theme Light)', () => {
  test.use({ colorScheme: 'dark' });

  test('the generated CSS holds no never-matching rule', async ({ page }) => {
    await openLoader(page, 'light');
    await expect.poll(async () => (await tailwindGeneratedRules(page)).tailwindRan).toBe(true);
    const { neverMatching } = await tailwindGeneratedRules(page);
    expect(neverMatching, 'a `dark:` class reached the page (ADR-015)').toEqual([]);
  });

  test('an injected dark:bg-black does not paint black', async ({ page }) => {
    await openLoader(page, 'light');
    expect(await page.evaluate(() => document.documentElement.getAttribute('data-theme'))).toBe(
      'light'
    );
    await page.evaluate(() => {
      const el = document.createElement('div');
      el.id = 'dark-variant-probe';
      el.className = 'dark:bg-black';
      el.textContent = 'probe';
      document.body.appendChild(el);
    });
    // Wait until the CDN has generated a rule for the class, in whatever form
    // (`:not(*)`, or `@media (prefers-color-scheme: dark)` if darkMode were
    // unset) — otherwise "not black" would also pass with no rule at all.
    await expect
      .poll(() =>
        page.evaluate(() => {
          const has = (rules: CSSRuleList): boolean =>
            Array.from(rules).some(
              (r) =>
                (r instanceof CSSStyleRule && r.selectorText.includes('dark\\:bg-black')) ||
                ('cssRules' in r && has((r as CSSGroupingRule).cssRules))
            );
          return Array.from(document.styleSheets).some((s) => {
            try {
              return has(s.cssRules);
            } catch {
              return false;
            }
          });
        })
      )
      .toBe(true);
    const bg = await page
      .locator('#dark-variant-probe')
      .evaluate((el) => getComputedStyle(el).backgroundColor);
    expect(bg).not.toBe('rgb(0, 0, 0)');
  });
});
