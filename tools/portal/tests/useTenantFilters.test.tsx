/**
 * useTenantFilters: every filter of the tenant list is in one reducer and in
 * the URL — not only `q` — so a link or a reload shows the same list (#4783).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderHook, act, render, screen, waitFor, fireEvent } from '@testing-library/react';
import { useTenantFilters } from '../src/interactive/tools/tenant-manager/hooks/useTenantFilters.js';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';

function setURL(search: string) {
  window.history.replaceState(null, '', window.location.pathname + search);
}
const params = () => new URLSearchParams(window.location.search);

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('useTenantFilters', () => {
  it('reads every filter from the URL on mount', () => {
    setURL('?q=db&environment=staging&tier=tier-2&operational_mode=silent&domain=fin&expected_exporters=redis&group=g1');
    const { result } = renderHook(() => useTenantFilters());
    expect(result.current.filters).toEqual({
      q: 'db', environment: 'staging', tier: 'tier-2', operational_mode: 'silent',
      domain: 'fin', expected_exporters: 'redis', group: 'g1',
    });
    expect(result.current.debouncedQ).toBe('db');
  });

  it('writes a metadata filter or the group to the URL at once, and removes a cleared one', () => {
    const { result } = renderHook(() => useTenantFilters());
    act(() => { result.current.setFilter('tier', 'tier-1'); });
    act(() => { result.current.setFilter('group', 'g1'); });
    expect(params().get('tier')).toBe('tier-1');
    expect(params().get('group')).toBe('g1');
    act(() => { result.current.setFilter('tier', ''); });
    expect(params().has('tier')).toBe(false);
  });

  it('writes q only once typing stops (debounced)', () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useTenantFilters());
    act(() => { result.current.setFilter('q', 'mar'); });
    expect(params().has('q')).toBe(false);
    act(() => { vi.advanceTimersByTime(300); });
    expect(params().get('q')).toBe('mar');
    expect(result.current.debouncedQ).toBe('mar');
  });

  it('keeps other query parameters of the page', () => {
    setURL('?component=tenant-manager');
    const { result } = renderHook(() => useTenantFilters());
    act(() => { result.current.setFilter('domain', 'fin'); });
    expect(params().get('component')).toBe('tenant-manager');
    expect(params().get('domain')).toBe('fin');
  });

  it('a saved view sets its keys, clears the rest, and leaves the group', () => {
    setURL('?tier=tier-1&domain=fin&group=g1');
    const { result } = renderHook(() => useTenantFilters());
    act(() => { result.current.applyView({ environment: 'production' }); });
    expect(result.current.filters).toMatchObject({ environment: 'production', tier: '', domain: '', group: 'g1' });
    expect(result.current.viewFilters).not.toHaveProperty('group');
  });

  it('clearFilters clears search and metadata filters, not the group', () => {
    setURL('?tier=tier-1&q=x&group=g1');
    const { result } = renderHook(() => useTenantFilters());
    act(() => { result.current.clearFilters(); });
    expect(result.current.filters).toMatchObject({ q: '', tier: '', group: 'g1' });
  });

  it('a setter given a function updates from the current value', () => {
    setURL('?group=g1');
    const { result } = renderHook(() => useTenantFilters());
    act(() => { result.current.setFilter('group', (prev: string) => (prev === 'g1' ? '' : prev)); });
    expect(result.current.filters.group).toBe('');
  });
});

describe('TenantManager — filters in the URL', () => {
  it('a link with filters opens the list filtered, and a change goes back into the URL', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
    setURL('?environment=staging');
    render(<TenantManager />);
    await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
    const env = document.getElementById('filter-env') as HTMLSelectElement;
    expect(env.value).toBe('staging');
    expect(screen.getByText('Environment: staging')).toBeInTheDocument();
    fireEvent.change(document.getElementById('filter-tier') as HTMLSelectElement, { target: { value: 'tier-3' } });
    await waitFor(() => expect(params().get('tier')).toBe('tier-3'));
    expect(params().get('environment')).toBe('staging');
  });
});
