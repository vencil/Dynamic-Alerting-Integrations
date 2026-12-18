/**
 * Fails a run in which a passing test did not come through the CSP guard
 * (#4961).
 *
 * fixtures/portal-test.ts runs every page under the CSP the portal ships and
 * fails the test on a violation — but only for tests declared with ITS
 * `test`. A spec that takes `test` from `@playwright/test` (or any other
 * way around it) opens pages with no CSP at all and passes. This reporter
 * judges what the runner did rather than how the spec is spelled: the
 * fixture's auto `cspGuard` adds an annotation of type `csp-guard` to every
 * test it runs, and a test whose final attempt passed without one is
 * reported here.
 *
 * Only PASSING tests are judged: a skipped test runs no fixture, and a
 * failing one already fails the run — the harm this prevents is a green
 * result that was never checked.
 *
 * ⛔ Like reporters/parked-tests.ts it must stay in the config's reporter
 * list: a `--reporter` flag replaces that list and drops it. Both are pinned
 * by tests/lint/test_e2e_spec_lint.py (no `--reporter` in any invocation;
 * this file in both reporter lists).
 */
import type {
  Reporter, TestCase, TestResult, FullResult,
} from '@playwright/test/reporter';

const MARK = 'csp-guard';

export default class CspGuardReporter implements Reporter {
  private last = new Map<string, { test: TestCase; result: TestResult }>();

  onTestEnd(test: TestCase, result: TestResult): void {
    this.last.set(test.id, { test, result });
  }

  onEnd(): { status?: FullResult['status'] } | undefined {
    const offenders: string[] = [];
    for (const { test, result } of this.last.values()) {
      if (result.status !== 'passed') continue;
      if ([...test.annotations, ...result.annotations].some((a) => a.type === MARK)) continue;
      offenders.push(`${test.location.file}:${test.location.line} ` +
        `"${test.titlePath().slice(1).join(' › ')}"`);
    }
    if (offenders.length === 0) return undefined;
    process.stderr.write(
      '[csp-guard] test(s) passed without running under the shipped CSP — ' +
      "import `test` (and the rest) from './fixtures/portal-test', not from " +
      "'@playwright/test' (#4961):\n" + offenders.map((o) => `  ${o}\n`).join(''));
    return { status: 'failed' };
  }

  printsToStdio(): boolean {
    return false;
  }
}
