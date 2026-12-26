/**
 * TenantManager render cost and honest values (#4783 W4):
 *   - hover / focus on a card is CSS: it changes no React state, so moving
 *     the pointer across the grid commits nothing;
 *   - TenantCard is memoised and gets one toggle function for every card;
 *   - over live data, the fields tenant-api's search does not give (routing
 *     channel, metric count) read "—", not an empty value or a made-up 0.
 */
import React, { Profiler } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';
import { TenantCard } from '../src/interactive/tools/tenant-manager/components/TenantCard.jsx';
import { apiFixture } from './helpers/api-fixture';
import { wire } from './helpers/fetch-stub';

const json = (body: any, status = 200) => Promise.resolve(wire(status, body));

const SEARCH = apiFixture('SearchResponse', {
  items: [{ id: 'live-1', environment: 'production', tier: 'tier-1', domain: 'finance', owner: 'team-a' }],
  total_matched: 1,
  page_size: 500,
  next_offset: null,
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function rowValue(card: HTMLElement, label: string) {
  const labelEl = within(card).getByText(label);
  return (labelEl.nextElementSibling as HTMLElement).textContent;
}

describe('TenantManager — hover is CSS', () => {
  it('moving the pointer over and off a card, or focusing it, commits no render', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
    let commits = 0;
    render(
      <Profiler id="tm" onRender={() => { commits += 1; }}>
        <TenantManager />
      </Profiler>,
    );
    await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
    const card = screen.getAllByRole('article')[0];
    // Let the load settle (debounce, /me, /prs) before counting: quiet for
    // a real-time window is the thing measured, so this one waits on a clock.
    await new Promise((r) => setTimeout(r, 500));
    const settled = commits;
    await new Promise((r) => setTimeout(r, 100));
    expect(commits).toBe(settled);
    commits = 0;
    fireEvent.mouseEnter(card);
    fireEvent.mouseLeave(card);
    fireEvent.focus(card);
    fireEvent.blur(card);
    // fireEvent runs inside act(), so a render it causes directly has already
    // committed; the window also catches one a handler defers to a timer.
    await new Promise((r) => setTimeout(r, 20));
    expect(commits).toBe(0);
  });
});

describe('TenantCard — memoised, one toggle for all cards', () => {
  it('is a memo component and calls onToggleSelect with its own name', () => {
    expect((TenantCard as any).$$typeof).toBe(Symbol.for('react.memo'));
    const onToggleSelect = vi.fn();
    render(
      <TenantCard
        name="t-9"
        data={{ environment: 'production', tier: 'tier-1', operational_mode: 'normal', expected_exporters: [] }}
        isSelected={false}
        pendingPR={null}
        modeColors={{}}
        onToggleSelect={onToggleSelect}
      />,
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select t-9' }));
    expect(onToggleSelect).toHaveBeenCalledWith('t-9');
  });

  it('a field the source does not give reads "—"; a real 0 stays 0', () => {
    const base = { environment: 'production', tier: '', operational_mode: 'normal', expected_exporters: [] };
    const { unmount } = render(
      <TenantCard name="a" data={{ ...base, metric_count: null, routing_channel: null, owner: '', domain: '' }}
        isSelected={false} pendingPR={null} modeColors={{}} onToggleSelect={() => {}} />,
    );
    const card = screen.getByRole('article');
    expect(rowValue(card, 'Metrics')).toBe('—');
    expect(rowValue(card, 'Routing')).toBe('—');
    expect(rowValue(card, 'Owner')).toBe('—');
    expect(rowValue(card, 'Domain')).toBe('—');
    expect(rowValue(card, 'Expected exporters')).toBe('—');
    unmount();
    render(
      <TenantCard name="b" data={{ ...base, metric_count: 0, routing_channel: 'slack:#x' }}
        isSelected={false} pendingPR={null} modeColors={{}} onToggleSelect={() => {}} />,
    );
    const card2 = screen.getByRole('article');
    expect(rowValue(card2, 'Metrics')).toBe('0');
    expect(rowValue(card2, 'Routing')).toBe('slack:#x');
  });
});

describe('TenantManager — live data draws no row for what the API never gives', () => {
  it('no routing row, no metric-count row', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      const u = String(url);
      if (u.startsWith('/api/v1/tenants/search')) return json(SEARCH);
      if (u === '/api/v1/groups') return json([]);
      return Promise.reject(new Error('offline test'));
    }));
    render(<TenantManager />);
    const card = await screen.findByRole('article', { name: /Tenant: live-1/ });
    expect(within(card).queryByText('Metrics')).toBeNull();
    expect(within(card).queryByText('Routing')).toBeNull();
    expect(rowValue(card, 'Owner')).toBe('team-a');
  });
});
