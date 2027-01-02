/**
 * The batch maintenance / silent dialog: what it sends for each action, which
 * tenants it leaves out, and what it says of each answer; and, on the page,
 * when it can be opened at all.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';
import { OperationalModeModal } from '../src/interactive/tools/tenant-manager/components/OperationalModeModal.jsx';
import { toLocalInput } from '../src/interactive/tools/tenant-manager/utils/mode-expiry.js';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell } from './helpers/in-shell';
import { stubFetch, wire } from './helpers/fetch-stub';

const NOW = new Date('2026-09-25T10:00:00.123Z');
const DAY_LATER = '2026-09-26T10:00:00Z';

type Tenant = { name: string; configError?: string; pendingPR?: any; expired?: boolean };

function open(kind: string, tenants: Tenant[], answer: () => Response = () => wire(200, done(tenants)), props = {}) {
  const fetchFn = stubFetch(answer);
  const onWritten = vi.fn();
  const onClose = vi.fn();
  renderInShell(<OperationalModeModal kind={kind} tenants={tenants} prMode={false} onClose={onClose}
    onWritten={onWritten} now={NOW} {...props} />);
  return { fetchFn, onWritten, onClose };
}

const done = (tenants: Tenant[], extra = {}) => apiFixture('BatchResponse', {
  status: 'completed', results: tenants.map((x) => ({ tenant_id: x.name, status: 'ok' })), summary: '', ...extra,
});
const sent = (fetchFn: any, i = 0) => apiFixture('BatchRequest', JSON.parse(fetchFn.mock.calls[i][1].body)).operations;
const submit = () => screen.getByTestId('mode-submit') as HTMLButtonElement;

afterEach(() => { vi.unstubAllGlobals(); });

describe('OperationalModeModal — what is sent', () => {
  it.each([
    ['maintenance', { action: 'start', expires: DAY_LATER }],
    ['silent', { action: 'start', expires: DAY_LATER, target: 'all' }],
  ])('%s: start ends 24 hours later by default, one operation per tenant', async (kind, op) => {
    const { fetchFn, onWritten } = open(kind, [{ name: 't-a' }, { name: 't-b' }]);
    expect(submit()).toHaveTextContent('Apply to 2 tenants');
    fireEvent.click(submit());
    await screen.findByTestId('written');
    expect(fetchFn.mock.calls[0][0]).toBe('/api/v1/tenants/batch');
    expect(sent(fetchFn)).toEqual([{ tenant_id: 't-a', [kind]: op }, { tenant_id: 't-b', [kind]: op }]);
    expect(onWritten).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('mode-submit')).toBeNull();
  });

  it('start sends the chosen end, target and reason', async () => {
    const { fetchFn } = open('silent', [{ name: 't-a' }]);
    fireEvent.change(screen.getByTestId('mode-until'), { target: { value: toLocalInput('2026-09-25T12:30:00Z') } });
    fireEvent.change(screen.getByLabelText('Which alerts'), { target: { value: 'warning' } });
    fireEvent.change(screen.getByLabelText('Reason (optional)'), { target: { value: ' migration ' } });
    fireEvent.click(submit());
    await screen.findByTestId('written');
    expect(sent(fetchFn)[0].silent).toEqual({ action: 'start', expires: '2026-09-25T12:30:00Z', target: 'warning', reason: 'migration' });
  });

  it.each(['', toLocalInput('2026-09-25T09:00:00Z')])('an end of %j cannot be sent', (value) => {
    open('silent', [{ name: 't-a' }]);
    fireEvent.change(screen.getByTestId('mode-until'), { target: { value } });
    expect(submit()).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('must be in the future');
  });

  it('end early sends the action alone, whatever the end-time field held', async () => {
    const { fetchFn } = open('maintenance', [{ name: 't-a' }]);
    fireEvent.change(screen.getByTestId('mode-until'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('mode-action-end'));
    fireEvent.click(submit());
    await screen.findByTestId('written');
    expect(sent(fetchFn)).toEqual([{ tenant_id: 't-a', maintenance: { action: 'end' } }]);
  });

  it('remove expired is offered only when something has expired, and goes to those tenants only', async () => {
    const { fetchFn } = open('silent', [{ name: 't-a' }, { name: 't-old', expired: true }]);
    fireEvent.click(screen.getByTestId('mode-action-clear_expired'));
    expect(screen.getByTestId('modal-excluded')).toHaveTextContent('t-a: nothing has expired');
    fireEvent.click(submit());
    await screen.findByTestId('written');
    expect(sent(fetchFn)).toEqual([{ tenant_id: 't-old', silent: { action: 'clear_expired' } }]);
  });

  it('nothing expired: no such action (control)', () => {
    open('silent', [{ name: 't-a' }]);
    expect(screen.queryByTestId('mode-action-clear_expired')).toBeNull();
  });
});

describe('OperationalModeModal — focus (#4898)', () => {
  it('stays on the button while sending, then goes to Close', async () => {
    const { fetchFn } = open('maintenance', [{ name: 't-a' }]);
    submit().focus();
    fireEvent.click(submit());
    expect(submit()).toHaveAttribute('aria-disabled', 'true');
    expect(submit()).toHaveFocus();
    fireEvent.click(submit());
    await screen.findByTestId('written');
    expect(fetchFn).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus();
  });
});

describe('OperationalModeModal — left out', () => {
  it('an unusable file and a waiting PR are listed and not sent', async () => {
    const { fetchFn } = open('silent', [{ name: 't-bad', configError: 'malformed_yaml' }, { name: 't-pr', pendingPR: { number: 7 } }, { name: 't-a' }]);
    const box = screen.getByTestId('modal-excluded');
    expect(box).toHaveTextContent(/t-bad: .*not valid YAML.*malformed_yaml/);
    expect(box).toHaveTextContent('t-pr: PR #7');
    expect(box).not.toHaveTextContent('t-a');
    fireEvent.click(submit());
    await screen.findByTestId('written');
    expect(sent(fetchFn).map((op: any) => op.tenant_id)).toEqual(['t-a']);
  });

  it('nobody left: nothing to send', () => {
    open('silent', [{ name: 't-bad', configError: 'malformed_yaml' }]);
    expect(submit()).toBeDisabled();
  });

  it('more tenants than one batch takes cannot be sent', () => {
    open('silent', Array.from({ length: 1001 }, (_, i) => ({ name: `t-${i}` })));
    expect(submit()).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('At most 1000 tenants');
  });
});

describe('OperationalModeModal — answers', () => {
  const PENDING = apiFixture('BatchResponse', {
    status: 'pending_review', results: [{ tenant_id: 't-a', status: 'included' }], summary: '',
    pr_url: 'https://forge.example/pr/9', pr_number: 9, warnings: ['NOTICE: tenant=t-a: something to know'],
  });

  it('PR write-back: says before and after that a late merge does nothing, links the PR, shows notices', async () => {
    const { onWritten } = open('maintenance', [{ name: 't-a' }], () => wire(202, PENDING), { prMode: true });
    expect(screen.getByTestId('pr-note')).toHaveTextContent('if that is after the end time, it never does');
    fireEvent.click(submit());
    const box = await screen.findByTestId('pending-review');
    expect(box).toHaveTextContent('never takes effect unless it is merged before');
    expect(within(box).getByRole('link')).toHaveAttribute('href', 'https://forge.example/pr/9');
    expect(screen.getByTestId('warnings')).toHaveTextContent('something to know');
    expect(onWritten).not.toHaveBeenCalled();
  });

  it('direct mode shows each operation\'s notices', async () => {
    open('silent', [{ name: 't-a' }], () => wire(200, done([], { results: [{ tenant_id: 't-a', status: 'ok', warnings: ['NOTICE: x'] }] })));
    fireEvent.click(submit());
    expect(await screen.findByTestId('warnings')).toHaveTextContent('NOTICE: x');
    expect(screen.queryByTestId('pr-note')).toBeNull();
  });

  it('a refused batch names who was refused and why, and sends the rest on request', async () => {
    let first = true;
    const { fetchFn, onWritten } = open('silent', [{ name: 't-a' }, { name: 't-git' }], () => {
      if (!first) return wire(200, done([{ name: 't-a' }]));
      first = false;
      return wire(422, apiFixture('BatchResponse', { status: 'rejected', summary: '1 failed, 1 not applied', results: [
        { tenant_id: 't-a', status: 'not_applied', message: 'not applied' },
        { tenant_id: 't-git', status: 'error', code: 'BAD_REQUEST', message: 'silent mode is already on with no end' },
      ] }));
    });
    fireEvent.click(submit());
    const box = await screen.findByTestId('mode-error');
    expect(box).toHaveTextContent('Nothing was written');
    expect(box).toHaveTextContent(/t-git: .*already on with no end/);
    expect(box).not.toHaveTextContent('t-a:');
    expect(onWritten).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('mode-submit-rest'));
    await screen.findByTestId('written');
    expect(sent(fetchFn, 1).map((op: any) => op.tenant_id)).toEqual(['t-a']);
  });

  it('a batch refused for another tenant\'s problem says so', async () => {
    open('silent', [{ name: 't-a' }], () => wire(422, apiFixture('BatchResponse', {
      status: 'rejected', summary: '1 failed', findings_compared_with_base: true, unrelated_findings_withheld: 1,
      results: [{ tenant_id: 't-a', status: 'error', code: 'GENERATOR_FINDINGS', message: 'refused' }],
    })));
    fireEvent.click(submit());
    expect(await screen.findByTestId('mode-error')).toHaveTextContent(/not in the tenant you changed/);
  });

  it('a tenant refused in an earlier round is not sent again with the rest', async () => {
    const refusals = ['t-a', 't-b'];
    const { fetchFn } = open('silent', [{ name: 't-a' }, { name: 't-b' }, { name: 't-c' }], () => {
      const name = refusals.shift();
      return name ? wire(422, apiFixture('BatchResponse', { status: 'rejected', summary: '', results: [{ tenant_id: name, status: 'error', code: 'FORBIDDEN', message: 'no' }] }))
        : wire(200, done([{ name: 't-c' }]));
    });
    fireEvent.click(submit());
    fireEvent.click(await screen.findByTestId('mode-submit-rest'));
    await waitFor(() => expect(screen.getByTestId('mode-submit-rest')).toHaveTextContent('other 1'));
    expect(screen.getByTestId('mode-error')).toHaveTextContent(/t-a: .*t-b: /);
    fireEvent.click(screen.getByTestId('mode-submit-rest'));
    await screen.findByTestId('written');
    expect(sent(fetchFn, 2).map((op: any) => op.tenant_id)).toEqual(['t-c']);
  });

  it('a failure with no per-tenant reason shows the server\'s, and can be sent again', async () => {
    open('silent', [{ name: 't-a' }], () => wire(503, apiFixture('ErrorResponse', { error: 'busy', code: 'WRITE_OVERLOADED' })));
    fireEvent.click(submit());
    expect((await screen.findByTestId('mode-error')).textContent).not.toBe('');
    expect(screen.queryByTestId('mode-submit-rest')).toBeNull();
    expect(submit()).toBeEnabled();
  });
});

describe('TenantManager — opening the dialog', () => {
  const me = (extra = {}) => apiFixture('MeResponse', {
    email: 'w@example.com', user: 'w', groups: ['g'], accessible_tenants: ['*'], accessible_environments: ['*'],
    accessible_domains: ['*'], permissions: { g: ['read', 'write'] }, ...extra,
  });
  const search = apiFixture('SearchResponse', {
    items: [{ id: 't-a', environment: 'prod', config_derived: { silent_targets: [], maintenance_active: false, expired_modes: ['silent'] } }],
    total_matched: 1, page_size: 500, next_offset: null,
  });

  async function select(meBody: unknown) {
    const fetchFn = stubFetch((url, init) => {
      if (init?.method === 'POST') return wire(200, done([{ name: 't-a' }]));
      if (url.startsWith('/api/v1/me')) return wire(200, meBody);
      if (url.startsWith('/api/v1/tenants/search')) return wire(200, search);
      if (url.startsWith('/api/v1/groups') || url.startsWith('/api/v1/views')) return wire(200, []);
      return wire(404, {});
    });
    render(<TenantManager />);
    fireEvent.click(await screen.findByLabelText('Select t-a'));
    return { fetchFn, opener: await screen.findByRole('button', { name: 'Silent mode' }) };
  }

  it('the card marks an expired setting; a write re-reads the list; Esc closes and returns the focus', async () => {
    const { fetchFn, opener } = await select(me());
    expect(screen.getByTestId('tenant-mode-expired')).toBeInTheDocument();
    await waitFor(() => expect(opener).toBeEnabled());
    opener.focus();
    fireEvent.click(opener);
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));
    const searches = () => fetchFn.mock.calls.filter(([u]: any[]) => String(u).startsWith('/api/v1/tenants/search')).length;
    const before = searches();
    fireEvent.click(within(dialog).getByTestId('mode-action-clear_expired'));
    fireEvent.click(within(dialog).getByTestId('mode-submit'));
    await within(dialog).findByTestId('written');
    await waitFor(() => expect(searches()).toBe(before + 1));
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it('a selected tenant a new search leaves out keeps what is known of it', async () => {
    const other = { ...search, items: [{ id: 't-b' }] };
    stubFetch((url) => {
      if (url.startsWith('/api/v1/me')) return wire(200, me());
      if (url.startsWith('/api/v1/tenants/search')) return wire(200, url.includes('q=') ? other : search);
      if (url.startsWith('/api/v1/groups') || url.startsWith('/api/v1/views')) return wire(200, []);
      return wire(404, {});
    });
    render(<TenantManager />);
    fireEvent.click(await screen.findByLabelText('Select t-a'));
    fireEvent.change(screen.getByPlaceholderText(/^Search tenant/), { target: { value: 't-b' } });
    await screen.findByLabelText('Select t-b');
    fireEvent.click(screen.getByRole('button', { name: 'Silent mode' }));
    expect(await screen.findByTestId('mode-action-clear_expired')).toBeInTheDocument();
  });

  it.each([
    ['a deployment that does not deliver writes', { writes_not_delivered: true }, /writeBack\.mode/],
    ['a caller who may only read', { permissions: { g: ['read'] } }, /write permission/],
  ])('%s: the buttons are off and say why', async (_name, extra, why) => {
    const { opener } = await select(me(extra));
    await waitFor(() => expect(opener).toHaveAccessibleDescription(why));
    expect(opener).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Maintenance mode' })).toBeDisabled();
  });
});
