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
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { SavedViewsPanel } from '../src/interactive/tools/tenant-manager/components/SavedViewsPanel.jsx';
import { apiFixture } from './helpers/api-fixture';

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

  it('deletes the view whose id was picked', async () => {
    const remove = vi.fn(() => Promise.resolve(true));
    render(
      <SavedViewsPanel
        currentFilters={{}}
        onApplyView={() => {}}
        canWrite={true}
        savedViews={{ ...baseHookReturn, views: twoViews, remove }}
      />,
    );
    fireEvent.change(screen.getByTestId('saved-views-delete-select'), { target: { value: 'critical-silent' } });
    await act(async () => {
      fireEvent.click(screen.getByTestId('saved-views-delete-confirm'));
    });
    expect(remove).toHaveBeenCalledWith('critical-silent');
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

    it('delete dialog: labelled by its title, focus moves in, Esc closes it', () => {
      renderWritable();
      fireEvent.change(screen.getByTestId('saved-views-delete-select'), { target: { value: 'critical-silent' } });
      const dialog = screen.getByTestId('saved-views-delete-modal');
      const titleId = dialog.getAttribute('aria-labelledby');
      expect(titleId).toBeTruthy();
      expect(document.getElementById(titleId as string)?.textContent).toMatch(/Confirm delete view/);
      expect(dialog.contains(document.activeElement)).toBe(true);
      fireEvent.keyDown(document, { key: 'Escape' });
      expect(screen.queryByTestId('saved-views-delete-modal')).toBeNull();
    });
  });
});
