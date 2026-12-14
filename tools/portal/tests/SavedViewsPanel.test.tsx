/**
 * Unit tests for `SavedViewsPanel` — TECH-DEBT-030b first-batch.
 *
 * RTL render. window.__t provided via test-setup.ts.
 * The panel takes `savedViews` as a prop (the hook return), so tests
 * pass plain objects rather than mocking the hook itself.
 *
 * `views` is the GET /api/v1/views body, so it goes through
 * `apiFixture('ViewResponse[]', …)` (#2833 / #3231).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent, act, waitFor, within } from '@testing-library/react';
import { SavedViewsPanel } from '../src/interactive/tools/tenant-manager/components/SavedViewsPanel.jsx';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';

const views = (list: unknown[]) => apiFixture('ViewResponse[]', list);

const baseHookReturn = {
  views: views([]),
  loading: false,
  reachable: true,
  reload: vi.fn(),
  save: vi.fn(),
  remove: vi.fn(),
};

describe('SavedViewsPanel', () => {
  it('renders nothing when reachable=false (demo-mode contract)', () => {
    const { container } = render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{ ...baseHookReturn, reachable: false }}
      />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('shows empty-state hint when reachable but no views', () => {
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{ ...baseHookReturn, views: views([]) }}
      />,
    );
    expect(screen.getByTestId('saved-views-panel')).toBeInTheDocument();
    expect(screen.getByTestId('saved-views-empty')).toBeInTheDocument();
    expect(screen.queryByTestId('saved-views-select')).not.toBeInTheDocument();
  });

  it('lists saved views in a select dropdown when populated', () => {
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{
          ...baseHookReturn,
          views: views([
            { id: 'prod-finance', label: 'Production Finance', filters: { environment: 'production' } },
            { id: 'critical-silent', label: 'Critical + Silent', filters: { tier: 'tier-1' } },
          ]),
        }}
      />,
    );
    const select = screen.getByTestId('saved-views-select');
    expect(select).toBeInTheDocument();
    // Both view ids should be present as <option value="...">
    expect(select.querySelector('option[value="prod-finance"]')).not.toBeNull();
    expect(select.querySelector('option[value="critical-silent"]')).not.toBeNull();
  });

  // #3231: the option value and the applied / deleted view are the view's
  // `id`, not its position in the list — reading the array as an id map
  // made them '0' / '1' and sent apply and delete to the wrong view.
  const twoViews = views([
    { id: 'prod-finance', label: 'Production Finance', filters: { environment: 'production' } },
    { id: 'critical-silent', label: 'Critical + Silent', filters: { tier: 'tier-1' } },
  ]);

  it('applies the filters of the view whose id was picked', () => {
    const onApplyView = vi.fn();
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={onApplyView}
        canWrite={false}
        savedViews={{ ...baseHookReturn, views: twoViews }}
      />,
    );
    const select = screen.getByTestId('saved-views-select') as HTMLSelectElement;
    const values = Array.from(select.options).map(o => o.value).filter(Boolean);
    expect(values).toEqual(['critical-silent', 'prod-finance']);
    fireEvent.change(select, { target: { value: 'prod-finance' } });
    expect(onApplyView).toHaveBeenCalledWith({ environment: 'production' });
  });

  // #4097: a view stored by v2.9 filters on `db_type`, a key nothing reads
  // any more. Applied as stored, the filter was dropped and the view listed
  // every tenant; its value is applied as the `expected_exporters` filter.
  it.each([
    ['maps a stored db_type filter to expected_exporters',
      { environment: 'production', db_type: 'redis' },
      { environment: 'production', expected_exporters: 'redis' }],
    ['keeps the expected_exporters a view already has',
      { db_type: 'redis', expected_exporters: 'mariadb' },
      { expected_exporters: 'mariadb' }],
  ])('%s', (_name, stored, applied) => {
    const onApplyView = vi.fn();
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={onApplyView}
        canWrite={false}
        savedViews={{ ...baseHookReturn, views: views([{ id: 'old', label: 'Old', filters: stored }]) }}
      />,
    );
    fireEvent.change(screen.getByTestId('saved-views-select'), { target: { value: 'old' } });
    expect(onApplyView).toHaveBeenCalledWith(applied);
  });

  it('deletes the view whose id was picked, after the confirmation', async () => {
    const remove = vi.fn(() => Promise.resolve(true));
    renderInShell(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{ ...baseHookReturn, views: twoViews, remove }}
      />,
    );
    fireEvent.change(screen.getByTestId('saved-views-delete-select'), { target: { value: 'critical-silent' } });
    fireEvent.click(screen.getByTestId('saved-views-delete-btn'));
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(dialog.textContent).toMatch(/Delete view "Critical \+ Silent"/);
    expect(within(dialog).getByTestId('confirm-consequence').textContent).toMatch(/\?view= stop working/);
    expect(remove).not.toHaveBeenCalled();
    await answerConfirm('Delete view');
    await waitFor(() => expect(remove).toHaveBeenCalledWith('critical-silent'));
  });

  // #4828 F5: a <select> fires change on every arrow-key step, so picking
  // a view in the delete list must not start the deletion by itself.
  it('picking views in the delete list (arrow keys) deletes nothing until Delete is pressed', async () => {
    const remove = vi.fn(() => Promise.resolve(true));
    renderInShell(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{ ...baseHookReturn, views: twoViews, remove }}
      />,
    );
    const select = screen.getByTestId('saved-views-delete-select') as HTMLSelectElement;
    expect(screen.getByTestId('saved-views-delete-btn')).toBeDisabled();
    for (const id of twoViews.map((v: { id: string }) => v.id)) {
      fireEvent.change(select, { target: { value: id } });
    }
    await act(async () => {});
    expect(screen.queryByTestId('confirm-dialog')).toBeNull();
    expect(remove).not.toHaveBeenCalled();
    expect(select.value).toBe(twoViews[twoViews.length - 1].id);
    expect(screen.getByTestId('saved-views-delete-btn')).toBeEnabled();
    // #4828: the button's accessible name says which view it deletes.
    const last = twoViews[twoViews.length - 1] as { id: string; label?: string };
    expect(screen.getByTestId('saved-views-delete-btn')).toHaveAccessibleName(`Delete view "${last.label || last.id}"`);
  });

  it('hides Save / Delete controls when canWrite=false (RBAC)', () => {
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={false}
        savedViews={{
          ...baseHookReturn,
          views: views([{ id: 'a', label: 'A', filters: {} }]),
        }}
      />,
    );
    expect(screen.queryByTestId('saved-views-save-btn')).not.toBeInTheDocument();
    expect(screen.queryByTestId('saved-views-delete-select')).not.toBeInTheDocument();
    // List + apply still works.
    expect(screen.getByTestId('saved-views-select')).toBeInTheDocument();
  });

  it('shows Save / Delete controls when canWrite=true', () => {
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{
          ...baseHookReturn,
          views: views([{ id: 'a', label: 'A', filters: {} }]),
        }}
      />,
    );
    expect(screen.getByTestId('saved-views-save-btn')).toBeInTheDocument();
    expect(screen.getByTestId('saved-views-delete-select')).toBeInTheDocument();
  });

  describe('dialogs: focus, Esc, labelled (WCAG 2.1.2 / 2.4.3 / 4.1.2)', () => {
    function renderWritable() {
      render(
        <SavedViewsPanel
          currentFilters={{ q: 'x' }}
          onApplyView={() => {}}
          canWrite={true}
          savedViews={{ ...baseHookReturn, views: twoViews }}
        />,
      );
    }

    it('save dialog: focus moves in, Tab stays inside, Esc closes and returns focus to the opener', () => {
      renderWritable();
      const opener = screen.getByTestId('saved-views-save-btn');
      opener.focus();
      fireEvent.click(opener);
      const dialog = screen.getByTestId('saved-views-save-modal');
      expect(dialog.getAttribute('aria-labelledby')).toBe('saved-views-save-modal-title');
      expect(dialog.contains(document.activeElement)).toBe(true);
      // Tab from the last control wraps to the first one inside the dialog
      const cancel = screen.getByTestId('saved-views-save-cancel');
      cancel.focus();
      fireEvent.keyDown(document, { key: 'Tab' });
      expect(dialog.contains(document.activeElement)).toBe(true);
      fireEvent.keyDown(document, { key: 'Escape' });
      expect(screen.queryByTestId('saved-views-save-modal')).toBeNull();
      expect(document.activeElement).toBe(opener);
    });
  });
});

describe('SavedViewsPanel — lifecycle', () => {
  const list = views([
    { id: 'prod', label: 'Prod', description: 'd', filters: { environment: 'production' } },
    { id: 'tier1', label: 'Tier 1', filters: { tier: 'tier-1' } },
  ]);

  // The page's filter state follows applied views, as useTenantFilters does.
  function Page({ hook, onNotice }: { hook: any; onNotice?: (m: string) => void }) {
    const [filters, setFilters] = useState<Record<string, string>>({});
    return (
      <SavedViewsPanel currentFilters={filters} onApplyView={(f: any) => setFilters(f)} canWrite
        savedViews={hook} onNotice={onNotice} />
    );
  }

  afterEach(() => { window.history.replaceState(null, '', '/'); });

  it('names the applied view, marks it when the filters change, and keeps ?view= only while they match', () => {
    function Editable() {
      const [filters, setFilters] = useState<Record<string, string>>({});
      return (
        <>
          <button onClick={() => setFilters((f) => ({ ...f, tier: 'tier-2' }))}>change</button>
          <SavedViewsPanel currentFilters={filters} onApplyView={(f: any) => setFilters(f)} canWrite={false}
            savedViews={{ ...baseHookReturn, views: list }} />
        </>
      );
    }
    render(<Editable />);
    expect(screen.queryByTestId('saved-views-active')).toBeNull();
    fireEvent.change(screen.getByTestId('saved-views-select'), { target: { value: 'prod' } });
    expect(screen.getByTestId('saved-views-active')).toHaveTextContent('Applied: Prod');
    expect(screen.queryByTestId('saved-views-modified')).toBeNull();
    expect(new URLSearchParams(window.location.search).get('view')).toBe('prod');
    fireEvent.click(screen.getByText('change'));
    expect(screen.getByTestId('saved-views-modified')).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get('view')).toBeNull();
  });

  it('?view=<id> applies that view once the list has loaded, leaving the other parameters', () => {
    window.history.replaceState(null, '', '/?component=tenant-manager&view=tier1');
    const onApplyView = vi.fn();
    const { rerender } = render(<SavedViewsPanel currentFilters={{}} onApplyView={onApplyView} canWrite={false}
      savedViews={{ ...baseHookReturn, loading: true, views: views([]) }} />);
    expect(onApplyView).not.toHaveBeenCalled();
    rerender(<SavedViewsPanel currentFilters={{}} onApplyView={onApplyView} canWrite={false}
      savedViews={{ ...baseHookReturn, views: list }} />);
    expect(onApplyView).toHaveBeenCalledTimes(1);
    expect(onApplyView).toHaveBeenCalledWith({ tier: 'tier-1' });
    expect(new URLSearchParams(window.location.search).get('component')).toBe('tenant-manager');
  });

  it('?view= naming no view says so and drops the parameter', () => {
    window.history.replaceState(null, '', '/?view=gone');
    const onNotice = vi.fn();
    const onApplyView = vi.fn();
    render(<SavedViewsPanel currentFilters={{}} onApplyView={onApplyView} canWrite={false}
      savedViews={{ ...baseHookReturn, views: list }} onNotice={onNotice} />);
    expect(onApplyView).not.toHaveBeenCalled();
    expect(onNotice).toHaveBeenCalledWith(expect.stringMatching(/"gone" in the link was not found/));
    expect(new URLSearchParams(window.location.search).get('view')).toBeNull();
  });

  it('saving over an existing id asks first; Cancel sends nothing, Overwrite sends it', async () => {
    const save = vi.fn(() => Promise.resolve(true));
    renderInShell(<Page hook={{ ...baseHookReturn, views: list, save }} />);
    fireEvent.click(screen.getByTestId('saved-views-save-btn'));
    // the status region is in the page before the id is taken; only its text changes
    const status = screen.getByTestId('saved-views-id-status');
    expect(status).toHaveAttribute('role', 'status');
    expect(status).toHaveTextContent('');
    fireEvent.change(screen.getByTestId('saved-views-new-id'), { target: { value: 'prod' } });
    fireEvent.change(screen.getByTestId('saved-views-new-label'), { target: { value: 'New' } });
    expect(screen.getByTestId('saved-views-id-status')).toBe(status);
    expect(status).toHaveTextContent('A view already has this id');
    fireEvent.click(screen.getByTestId('saved-views-save-confirm'));
    await answerConfirm('Cancel');
    await waitFor(() => expect(screen.queryByTestId('confirm-dialog')).toBeNull());
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('saved-views-save-confirm'));
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(dialog.textContent).toMatch(/Overwrite view "Prod"/);
    await answerConfirm('Overwrite view');
    await waitFor(() => expect(save).toHaveBeenCalledWith('prod', 'New', '', {}));
  });

  it('control: a new id saves without asking', async () => {
    const save = vi.fn(() => Promise.resolve(true));
    renderInShell(<Page hook={{ ...baseHookReturn, views: list, save }} />);
    fireEvent.click(screen.getByTestId('saved-views-save-btn'));
    fireEvent.change(screen.getByTestId('saved-views-new-id'), { target: { value: 'fresh' } });
    fireEvent.change(screen.getByTestId('saved-views-new-label'), { target: { value: 'Fresh' } });
    fireEvent.click(screen.getByTestId('saved-views-save-confirm'));
    await waitFor(() => expect(save).toHaveBeenCalledWith('fresh', 'Fresh', '', {}));
    expect(screen.queryByTestId('confirm-dialog')).toBeNull();
  });

  it('Rename keeps the id, description and filters and changes the label only', async () => {
    const save = vi.fn(() => Promise.resolve(true));
    renderInShell(<Page hook={{ ...baseHookReturn, views: list, save }} />);
    fireEvent.change(screen.getByTestId('saved-views-select'), { target: { value: 'prod' } });
    fireEvent.click(screen.getByTestId('saved-views-rename-btn'));
    const input = screen.getByTestId('saved-views-new-label') as HTMLInputElement;
    expect(input.value).toBe('Prod');
    fireEvent.change(input, { target: { value: 'Production' } });
    fireEvent.click(screen.getByTestId('saved-views-save-confirm'));
    await waitFor(() => expect(save).toHaveBeenCalledWith('prod', 'Production', 'd', { environment: 'production' }));
    await waitFor(() => expect(screen.queryByTestId('saved-views-save-modal')).toBeNull());
  });

  it('a write in flight locks every control; a second delete is not started', async () => {
    let finish: (v: boolean) => void = () => {};
    const remove = vi.fn(() => new Promise<boolean>((res) => { finish = res; }));
    renderInShell(<Page hook={{ ...baseHookReturn, views: list, remove }} />);
    fireEvent.change(screen.getByTestId('saved-views-delete-select'), { target: { value: 'prod' } });
    fireEvent.click(screen.getByTestId('saved-views-delete-btn'));
    await answerConfirm('Delete view');
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId('saved-views-busy')).toBeInTheDocument();
    expect(screen.getByTestId('saved-views-delete-select')).toBeDisabled();
    expect(screen.getByTestId('saved-views-select')).toBeDisabled();
    expect(screen.getByTestId('saved-views-save-btn')).toBeDisabled();
    expect(screen.getByTestId('saved-views-delete-btn')).toBeDisabled();
    fireEvent.click(screen.getByTestId('saved-views-delete-btn'));
    expect(screen.queryByTestId('confirm-dialog')).toBeNull();
    await act(async () => { finish(true); });
    await waitFor(() => expect(screen.queryByTestId('saved-views-busy')).toBeNull());
    expect(remove).toHaveBeenCalledTimes(1);
  });

  it('after a delete, Undo puts the view back with the same id, label, description and filters', async () => {
    const remove = vi.fn(() => Promise.resolve(true));
    const save = vi.fn(() => Promise.resolve(true));
    renderInShell(<Page hook={{ ...baseHookReturn, views: list, remove, save }} />);
    fireEvent.change(screen.getByTestId('saved-views-delete-select'), { target: { value: 'prod' } });
    fireEvent.click(screen.getByTestId('saved-views-delete-btn'));
    await answerConfirm('Delete view');
    const toast = await screen.findByTestId('undo-toast');
    expect(toast).toHaveTextContent('View "Prod" deleted.');
    fireEvent.click(within(toast).getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(save).toHaveBeenCalledWith('prod', 'Prod', 'd', { environment: 'production' }));
    await waitFor(() => expect(screen.getByTestId('undo-toast')).toHaveTextContent('View "Prod" restored.'));
  });
});
