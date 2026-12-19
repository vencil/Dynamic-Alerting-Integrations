/**
 * Self-test for fixtures/portal-test.ts (#4961): the CSP guard must still
 * SEE a violation in the browser this suite runs.
 *
 * Every other spec passing under the guard proves only "no violation was
 * recorded". If Chromium stopped dispatching `securitypolicyviolation`, the
 * header stopped reaching the document, or the fixture stopped failing the
 * test, that would read the same. These cases break the policy on purpose
 * and require each link to show.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import {
  test, expect, guardContext, shippedCsp, cspRecordOf, assertNoCspViolations, HEADERS_CONF,
} from './fixtures/portal-test';

/** A request the shipped `connect-src 'self'` refuses. */
async function fetchElsewhere(page: import('./fixtures/portal-test').Page): Promise<void> {
  await page.evaluate(() => fetch('https://example.com/csp-guard-probe').catch(() => 0));
  await page.evaluate(() => 0);
}

test.describe('CSP guard self-test (#4961)', () => {
  test('reads the shipped policy, and refuses a config without one', async ({}, testInfo) => {
    const csp = shippedCsp();
    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("connect-src 'self'");

    const stripped = testInfo.outputPath('headers-without-csp.conf');
    writeFileSync(stripped, readFileSync(HEADERS_CONF, 'utf-8')
      .replace(/^\s*add_header\s+Content-Security-Policy\b.*$/m, ''));
    expect(() => shippedCsp(stripped)).toThrow(/found 0/);
    expect(() => shippedCsp(testInfo.outputPath('missing.conf'))).toThrow(/cannot read/);
  });

  test('records an inline script and style the policy blocks, and an outside fetch', async ({ browser }, testInfo) => {
    // The shipped policy has no 'unsafe-inline' in script-src or style-src
    // (#4984). The probe brings its own inline script and style attribute, so
    // it tests the guard whatever the pages carry (they carry none since #4984).
    const strict = shippedCsp();
    for (const name of ['script-src', 'style-src']) {
      const directive = strict.match(new RegExp(`${name}\\b[^;]*`))?.[0];
      expect(directive, `no ${name} in the shipped policy`).toBeTruthy();
      expect(directive).not.toContain("'unsafe-inline'");
    }

    const context = await browser.newContext({ baseURL: testInfo.project.use.baseURL });
    try {
      const record = await guardContext(context, strict);
      const page = await context.newPage();
      await page.goto('./');
      await page.evaluate(() => {
        const s = document.createElement('script');
        s.textContent = 'window.__cspProbeRan = 1;';
        document.head.appendChild(s);
        const d = document.createElement('div');
        d.innerHTML = '<b style="color: red">probe</b>';
        document.body.appendChild(d);
      });
      expect(await page.evaluate(() => (window as { __cspProbeRan?: number }).__cspProbeRan),
        'the inline probe ran: the policy did not block it').toBeUndefined();
      await fetchElsewhere(page);

      const directives = record.violations.map((v) => v.directive);
      expect(directives, JSON.stringify(record, null, 2)).toContain('script-src-elem');
      expect(directives, JSON.stringify(record, null, 2)).toContain('style-src-attr');
      expect(directives, JSON.stringify(record, null, 2)).toContain('connect-src');
      expect(record.violations.find((v) => v.directive === 'connect-src')?.blockedURI)
        .toContain('example.com');
    } finally {
      await context.close();
    }
  });

  test('records a directive the browser does not understand', async ({ browser }, testInfo) => {
    // Chromium drops an unknown or malformed directive with a console error
    // and no event; a typo in security-headers.conf would otherwise switch a rule off
    // without anything failing.
    const typo = `${shippedCsp()}; worker-scr 'self'; frame-src: 'none'`;
    const context = await browser.newContext({ baseURL: testInfo.project.use.baseURL });
    try {
      const record = await guardContext(context, typo);
      const page = await context.newPage();
      await page.goto('./');
      await page.evaluate(() => 0);
      expect(record.console.join('\n')).toContain("Unrecognized Content-Security-Policy directive 'worker-scr'");
      expect(record.console.join('\n')).toContain("'frame-src:' contains one or more invalid characters");
    } finally {
      await context.close();
    }
  });

  // The two cases below go through the DEFAULT `page`, i.e. the fixture's
  // own `context` override, not a context made here.
  test('the default page gets the shipped header and its violations are recorded', async ({ page, context }) => {
    const response = await page.goto('./');
    expect(response?.headers()['content-security-policy']).toBe(shippedCsp());

    await fetchElsewhere(page);
    const record = cspRecordOf(context);
    expect(record, 'the fixture did not guard the default context').toBeDefined();
    expect(record!.violations.map((v) => v.directive)).toContain('connect-src');
    expect(() => assertNoCspViolations(record!)).toThrow(/\[csp-guard\] the page broke/);

    // Recorded as expected: clear it so this test's own teardown passes.
    record!.violations.length = 0;
    record!.console.length = 0;
  });

  // ⛔ Expected to FAIL, and only through the fixture's teardown: the body
  // does the same steps the case above proves succeed, then leaves the
  // violation in place. If the override stops judging (its throw or the
  // override itself removed), this test passes and Playwright reports the
  // unexpected pass as a failure. The issue annotation is what
  // reporters/parked-tests.ts requires of any `test.fail`.
  test.fail('a violation on the default page fails the test',
    { annotation: { type: 'issue', description: '#4961' } },
    async ({ page }) => {
      await page.goto('./');
      await fetchElsewhere(page);
    });
});
