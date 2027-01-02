// What NVDA and VoiceOver say on the portal's four main flows (#4898).
// Run by .github/workflows/screen-reader.yaml, not by the main E2E suite: it
// needs Windows or macOS with the screen reader set up. Each phrase below was
// said in every run of both screen readers when this was written; one that
// was not (Hub's #da-asset-notice) is left out on purpose.
import { apiFixture } from '../../../tools/portal/tests/helpers/api-fixture';
import { expect, test, type Page } from '../fixtures/portal-test';
import { loadPortalTool } from '../fixtures/portal-tool-smoke';
import { loadTenantManager } from '../fixtures/tenant-api';
import { expectNotSaid, expectSaid, ScreenReader } from './screen-reader';

async function listen(page: Page, flow: string, steps: (sr: ScreenReader) => Promise<void>) {
  const sr = new ScreenReader(page, flow);
  try {
    await sr.start();
    await steps(sr);
  } finally {
    await sr.stop();
  }
}

test('the stand-in API answers in tenant-api shapes', async ({ request }) => {
  const check = async (definition: string, method: 'get' | 'post' | 'delete', path: string, data?: object) => {
    const response = await request[method](`/api/v1/${path}`, data ? { data } : undefined);
    apiFixture(response.ok() ? definition : 'ErrorResponse', await response.json());
    return response.status();
  };
  expect(await check('MeResponse', 'get', 'me')).toBe(200);
  expect(await check('SearchResponse', 'get', 'tenants/search?q=al')).toBe(200);
  expect(await check('SearchResponse', 'get', 'tenants/search?q=error')).toBe(500);
  expect(await check('SearchResponse', 'get', 'tenants/search?q=busy')).toBe(429);
  expect(await check('BatchResponse', 'post', 'tenants/batch', { operations: [{ tenant_id: 'alpha' }] })).toBe(200);
  expect(await check('FederationTokenRecord[]', 'get', 'federation/tokens')).toBe(200);
  expect(await check('FederationTokenHistoryResponse', 'get', 'federation/tokens/history')).toBe(200);
  expect(await check('CreateFederationTokenResponse', 'post', 'federation/tokens', { tenant_id: 'alpha' })).toBe(201);
  expect(await check('CreateFederationTokenResponse', 'post', 'federation/tokens',
    { tenant_id: 'alpha', description: 'refuse' })).toBe(403);
});

test('hub', async ({ page }) => {
  await page.goto('./?role=tenant');
  await page.locator('#role-clear').waitFor();
  await listen(page, 'hub', async (sr) => {
    await sr.during('focus Change role', () => page.locator('#role-clear').focus());
    expectSaid(await sr.press('Enter on Change role', 'Enter'), 'start with your role');
  });
});

test('wizard', async ({ page }) => {
  await loadPortalTool(page, 'wizard');
  await page.getByTestId('gs-role-platform').waitFor();
  await listen(page, 'wizard', async (sr) => {
    await sr.during('focus a role', () => page.getByTestId('gs-role-platform').focus());
    expectSaid(await sr.press('Enter on the role', 'Enter'), 'What do you want to get done?');
    await sr.during('focus a goal', () => page.getByTestId('gs-goal-greenfield').focus());
    expectSaid(await sr.press('Enter on the goal', 'Enter'), 'Deploy the platform from scratch');
    const link = await sr.during('focus the first step', () => page.locator('ol a').first().focus());
    expectSaid(link, 'quick start');
    // The → after it. Not just 'arrow': VoiceOver's key hints say 'Up Arrow'.
    expectNotSaid(link, 'start right arrow');
    await sr.during('focus the first checkbox', () => page.locator('ol input[type=checkbox]').first().focus());
    const ticked = await sr.press('Space ticks it', 'Space');
    expectSaid(ticked, 'checked');
    expectNotSaid(ticked, 'not checked');
    await sr.during('focus Start over', () => page.getByRole('button', { name: 'Start over' }).focus());
    expectSaid(await sr.press('Enter on Start over', 'Enter'), 'What is your role?');
  });
});

test('tenant manager', async ({ page }) => {
  await loadTenantManager(page);
  const search = page.locator('#search-tenants');
  await listen(page, 'tenant-manager', async (sr) => {
    await sr.during('focus the search', () => search.focus());
    expectSaid(await sr.during('search narrows the list', () => search.fill('beta')), '1 tenant listed');
    expectSaid(await sr.during('search matches nothing', () => search.fill('zzz')), '0 tenants listed');
    expectSaid(await sr.during('search fails', () => search.fill('error')), 'The search failed (HTTP 500)');
    expectSaid(await sr.during('search is rate limited', () => search.fill('busy')), 'API rate limit hit');
    const first = page.getByLabel('Select alpha');
    await first.waitFor();
    await sr.during('focus the first tenant', () => first.focus());
    expectSaid(await sr.press('Space selects it', 'Space'), 'Selected: 1 tenant');
    await sr.during('focus Maintenance mode', () => page.getByRole('button', { name: 'Maintenance mode' }).focus());
    expectSaid(await sr.press('Enter opens the dialog', 'Enter'), 'Maintenance mode');
    const until = page.getByTestId('mode-until');
    expectSaid(await sr.during('the end is in the past', () => until.fill('2020-01-01T00:00')), 'The end must be in the future');
    await until.fill(new Date(Date.now() + 86_400_000).toISOString().slice(0, 16));
    await sr.during('focus Apply', () => page.getByTestId('mode-submit').focus());
    expectSaid(await sr.press('Enter applies it', 'Enter'), 'Applied. It takes effect');
    expectSaid(await sr.press('Escape closes the dialog', 'Escape'), 'Maintenance mode');
    // Last: VoiceOver stops passing keys to the page once it runs out of headings.
    expectSaid(await sr.nextHeading('next heading'), 'level 2');
  });
});

test('federation tokens', async ({ page }) => {
  await loadTenantManager(page);
  await page.getByLabel('Select alpha').check();
  await listen(page, 'federation', async (sr) => {
    const description = page.getByTestId('fed-description');
    const issue = page.getByTestId('fed-issue');
    await sr.during('focus Federation tokens', () => page.getByTestId('open-federation-tokens').focus());
    expectSaid(await sr.press('Enter opens the dialog', 'Enter'), 'Federation tokens — alpha');
    await description.fill('refuse');
    await sr.during('focus Issue', () => issue.focus());
    expectSaid(await sr.press('Enter issues, refused', 'Enter'), 'You lack the permission');
    await description.fill('listening');
    await sr.during('focus Issue again', () => issue.focus());
    expectSaid(await sr.press('Enter issues a token', 'Enter'), 'This is the only time the token is shown');
    expectSaid(await sr.press('Escape before it is saved', 'Escape'), 'The token is still on screen');
    await sr.during('focus I have saved it', () => page.getByTestId('fed-token-saved').focus());
    const saved = await sr.press('Enter on I have saved it', 'Enter');
    expectSaid(saved, 'Federation tokens — alpha');
    expectNotSaid(saved, 'unavailable');
    await sr.during('focus Revoke', () => page.getByTestId('fed-revoke').first().focus());
    expectSaid(await sr.press('Enter on Revoke', 'Enter'), 'Revoke tok-1?');
    await sr.during('focus Confirm revoke', () => page.getByTestId('fed-revoke-confirm').focus());
    expectSaid(await sr.press('Enter on Confirm revoke', 'Enter'), 'Revoked tok-1');
    expectSaid(await sr.press('Escape closes the dialog', 'Escape'), 'Federation tokens');
  });
});

// The counter-example: the same step as in 'tenant manager', on a page whose
// alerts are not announced. Hearing the phrase here would mean the checks
// above pass whatever the page does.
test('an alert without role="alert" is not heard', async ({ page }) => {
  await page.addInitScript(() => {
    const set = Element.prototype.setAttribute;
    Element.prototype.setAttribute = function (name: string, value: string) {
      if (name !== 'role' || value !== 'alert') set.call(this, name, value);
    };
  });
  await loadTenantManager(page);
  await page.getByLabel('Select alpha').check();
  await listen(page, 'counter-example', async (sr) => {
    await sr.during('open the dialog', () => page.getByRole('button', { name: 'Maintenance mode' }).click());
    const until = page.getByTestId('mode-until');
    await sr.during('focus the end', () => until.focus());
    const said = await sr.during('the end is in the past', () => until.fill('2020-01-01T00:00'));
    await expect(page.getByText('The end must be in the future')).toBeVisible();
    // It was listening: both readers name the field. Silence would pass below.
    expect(said).toMatch(/\w/);
    expectNotSaid(said, 'The end must be in the future');
  });
});
