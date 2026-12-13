/**
 * The step bars of the CI/CD Setup and Deployment wizards. Next holds each
 * step's check (cicd's canNext: no tenants / no packs; deployment's "select
 * at least one Rule Pack" warning). A step bar that jumps to any step skipped
 * those checks and reached Review with an empty selection. The bar goes back
 * only: a step after the current one is disabled and a click on it does
 * nothing (the alert-builder / routing-trace rule).
 */
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import CICDSetupWizard from '../src/interactive/tools/cicd-setup-wizard.jsx';
import DeploymentWizard from '../src/interactive/tools/deployment-wizard.jsx';

const bar = () => screen.getAllByRole('listitem').filter((el) => el.tagName === 'BUTTON');
const current = () => bar().findIndex((el) => el.getAttribute('aria-current') === 'step');

describe.each([
  ['cicd-setup-wizard', CICDSetupWizard],
  ['deployment-wizard', DeploymentWizard],
])('%s step bar', (_name, Wizard) => {
  it('cannot jump ahead of the current step', () => {
    render(<Wizard />);
    const steps = bar();
    expect(steps.length).toBeGreaterThan(2);
    expect(current()).toBe(0);
    const last = steps[steps.length - 1];
    expect(last).toBeDisabled();
    fireEvent.click(last);
    expect(current()).toBe(0);
  });

  it('can still go back to a step already passed', () => {
    render(<Wizard />);
    fireEvent.click(screen.getByRole('button', { name: /Next/ }));
    expect(current()).toBe(1);
    expect(bar()[0]).not.toBeDisabled();
    fireEvent.click(bar()[0]);
    expect(current()).toBe(0);
  });
});
