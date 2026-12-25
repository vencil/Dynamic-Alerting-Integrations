/**
 * Custom Alert Recipe Builder — E2E.
 *
 * The form's rules, summary and YAML quoting are unit tested in
 * tools/portal/tests/recipe-builder*.test.*, which hand the component a
 * tenant id and stub its fetchers. What only a browser shows is checked here,
 * on the page a user opens (jsx-loader + built bundle):
 *   - the page loads and passes axe, empty, with a result and with a field
 *     refused. axe does not judge the contrast of text that sits straight on
 *     the page's gradient background (it answers `incomplete`, which
 *     runToolSmokeChecks does not read);
 *   - `?tenant_id=` reaches the API paths and the YAML;
 *   - filling in one alert gives the exact YAML block
 *     to paste, and an incomplete form gives none;
 *   - metric discovery and the would-fire preview reach tenant-api, and the
 *     page takes the answers its OpenAPI spec allows.
 */
import { test, expect, type Page } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';
import { fulfillApi } from './fixtures/tenant-api';

const TENANT = 'db-a';
const METRIC = 'rabbitmq_queue_messages_ready';

const YAML_PLACEHOLDER = 'Fill the required fields to generate the YAML here.';

const EXPECTED_YAML = `# add under your conf.d tenant file
tenants:
  ${TENANT}:
    _custom_alerts:
      - recipe: threshold
        name: queue_backlog
        metric: ${METRIC}
        threshold: "500:critical"
        op: ">="
        window: 10m
        reduce: last
        mode: page
        for: 5m`;

async function fillQueueBacklog(page: Page) {
  await page.getByTestId('field-name').fill('queue_backlog');
  await page.getByTestId('field-metric').fill(METRIC);
  await page.getByTestId('field-op').selectOption('>=');
  await page.getByTestId('field-window').fill('10m');
  await page.getByTestId('field-threshold').fill('500');
  await page.getByTestId('field-severity').selectOption('critical');
  await page.getByTestId('field-for').selectOption('5m');
}

test.describe('Custom Alert Recipe Builder @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, 'recipe-builder');
    await expect(page.getByTestId('recipe-builder')).toBeVisible({ timeout: 10000 });
    await runToolSmokeChecks(page, { expectedTitleMatch: /Recipe Builder/i });
    await assertNoAbsoluteRootHrefs(page);
  });

  test('one alert filled in gives the exact YAML and a preview verdict', async ({ page }) => {
    const discovery: (string | null)[] = [];
    await page.route(`**/api/v1/tenants/${TENANT}/metrics**`, async (route) => {
      const q = new URL(route.request().url()).searchParams.get('q');
      discovery.push(q);
      const metrics = [METRIC].filter((m) => m.startsWith(q ?? ''));
      await fulfillApi(route, 'DiscoverMetricsResponse', { body: { metrics, truncated: false } });
    });
    const previews: unknown[] = [];
    await page.route(`**/api/v1/tenants/${TENANT}/recipe-preview`, async (route) => {
      expect(route.request().method()).toBe('POST');
      previews.push(route.request().postDataJSON());
      await fulfillApi(route, 'RecipePreviewResponse', {
        body: {
          supported: true,
          alertname: 'queue_backlog',
          states: [{ severity: 'critical', mode: 'page', state: 'firing', reason: 'value 600 >= threshold 500' }],
          warnings: [],
        },
      });
    });

    await loadPortalTool(page, 'recipe-builder', `tenant_id=${TENANT}`);
    // A name tenant-api does not know warns, once the field is left…
    const metric = page.getByTestId('field-metric');
    await metric.fill('no_such_metric');
    await metric.blur();
    await expect(page.getByTestId('field-metric-ghost')).toBeVisible();

    const yaml = page.getByTestId('yaml-output').locator('pre');
    await expect(yaml).toHaveText(YAML_PLACEHOLDER);
    await expect(page.getByTestId('wouldfire-run')).toBeDisabled();

    await fillQueueBacklog(page);

    // Exact text, whitespace included: this block is pasted into conf.d.
    await expect.poll(() => yaml.textContent()).toBe(EXPECTED_YAML);
    await expect(page.getByTestId('summary')).toContainText(`${METRIC} >= 500`);
    await expect(page.locator(`datalist option[value="${METRIC}"]`)).toBeAttached();
    // Suggestions and the check on leaving the field both narrow by name:
    // without `q` the server's cap on the answer would hide the metric.
    await expect.poll(() => discovery.filter((q) => q === METRIC).length).toBe(2);
    expect(discovery.filter((q) => !q)).toEqual([]);
    // …and one it knows does not, once the check has answered.
    await expect(page.getByText('Validating...')).toHaveCount(0);
    await expect(page.getByTestId('field-metric-ghost')).toHaveCount(0);

    await page.getByTestId('wouldfire-value').fill('600');
    await page.getByTestId('wouldfire-run').click();
    await expect(page.getByTestId('wouldfire-firing')).toContainText('value 600 >= threshold 500');
    expect(previews).toEqual([{
      recipe: {
        recipe: 'threshold',
        name: 'queue_backlog',
        metric: METRIC,
        op: '>=',
        window: '10m',
        reduce: 'last',
        threshold: '500:critical',
        mode: 'page',
        for: '5m',
      },
      scenario: { value: 600 },
    }]);

    // axe again, now with the summary, the YAML and a verdict on screen.
    await runToolSmokeChecks(page);
  });

  test('a field made invalid takes the YAML away again', async ({ page }) => {
    await loadPortalTool(page, 'recipe-builder', `tenant_id=${TENANT}`);
    const yaml = page.getByTestId('yaml-output').locator('pre');
    await fillQueueBacklog(page);
    await expect(yaml).toContainText('name: queue_backlog');

    await page.getByTestId('field-metric').fill('not a metric');
    await expect(page.getByTestId('field-metric-badformat')).toBeVisible();
    await expect(yaml).toHaveText(YAML_PLACEHOLDER);
    // No tenant-api behind this page (the static server answers 404), which
    // leaving the field tells the user; axe then sees both messages.
    await page.getByTestId('field-metric').blur();
    await expect(page.getByText('Discovery unavailable — manual entry is fine')).toBeVisible();
    await runToolSmokeChecks(page);
  });
});
