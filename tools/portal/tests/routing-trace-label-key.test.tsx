/**
 * Routing Trace's label-key fields use the same rule as Alert Builder
 * (_common/validation/prom-identifiers.js). Before, routing.js exported an
 * isValidLabelKey that only its unit test called: the page accepted `Team`
 * or `my-key` without a word while Alert Builder warned on both.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import RoutingTrace from '../src/interactive/tools/routing-trace.jsx';
import * as shared from '../src/interactive/tools/_common/validation/prom-identifiers.js';
import * as routing from '../src/interactive/tools/routing-trace/routing.js';
import * as builder from '../src/interactive/tools/alert-builder/builder.js';

const WARN = 'routing-trace-alert-label-warning';

describe('routing-trace label key', () => {
  beforeEach(() => { (window as any).__t = (_zh: string, en: string) => en; });

  it('warns on a key outside the convention and clears once it is fixed', () => {
    render(<RoutingTrace />);
    fireEvent.click(screen.getByText(/Add Label/));
    const keys = screen.getAllByPlaceholderText('key');
    const input = keys[keys.length - 1];
    expect(screen.queryByTestId(WARN)).toBeNull();

    fireEvent.change(input, { target: { value: 'Team' } });
    expect(screen.getByTestId(WARN)).toBeTruthy();
    expect(screen.getByDisplayValue('Team')).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(screen.getByDisplayValue('Team'), { target: { value: 'team' } });
    expect(screen.queryByTestId(WARN)).toBeNull();
    expect(screen.getByDisplayValue('team')).toHaveAttribute('aria-invalid', 'false');
  });

  it('both wizards use the one shared validator', () => {
    expect(routing.isValidLabelKey).toBe(shared.isValidLabelKey);
    expect(builder.isValidLabelKey).toBe(shared.isValidLabelKey);
    expect(routing.isValidAlertName).toBe(shared.isValidAlertName);
    expect(builder.isValidAlertName).toBe(shared.isValidAlertName);
  });
});
