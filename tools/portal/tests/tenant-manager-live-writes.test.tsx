/**
 * TenantManager over live tenant-api data: group writes, later searches,
 * the /me and /prs answers, and the notification toast (#4783).
 *
 *   - a group write changes the list only once tenant-api has confirmed
 *     it; a refused or unsent write leaves the list as it was;
 *   - creating needs selected tenants (PUT refuses an empty group) and an
 *     id not already listed (tenant-api refuses a taken id, #4839);
 *   - every page of the search is read (next_offset), a later search that
 *     fails keeps the live, writable page, an older search's answer never
 *     overwrites a newer one, and groups are read once;
 *   - /me answering neither 200 nor 401/403 says so; /prs 404 stops polling;
 *   - deleting asks first (ConfirmDialog), and Undo re-creates the group
 *     with the same content through PUT; a failed undo says so;
 *   - an error toast stays until dismissed;
 *   - a rename or delete sends the group's source_hash as X-DA-Base-Hash,
 *     and a 409 CONFLICT naming current_source_hash asks, over what
 *     differs, whether to apply the change to the current version (#4828);
 *   - members change one at a time through PUT / DELETE
 *     /api/v1/groups/{id}/members/{tenant}; Undo is the reverse (#4839).
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, waitFor, within, fireEvent, act } from '@testing-library/react';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';

const ME = apiFixture('MeResponse', {
  email: 'alice@example.com',
  user: 'alice',
  groups: ['production-dba'],
  accessible_tenants: [],
  accessible_environments: ['*'],
  accessible_domains: ['*'],
  permissions: { 'production-dba': ['read', 'write'] },
});

function search(ids: string[], nextOffset: number | null = null, total?: number) {
  return apiFixture('SearchResponse', {
    items: ids.map((id) => ({ id, environment: 'production' })),
    total_matched: total ?? ids.length,
    page_size: 500,
    next_offset: nextOffset,
  });
}

const EXISTING_GROUPS = apiFixture('GroupResponse[]', [
  { id: 'existing', label: 'Existing', description: '', members: ['t-1'] },
]);

type Route = (url: string, opts?: any) => Promise<any> | undefined;

const json = (body: any, status = 200) =>
  Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(),
    json: () => Promise.resolve(body),
  } as any);

/** fetch stub: /me 200, search → `searchBody`, GET /groups → EXISTING_GROUPS;
 *  `extra` answers first when it returns a promise. */
function stubLive(extra: Route = () => undefined, searchBody: any = search(['t-1', 't-2'])) {
  const fetchMock = vi.fn((url: string, opts?: any) => {
    const u = String(url);
    const special = extra(u, opts);
    if (special) return special;
    if (u.includes('/api/v1/me')) return json(ME);
    if (u.startsWith('/api/v1/tenants/search')) return json(searchBody);
    if (u === '/api/v1/groups') return json(EXISTING_GROUPS);
    return Promise.reject(new Error('offline test'));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

async function renderLive() {
  renderInShell(<TenantManager />);
  await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
  const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
  await waitFor(() => expect(within(sidebar).getByRole('button', { name: 'Create new group' })).toBeInTheDocument());
  return sidebar;
}

function openCreateForm(sidebar: HTMLElement, id: string, label = 'New group') {
  fireEvent.click(within(sidebar).getByRole('button', { name: 'Create new group' }));
  fireEvent.change(within(sidebar).getByLabelText('Group ID'), { target: { value: id } });
  fireEvent.change(within(sidebar).getByLabelText('Display Label'), { target: { value: label } });
}

const putCalls = (fetchMock: any) =>
  fetchMock.mock.calls.filter(([, opts]: any[]) => opts && opts.method === 'PUT');

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('TenantManager — group create waits for tenant-api', () => {
  it('no tenant selected → Create Group is disabled and says why; nothing is sent', async () => {
    const fetchMock = stubLive();
    const sidebar = await renderLive();
    openCreateForm(sidebar, 'empty-group');
    expect(within(sidebar).getByTestId('new-group-no-members')).toBeInTheDocument();
    const create = within(sidebar).getByRole('button', { name: 'Create Group' });
    expect(create).toBeDisabled();
    fireEvent.click(create);
    expect(putCalls(fetchMock)).toEqual([]);
  });

  it('an id already listed is refused before any PUT', async () => {
    const fetchMock = stubLive();
    const sidebar = await renderLive();
    await within(sidebar).findByRole('button', { name: /Select group: Existing/ });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select t-2' }));
    openCreateForm(sidebar, 'existing', 'Overwritten');
    expect(within(sidebar).getByTestId('new-group-id-taken')).toBeInTheDocument();
    const create = within(sidebar).getByRole('button', { name: 'Create Group' });
    expect(create).toBeDisabled();
    fireEvent.click(create);
    expect(putCalls(fetchMock)).toEqual([]);
    // the stored group keeps its label
    expect(within(sidebar).getByRole('button', { name: /Select group: Existing/ })).toBeInTheDocument();
  });

  it('the group appears only after the PUT answers 200, with the selected members', async () => {
    let answer: (v: any) => void = () => {};
    const fetchMock = stubLive((u, opts) =>
      u === '/api/v1/groups/new-group' && opts?.method === 'PUT'
        ? new Promise((resolve) => { answer = resolve; })
        : undefined);
    const sidebar = await renderLive();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select t-1' }));
    openCreateForm(sidebar, 'new-group', 'Fresh');
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Create Group' }));
    await waitFor(() => expect(putCalls(fetchMock)).toHaveLength(1));
    expect(JSON.parse(putCalls(fetchMock)[0][1].body).members).toEqual(['t-1']);
    // not yet confirmed → not listed
    expect(within(sidebar).queryByRole('button', { name: /Select group: Fresh/ })).toBeNull();
    await act(async () => { answer({ ok: true, status: 200, headers: new Headers(), json: () => Promise.resolve({}) }); });
    expect(await within(sidebar).findByRole('button', { name: /Select group: Fresh/ })).toBeInTheDocument();
  });

  it('a network error on the PUT is an error, not a local-only success: no group, the form stays filled in', async () => {
    stubLive((u, opts) =>
      u.startsWith('/api/v1/groups/') && opts?.method === 'PUT' ? Promise.reject(new TypeError('Failed to fetch')) : undefined);
    const sidebar = await renderLive();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select t-1' }));
    openCreateForm(sidebar, 'unsent', 'Unsent');
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Create Group' }));
    expect(await screen.findByText(/Could not reach tenant-api; the change was not sent/)).toBeInTheDocument();
    expect(within(sidebar).queryByRole('button', { name: /Select group: Unsent/ })).toBeNull();
    expect((within(sidebar).getByLabelText('Group ID') as HTMLInputElement).value).toBe('unsent');
  });
});

describe('TenantManager — group delete waits for tenant-api', () => {
  it('a network error on the DELETE keeps the group listed and says the change was not sent', async () => {
    stubLive((u, opts) =>
      u === '/api/v1/groups/existing' && opts?.method === 'DELETE' ? Promise.reject(new TypeError('Failed to fetch')) : undefined);
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Existing/ }));
    await answerConfirm('Delete group');
    expect(await screen.findByText(/the change was not sent/)).toBeInTheDocument();
    expect(screen.queryByTestId('undo-toast')).toBeNull();
    expect(within(sidebar).getByRole('button', { name: /Select group: Existing/ })).toBeInTheDocument();
  });

  it('asks first: Cancel sends nothing and keeps the group', async () => {
    const fetchMock = stubLive();
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Existing/ }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Delete group "Existing"?');
    expect(dialog).toHaveTextContent('The group has 1 member. Only the group is deleted');
    expect(within(dialog).getByTestId('confirm-consequence')).toHaveTextContent(/at once.*undo for 10 seconds/);
    await answerConfirm('Cancel');
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(fetchMock.mock.calls.some(([, o]: any[]) => o && o.method === 'DELETE')).toBe(false);
    expect(within(sidebar).getByRole('button', { name: /Select group: Existing/ })).toBeInTheDocument();
  });

  it('a 200 DELETE removes the group and offers Undo', async () => {
    stubLive((u, opts) =>
      u === '/api/v1/groups/existing' && opts?.method === 'DELETE' ? json({}) : undefined);
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Existing/ }));
    await answerConfirm('Delete group');
    await waitFor(() => expect(within(sidebar).queryByRole('button', { name: /Select group: Existing/ })).toBeNull());
    expect(screen.getByTestId('undo-toast')).toHaveTextContent('Group "Existing" deleted.');
  });

  it('Undo re-creates the group with the same content (PUT), and it is listed again', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups/existing' && opts?.method === 'DELETE') return json({});
      if (u === '/api/v1/groups/existing' && opts?.method === 'PUT') return json({});
      return undefined;
    });
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Existing/ }));
    await answerConfirm('Delete group');
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(await within(sidebar).findByRole('button', { name: /Select group: Existing/ })).toBeInTheDocument();
    expect(JSON.parse(putCalls(fetchMock)[0][1].body)).toEqual({ label: 'Existing', description: '', members: ['t-1'] });
    expect(screen.getByTestId('undo-toast')).toHaveTextContent('Group "Existing" restored.');
  });

  it("the sidebar's ✕ delete button is named for its group and at least 24×24 px", async () => {
    stubLive(() => undefined);
    const sidebar = await renderLive();
    const del = await within(sidebar).findByRole('button', { name: 'Delete group: Existing' });
    expect(del.textContent).toBe('✕');
    // --da-space-6 is 24px (design-tokens.css).
    expect(del.style.minWidth).toBe('var(--da-space-6)');
    expect(del.style.minHeight).toBe('var(--da-space-6)');
  });

  it('a failed Undo says the group stays deleted, and does not list it', async () => {
    stubLive((u, opts) => {
      if (u === '/api/v1/groups/existing' && opts?.method === 'DELETE') return json({});
      if (u === '/api/v1/groups/existing' && opts?.method === 'PUT') return Promise.reject(new TypeError('Failed to fetch'));
      return undefined;
    });
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Existing/ }));
    await answerConfirm('Delete group');
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    // The failed toast is a new alert element (outside the polite region).
    const failed = await screen.findByRole('alert');
    expect(failed).toHaveAttribute('data-phase', 'failed');
    expect(failed).toHaveTextContent(/could not be restored, so it stays deleted.*Could not reach tenant-api/);
    expect(within(sidebar).queryByRole('button', { name: /Select group: Existing/ })).toBeNull();
  });
});

describe('TenantManager — search over live data', () => {
  it('reads every page, following next_offset', async () => {
    const fetchMock = stubLive((u) => {
      if (!u.startsWith('/api/v1/tenants/search')) return undefined;
      return u.includes('offset=500') ? json(search(['t-page-2'], null, 2)) : json(search(['t-page-1'], 500, 2));
    });
    render(<TenantManager />);
    expect(await screen.findByText('t-page-2')).toBeInTheDocument();
    expect(screen.getByText('t-page-1')).toBeInTheDocument();
    const searches = fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.startsWith('/api/v1/tenants/search'));
    expect(searches).toEqual([
      '/api/v1/tenants/search?page_size=500',
      '/api/v1/tenants/search?page_size=500&offset=500',
    ]);
  });

  it('a later search that fails keeps the live, writable list and says the search failed', async () => {
    stubLive((u) => (u.includes('q=boom') ? json({ error: 'internal' }, 500) : undefined));
    const sidebar = await renderLive();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'boom' } });
    expect(await screen.findByTestId('search-error-notice', {}, { timeout: 3000 })).toHaveTextContent(/HTTP 500/);
    expect(screen.getByTestId('capability-banner')).toHaveAttribute('data-mode', 'live');
    expect(screen.getAllByText('t-1').length).toBeGreaterThan(0);
    expect(within(sidebar).getByRole('button', { name: 'Create new group' })).toBeInTheDocument();
  });

  it('reads /api/v1/groups once, not on every search', async () => {
    const fetchMock = stubLive((u) => (u.includes('q=t-1') ? json(search(['t-1'])) : undefined));
    await renderLive();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 't-1' } });
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('q=t-1'))).toBe(true), { timeout: 3000 });
    await waitFor(() => expect(screen.queryByText('t-2')).toBeNull());
    expect(fetchMock.mock.calls.filter(([u]) => String(u) === '/api/v1/groups')).toHaveLength(1);
  });

  it("an older search's late answer does not overwrite the newer one", async () => {
    let answerOld: (v: any) => void = () => {};
    stubLive((u) => {
      if (u.includes('q=old')) return new Promise((resolve) => { answerOld = resolve; });
      if (u.includes('q=new')) return json(search(['t-new']));
      return undefined;
    });
    await renderLive();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'old' } });
    await waitFor(() => expect(answerOld).not.toBe(undefined), { timeout: 3000 });
    await new Promise((r) => setTimeout(r, 400)); // the q=old request is in flight
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'new' } });
    expect(await screen.findByText('t-new', {}, { timeout: 3000 })).toBeInTheDocument();
    await act(async () => {
      answerOld({ ok: true, status: 200, headers: new Headers(), json: () => Promise.resolve(search(['t-old'])) });
    });
    expect(screen.queryByText('t-old')).toBeNull();
    expect(screen.getByText('t-new')).toBeInTheDocument();
  });

  it('a search aborted while it waits out a 429 does not leave the "retrying" notice up', async () => {
    stubLive((u) => {
      if (u.includes('q=old')) {
        return Promise.resolve({
          ok: false, status: 429, headers: new Headers({ 'Retry-After': '2' }),
          json: () => Promise.resolve({ error: 'rate limited' }),
        } as any);
      }
      if (u.includes('q=new')) return json(search(['t-new']));
      return undefined;
    });
    await renderLive();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'old' } });
    expect(await screen.findByText(/retrying in 2s/, {}, { timeout: 3000 })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'new' } });
    expect(await screen.findByText('t-new', {}, { timeout: 3000 })).toBeInTheDocument();
    // The aborted run's wait ends ~2 s after the 429: the notice goes with it.
    await waitFor(() => expect(screen.queryByText(/retrying in 2s/)).toBeNull(), { timeout: 4000 });
  });
});

describe('TenantManager — /me and /prs answers', () => {
  it('/me answering 500 says identity could not be checked, and nothing is writable', async () => {
    stubLive((u) => (u.includes('/api/v1/me') ? json({ error: 'boom' }, 500) : undefined));
    renderInShell(<TenantManager />);
    const notice = await screen.findByTestId('capability-banner');
    expect(notice).toHaveAttribute('data-mode', 'readonly');
    expect(notice).toHaveTextContent(/HTTP 500/);
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    expect(within(sidebar).queryByRole('button', { name: 'Create new group' })).toBeNull();
  });

  it('/prs answering 404 (direct-write mode) stops the polling', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = stubLive((u) => (u.includes('/api/v1/prs') ? json({ error: 'not found' }, 404) : undefined));
    await renderLive();
    await act(async () => { vi.advanceTimersByTime(30000 * 3); });
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/v1/prs'))).toHaveLength(1);
  });

  it('/prs is not polled while the tab is hidden', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = stubLive((u) => (u.includes('/api/v1/prs') ? json({ pending_prs: [], count: 0 }) : undefined));
    await renderLive();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    await act(async () => { vi.advanceTimersByTime(30000 * 3); });
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/v1/prs'))).toHaveLength(1);
    hidden.mockReturnValue(false);
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/v1/prs'))).toHaveLength(2);
  });
});

describe('TenantManager — notification toast', () => {
  it('an error toast stays until it is dismissed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    stubLive((u, opts) =>
      u === '/api/v1/groups/existing' && opts?.method === 'DELETE' ? json({ error: 'nope', code: 'FORBIDDEN' }, 403) : undefined);
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Existing/ }));
    await answerConfirm('Delete group');
    const toast = await screen.findByRole('alert');
    await act(async () => { vi.advanceTimersByTime(20000); });
    expect(screen.getByRole('alert')).toBe(toast);
    fireEvent.click(within(toast).getByRole('button', { name: 'Dismiss notification' }));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it("a success toast leaves after its time, and an earlier toast's timer does not clear a later one", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    stubLive((u, opts) =>
      (u.startsWith('/api/v1/groups/') && opts?.method === 'PUT' ? json({}) : undefined));
    const sidebar = await renderLive();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select t-1' }));
    openCreateForm(sidebar, 'earlier', 'Earlier');
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Create Group' }));
    expect(await screen.findByText('Group created successfully.')).toBeInTheDocument();
    await act(async () => { vi.advanceTimersByTime(4000); });
    openCreateForm(sidebar, 'later', 'Later');
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Create Group' }));
    await within(sidebar).findByRole('button', { name: /Select group: Later/ });
    expect(screen.getByText('Group created successfully.')).toBeInTheDocument();
    // 6.5 s after the first toast: its timer is gone, the second toast stays
    await act(async () => { vi.advanceTimersByTime(2500); });
    expect(screen.getByText('Group created successfully.')).toBeInTheDocument();
    // and leaves once its own time is up
    await act(async () => { vi.advanceTimersByTime(4000); });
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('TenantManager — group rename and members', () => {
  const TWO = apiFixture('GroupResponse[]', [
    { id: 'pair', label: 'Pair', description: 'kept', members: ['t-1', 't-2'] },
  ]);

  // #4839: members change one at a time — PUT / DELETE
  // /api/v1/groups/{id}/members/{tenant} — each answering the group.
  const memberRoute = /^\/api\/v1\/groups\/([^/]+)\/members\/([^/]+)$/;

  function stubGroups(groups: any, put: (body: any) => Promise<any> = () => json({})) {
    return stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(groups);
      const m = memberRoute.exec(u);
      if (m) {
        const g = groups.find((x: any) => x.id === m[1]);
        const tenant = decodeURIComponent(m[2]);
        const members = opts?.method === 'DELETE'
          ? g.members.filter((x: string) => x !== tenant)
          : (g.members.includes(tenant) ? g.members : [...g.members, tenant]);
        return json(apiFixture('GroupResponse', { ...g, members }));
      }
      // a rename reads the group as tenant-api has it first
      if (u.startsWith('/api/v1/groups/') && !opts?.method) {
        const g = groups.find((x: any) => `/api/v1/groups/${x.id}` === u);
        return g ? json(g) : json(apiFixture('ErrorResponse', { error: 'not found', code: 'NOT_FOUND' }), 404);
      }
      if (u.startsWith('/api/v1/groups/') && opts?.method === 'PUT') return put(JSON.parse(opts.body));
      return undefined;
    }, search(['t-1', 't-2', 't-3']));
  }

  const calls = (fetchMock: any, method: string) =>
    fetchMock.mock.calls.filter(([, o]: any[]) => o && o.method === method);

  async function openGroup(sidebar: HTMLElement, label: string) {
    fireEvent.click(await within(sidebar).findByRole('button', { name: new RegExp(`Select group: ${label}`) }));
    return screen.findByTestId('group-detail');
  }

  async function rename(panel: HTMLElement, label: string) {
    fireEvent.click(within(panel).getByTestId('group-rename'));
    fireEvent.change(within(panel).getByTestId('group-rename-input'), { target: { value: label } });
    fireEvent.click(within(panel).getByTestId('group-rename-save'));
  }

  it('Rename sends label, description and filters — never members — and the sidebar shows it', async () => {
    const fetchMock = stubGroups(TWO);
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    await rename(panel, 'Pair v2');
    expect(await within(sidebar).findByRole('button', { name: /Select group: Pair v2/ })).toBeInTheDocument();
    const [url, opts] = putCalls(fetchMock)[0];
    expect(url).toBe('/api/v1/groups/pair');
    expect(JSON.parse(opts.body)).toEqual({ label: 'Pair v2', description: 'kept' });
  });

  it("a rename keeps the group's filters and goes on the group as tenant-api has it now", async () => {
    const LISTED = apiFixture('GroupResponse[]', [
      { id: 'pair', label: 'Pair', description: 'kept', filters: { environment: 'production' }, members: ['t-1', 't-2'] },
    ]);
    // since the page loaded, someone else added t-9 and changed the description
    const NOW = apiFixture('GroupResponse', {
      id: 'pair', label: 'Pair', description: 'theirs', filters: { environment: 'production' }, members: ['t-1', 't-2', 't-9'],
    });
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(NOW);
      if (u === '/api/v1/groups/pair' && opts?.method === 'PUT') return json({});
      return undefined;
    }, search(['t-1', 't-2', 't-3']));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    await rename(panel, 'Pair v2');
    await waitFor(() => expect(putCalls(fetchMock)).toHaveLength(1));
    expect(JSON.parse(putCalls(fetchMock)[0][1].body)).toEqual({
      label: 'Pair v2', description: 'theirs', filters: { environment: 'production' },
    });
    expect(await within(panel).findByTestId('group-member-t-9')).toBeInTheDocument();
  });

  it('when the group cannot be read (500), a rename sends nothing and the page says why', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(TWO);
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(apiFixture('ErrorResponse', { error: 'boom', code: 'INTERNAL' }), 500);
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    await rename(panel, 'Other');
    expect(await screen.findByText(/Could not read the group as it is now, so nothing was sent/)).toBeInTheDocument();
    expect(putCalls(fetchMock)).toHaveLength(0);
  });

  it('a rename of a group tenant-api no longer has sends nothing and says so', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(TWO);
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(apiFixture('ErrorResponse', { error: 'not found', code: 'NOT_FOUND' }), 404);
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    await rename(panel, 'Other');
    expect(await screen.findByText('The group no longer exists; reload the page.')).toBeInTheDocument();
    expect(putCalls(fetchMock)).toHaveLength(0);
  });

  it('Rename puts focus in the field, and Cancel puts it back on Rename', async () => {
    stubGroups(TWO);
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    fireEvent.click(within(panel).getByTestId('group-rename'));
    expect(within(panel).getByTestId('group-rename-input')).toHaveFocus();
    fireEvent.click(within(panel).getByRole('button', { name: 'Cancel' }));
    expect(within(panel).getByTestId('group-rename')).toHaveFocus();
  });

  it('a refused rename keeps the old label and the form open', async () => {
    stubGroups(TWO, () => json(apiFixture('ErrorResponse', { error: 'nope', code: 'FORBIDDEN' }), 403));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    await rename(panel, 'Other');
    await waitFor(() => expect(within(panel).getByTestId('group-rename-save')).toBeEnabled());
    expect(within(panel).getByTestId('group-rename-form')).toBeInTheDocument();
    expect(within(sidebar).getByRole('button', { name: /Select group: Pair/ })).toHaveAccessibleName(/Pair$/);
  });

  it('the panel counts members in words that agree with the number, and names its delete button in sentence case', async () => {
    stubLive((u, opts) => (u === '/api/v1/groups' && !opts?.method ? json(TWO) : undefined), search(['t-1', 't-2', 't-3', 't-4']));
    const sidebar = await renderLive();
    fireEvent.click(await screen.findByLabelText('Select t-3'));
    fireEvent.click(screen.getByLabelText('Select t-4'));
    const panel = await openGroup(sidebar, 'Pair');
    expect(within(panel).getByText('2 members')).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Delete group' })).toBeInTheDocument();
    expect(within(panel).getByTestId('group-add-selected')).toHaveTextContent(/^Add 2 selected tenants$/);
  });

  it('Add selected tenants: one PUT of the member route per tenant not in the group, no body', async () => {
    const fetchMock = stubGroups(TWO);
    const sidebar = await renderLive();
    fireEvent.click(await screen.findByLabelText('Select t-3'));
    fireEvent.click(screen.getByLabelText('Select t-1'));
    const panel = await openGroup(sidebar, 'Pair');
    const add = within(panel).getByTestId('group-add-selected');
    expect(add).toHaveTextContent(/^Add 1 selected tenant$/);
    fireEvent.click(add);
    expect(await within(panel).findByTestId('group-member-t-3')).toBeInTheDocument();
    expect(putCalls(fetchMock).map(([u, o]: any[]) => [u, o.body])).toEqual([['/api/v1/groups/pair/members/t-3', undefined]]);
    // no read first, no whole-group write
    expect(fetchMock.mock.calls.some(([u, o]: any[]) => u === '/api/v1/groups/pair' && (!o || !o.method || o.method === 'PUT'))).toBe(false);
    expect(await screen.findByText(/Added 1 tenant\./)).toBeInTheDocument();
  });

  it('with nothing new selected, Add is off and says how to select', async () => {
    stubGroups(TWO);
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    expect(within(panel).getByTestId('group-add-selected')).toBeDisabled();
    expect(within(panel).getByText(/Switch to All Tenants/)).toBeInTheDocument();
  });

  it('Remove a member is a DELETE of its member route, and Undo is the reverse PUT', async () => {
    const fetchMock = stubGroups(TWO);
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove from group: t-2' }));
    await waitFor(() => expect(within(panel).queryByTestId('group-member-t-2')).toBeNull());
    expect(calls(fetchMock, 'DELETE').map(([u, o]: any[]) => [u, o.body])).toEqual([['/api/v1/groups/pair/members/t-2', undefined]]);
    expect(putCalls(fetchMock)).toHaveLength(0);
    const toast = await screen.findByTestId('undo-toast');
    expect(toast).toHaveTextContent('Removed t-2 from "Pair".');
    fireEvent.click(within(toast).getByRole('button', { name: 'Undo' }));
    expect(await within(panel).findByTestId('group-member-t-2')).toBeInTheDocument();
    expect(putCalls(fetchMock).map(([u, o]: any[]) => [u, o.body])).toEqual([['/api/v1/groups/pair/members/t-2', undefined]]);
  });

  it('a refused member removal keeps the member listed and offers no Undo', async () => {
    stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(TWO);
      if (u === '/api/v1/groups/pair/members/t-2' && opts?.method === 'DELETE') {
        return json(apiFixture('ErrorResponse', { error: 'insufficient permission', code: 'FORBIDDEN' }), 403);
      }
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove from group: t-2' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(within(panel).getByTestId('group-member-t-2')).toBeInTheDocument();
    expect(screen.queryByTestId('undo-toast')).toBeNull();
  });

  // #4839 review: the members shown are only those the caller can read, so
  // one shown member need not be the last — tenant-api judges that.
  it('the only member shown still has Remove; tenant-api refusing the last member keeps it and offers no Undo', async () => {
    stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(EXISTING_GROUPS);
      if (u === '/api/v1/groups/existing/members/t-1' && opts?.method === 'DELETE') {
        return json(apiFixture('ErrorResponse', {
          error: "the tenant is the group's only member and a group keeps at least one; delete the group with DELETE /api/v1/groups/{id} instead",
          code: 'GROUP_LAST_MEMBER',
        }), 409);
      }
      return undefined;
    }, search(['t-1']));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Existing');
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove from group: t-1' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(within(panel).getByTestId('group-member-t-1')).toBeInTheDocument();
    expect(screen.queryByTestId('undo-toast')).toBeNull();
  });

  it('an add refused part-way keeps the refusal on screen, not a success notice; the ones added are listed', async () => {
    const ONE = apiFixture('GroupResponse[]', [{ id: 'pair', label: 'Pair', description: 'kept', members: ['t-1'] }]);
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(ONE);
      if (u === '/api/v1/groups/pair/members/t-2' && opts?.method === 'PUT') {
        return json(apiFixture('GroupResponse', { id: 'pair', label: 'Pair', description: 'kept', members: ['t-1', 't-2'] }));
      }
      if (u === '/api/v1/groups/pair/members/t-3' && opts?.method === 'PUT') {
        return json(apiFixture('ErrorResponse', { error: 'insufficient permission', code: 'FORBIDDEN' }), 403);
      }
      return undefined;
    }, search(['t-1', 't-2', 't-3']));
    const sidebar = await renderLive();
    fireEvent.click(await screen.findByLabelText('Select t-2'));
    fireEvent.click(screen.getByLabelText('Select t-3'));
    const panel = await openGroup(sidebar, 'Pair');
    fireEvent.click(within(panel).getByTestId('group-add-selected'));
    expect(await within(panel).findByTestId('group-member-t-2')).toBeInTheDocument();
    await waitFor(() => expect(putCalls(fetchMock)).toHaveLength(2));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText(/Added 1 tenant\./)).toBeNull();
    expect(within(panel).queryByTestId('group-member-t-3')).toBeNull();
  });

  it('a member change confirmed while a rename is out is not reverted by the rename', async () => {
    // tenant-api's group, changed by the member routes as they answer
    let members = ['t-1', 't-2'];
    const group = () => ({ id: 'pair', label: 'Pair', description: 'kept', members: [...members] });
    let answerRename: (r: any) => void = () => {};
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(apiFixture('GroupResponse[]', [group()]));
      if (u === '/api/v1/groups/pair/members/t-2') {
        members = opts?.method === 'DELETE' ? members.filter((m) => m !== 't-2') : [...members, 't-2'];
        return json(apiFixture('GroupResponse', group()));
      }
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(apiFixture('GroupResponse', group()));
      if (u === '/api/v1/groups/pair' && opts?.method === 'PUT') {
        return new Promise((resolve) => { answerRename = resolve; });
      }
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    const panel = await openGroup(sidebar, 'Pair');
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove from group: t-2' }));
    await waitFor(() => expect(within(panel).queryByTestId('group-member-t-2')).toBeNull());
    const toast = await screen.findByTestId('undo-toast');
    // the rename reads the group (t-1 alone) and its PUT is still out …
    await rename(panel, 'Pair v2');
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]: any[]) => u === '/api/v1/groups/pair' && o?.method === 'PUT')).toBe(true));
    // … when Undo puts t-2 back
    fireEvent.click(within(toast).getByRole('button', { name: 'Undo' }));
    expect(await within(panel).findByTestId('group-member-t-2')).toBeInTheDocument();
    await act(async () => { answerRename(await json({})); });
    expect(await within(sidebar).findByRole('button', { name: /Select group: Pair v2/ })).toBeInTheDocument();
    expect(within(panel).getByTestId('group-member-t-2')).toBeInTheDocument();
  });
});

// #4828 (owner ruling D6): a rename and a delete carry the group's
// source_hash as X-DA-Base-Hash, and a 409 CONFLICT naming
// current_source_hash opens the conflict choice (apply mine to the current
// version / keep the current). #4839: the hash covers label, description and
// filters only, so the dialog names those.
describe('TenantManager — group base hash (X-DA-Base-Hash)', () => {
  const H1 = '1111111111111111';
  const H2 = '2222222222222222';
  const H3 = '3333333333333333';
  const LISTED = apiFixture('GroupResponse[]', [
    { id: 'pair', label: 'Pair', description: 'kept', filters: { environment: 'production' }, members: ['t-1', 't-2'], source_hash: H1 },
  ]);
  const AT_H1 = apiFixture('GroupResponse', {
    id: 'pair', label: 'Pair', description: 'kept', filters: { environment: 'production' }, members: ['t-1', 't-2'], source_hash: H1,
  });
  // someone else renamed it (and added t-9) after our GET
  const AT_H2 = apiFixture('GroupResponse', {
    id: 'pair', label: 'Pair (theirs)', description: 'kept', filters: { environment: 'production' }, members: ['t-1', 't-2', 't-9'], source_hash: H2,
  });
  const CONFLICT = (current: string) => json(apiFixture('ErrorResponse', {
    error: 'the group was updated by someone else; refresh and retry', code: 'CONFLICT', current_source_hash: current,
  }), 409);

  const baseHashOf = (opts: any) => (opts && opts.headers ? opts.headers['X-DA-Base-Hash'] : undefined);
  const writes = (fetchMock: any, method: string) =>
    fetchMock.mock.calls.filter(([, o]: any[]) => o && o.method === method);

  async function openPair(sidebar: HTMLElement, label = 'Pair') {
    fireEvent.click(await within(sidebar).findByRole('button', { name: new RegExp(`Select group: ${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`) }));
    return screen.findByTestId('group-detail');
  }

  async function renamePair(panel: HTMLElement, label: string) {
    fireEvent.click(within(panel).getByTestId('group-rename'));
    fireEvent.change(within(panel).getByTestId('group-rename-input'), { target: { value: label } });
    fireEvent.click(within(panel).getByTestId('group-rename-save'));
  }

  it("a rename sends the hash its GET returned, and the next write sends the PUT's answered hash", async () => {
    let stored: any = AT_H1;
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(stored);
      if (u === '/api/v1/groups/pair' && opts?.method === 'PUT') {
        const body = JSON.parse(opts.body);
        stored = { ...stored, ...body, source_hash: H3 };
        return json(apiFixture('PutGroupResponse', { status: 'ok', group_id: 'pair', source_hash: H3 }));
      }
      return undefined;
    }, search(['t-1', 't-2', 't-3']));
    const sidebar = await renderLive();
    const panel = await openPair(sidebar);
    await renamePair(panel, 'Pair v2');
    await waitFor(() => expect(writes(fetchMock, 'PUT')).toHaveLength(1));
    expect(baseHashOf(writes(fetchMock, 'PUT')[0][1])).toBe(H1);
    // the hash never rides in the body
    expect(JSON.parse(writes(fetchMock, 'PUT')[0][1].body)).not.toHaveProperty('source_hash');
    // the delete afterwards bases itself on the hash the PUT answered
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Pair v2/ }));
    await answerConfirm('Delete group');
    await waitFor(() => expect(writes(fetchMock, 'DELETE')).toHaveLength(1));
    expect(baseHashOf(writes(fetchMock, 'DELETE')[0][1])).toBe(H3);
  });

  it('a member change carries no X-DA-Base-Hash (#4839)', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair/members/t-2' && opts?.method === 'DELETE') return json(apiFixture('GroupResponse', { ...AT_H1, members: ['t-1'] }));
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    const panel = await openPair(sidebar);
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove from group: t-2' }));
    await waitFor(() => expect(writes(fetchMock, 'DELETE')).toHaveLength(1));
    expect(baseHashOf(writes(fetchMock, 'DELETE')[0][1])).toBeUndefined();
  });

  it('a delete sends the hash of the version the list showed', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && opts?.method === 'DELETE') return json({ status: 'ok', group_id: 'pair' });
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Pair/ }));
    await answerConfirm('Delete group');
    await waitFor(() => expect(within(sidebar).queryByRole('button', { name: /Select group: Pair/ })).toBeNull());
    expect(baseHashOf(writes(fetchMock, 'DELETE')[0][1])).toBe(H1);
  });

  it('409 on a rename: the dialog names what differs; Apply re-sends the rename on the current version with its hash, filters kept', async () => {
    let gets = 0;
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && !opts?.method) { gets += 1; return json(gets === 1 ? AT_H1 : AT_H2); }
      if (u === '/api/v1/groups/pair' && opts?.method === 'PUT') {
        return baseHashOf(opts) === H2
          ? json(apiFixture('PutGroupResponse', { status: 'ok', group_id: 'pair', source_hash: H3 }))
          : CONFLICT(H2);
      }
      return undefined;
    }, search(['t-1', 't-2', 't-3']));
    const sidebar = await renderLive();
    const panel = await openPair(sidebar);
    await renamePair(panel, 'Pair v2');
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(dialog).toHaveTextContent('Group "Pair (theirs)" was updated by someone else');
    expect(dialog).toHaveTextContent('Label: "Pair" → "Pair (theirs)"');
    // members are not what the hash covers: the dialog does not list them
    expect(dialog).not.toHaveTextContent(/Members/);
    // no error toast for the conflict itself: the dialog is the answer
    expect(screen.queryByText(/Configuration was updated by someone else/)).toBeNull();
    await answerConfirm('Apply to the current version');
    await waitFor(() => expect(writes(fetchMock, 'PUT')).toHaveLength(2));
    const [, second] = writes(fetchMock, 'PUT')[1];
    expect(baseHashOf(second)).toBe(H2);
    expect(JSON.parse(second.body)).toEqual({ label: 'Pair v2', description: 'kept', filters: { environment: 'production' } });
    expect(await within(sidebar).findByRole('button', { name: /Select group: Pair v2/ })).toBeInTheDocument();
    expect(within(panel).getByTestId('group-member-t-9')).toBeInTheDocument();
  });

  it('409 on a rename: Keep the current version sends nothing more and shows the current version', async () => {
    let gets = 0;
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && !opts?.method) { gets += 1; return json(gets === 1 ? AT_H1 : AT_H2); }
      if (u === '/api/v1/groups/pair' && opts?.method === 'PUT') return CONFLICT(H2);
      return undefined;
    }, search(['t-1', 't-2', 't-3']));
    const sidebar = await renderLive();
    const panel = await openPair(sidebar);
    await renamePair(panel, 'Pair v2');
    await answerConfirm('Keep the current version');
    expect(await within(sidebar).findByRole('button', { name: /Select group: Pair \(theirs\)/ })).toBeInTheDocument();
    expect(within(panel).getByTestId('group-member-t-9')).toBeInTheDocument();
    expect(writes(fetchMock, 'PUT')).toHaveLength(1);
  });

  it('409 on a delete: asks again over the current version; Cancel keeps it and deletes nothing', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(AT_H2);
      if (u === '/api/v1/groups/pair' && opts?.method === 'DELETE') return CONFLICT(H2);
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Pair/ }));
    await answerConfirm('Delete group');
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(dialog).toHaveTextContent('Label: "Pair" → "Pair (theirs)"');
    await answerConfirm('Keep the current version');
    await waitFor(() => expect(screen.queryByTestId('confirm-dialog')).toBeNull());
    expect(writes(fetchMock, 'DELETE')).toHaveLength(1);
    expect(within(sidebar).getByRole('button', { name: /Select group: Pair \(theirs\)/ })).toBeInTheDocument();
  });

  it('409 on a delete: deleting the current version sends its hash, and Undo restores that version', async () => {
    const fetchMock = stubLive((u, opts) => {
      if (u === '/api/v1/groups' && !opts?.method) return json(LISTED);
      if (u === '/api/v1/groups/pair' && !opts?.method) return json(AT_H2);
      if (u === '/api/v1/groups/pair' && opts?.method === 'DELETE') {
        return baseHashOf(opts) === H2 ? json({ status: 'ok', group_id: 'pair' }) : CONFLICT(H2);
      }
      if (u === '/api/v1/groups/pair' && opts?.method === 'PUT') return json(apiFixture('PutGroupResponse', { status: 'ok', group_id: 'pair', source_hash: H3 }));
      return undefined;
    }, search(['t-1', 't-2']));
    const sidebar = await renderLive();
    fireEvent.click(await within(sidebar).findByRole('button', { name: /Delete group: Pair/ }));
    await answerConfirm('Delete group');
    await answerConfirm('Delete the current version');
    await waitFor(() => expect(within(sidebar).queryByRole('button', { name: /Select group: Pair/ })).toBeNull());
    expect(writes(fetchMock, 'DELETE').map(([, o]: any[]) => baseHashOf(o))).toEqual([H1, H2]);
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    await within(sidebar).findByRole('button', { name: /Select group: Pair \(theirs\)/ });
    // Undo is a create: the group's whole record, its members included
    expect(JSON.parse(writes(fetchMock, 'PUT')[0][1].body)).toEqual({
      label: 'Pair (theirs)', description: 'kept', filters: { environment: 'production' }, members: ['t-1', 't-2', 't-9'],
    });
  });
});
