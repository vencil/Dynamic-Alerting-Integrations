/**
 * TenantManager live regions (#4783): the tenant grid and the group sidebar
 * are not live regions — every filter keystroke would read the whole list
 * out. Only short status text is announced, politely: the selection count.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('TenantManager — live regions', () => {
  it('the tenant list and the group sidebar are not live regions', async () => {
    render(<TenantManager />);
    await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
    expect(screen.getByRole('region', { name: 'Tenant list' }).getAttribute('aria-live')).toBeNull();
    expect(screen.getByRole('complementary', { name: 'Group management sidebar' }).getAttribute('aria-live')).toBeNull();
  });

  it('selecting tenants announces only the count, politely', async () => {
    render(<TenantManager />);
    await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
    const [first] = screen.getAllByRole('checkbox', { name: /^Select / });
    fireEvent.click(first);
    const bar = await screen.findByRole('region', { name: 'Batch operations' });
    expect(bar.getAttribute('aria-live')).toBeNull();
    const live = bar.querySelectorAll('[aria-live]');
    expect(live).toHaveLength(1);
    expect(live[0].getAttribute('aria-live')).toBe('polite');
    expect(live[0].textContent).toBe('Selected: 1 tenant');
    fireEvent.click(screen.getAllByRole('checkbox', { name: /^Select / })[1]);
    await waitFor(() => expect(live[0].textContent).toBe('Selected: 2 tenants'));
  });
});
