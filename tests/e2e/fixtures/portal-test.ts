/**
 * The `test` every E2E spec uses: pages run under the CSP the portal ships,
 * and any violation fails the test (#4961).
 *
 * Why
 * ---
 * The portal's CSP lives in components/da-portal/nginx.conf (the
 * `portal-shared: security-headers` block). The servers the specs run
 * against (serve_threaded.py, mkdocs) do not send it, so until this file no
 * browser test ever applied it: a change the CSP blocks — a fetch to another
 * origin, a `blob:` worker, `eval`, a new inline handler once `script-src`
 * is tightened — passed every check and broke only in a real deployment,
 * usually silently (a blocked request leaves a blank panel or demo data).
 *
 * What it does
 * ------------
 * - Reads the CSP from nginx.conf, the one place it is written. Not found,
 *   or found more than once ⇒ the test fails; nothing is skipped.
 * - Adds it as a `Content-Security-Policy` header to DOCUMENT responses
 *   only: the document's header is what the browser enforces, so the other
 *   requests go untouched (they fall through to the server or to a spec's
 *   own `page.route`).
 * - Records every `securitypolicyviolation` event (directive, blocked URI,
 *   where) and every console error Chromium logs about the CSP: a refusal
 *   (usually the same one again, in the browser's own words) or a policy it
 *   could not parse — an unknown or misspelt directive is dropped with only
 *   a console error, no event. Any record ⇒ the test fails after it ran,
 *   listing both.
 *
 * Who makes sure specs use it
 * ---------------------------
 * reporters/csp-guard.ts fails a run in which a passing test did not come
 * from this `test` (it reads the `csp-guard` annotation set below). That is
 * the rule; the `no-restricted-imports` entry in eslint.config.mjs is
 * commit-time feedback for its most likely breach, a spec importing
 * `@playwright/test` itself.
 *
 * csp-guard-self-test.spec.ts pins the path end to end: the default `page`
 * gets the header, a violation is recorded, and the test then FAILS.
 *
 * ⚠️ Not covered (none occurs in the specs today):
 * - a context a spec creates with `browser.newContext()` — call
 *   `guardContext()` on it;
 * - a document a spec answers itself (`page.route` + `fulfill`/`continue`
 *   on a document URL, `page.setContent`): page routes win over this
 *   context route, so that document carries no CSP;
 * - a dedicated or shared worker loaded from a URL: its policy comes from
 *   its own script response, which gets no header here (a `blob:` worker's
 *   creation is still checked against the document's `worker-src`);
 * - a violation that happens only on some attempts passes as `flaky`
 *   under CI's `retries: 1`, and a `test.fail()` test absorbs one.
 *
 * Usage: import from here exactly what you would import from
 * `@playwright/test` — everything else is re-exported unchanged.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test as base, type BrowserContext } from '@playwright/test';

export * from '@playwright/test';

/** nginx.conf, located from this file so the working directory does not matter. */
export const NGINX_CONF = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'components', 'da-portal', 'nginx.conf');

const BLOCK = 'security-headers';
const CSP_DIRECTIVE = /^\s*add_header\s+Content-Security-Policy\s+"([^"]*)"\s+always\s*;/gm;

/**
 * The shipped CSP. Throws unless the `portal-shared: security-headers` block
 * exists and sets exactly one Content-Security-Policy.
 */
export function shippedCsp(conf: string = NGINX_CONF): string {
  let text: string;
  try {
    text = readFileSync(conf, 'utf-8');
  } catch (err) {
    throw new Error(`[csp-guard] cannot read ${conf}: ${(err as Error).message}`);
  }
  const open = `# >>> portal-shared: ${BLOCK}`;
  const close = `# <<< portal-shared: ${BLOCK}`;
  const start = text.indexOf(open);
  const end = text.indexOf(close, start + 1);
  if (start < 0 || end < 0) {
    throw new Error(`[csp-guard] ${conf} has no "${open}" … "${close}" block`);
  }
  const found = [...text.slice(start, end).matchAll(CSP_DIRECTIVE)].map((m) => m[1]);
  if (found.length !== 1 || found[0].trim() === '') {
    throw new Error(
      `[csp-guard] expected exactly one non-empty \`add_header Content-Security-Policy "…" always;\` ` +
      `in the ${BLOCK} block of ${conf}, found ${found.length}`);
  }
  return found[0];
}

export interface CspViolation {
  page: string;
  directive: string;
  blockedURI: string;
  location: string;
}

export interface CspRecord {
  /** `securitypolicyviolation` events. */
  violations: CspViolation[];
  /** Console errors about the CSP (refusal or unparsable policy), verbatim (`page — text`). */
  console: string[];
}

const BINDING = '__daCspViolation';
// Chromium spells it with spaces in refusals ("…violates the following
// Content Security Policy directive…") and with hyphens when the policy
// itself is wrong ("Unrecognized Content-Security-Policy directive…").
const CSP_CONSOLE = /Content[- ]Security[- ]Policy/;
const RECORDS = new WeakMap<BrowserContext, CspRecord>();

/** What the guard has recorded so far for a context `guardContext` set up. */
export function cspRecordOf(context: BrowserContext): CspRecord | undefined {
  return RECORDS.get(context);
}

/** Throws, listing the record, unless nothing was recorded. */
export function assertNoCspViolations(record: CspRecord): void {
  if (record.violations.length === 0 && record.console.length === 0) return;
  throw new Error(
    '[csp-guard] the page broke the Content-Security-Policy shipped in ' +
    `components/da-portal/nginx.conf (#4961).\n${formatRecord(record)}`);
}

/**
 * Serve `csp` on every document response of `context` and collect what it
 * blocks into the returned array.
 */
export async function guardContext(
  context: BrowserContext, csp: string): Promise<CspRecord> {
  const record: CspRecord = { violations: [], console: [] };
  RECORDS.set(context, record);

  await context.exposeBinding(BINDING, ({ page }, v: Omit<CspViolation, 'page'>) => {
    record.violations.push({ page: page?.url() ?? '', ...v });
  });
  await context.addInitScript((binding: string) => {
    document.addEventListener('securitypolicyviolation', (e) => {
      (window as unknown as Record<string, (v: unknown) => void>)[binding]({
        directive: e.effectiveDirective || e.violatedDirective,
        blockedURI: e.blockedURI,
        location: `${e.sourceFile || '(unknown source)'}:${e.lineNumber}:${e.columnNumber}` +
          (e.sample ? ` sample=${JSON.stringify(e.sample)}` : ''),
      });
    });
  }, BINDING);
  context.on('console', (msg) => {
    if (msg.type() !== 'error' || !CSP_CONSOLE.test(msg.text())) return;
    record.console.push(`${msg.page()?.url() ?? '(worker)'} — ${msg.text()}`);
  });

  await context.route('**/*', async (route) => {
    if (route.request().resourceType() !== 'document') {
      await route.fallback();
      return;
    }
    // maxRedirects 0: a redirect goes back to the browser as a redirect, so
    // the next hop is a new document request and gets its own header.
    const response = await route.fetch({ maxRedirects: 0 });
    await route.fulfill({
      response,
      headers: { ...response.headers(), 'content-security-policy': csp },
    });
  });

  return record;
}

export function formatRecord(record: CspRecord): string {
  const lines = [`securitypolicyviolation events (${record.violations.length}):`];
  for (const v of record.violations) {
    lines.push(`  - ${v.directive} blocked ${v.blockedURI || '(empty)'} on ${v.page}`,
      `    source: ${v.location}`);
  }
  lines.push(`console errors about CSP (${record.console.length}; usually the same refusals, ` +
    'plus any from workers):');
  for (const c of record.console) lines.push(`  - ${c}`);
  return lines.join('\n');
}

export const test = base.extend<{ cspGuard: void }>({
  // Marks the test as having come from this `test`; reporters/csp-guard.ts
  // fails the run for a passing test without it. Auto and dependency-free,
  // so a test that never opens a page pays nothing for it.
  cspGuard: [async ({}, use, testInfo) => {
    testInfo.annotations.push({ type: 'csp-guard', description: '#4961' });
    await use();
  }, { auto: true }],

  context: async ({ context }, use) => {
    const record = await guardContext(context, shippedCsp());
    await use(context);
    // A navigation still in flight when the test ends would make the route's
    // node-side fetch throw "target closed" once the context closes; what it
    // would load comes after the test, so stop routing.
    await context.unrouteAll({ behavior: 'ignoreErrors' });
    // Let bindings still in flight from open pages arrive before judging. A
    // page mid-navigation has no context to evaluate in yet: bounded wait.
    await Promise.all(context.pages().map(async (p) => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      await Promise.race([
        p.evaluate(() => 0).catch(() => 0),
        new Promise((resolve) => { timer = setTimeout(resolve, 2000); }),
      ]);
      clearTimeout(timer);
    }));
    // Judged even when the test already failed: Playwright lists this error
    // after the test's own, and a blocked request is often why it failed.
    assertNoCspViolations(record);
  },
});
