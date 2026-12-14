/**
 * English counts agree with their noun (#4828 F5): "1 tenant", "2 tenants",
 * never "tenant(s)". The repo's way is an inline `n === 1 ? … : …` beside
 * the zh text (as GroupDetailPanel's member count); these tests render the
 * two tools that still wrote "(s)" and read what a reader sees.
 */
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import MultiTenantComparison from '../src/interactive/tools/multi-tenant-comparison.jsx';
import TenantYAMLPlayground from '../src/interactive/tools/playground.jsx';

describe('multi-tenant-comparison: insight counts', () => {
  it('the sample (one tenant in maintenance, one silent) reads in the singular, with no "(s)"', () => {
    const { container } = render(<MultiTenantComparison />);
    const text = container.textContent || '';
    expect(text).not.toMatch(/\(s\)/);
    expect(text).toContain('1 tenant is in maintenance mode. Verify whether it should return to normal operations.');
    expect(text).toContain('1 tenant has silent mode on. Its alerts may be suppressed.');
  });

  it('the outlier count agrees with its noun at every threshold', () => {
    const { container } = render(<MultiTenantComparison />);
    const slider = container.querySelector('input[type="range"]') as HTMLInputElement;
    const seen = new Set<string>();
    for (const v of ['1', '1.2', '1.5', '2', '3']) {
      fireEvent.change(slider, { target: { value: v } });
      const text = container.textContent || '';
      expect(text).not.toMatch(/outlier\(s\)/);
      const m = text.match(/Found (\d+) (outliers?)\b/);
      if (!m) continue;
      seen.add(m[2]);
      expect(m[2], `Found ${m[1]} ${m[2]}`).toBe(m[1] === '1' ? 'outlier' : 'outliers');
    }
    // At least one count was shown, or this test read nothing.
    expect(seen.size).toBeGreaterThan(0);
  });
});

describe('playground: tenant and error counts', () => {
  const edit = (yaml: string) =>
    fireEvent.change(screen.getByRole('textbox', { name: /yaml/i }), { target: { value: yaml } });

  it('1 tenant / 2 tenants', () => {
    render(<TenantYAMLPlayground />);
    edit('tenants:\n  db-x:\n    mysql_connections: "80"\n');
    expect(screen.getByText('1 tenant')).toBeInTheDocument();
    edit('tenants:\n  db-x:\n    mysql_connections: "80"\n  db-y:\n    mysql_connections: "70"\n');
    expect(screen.getByText('2 tenants')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\(s\)/);
  });

  it('1 error found', () => {
    render(<TenantYAMLPlayground />);
    edit('not_tenants: {}\n');
    const status = screen.getByTestId('validation-status');
    expect(within(status).getByText(/error/).textContent).toBe('1 error found');
  });
});
