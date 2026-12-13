/**
 * The step bar of every step wizard (_common/hooks/useWizard.js +
 * _common/components/WizardShell.jsx). Next holds each step's check
 * (cicd: no packs / no tenants; deployment: "select at least one Rule
 * Pack"; rbac: no groups / no permission; operator: environment not
 * described). A step bar that jumps to any step skips those checks and
 * reaches Review with an empty selection, so the bar goes back only: a step
 * after the current one is disabled and a click on it does nothing.
 */
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent, within, renderHook, act } from '@testing-library/react';
import CICDSetupWizard from '../src/interactive/tools/cicd-setup-wizard.jsx';
import DeploymentWizard from '../src/interactive/tools/deployment-wizard.jsx';
import RBACSetupWizard from '../src/interactive/tools/rbac-setup-wizard.jsx';
import OperatorSetupWizard from '../src/interactive/tools/operator-setup-wizard.jsx';
import AlertBuilder from '../src/interactive/tools/alert-builder.jsx';
import RoutingTrace from '../src/interactive/tools/routing-trace.jsx';
import { useWizard } from '../src/interactive/tools/_common/hooks/useWizard.js';

const bar = () => within(screen.getAllByRole('navigation')[0]).getAllByRole('button');
const current = () => bar().findIndex((el) => el.getAttribute('aria-current') === 'step');
const next = () => screen.getByRole('button', { name: /^Next/ });

const ALL = [
  ['cicd-setup-wizard', CICDSetupWizard],
  ['deployment-wizard', DeploymentWizard],
  ['rbac-setup-wizard', RBACSetupWizard],
  ['operator-setup-wizard', OperatorSetupWizard],
  ['alert-builder', AlertBuilder],
  ['routing-trace', RoutingTrace],
] as const;

describe.each(ALL)('%s step bar', (_name, Wizard) => {
  it('cannot jump ahead of the current step', () => {
    render(<Wizard />);
    const steps = bar();
    expect(steps.length).toBeGreaterThan(2);
    expect(current()).toBe(0);
    for (const later of steps.slice(1)) {
      expect(later).toBeDisabled();
      fireEvent.click(later);
      expect(current()).toBe(0);
    }
  });
});

// Wizards whose first step is complete on load: Next moves, and the bar can
// return to the step left behind.
describe.each([ALL[0], ALL[1], ALL[5]])('%s back navigation', (_name, Wizard) => {
  it('can still go back to a step already passed', () => {
    render(<Wizard />);
    fireEvent.click(next());
    expect(current()).toBe(1);
    expect(bar()[0]).not.toBeDisabled();
    fireEvent.click(bar()[0]);
    expect(current()).toBe(0);
  });
});

describe('rbac-setup-wizard', () => {
  it('Next stays shut with no group, and the bar does not reach Review around it', () => {
    render(<RBACSetupWizard />);
    expect(next()).toBeDisabled();
    fireEvent.click(bar()[bar().length - 1]);
    expect(current()).toBe(0);
    expect(screen.queryByText(/Download _rbac.yaml/)).toBeNull();
  });
});

describe('useWizard', () => {
  const STEPS = ['a', 'b', 'c', 'd'].map((id) => ({ id, label: () => id }));

  it('canGoTo admits only the current step and the ones before it', () => {
    const { result } = renderHook(() => useWizard(STEPS));
    act(() => { result.current.next(); });
    act(() => { result.current.next(); });
    expect([0, 1, 2, 3].map((i) => result.current.canGoTo(i))).toEqual([true, true, true, false]);
    expect(result.current.canGoTo(-1)).toBe(false);
    expect(result.current.canGoTo(1.5)).toBe(false);
  });

  it('next asks canAdvance; goTo never moves forward, even to a step visited before', () => {
    let ok = true;
    const { result, rerender } = renderHook(() => useWizard(STEPS, () => ok));
    act(() => { result.current.next(); });
    act(() => { result.current.next(); });
    expect(result.current.index).toBe(2);
    act(() => { result.current.goTo(0); });
    expect(result.current.index).toBe(0);
    act(() => { result.current.goTo(2); });
    expect(result.current.index).toBe(0);
    ok = false;
    rerender();
    let moved = true;
    act(() => { moved = result.current.next(); });
    expect(moved).toBe(false);
    expect(result.current.index).toBe(0);
  });

  it('an initial step (a deep link) is honoured only as far as canAdvance allows', () => {
    const passes = new Set([0]);
    const { result } = renderHook(() => useWizard(STEPS, (i) => passes.has(i), 3));
    // Step 1's check fails, so the wizard opens on step 1, not 3.
    expect(result.current.index).toBe(1);
    const all = renderHook(() => useWizard(STEPS, () => true, 2));
    expect(all.result.current.index).toBe(2);
    const wild = renderHook(() => useWizard(STEPS, undefined, 99));
    expect(wild.result.current.index).toBe(3);
    const none = renderHook(() => useWizard(STEPS));
    expect(none.result.current.index).toBe(0);
  });

  it('clamps the index when the step list shrinks, and stops at the last step', () => {
    let steps = STEPS;
    const { result, rerender } = renderHook(() => useWizard(steps));
    for (let i = 0; i < 5; i += 1) act(() => { result.current.next(); });
    expect(result.current.index).toBe(3);
    expect(result.current.isLast).toBe(true);
    steps = STEPS.slice(0, 2);
    rerender();
    expect(result.current.index).toBe(1);
    expect(result.current.step.id).toBe('b');
  });
});
