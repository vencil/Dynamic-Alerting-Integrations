/**
 * What Next asks before the Operator Setup Wizard leaves a step (#4970).
 *
 * The CRD step's namespace input shows a default. The wizard used to show it
 * only as the input's display fallback while its state held no namespace, so
 * a user who kept the default could never leave the step. The default now
 * lives in the initial state; these cases pin the check against that state.
 */
import { describe, it, expect } from 'vitest';
import { canLeaveStep, initialConfig } from '../src/interactive/tools/operator-setup-wizard/utils/step-checks.js';
import { OSW_DEFAULT_NAMESPACE } from '../src/interactive/tools/operator-setup-wizard/fixtures/wizard-defaults.js';

describe('canLeaveStep(crd-config)', () => {
  it('the initial state carries the default namespace', () => {
    expect(initialConfig().namespace).toBe(OSW_DEFAULT_NAMESPACE);
  });

  it('keeping the default namespace and choosing a rule mode can leave', () => {
    expect(canLeaveStep('crd-config', { ...initialConfig(), ruleMode: 'operator' })).toBe(true);
  });

  it('a cleared namespace cannot leave', () => {
    expect(canLeaveStep('crd-config', { ...initialConfig(), namespace: '', ruleMode: 'operator' })).toBe(false);
  });

  it('no rule mode cannot leave, even with the default namespace', () => {
    expect(canLeaveStep('crd-config', initialConfig())).toBe(false);
  });
});
