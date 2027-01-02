/**
 * TenantManager live regions (#4783): the tenant grid and the group sidebar
 * are not live regions — every filter keystroke would read the whole list
 * out. Only short status text is announced, politely: the selection count,
 * and how many tenants a search left or that it failed. Each region is in
 * the page before its text is: one that arrives with its text is not read
 * out (#4898, heard with NVDA).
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
    const live = screen.getByTestId('selection-status');
    expect(live).toHaveAttribute('role', 'status');
    expect(live).toBeEmptyDOMElement();
    const [first] = screen.getAllByRole('checkbox', { name: /^Select / });
    fireEvent.click(first);
    const bar = await screen.findByRole('region', { name: 'Batch operations' });
    expect(bar.getAttribute('aria-live')).toBeNull();
    expect(bar.querySelectorAll('[aria-live], [role="status"]')).toHaveLength(0);
    expect(live.textContent).toBe('Selected: 1 tenant');
    fireEvent.click(screen.getAllByRole('checkbox', { name: /^Select / })[1]);
    await waitFor(() => expect(live.textContent).toBe('Selected: 2 tenants'));
    expect(screen.getByTestId('selection-status')).toBe(live);
  });

  it('a search announces how many tenants it left', async () => {
    render(<TenantManager />);
    await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
    const live = screen.getByTestId('search-status');
    expect(live).toHaveAttribute('role', 'status');
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'no-such-tenant' } });
    await waitFor(() => expect(live.textContent).toBe('0 tenants listed'));
    expect(screen.getByTestId('search-status')).toBe(live);
  });

  it('has a page heading and one per section, to jump by (#4898)', async () => {
    render(<TenantManager />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Tenant Manager' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: /^Groups/ })).toBeInTheDocument();
  });
});
