/**
 * Every portal input that takes a tenant id checks it against the one rule
 * (_common/validation/tenant-id.js, generated from the tenant-config schema),
 * and says what is wrong instead of rewriting or forwarding a bad id:
 *   - CI/CD wizard "Configure Tenants": `Prod_DB` is refused, not turned into
 *     `prod-db` behind the operator's back;
 *   - CLI Playground: the `tenant` positional, `--tenant` and `--tenants`;
 *   - Recipe Builder: a `?tenant_id=` that is not a tenant id is ignored (not
 *     sent to tenant-api, not written into the YAML snippet).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
import CICDSetupWizard from '../src/interactive/tools/cicd-setup-wizard.jsx';
import CLIPlayground from '../src/interactive/tools/cli-playground.jsx';
import RecipeBuilder from '../src/interactive/tools/recipe-builder.jsx';
import { COMMANDS } from '../src/interactive/tools/cli-playground/commands.js';
import { tenantFieldError } from '../src/interactive/tools/cli-playground/tenant-fields.js';
import { TENANT_ID_DESCRIPTION } from '../src/interactive/tools/_common/validation/tenant-id.js';

afterEach(() => {
  window.history.replaceState(null, '', '/');
  window.location.hash = '';
});

describe('CI/CD wizard — tenant names', () => {
  function openTenantsStep() {
    render(<CICDSetupWizard />);
    for (let i = 0; i < 3; i++) fireEvent.click(screen.getByTestId('cicd-next'));
    return screen.getByLabelText('Tenant name') as HTMLInputElement;
  }
  const added = () => {
    const list = screen.queryByRole('list', { name: 'Added tenants' });
    return list ? within(list).getAllByRole('listitem').map((li) => li.querySelector('code')!.textContent) : [];
  };

  it('refuses a name that is not a tenant id, keeps it in the box and says why', () => {
    const input = openTenantsStep();
    fireEvent.change(input, { target: { value: 'Prod_DB' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(added()).toEqual([]);
    expect(input.value).toBe('Prod_DB');
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByRole('alert').textContent).toBe(TENANT_ID_DESCRIPTION);
  });

  it('adds a valid id as typed and clears the error once the text changes', () => {
    const input = openTenantsStep();
    fireEvent.change(input, { target: { value: 'Prod_DB' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.change(input, { target: { value: ' prod-db ' } });
    expect(screen.queryByRole('alert')).toBeNull();
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(added()).toEqual(['prod-db']);
    expect(input.value).toBe('');
  });
});

describe('CLI Playground — tenant fields', () => {
  it('checks every tenant field the commands define, and only those', () => {
    const names = new Set<string>();
    for (const c of Object.values(COMMANDS) as any[]) {
      for (const f of [...c.args, ...c.flags]) names.add(f.name);
    }
    const tenantish = [...names].filter((n) => /tenant/.test(n));
    // The last two name a label and a file, not a tenant.
    const notIds = ['--tenant-config', '--tenant-label'];
    expect(tenantish.sort()).toEqual(['--tenant', ...notIds, '--tenants', 'tenant', 'tenant_id'].sort());
    for (const n of notIds) expect(tenantFieldError(n, 'Bad_ID'), n).toBeNull();
    for (const n of tenantish.filter((x) => !notIds.includes(x))) {
      expect(tenantFieldError(n, 'Bad_ID'), n).toBe(TENANT_ID_DESCRIPTION);
      expect(tenantFieldError(n, 'db-a'), n).toBeNull();
      expect(tenantFieldError(n, ''), n).toBeNull();
    }
    expect(tenantFieldError('--prometheus', 'Bad_ID')).toBeNull();
  });

  it('--tenants checks each comma-separated id', () => {
    expect(tenantFieldError('--tenants', 'db-a,db-b')).toBeNull();
    expect(tenantFieldError('--tenants', 'db-a,DB_B')).toBe(TENANT_ID_DESCRIPTION);
    expect(tenantFieldError('--tenants', 'db-a,')).toBe(TENANT_ID_DESCRIPTION);
  });

  it('a repeatable field checks each space-separated id', () => {
    expect(tenantFieldError('--tenant', 'db-a db-b', true)).toBeNull();
    expect(tenantFieldError('--tenant', 'db-a DB_B', true)).toBe(TENANT_ID_DESCRIPTION);
    expect(tenantFieldError('--tenant', 'db-a db-b')).toBe(TENANT_ID_DESCRIPTION);
  });

  it('marks the input and says why', () => {
    render(<CLIPlayground />);
    const input = screen.getByRole('textbox', { name: 'tenant' });
    fireEvent.change(input, { target: { value: 'Bad_ID' } });
    expect(input.getAttribute('aria-invalid')).toBe('true');
    const msg = screen.getByRole('alert');
    expect(msg.textContent).toBe(TENANT_ID_DESCRIPTION);
    expect(input.getAttribute('aria-describedby')!.split(' ')).toContain(msg.id);
    fireEvent.change(input, { target: { value: 'db-a' } });
    expect(input.getAttribute('aria-invalid')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('Recipe Builder — ?tenant_id=', () => {
  const fetchMetrics = () => vi.fn((_tenant: string, _q: string) => Promise.resolve(['queue_depth']));

  it('ignores a tenant_id that is not a tenant id and says so', async () => {
    window.history.replaceState(null, '', '/?tenant_id=Bad_ID');
    const fm = fetchMetrics();
    render(<RecipeBuilder fetchMetrics={fm} />);
    expect(screen.getByTestId('recipe-bad-tenant-id').textContent).toContain('"Bad_ID" is not a tenant id');
    vi.useFakeTimers();
    try {
      fireEvent.change(screen.getByTestId('field-metric'), { target: { value: 'queue' } });
      await vi.advanceTimersByTimeAsync(400); // past the suggestion debounce
    } finally {
      vi.useRealTimers();
    }
    expect(fm).not.toHaveBeenCalled();
  });

  it('uses a valid tenant_id', async () => {
    window.history.replaceState(null, '', '/?tenant_id=db-a');
    const fm = fetchMetrics();
    render(<RecipeBuilder fetchMetrics={fm} />);
    expect(screen.queryByTestId('recipe-bad-tenant-id')).toBeNull();
    fireEvent.change(screen.getByTestId('field-metric'), { target: { value: 'queue' } });
    await waitFor(() => expect(fm).toHaveBeenCalled());
    expect(fm.mock.calls[0][0]).toBe('db-a');
  });
});
