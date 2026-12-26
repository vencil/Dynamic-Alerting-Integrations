import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { CustomAlertsModal } from '../src/interactive/tools/tenant-manager/components/CustomAlertsModal.jsx';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';
import { useReportCapability } from '../src/interactive/tools/_common/shell/shell-context.js';
import { wire } from './helpers/fetch-stub';

const mockMetrics = (catalog: string[]) =>
  vi.fn((_t: string, q: string) => Promise.resolve(catalog.filter((m) => m.startsWith(q || ''))));

// fetchTenant resolves GET /api/v1/tenants/{id}'s body (TenantDetail); every
// such body below goes through apiFixture (#2833), so it can only carry what
// the API sends.
function fetchTenant(custom_alerts: any[], source_hash = 'h1') {
  return vi.fn(() => Promise.resolve(apiFixture('TenantDetail', { custom_alerts, source_hash })));
}

function fillRecipeForm(name: string, metric: string) {
  fireEvent.change(screen.getByTestId('field-name'), { target: { value: name } });
  fireEvent.change(screen.getByTestId('field-metric'), { target: { value: metric } });
  fireEvent.change(screen.getByTestId('field-window'), { target: { value: '5m' } });
  fireEvent.change(screen.getByTestId('field-threshold'), { target: { value: '100' } });
}


// Save needs a change (an unchanged list has nothing to save): add one
// recipe at the end, which leaves the indexes of the listed ones as they are.
async function touch() {
  fireEvent.click(screen.getByTestId('add'));
  fillRecipeForm('zz_touch', 'm');
  fireEvent.click(screen.getByTestId('submit'));
  await waitFor(() => expect(screen.getByTestId('recipe-zz_touch')).toBeInTheDocument());
}

describe('CustomAlertsModal', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('Reef 9: JIT-fetches fresh on open and lists existing recipes', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'existing', metric: 'm', threshold: '1', window: '5m' }]);
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    expect(screen.getByTestId('loading')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('recipe-existing')).toBeInTheDocument());
    expect(ft).toHaveBeenCalledTimes(1); // fresh fetch, not grid cache
  });

  it('add → submit appends the recipe to the list', async () => {
    const ft = fetchTenant([]);
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics(['queue_depth'])} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('add'));
    fillRecipeForm('new_one', 'queue_depth');
    fireEvent.click(screen.getByTestId('submit'));
    await waitFor(() => expect(screen.getByTestId('recipe-new_one')).toBeInTheDocument());
  });

  it('Reef 5: editing with a rename replaces by ORIGINAL name (no duplicate)', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'old_name', metric: 'm', threshold: '1', window: '5m' }]);
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics(['m'])} />);
    await waitFor(() => expect(screen.getByTestId('recipe-old_name')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('edit-old_name'));
    fireEvent.change(screen.getByTestId('field-name'), { target: { value: 'renamed' } });
    fireEvent.click(screen.getByTestId('submit'));
    await waitFor(() => expect(screen.getByTestId('recipe-renamed')).toBeInTheDocument());
    expect(screen.queryByTestId('recipe-old_name')).toBeNull(); // no duplicate / orphan
  });

  // #3920: the form's output replaces the stored recipe, and the form has no
  // field for selectors / selectors_re / group_by. These go through the modal
  // to the PUT payload — the recipe as the API will store it.
  describe('#3920: an edit keeps the members the form has no field for', () => {
    const TENANT = 'tenant-fixture';
    const stored = () => ({
      recipe: 'threshold',
      name: 'pvc_usage',
      selectors: { namespace: 'ns-one' },
      metric: 'volume_used_ratio',
      selectors_re: { persistentvolumeclaim: 'data-.*' },
      group_by: ['persistentvolumeclaim'],
      threshold: '80:critical',
      window: '10m',
    });
    const other = () => ({ recipe: 'threshold', name: 'untouched_one', metric: 'm', threshold: '1', window: '5m' });

    async function openEdit() {
      const save = vi.fn(() => Promise.resolve({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', { source_hash: 'h2' }) }));
      render(<CustomAlertsModal tenantId={TENANT} onClose={() => {}} fetchTenant={fetchTenant([other(), stored()])}
        fetchMetrics={mockMetrics(['volume_used_ratio'])} saveCustomAlerts={save} />);
      await waitFor(() => expect(screen.getByTestId('edit-pvc_usage')).toBeInTheDocument());
      fireEvent.click(screen.getByTestId('edit-pvc_usage'));
      return save;
    }
    async function submitAndSave(save: any, listedAs: string, { untouched = false } = {}) {
      fireEvent.click(screen.getByTestId('submit'));
      await waitFor(() => expect(screen.getByTestId(`recipe-${listedAs}`)).toBeInTheDocument());
      if (untouched) {
        // the edit changed nothing: nothing to save until something else does
        expect(screen.getByTestId('save')).toBeDisabled();
        await touch();
      }
      fireEvent.click(screen.getByTestId('save'));
      await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
      expect(save.mock.calls[0][0]).toBe(TENANT);
      return save.mock.calls[0][1].custom_alerts;
    }

    it('edit → submit untouched → save: the PUT carries selectors, selectors_re and group_by as stored', async () => {
      const save = await openEdit();
      const sent = await submitAndSave(save, 'pvc_usage', { untouched: true });
      expect(sent).toHaveLength(3);
      expect(sent[1].selectors).toEqual({ namespace: 'ns-one' });
      expect(sent[1].selectors_re).toEqual({ persistentvolumeclaim: 'data-.*' });
      expect(sent[1].group_by).toEqual(['persistentvolumeclaim']);
      // nothing was changed, so nothing is: same members, same order
      expect(sent.slice(0, 2)).toEqual([other(), stored()]);
      expect(Object.keys(sent[1])).toEqual(Object.keys(stored()));
    });

    it('a rename and a changed threshold take the form values; the three members stay', async () => {
      const save = await openEdit();
      fireEvent.change(screen.getByTestId('field-name'), { target: { value: 'pvc_usage_v2' } });
      fireEvent.change(screen.getByTestId('field-threshold'), { target: { value: '90' } });
      const sent = await submitAndSave(save, 'pvc_usage_v2');
      expect(sent[1]).toEqual({ ...stored(), name: 'pvc_usage_v2', threshold: '90:critical' });
    });

    it('changing the kind to one that takes no group_by drops it and keeps the selectors', async () => {
      const save = await openEdit();
      fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'absence' } });
      const sent = await submitAndSave(save, 'pvc_usage');
      expect(sent[1].recipe).toBe('absence');
      expect(sent[1]).not.toHaveProperty('group_by');
      expect(sent[1].selectors).toEqual({ namespace: 'ns-one' });
      expect(sent[1].selectors_re).toEqual({ persistentvolumeclaim: 'data-.*' });
    });

    it('control: a new recipe is sent with the form fields only', async () => {
      const save = vi.fn(() => Promise.resolve({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', { source_hash: 'h2' }) }));
      render(<CustomAlertsModal tenantId={TENANT} onClose={() => {}} fetchTenant={fetchTenant([stored()])}
        fetchMetrics={mockMetrics(['queue_depth'])} saveCustomAlerts={save} />);
      await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
      fireEvent.click(screen.getByTestId('add'));
      fillRecipeForm('new_one', 'queue_depth');
      const sent = await submitAndSave(save, 'new_one');
      expect(sent[0]).toEqual(stored());
      expect(sent[1]).toEqual({ recipe: 'threshold', name: 'new_one', metric: 'queue_depth', threshold: '100:warning', op: '>', window: '5m', reduce: 'last', mode: 'page', for: '1m' });
    });
  });

  it('delete removes a recipe', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'gone', metric: 'm', threshold: '1', window: '5m' }]);
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('recipe-gone')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('delete-gone'));
    expect(screen.queryByTestId('recipe-gone')).toBeNull();
  });

  it('save sends {custom_alerts} with the base hash beside it and shows a notice on 200', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }], 'h1');
    const save = vi.fn(() => Promise.resolve({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', { source_hash: 'h2' }) }));
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('notice')).toBeInTheDocument());
    expect(save).toHaveBeenCalledWith('db-a', { custom_alerts: expect.any(Array) }, 'h1');
    expect(save.mock.calls[0][1].custom_alerts).toHaveLength(2);
    // no warnings in the response → the advisory block never renders
    expect(screen.queryByTestId('deprecation-warnings')).toBeNull();
  });

  it('#1231: a 200 with warnings shows the advisory block verbatim (not error-red)', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }], 'h1');
    const apiWarning = 'NOTICE: tenant=db-a: key "mysql_cpu" was renamed to "mysql_threads_running" (#1231)';
    const save = vi.fn(() => Promise.resolve({
      ok: true, status: 200,
      data: apiFixture('PutCustomAlertsResponse', { source_hash: 'h2', warnings: [apiWarning] }),
    }));
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('deprecation-warnings')).toBeInTheDocument());
    // save still reads as a SUCCESS: the green notice renders alongside
    expect(screen.getByTestId('notice')).toBeInTheDocument();
    // API text is passed through verbatim (backend owns the wording)
    expect(screen.getByTestId('deprecation-warnings').textContent).toContain(apiWarning);
    // and it is NOT the blocking-violations surface
    expect(screen.queryByTestId('violations')).toBeNull();
  });

  it('Reef 6: a 409 is non-destructive — conflict shown, recipes preserved', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    // #3202: the base_hash race is code CONFLICT with current_source_hash; a
    // bare 409 no longer reads as one. current_source_hash is a field CONFLICT
    // declares (#3272), so the body goes through apiFixture.
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 409,
      data: apiFixture('ErrorResponse', { error: 'the tenant configuration was updated by someone else; refresh and retry', code: 'CONFLICT', current_source_hash: 'hX' }),
    }));
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('conflict')).toBeInTheDocument());
    expect(screen.getByTestId('recipe-keep')).toBeInTheDocument(); // input preserved, not wiped
  });

  // #2406: TENANT_CONFIG_NOT_LOADABLE (#2373) is a 409 too, but a broken
  // tenant file — not a base_hash race. Error bodies below go through
  // apiFixture('ErrorResponse'), which admits the fields each code declares
  // (#3272) beside error and code.
  it('#2406: GET with config_error does not open the editor and explains why', async () => {
    // GET on an unloadable file: raw_yaml + source_hash + config_error, and
    // custom_alerts ABSENT (not []).
    const ft = vi.fn(() => Promise.resolve(apiFixture('TenantDetail', { id: 'tenant-x', raw_yaml: 'tenants: [', source_hash: 'h1', config_error: 'malformed_yaml' })));
    const save = vi.fn();
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('config-not-loadable')).toBeInTheDocument());
    expect(screen.getByTestId('config-not-loadable').textContent).toContain('config_error: malformed_yaml');
    // not editable: no list, no add, no save
    expect(screen.queryByTestId('recipe-list')).toBeNull();
    expect(screen.queryByTestId('add')).toBeNull();
    expect(screen.queryByTestId('save')).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it('#2406: a 409 TENANT_CONFIG_NOT_LOADABLE shows the server reason, not the refresh-and-retry conflict', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    const serverError = 'tenant tenant-x: its config file cannot be loaded as a tenant config (config_error: invalid_config), '
      + 'so threshold-exporter skips it and a partial update is refused; repair the tenant file itself first';
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 409,
      data: apiFixture('ErrorResponse', { error: serverError, code: 'TENANT_CONFIG_NOT_LOADABLE', tenant_id: 'tenant-x', config_error: 'invalid_config' }),
    }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('not-loadable')).toBeInTheDocument());
    expect(screen.getByTestId('not-loadable').textContent).toContain(serverError);
    expect(screen.queryByTestId('conflict')).toBeNull();
    expect(document.body.textContent).not.toMatch(/updated by someone else/);
    expect(screen.getByTestId('recipe-keep')).toBeInTheDocument(); // edits kept
  });

  // #3064: a git-managed tenant (its file shared with other tenants, say) is
  // edited in git. GET marks it managed_by: git with no custom_alerts and no
  // source_hash; every write is a 409 TENANT_GIT_MANAGED.
  it('#3064: GET managed_by git does not open the editor and says the tenant is managed in git', async () => {
    const ft = vi.fn(() => Promise.resolve(apiFixture('TenantDetail', { id: 'tenant-x', resolved_thresholds: [], managed_by: 'git', git_managed_reason: 'tenant_count' })));
    const save = vi.fn();
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('git-managed')).toBeInTheDocument());
    expect(screen.getByTestId('git-managed').textContent).toContain('tenant_count');
    expect(screen.getByTestId('git-managed').textContent).toMatch(/managed in git/);
    expect(screen.queryByTestId('recipe-list')).toBeNull();
    expect(screen.queryByTestId('add')).toBeNull();
    expect(screen.queryByTestId('save')).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it('#3064: a git-managed tenant with config_error is shown as git-managed, not as a file to repair here', async () => {
    const ft = vi.fn(() => Promise.resolve(apiFixture('TenantDetail', { id: 'tenant-x', config_error: 'malformed_yaml', managed_by: 'git', git_managed_reason: 'not_tenant_document' })));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('git-managed')).toBeInTheDocument());
    expect(screen.queryByTestId('config-not-loadable')).toBeNull();
  });

  it('#3064: GET with raw_yaml_withheld (no source_hash) does not open an empty editor', async () => {
    // Before: the modal ignored raw_yaml_withheld, listed [] and the save
    // was a 400 (no base_hash).
    const ft = vi.fn(() => Promise.resolve(apiFixture('TenantDetail', { id: 'tenant-x', raw_yaml: '', source_hash: '', custom_alerts: [], raw_yaml_withheld: true, managed_by: 'api' })));
    const save = vi.fn();
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('read-only')).toBeInTheDocument());
    expect(screen.queryByTestId('recipe-list')).toBeNull();
    expect(screen.queryByTestId('save')).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it('#3064: an API-managed tenant read without source_hash (masked caller) lists the recipes read-only', async () => {
    // Regression guard: the #3064 change first refused to open the modal on
    // any GET without source_hash, so a read-only caller lost the list they
    // could see before.
    const ft = vi.fn(() => Promise.resolve(apiFixture('TenantDetail', {
      id: 'tenant-x', source_hash: '', masked: true, managed_by: 'api',
      custom_alerts: [{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }],
    })));
    const save = vi.fn();
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('recipe-a')).toBeInTheDocument());
    expect(screen.getByTestId('read-only-list')).toBeInTheDocument();
    expect(screen.queryByTestId('read-only')).toBeNull();
    expect(screen.queryByTestId('edit-a')).toBeNull();
    expect(screen.queryByTestId('delete-a')).toBeNull();
    expect(screen.queryByTestId('add')).toBeNull();
    expect(screen.queryByTestId('save')).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it('#3064 control: with a source_hash the list is editable (no read-only note)', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }]);
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    expect(screen.getByTestId('edit-a')).toBeInTheDocument();
    expect(screen.queryByTestId('read-only-list')).toBeNull();
  });

  it('#3064: a 409 TENANT_GIT_MANAGED on save says "managed in git", keeps the edits, no refresh-and-retry', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    const serverError = 'tenant tenant-x is git-managed (tenant_count): its config file is not one tenant-api writes';
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 409,
      data: apiFixture('ErrorResponse', { error: serverError, code: 'TENANT_GIT_MANAGED', tenant_id: 'tenant-x', git_managed_reason: 'tenant_count' }),
    }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('git-managed-save')).toBeInTheDocument());
    expect(screen.getByTestId('git-managed-save').textContent).toContain(serverError);
    expect(screen.queryByTestId('conflict')).toBeNull();
    expect(screen.queryByTestId('not-loadable')).toBeNull();
    expect(screen.getByTestId('recipe-keep')).toBeInTheDocument(); // edits kept
  });

  it('#1535: a 409 TENANT_FILE_DIRTY on save shows the backend text, keeps the edits, no refresh-and-retry', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    const serverError = "the tenant's config file has uncommitted changes made outside tenant-api; nothing was written — commit or discard them in the repository, then retry";
    const save = vi.fn(() => Promise.resolve({ ok: false, status: 409, data: apiFixture('ErrorResponse', { error: serverError, code: 'TENANT_FILE_DIRTY' }) }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('file-dirty-save')).toBeInTheDocument());
    expect(screen.getByTestId('file-dirty-save').textContent).toContain(serverError);
    expect(screen.queryByTestId('conflict')).toBeNull();
    expect(screen.queryByTestId('git-managed-save')).toBeNull();
    expect(screen.getByTestId('recipe-keep')).toBeInTheDocument(); // edits kept
  });

  it('#2406 control: a base_hash 409 (code CONFLICT) still shows the conflict box', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 409,
      data: apiFixture('ErrorResponse', { error: 'the tenant configuration was updated by someone else; refresh and retry', code: 'CONFLICT', current_source_hash: 'hX' }),
    }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('conflict')).toBeInTheDocument());
    expect(screen.queryByTestId('not-loadable')).toBeNull();
  });

  // #3202 (original ticket): a fix-in-git 409 used to fall through to the
  // Reef 6 "updated by someone else — refresh and retry" box; a refresh
  // re-reads the same repository and the retry 409s again. Each must say
  // "fix it in git" and offer no retry. Bodies carry only error + code, so
  // they go through apiFixture (code is the ErrorCode enum).
  for (const code of ['TENANT_DECLARED_ELSEWHERE', 'TENANT_TREE_UNREADABLE', 'TENANT_FILE_AMBIGUOUS']) {
    it(`#3202: a 409 ${code} is fix-in-git — no base_hash conflict box, no retry, edits kept`, async () => {
      const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
      const serverError = `server text for ${code}`;
      const save = vi.fn(() => Promise.resolve({ ok: false, status: 409, data: apiFixture('ErrorResponse', { error: serverError, code }) }));
      render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
      await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
      await touch();
      fireEvent.click(screen.getByTestId('save'));
      await waitFor(() => expect(screen.getByTestId('save-error')).toBeInTheDocument());
      const box = screen.getByTestId('save-error');
      expect(box.getAttribute('data-remedy')).toBe('fix_in_repo');
      expect(box.textContent).toMatch(/fixed in git/);
      expect(box.textContent).toContain(serverError);
      expect(screen.queryByTestId('conflict')).toBeNull();
      expect(document.body.textContent).not.toMatch(/updated by someone else/);
      expect(within(box).queryByRole('button', { name: /retry|refresh/i })).toBeNull();
      expect(screen.getByTestId('recipe-keep')).toBeInTheDocument(); // edits kept
    });
  }

  it('#3202: an unknown code gets the generic message — even a 409 with current_source_hash is no conflict box', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    // Deliberately NOT through apiFixture: the enum would reject a code the
    // contract does not have, which is exactly the case under test.
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 409,
      data: { error: 'something new happened', code: 'SOME_FUTURE_CODE', current_source_hash: 'hX' },
    }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('save-error')).toBeInTheDocument());
    const box = screen.getByTestId('save-error');
    expect(box.getAttribute('data-remedy')).toBe('unknown');
    expect(box.textContent).toContain('something new happened');
    expect(screen.queryByTestId('conflict')).toBeNull();
    expect(document.body.textContent).not.toMatch(/updated by someone else/);
  });

  it('#3202: a 409 with no code at all gets the generic message, not the conflict box', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    const save = vi.fn(() => Promise.resolve({ ok: false, status: 409, data: { current_source_hash: 'hX' } }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('save-error')).toBeInTheDocument());
    expect(screen.getByTestId('save-error').getAttribute('data-remedy')).toBe('unknown');
    expect(screen.getByTestId('save-error').textContent).toMatch(/Operation failed/);
    expect(screen.queryByTestId('conflict')).toBeNull();
  });

  it('#3202: CONFLICT without current_source_hash says refresh-and-retry but opens no base_hash conflict box', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'keep', metric: 'm', threshold: '1', window: '5m' }]);
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 409,
      data: apiFixture('ErrorResponse', { error: 'the tenant configuration was updated by someone else; refresh and retry', code: 'CONFLICT' }),
    }));
    render(<CustomAlertsModal tenantId="tenant-x" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('save-error')).toBeInTheDocument());
    expect(screen.getByTestId('save-error').getAttribute('data-remedy')).toBe('refresh_retry');
    expect(screen.getByTestId('save-error').textContent).toMatch(/Your edits are kept/);
    expect(screen.queryByTestId('conflict')).toBeNull();
  });

  it('Reef 4: a 400 surfaces violations and flags the offending recipe', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'legacy_bad', metric: 'a:b', threshold: '1', window: '5m' }]);
    // real backend format from ValidateTenantCustomAlerts: `_custom_alerts[N] (name): ...`
    const save = vi.fn(() => Promise.resolve({ ok: false, status: 400, data: apiFixture('ErrorResponse', { error: 'validation failed', code: 'INVALID_BODY', violations: [{ field: '_custom_alerts', reason: '_custom_alerts[0] (legacy_bad): metric "a:b" is not a valid identifier' }] }) }));
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('violations')).toBeInTheDocument());
    expect(screen.getByTestId('violations').textContent).toMatch(/legacy_bad/);
  });

  it('Reef 4: badge anchors by array index, not by name-in-reason text', async () => {
    // index [0] is the offender; recipe at [1] is innocently named "metric"
    // and the reason text legitimately contains the word "metric" — index
    // mapping must badge [0] only, never the "metric" recipe at [1].
    const ft = fetchTenant([
      { recipe: 'threshold', name: 'CamelOffender', metric: 'a:b', threshold: '1', window: '5m' },
      { recipe: 'threshold', name: 'metric', metric: 'ok_metric', threshold: '1', window: '5m' },
    ]);
    const save = vi.fn(() => Promise.resolve({
      ok: false, status: 400,
      data: apiFixture('ErrorResponse', { error: 'validation failed', code: 'INVALID_BODY', violations: [{ field: '_custom_alerts', reason: '_custom_alerts[0] (CamelOffender): metric "a:b" is not a valid identifier' }] }),
    }));
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(screen.getByTestId('violations')).toBeInTheDocument());
    // offender at index 0 IS badged
    expect(within(screen.getByTestId('recipe-CamelOffender')).getByText('invalid')).toBeInTheDocument();
    // recipe at index 1 named "metric" is NOT badged despite "metric" in the reason text
    expect(within(screen.getByTestId('recipe-metric')).queryByText('invalid')).toBeNull();
  });

  async function renderDirty(onClose: () => void) {
    const ft = fetchTenant([]);
    renderInShell(<CustomAlertsModal tenantId="db-a" onClose={onClose} fetchTenant={ft} fetchMetrics={mockMetrics(['m'])} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('add'));
    fillRecipeForm('d', 'm');
    fireEvent.click(screen.getByTestId('submit'));
    await waitFor(() => expect(screen.getByTestId('recipe-d')).toBeInTheDocument());
  }

  it('Reef 8: closing with unsaved changes asks first; Keep editing keeps it open', async () => {
    const onClose = vi.fn();
    await renderDirty(onClose);
    fireEvent.click(screen.getByTestId('close'));
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(dialog).toHaveAttribute('data-tone', 'danger');
    expect(within(dialog).getByTestId('confirm-consequence')).toHaveTextContent(/lost on close/);
    await answerConfirm('Keep editing');
    await waitFor(() => expect(screen.queryByTestId('confirm-dialog')).toBeNull());
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('custom-alerts-modal')).toBeInTheDocument();
  });

  it('Reef 8: Discard changes closes it', async () => {
    const onClose = vi.fn();
    await renderDirty(onClose);
    fireEvent.click(screen.getByTestId('close'));
    await answerConfirm('Discard changes');
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('closing during a save says it is not cancelled, and nothing can be edited meanwhile', async () => {
    const onClose = vi.fn();
    let answer: (r: any) => void = () => {};
    const save = vi.fn(() => new Promise((resolve) => { answer = resolve; }));
    const ft = fetchTenant([{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }]);
    renderInShell(<CustomAlertsModal tenantId="db-a" onClose={onClose} fetchTenant={ft} fetchMetrics={mockMetrics(['m'])} saveCustomAlerts={save as any} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    for (const id of ['add', 'edit-a', 'delete-a']) expect(screen.getByTestId(id)).toBeDisabled();

    fireEvent.click(screen.getByTestId('close'));
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(dialog.textContent).toMatch(/does not cancel/);
    expect(dialog.textContent).not.toMatch(/not been sent/);
    await answerConfirm('Wait');
    await waitFor(() => expect(screen.queryByTestId('confirm-dialog')).toBeNull());
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('close'));
    await answerConfirm('Close anyway');
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    answer({ ok: true, committed: false, status: 200, data: { status: 'ok', source_hash: 'h2' }, retryAfter: null });
  });

  it('Reef 7: a double-click on Save fires the PUT only once', async () => {
    const ft = fetchTenant([{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }]);
    // a save that stays pending so the second click lands while isSubmitting
    let resolveSave: (v: any) => void = () => {};
    const save = vi.fn(() => new Promise((res) => { resolveSave = res; }));
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save as any} />);
    await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
    await touch();
    const saveBtn = screen.getByTestId('save') as HTMLButtonElement;
    fireEvent.click(saveBtn);
    expect(saveBtn.disabled).toBe(true); // locked immediately
    fireEvent.click(saveBtn); // the double-click
    expect(save).toHaveBeenCalledTimes(1); // ...but only one PUT
    resolveSave({ ok: true, status: 200, data: { source_hash: 'h2' } });
  });

  it.each([
    ['readonly', false],
    ['live', true],
  ])('Save follows the page banner (%s): writes %s', async (mode, writes) => {
    const save = vi.fn();
    function Page() {
      useReportCapability({ mode, reasons: ['why'] });
      return <CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={fetchTenant([])} fetchMetrics={mockMetrics([])} saveCustomAlerts={save as any} />;
    }
    renderInShell(<Page />);
    await screen.findByTestId('save');
    await touch();
    const btn = screen.getByTestId('save');
    if (writes) {
      expect(btn).toBeEnabled();
      expect(btn).not.toHaveAttribute('aria-describedby');
    } else {
      expect(btn).toBeDisabled();
      expect(btn.getAttribute('aria-describedby')).toBe(screen.getByTestId('capability-banner').id);
      fireEvent.click(btn);
      expect(save).not.toHaveBeenCalled();
    }
  });

  it('a clean modal closes without a confirm', async () => {
    const onClose = vi.fn();
    const ft = fetchTenant([]);
    renderInShell(<CustomAlertsModal tenantId="db-a" onClose={onClose} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('close'));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.queryByTestId('confirm-dialog')).toBeNull(); // not dirty
  });

  // ── useModalFocusTrap adoption (replaces the hand-rolled Esc listener) ──

  it('a11y: auto-focuses into the modal on open (focus enters the dialog)', async () => {
    const ft = fetchTenant([]);
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    // The shared hook focuses the ref'd panel on mount — focus must land
    // *inside* the modal, not on document.body as before the adoption.
    const modal = screen.getByTestId('custom-alerts-modal');
    expect(modal.contains(document.activeElement)).toBe(true);
  });

  it('a11y: restores focus to the opener when the modal unmounts on close (TRK-335, WCAG 2.4.3)', async () => {
    // CustomAlertsModal is a constant-`true` consumer of useModalFocusTrap:
    // the parent mounts it on open and unmounts it on close, so focus
    // restoration must fire in the hook's cleanup. Drive it through a real
    // opener→mount→close cycle to pin the wiring (the hook unit test pins
    // the mechanism; this pins that THIS component attaches the ref).
    const ft = fetchTenant([]);
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button data-testid="open-ca" onClick={() => setOpen(true)}>open</button>
          {open && (
            <CustomAlertsModal
              tenantId="db-a"
              onClose={() => setOpen(false)}
              fetchTenant={ft}
              fetchMetrics={mockMetrics([])}
            />
          )}
        </>
      );
    }
    render(<Harness />);
    const opener = screen.getByTestId('open-ca');
    opener.focus();
    expect(document.activeElement).toBe(opener);

    fireEvent.click(opener);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    // hook stole focus into the modal on open
    expect(screen.getByTestId('custom-alerts-modal').contains(document.activeElement)).toBe(true);

    // a clean modal closes without a confirm → unmounts → focus back to opener
    fireEvent.click(screen.getByTestId('close'));
    await waitFor(() => expect(screen.queryByTestId('custom-alerts-modal')).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it('a11y: the focused panel is a labelled dialog (role/aria-modal/aria-labelledby)', async () => {
    const ft = fetchTenant([]);
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    // The ref'd (focused) panel must expose dialog semantics for SR users —
    // matching the sibling tenant-manager modal, not a bare focusable div.
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    // labelled by the visible title (the <h2> carrying the tenant id)
    const labelId = dialog.getAttribute('aria-labelledby');
    expect(labelId).toBeTruthy();
    expect(document.getElementById(labelId as string)?.textContent).toMatch(/db-a/);
  });

  it('Reef 8 via Esc: Escape with unsaved changes prompts a confirm (stays open on cancel)', async () => {
    // Regression guard for the stale-closure trap: the hook subscribes ONCE
    // (constant modalType), so a direct `requestClose` would freeze at mount
    // (isDirty=false) and let Esc close silently. The ref keeps it fresh, so
    // Esc after an edit must see isDirty=true and fire the confirm.
    const onClose = vi.fn();
    await renderDirty(onClose);
    // Escape → hook routes to the LATEST requestClose → the dialog asks
    fireEvent.keyDown(screen.getByTestId('custom-alerts-modal'), { key: 'Escape' });
    const dialog = await screen.findByTestId('confirm-dialog');
    // Esc on the dialog cancels it only: the editor's own Esc handler does not
    // see it (no second question, no close).
    fireEvent.keyDown(dialog, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('confirm-dialog')).toBeNull());
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('custom-alerts-modal')).toBeInTheDocument();
  });

  it('Esc on a clean modal closes without a confirm', async () => {
    const onClose = vi.fn();
    const ft = fetchTenant([]);
    renderInShell(<CustomAlertsModal tenantId="db-a" onClose={onClose} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
    await waitFor(() => expect(screen.getByTestId('add')).toBeInTheDocument());
    fireEvent.keyDown(screen.getByTestId('custom-alerts-modal'), { key: 'Escape' });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.queryByTestId('confirm-dialog')).toBeNull(); // not dirty
  });
});

// #4800: the default save sends the base hash as the X-DA-Base-Hash header —
// tenant-api refuses a body base_hash as an unknown field.
describe('CustomAlertsModal default save', () => {
  it('sends X-DA-Base-Hash and a body without base_hash', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(wire(200, apiFixture('PutCustomAlertsResponse', { source_hash: 'h2' }))));
    vi.stubGlobal('fetch', fetchMock);
    try {
      const ft = fetchTenant([{ recipe: 'threshold', name: 'a', metric: 'm', threshold: '1', window: '5m' }], 'h1');
      render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} />);
      await waitFor(() => expect(screen.getByTestId('save')).toBeInTheDocument());
      await touch();
      fireEvent.click(screen.getByTestId('save'));
      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      const [url, init] = fetchMock.mock.calls[0] as any[];
      expect(String(url)).toMatch(/\/api\/v1\/tenants\/db-a\/custom-alerts$/);
      expect(init.method).toBe('PUT');
      expect(init.headers['X-DA-Base-Hash']).toBe('h1');
      const body = JSON.parse(init.body);
      expect(Object.keys(body)).toEqual(['custom_alerts']);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('CustomAlertsModal — a load that fails', () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it('an HTTP answer: says what could not be read, the status as detail, and what to do — as an alert', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(wire(404, { error: 'not found' }))));
    render(<CustomAlertsModal tenantId="t-x" onClose={() => {}} fetchMetrics={mockMetrics([])} />);
    const err = await screen.findByTestId('load-error');
    expect(err).toHaveAttribute('role', 'alert');
    expect(err).toHaveTextContent(
      "Could not read this tenant's custom alerts (tenant-api answered 404). Check that tenant-api is deployed and reachable, then try again.");
    expect(err.textContent).not.toMatch(/load failed/i);
    expect(err.textContent!.startsWith('HTTP')).toBe(false);
  });

  it('no answer at all: names that tenant-api could not be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))));
    render(<CustomAlertsModal tenantId="t-x" onClose={() => {}} fetchMetrics={mockMetrics([])} />);
    const err = await screen.findByTestId('load-error');
    expect(err).toHaveTextContent("Could not read this tenant's custom alerts (Could not reach tenant-api). Check");
  });

  it('the ✕ button is named Close', async () => {
    render(<CustomAlertsModal tenantId="t-x" onClose={() => {}} fetchTenant={fetchTenant([])} fetchMetrics={mockMetrics([])} />);
    expect(screen.getByTestId('close')).toHaveAccessibleName('Close');
  });
});

describe('CustomAlertsModal — unchanged, discard, conflict, committed-but-not-reloaded', () => {
  const rec = (name: string, threshold = '1') => ({ recipe: 'threshold', name, metric: 'm', threshold, window: '5m' });

  it('Save and Discard are off until something changes, and say why', async () => {
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={fetchTenant([rec('a')])} fetchMetrics={mockMetrics([])} />);
    const save = await screen.findByTestId('save');
    expect(save).toBeDisabled();
    expect(screen.getByTestId('discard')).toBeDisabled();
    expect(save.getAttribute('aria-describedby')).toBe(screen.getByTestId('unchanged').id);
    fireEvent.click(screen.getByTestId('delete-a'));
    expect(save).toBeEnabled();
    expect(screen.getByTestId('discard')).toBeEnabled();
    expect(screen.queryByTestId('unchanged')).toBeNull();
  });

  it('Discard changes asks, then puts the list back as loaded; Keep editing keeps the edits', async () => {
    renderInShell(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={fetchTenant([rec('a'), rec('b')])} fetchMetrics={mockMetrics([])} />);
    await screen.findByTestId('recipe-a');
    fireEvent.click(screen.getByTestId('delete-a'));
    fireEvent.click(screen.getByTestId('discard'));
    await answerConfirm('Keep editing');
    await waitFor(() => expect(screen.queryByTestId('confirm-dialog')).toBeNull());
    expect(screen.queryByTestId('recipe-a')).toBeNull();
    fireEvent.click(screen.getByTestId('discard'));
    const dialog = await screen.findByTestId('confirm-dialog');
    expect(within(dialog).getByTestId('confirm-consequence').textContent).toMatch(/not touched/);
    await answerConfirm('Discard changes');
    await waitFor(() => expect(screen.getByTestId('recipe-a')).toBeInTheDocument());
    expect(screen.getByTestId('save')).toBeDisabled();
  });

  async function conflictThenCompare(current: any[]) {
    const ft = vi.fn()
      .mockResolvedValueOnce(apiFixture('TenantDetail', { custom_alerts: [rec('a'), rec('b')], source_hash: 'h1' }))
      .mockResolvedValueOnce(apiFixture('TenantDetail', { custom_alerts: current, source_hash: 'h9' }));
    const save = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 409, data: apiFixture('ErrorResponse', { error: 'updated', code: 'CONFLICT', current_source_hash: 'h9' }) })
      .mockResolvedValueOnce({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', { source_hash: 'h10' }) });
    render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={ft} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await screen.findByTestId('recipe-a');
    fireEvent.click(screen.getByTestId('delete-a')); // mine: [b]
    fireEvent.click(screen.getByTestId('save'));
    await screen.findByTestId('conflict');
    fireEvent.click(screen.getByTestId('conflict-reload'));
    await screen.findByTestId('conflict-diff');
    expect(ft).toHaveBeenCalledTimes(2);
    return save;
  }

  it('409: loads the current version in the dialog and shows what differs, by name', async () => {
    // current: a changed, b as before, c added; mine: b only
    await conflictThenCompare([rec('a', '9'), rec('b'), rec('c')]);
    expect(screen.getByTestId('conflict-only-current').textContent).toMatch(/a, c/);
    expect(screen.queryByTestId('conflict-only-mine')).toBeNull();
    expect(screen.queryByTestId('conflict-changed')).toBeNull();
    expect(screen.getByTestId('recipe-b')).toBeInTheDocument(); // my list still on screen
    expect(screen.queryByTestId('recipe-c')).toBeNull();
  });

  it('409 → Keep mine: the next save is based on the current hash and sends my list', async () => {
    const save = await conflictThenCompare([rec('b', '5')]);
    expect(screen.getByTestId('conflict-changed').textContent).toMatch(/b/);
    fireEvent.click(screen.getByTestId('conflict-keep-mine'));
    expect(screen.queryByTestId('conflict')).toBeNull();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect(save.mock.calls[1][1].custom_alerts).toEqual([rec('b')]);
    expect(save.mock.calls[1][2]).toBe('h9');
  });

  it('409 → Use the current version: the list becomes it, with nothing to save', async () => {
    const save = await conflictThenCompare([rec('a'), rec('b'), rec('c')]);
    fireEvent.click(screen.getByTestId('conflict-take-current'));
    expect(screen.getByTestId('recipe-c')).toBeInTheDocument();
    expect(screen.getByTestId('recipe-a')).toBeInTheDocument();
    expect(screen.getByTestId('save')).toBeDisabled();
    expect(save).toHaveBeenCalledTimes(1);
  });

  it('a 503 STATE_RELOAD_FAILED with committed: true reads as saved, not as a failure', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(wire(503, apiFixture('ErrorResponse', {
        error: 'the change was saved, but this server could not load it yet', code: 'STATE_RELOAD_FAILED', committed: true,
      }))));
    vi.stubGlobal('fetch', fetchMock);
    try {
      render(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={fetchTenant([rec('a')])} fetchMetrics={mockMetrics([])} />);
      await screen.findByTestId('recipe-a');
      fireEvent.click(screen.getByTestId('delete-a'));
      fireEvent.click(screen.getByTestId('save'));
      const notice = await screen.findByTestId('notice');
      expect(notice.textContent).toMatch(/Saved and committed/);
      expect(notice.textContent).toMatch(/could not load it yet/);
      expect(screen.queryByTestId('save-error')).toBeNull();
      expect(screen.getByTestId('save')).toBeDisabled(); // nothing left to save
    } finally {
      vi.unstubAllGlobals();
    }
  });

  // ADR-301: PR write-back mode — nothing changes until the PR/MR is merged.
  async function saveAnswered(answer: any) {
    const save = vi.fn(() => Promise.resolve(answer));
    renderInShell(<CustomAlertsModal tenantId="db-a" onClose={() => {}} fetchTenant={fetchTenant([rec('a')])} fetchMetrics={mockMetrics([])} saveCustomAlerts={save} />);
    await screen.findByTestId('recipe-a');
    fireEvent.click(screen.getByTestId('delete-a'));
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    return save;
  }

  it('pending_review: says it waits for the PR, with its link, not that it is saved', async () => {
    const save = await saveAnswered({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', {
      status: 'pending_review', source_hash: 'h1', pr_url: 'https://example/pr/9', pr_number: 9, warnings: ['w1'] }) });
    const box = await screen.findByTestId('pending-review');
    expect(box.textContent).toMatch(/not in effect yet/);
    expect(within(box).getByTestId('pr-link')).toHaveAttribute('href', 'https://example/pr/9');
    expect(screen.queryByTestId('notice')).toBeNull();
    expect(screen.getByTestId('deprecation-warnings').textContent).not.toMatch(/Saved/);
    expect(screen.getByTestId('save')).toBeDisabled();
    // The next save is still based on the file as it is.
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect((save.mock.calls as any[])[1][2]).toBe('h1');
  });

  it('discarding or failing a later edit keeps the pending notice: the list shown still waits for the PR', async () => {
    const save = await saveAnswered({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', {
      status: 'pending_review', source_hash: 'h1', pr_url: 'https://example/pr/9', pr_number: 9 }) });
    await screen.findByTestId('pending-review');
    await touch();
    save.mockResolvedValueOnce({ ok: false, status: 409, data: apiFixture('ErrorResponse', { error: 'pending_pr_exists', code: 'PENDING_PR_EXISTS' }) });
    fireEvent.click(screen.getByTestId('save'));
    await screen.findByTestId('save-error');
    expect(screen.getByTestId('pending-review')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('discard'));
    await answerConfirm('Discard changes');
    await waitFor(() => expect(screen.queryByTestId('recipe-zz_touch')).toBeNull());
    expect(within(screen.getByTestId('pending-review')).getByTestId('pr-link')).toHaveAttribute('href', 'https://example/pr/9');
    // A save that lands without a PR ends it.
    save.mockResolvedValueOnce({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', { status: 'no_changes', source_hash: 'h1' }) });
    await touch();
    fireEvent.click(screen.getByTestId('save'));
    await screen.findByTestId('notice');
    expect(screen.queryByTestId('pending-review')).toBeNull();
  });

  it('no_changes: says no PR was opened', async () => {
    await saveAnswered({ ok: true, status: 200, data: apiFixture('PutCustomAlertsResponse', { status: 'no_changes', source_hash: 'h1' }) });
    expect((await screen.findByTestId('notice')).textContent).toMatch(/no PR was opened/);
    expect(screen.queryByTestId('pending-review')).toBeNull();
  });

  it('PENDING_PR_EXISTS: keeps the edits and links the open PR', async () => {
    await saveAnswered({ ok: false, status: 409, data: apiFixture('ErrorResponse', {
      error: 'pending_pr_exists', code: 'PENDING_PR_EXISTS', existing_pr_url: 'https://example/pr/7', pr_number: 7, message: 'merge or close it first' }) });
    const box = await screen.findByTestId('save-error');
    expect(box.textContent).toMatch(/merge or close it first/);
    expect(box.textContent).not.toMatch(/pending_pr_exists/);
    expect(within(box).getByTestId('pr-link')).toHaveAttribute('href', 'https://example/pr/7');
    expect(screen.queryByTestId('conflict')).toBeNull();
    expect(screen.queryByTestId('recipe-a')).toBeNull(); // my edit is still there
  });
});
