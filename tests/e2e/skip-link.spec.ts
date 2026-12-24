/**
 * Every page starts with a skip link (#5125). On a tool page the loader adds
 * it before the flow's step links and the ToolShell header, so one Tab and
 * Enter reach the tool from either. The address bar keeps its hash: some
 * tools hold their state there.
 */
import { test, expect } from './fixtures/portal-test';

const LOADER = '../assets/jsx-loader.html';

for (const [name, query] of [
  ['a tool page', '?component=playground&lang=en#keep=me'],
  ['a flow step', '?flow=onboarding&step=0&lang=en#keep=me'],
] as const) {
  test(`${name}: the first Tab stop skips to the tool @critical`, async ({ page }) => {
    await page.goto(LOADER + query);
    await page.getByTestId('tool-shell-header').waitFor();
    const hash = new URL(page.url()).hash;

    await page.keyboard.press('Tab');
    const link = page.getByRole('link', { name: 'Skip to main content' });
    await expect(link).toBeFocused();
    await expect(link).toBeInViewport();

    await page.keyboard.press('Enter');
    await expect(page.locator('#tool-content')).toBeFocused();
    expect(new URL(page.url()).hash).toBe(hash);

    // The next Tab stop is inside the tool, past the header and the steps.
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.getElementById('tool-content')!.contains(document.activeElement))).toBe(true);
  });
}

test('an error page: the skip link goes to the error', async ({ page }) => {
  await page.goto(`${LOADER}?component=no-such-tool&lang=en`);
  await expect(page.locator('#error')).toBeVisible();
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await expect(page.locator('#error')).toBeFocused();
});

// A wrapper that stays focusable takes the click, and Tab then goes back to
// the tool's first control: whether it was always focusable, or the skip link
// left it so. Using the link first would hide the former (losing focus cleans up).
for (const useLink of [false, true]) {
  test(`after a click on plain text${useLink ? ', once the skip link was used' : ''}, Tab goes on from there`, async ({ page }) => {
    await page.goto(`${LOADER}?component=threshold-calculator&lang=en`);
    await page.getByTestId('tool-shell-header').waitFor();
    if (useLink) {
      await page.keyboard.press('Tab');
      await page.keyboard.press('Enter');
      await expect(page.locator('#tool-content')).toBeFocused();
      await page.keyboard.press('Tab');
    }
    const probe = await page.evaluate(() => {
      const tool = document.getElementById('tool-content')!;
      const controls = [...tool.querySelectorAll<HTMLElement>('button, input, select, a[href]')];
      const label = document.createElement('p');
      label.textContent = 'plain text';
      label.dataset.testid = 'plain';
      const last = controls[controls.length - 1];
      last.before(label);
      last.dataset.testid = 'after-plain';
      return controls.length;
    });
    expect(probe).toBeGreaterThan(1);
    await page.getByTestId('plain').click();
    await page.keyboard.press('Tab');
    await expect(page.getByTestId('after-plain')).toBeFocused();
  });
}

test('the Hub: the first Tab stop is the skip link @critical', async ({ page }) => {
  await page.goto('../interactive/index.html');
  await page.keyboard.press('Tab');
  const link = page.locator('a.da-skip-link');
  await expect(link).toBeFocused();
  await expect(link).toBeInViewport();
  await expect(link).toHaveAttribute('href', '#main-content');
});
