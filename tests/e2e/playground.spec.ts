/**
 * Playground — E2E smoke test (Phase .a A-6, v2.7.0)
 *
 * Validates:
 *   - jsx-loader loads playground without 404 / JS error
 *   - Page title matches expected pattern
 *   - Core UI contract: YAML editor region is visible
 *   - No TRK-104-style hardcoded portal-absolute hrefs
 *   - axe-core WCAG 2.1 AA: 0 Critical violations
 */
import { test, expect } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('Playground @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'playground');

    await runToolSmokeChecks(page, {
      expectedTitleMatch: /Playground|Config|YAML|Alert/i,
      allowedNonCriticalViolations: 0,
    });
  });

  test('renders YAML editor region', async ({ page }) => {
    await loadPortalTool(page, 'playground');

    // v2.7.0 calibration (§8.11.4): playground.jsx:633-636 renders a
    // <textarea aria-label={t('租戶 YAML 編輯器', 'Tenant YAML editor')}>.
    // getByRole('textbox', { name: /YAML/i }) matches both locales.
    const editor = page.getByRole('textbox', { name: /YAML/i });
    await expect(editor).toBeVisible({ timeout: 10000 });
  });

  test('its header leaves the shared bar usable', async ({ page }) => {
    await loadPortalTool(page, 'playground');
    await expect(page.getByRole('textbox', { name: /YAML/i })).toBeVisible({ timeout: 10000 });
    // trial: the actionability checks only. A click that another element
    // would receive fails here.
    await page.locator('#theme-toggle').click({ trial: true, timeout: 5000 });
  });

  // The editor used to shrink to nothing under a wrapped header, and the page
  // was taller than the window by the height of the shared bar.
  for (const [width, height] of [[1280, 720], [640, 360]]) {
    test(`the editor keeps a usable height at ${width}x${height}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loadPortalTool(page, 'playground');
      const editor = page.getByRole('textbox', { name: /YAML/i });
      await editor.fill(Array.from({ length: 40 }, (_, i) => `key_${i}: ${i}`).join('\n'));
      await page.getByRole('button', { name: /^Diff/ }).click();
      for (const pane of [editor, page.getByRole('region', { name: 'Check results' })]) {
        expect(await pane.evaluate((el) => el.clientHeight)).toBeGreaterThan(120);
      }
      if (height === 720) {
        const extra = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
        expect(extra, 'the page scrolls as well as its panes').toBeLessThanOrEqual(0);
      }
    });
  }

  // The numbers had their own row height and did not scroll with the text.
  test('each line number is level with its line, also after scrolling', async ({ page }) => {
    await loadPortalTool(page, 'playground');
    const editor = page.getByRole('textbox', { name: /YAML/i });
    // Line 3 is wider than the editor: it must not wrap onto a second row.
    await editor.fill(Array.from({ length: 60 }, (_, i) => `key_${i}: ${i === 2 ? 'x'.repeat(300) : i}`).join('\n'));
    const offsets = () => editor.evaluate((el: HTMLTextAreaElement) => {
      const style = getComputedStyle(el);
      const rowHeight = parseFloat(style.lineHeight);
      const firstLine = el.getBoundingClientRect().top + parseFloat(style.paddingTop) - el.scrollTop;
      const numbers = document.querySelector('[data-testid="line-numbers"]')!.children;
      return [0, 19, 59].map((i) => Math.abs(numbers[i].getBoundingClientRect().top - (firstLine + i * rowHeight)));
    });
    for (const offset of await offsets()) expect(offset).toBeLessThanOrEqual(1);
    // The text really is 60 rows high: nothing wrapped.
    const extraHeight = await editor.evaluate((el) => {
      const style = getComputedStyle(el);
      return el.scrollHeight - 60 * parseFloat(style.lineHeight) - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
    });
    expect(Math.abs(extraHeight)).toBeLessThanOrEqual(1);

    await editor.evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await expect.poll(async () => Math.max(...await offsets())).toBeLessThanOrEqual(1);
    expect(await editor.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, 'playground');
    await assertNoAbsoluteRootHrefs(page);
  });

  test('primary action (Export .yaml) is present', async ({ page }) => {
    await loadPortalTool(page, 'playground');

    // v2.7.0 calibration (§8.11.4): Playground validation is reactive
    // (runs on every keystroke / template change — see playground.jsx:331)
    // so there is no "Validate" / "Run" / "Apply" button. The primary
    // user-triggered action is "Export .yaml" (playground.jsx:581-585).
    // Secondary actions: Reset / Diff / Share Link. We assert Export
    // since it's the terminal user action of the workflow.
    const exportBtn = page.getByRole('button', { name: /Export|匯出/i });
    await expect(exportBtn).toBeVisible({ timeout: 10000 });
  });
});
