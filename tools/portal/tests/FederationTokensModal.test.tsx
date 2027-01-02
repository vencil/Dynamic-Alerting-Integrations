/**
 * ADR-305 §4 / #1040 S6: federation tokens are issued, listed and revoked
 * from the portal (a tenant admin's human operation), against tenant-api's
 * /api/v1/federation/tokens. Every API body below goes through apiFixture
 * (#2833), so it can only carry what the generated spec says the API sends.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';
import { FederationTokensModal } from '../src/interactive/tools/tenant-manager/components/FederationTokensModal.jsx';
import { signInHeld, SIGN_IN_ATTEMPT_KEY } from '../src/interactive/tools/_common/auth/sign-in.js';
import { apiFetch } from '../src/interactive/tools/_common/api/api-fetch.js';
import { useReportCapability } from '../src/interactive/tools/_common/shell/shell-context.js';
import { wire } from './helpers/fetch-stub';

type Answer = { ok: boolean; status: number; data: any; retryAfter?: string | null };

const record = (over: Record<string, unknown> = {}) => apiFixture('FederationTokenRecord', {
  token_id: 'tok-1',
  tenant_id: 'tenant-x',
  issued_by: 'alice@example.com',
  description: 'grafana pull',
  issued_at: '2026-11-11T10:00:00Z',
  expires_at: '2026-11-12T10:00:00Z',
  ...over,
});

const ok = (data: any, status = 200): Answer => ({ ok: true, status, data });
const fail = (status: number, data: any): Answer => ({ ok: false, status, data });

const ended = (over: Record<string, unknown> = {}) => apiFixture('FederationTokenHistoryEntry', {
  token_id: 'tok-old',
  tenant_id: 'tenant-x',
  capability: 'metrics',
  issued_by: 'alice@example.com',
  issued_at: '2026-11-01T10:00:00Z',
  expires_at: '2026-11-08T10:00:00Z',
  ended_at: '2026-11-05T10:00:00Z',
  end_reason: 'revoked',
  revoked_by: 'bob@example.com',
  ...over,
});
const history = (entries: any[]) => apiFixture('FederationTokenHistoryResponse', { entries, best_effort: true });

function api(over: Partial<Record<'list' | 'issue' | 'revoke' | 'history', any>> = {}) {
  return {
    list: vi.fn(() => Promise.resolve(ok([record()]))),
    history: vi.fn(() => Promise.resolve(ok(history([])))),
    issue: vi.fn(() => Promise.resolve(ok(apiFixture('CreateFederationTokenResponse', {
      token: 'eyJ.signed.jwt',
      record: record({ token_id: 'tok-2', description: 'new one' }),
    }), 201))),
    revoke: vi.fn(() => Promise.resolve(ok({
      status: 'revocation_initiated', token_id: 'tok-1',
      detail: 'revocation propagates to the gateway within ~2 minutes',
    }))),
    ...over,
  };
}

function open(a = api()) {
  render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} api={a} />);
  return { a };
}

// The dialog's own requests (no `api` prop): fetch answers per method, in
// order; the last answer repeats. The ended-token history is its own lane
// (HISTORY, default 404: an older tenant-api), so it never takes a list
// answer. location.assign records leaving for sign-in.
type Wire = { status: number; data: any };
const isHistoryUrl = (url: unknown) => String(url).includes('/federation/tokens/history');
function liveFetch(answers: Partial<Record<'GET' | 'POST' | 'DELETE' | 'HISTORY', Wire[]>>) {
  const seen: Record<string, number> = {};
  if (!answers.HISTORY) answers = { ...answers, HISTORY: [{ status: 404, data: { error: '404 page not found' } }] };
  const f = vi.fn((url: string, init?: RequestInit) => {
    const method = isHistoryUrl(url) ? 'HISTORY' : (init && init.method) || 'GET';
    const list = answers[method as 'GET'] || [{ status: 500, data: null }];
    const i = Math.min(seen[method] = (seen[method] ?? -1) + 1, list.length - 1);
    const { status, data } = list[i];
    return Promise.resolve(wire(status, data));
  });
  vi.stubGlobal('fetch', f);
  return f;
}
const TOKEN_ANSWER = () => ({ token: 'eyJ.signed.jwt', record: record({ token_id: 'tok-2', description: 'new one' }) });
let assign: ReturnType<typeof vi.fn>;
beforeEach(() => {
  window.sessionStorage.clear();
  assign = vi.fn();
  vi.stubGlobal('location', { ...window.location, pathname: '/interactive/', search: '', hash: '', assign });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe('FederationTokensModal — list', () => {
  it('lists the tenant\'s tokens without any signed token', async () => {
    const { a } = open(api({
      list: vi.fn(() => Promise.resolve(ok([record(), record({ token_id: 'tok-l', capability: 'logs', account_id: 7, description: '' })]))),
    }));
    await waitFor(() => expect(screen.getAllByTestId('fed-row')).toHaveLength(2));
    expect(a.list).toHaveBeenCalledWith('tenant-x');
    const [metrics, logs] = screen.getAllByTestId('fed-row');
    expect(metrics.textContent).toContain('tok-1');
    expect(metrics.textContent).toContain('metrics');
    expect(metrics.textContent).toContain('grafana pull');
    expect(metrics.textContent).toContain('alice@example.com');
    expect(logs.textContent).toContain('logs');
    expect(screen.queryByTestId('fed-new-token')).toBeNull();
  });

  it('an empty list says so', async () => {
    open(api({ list: vi.fn(() => Promise.resolve(ok([]))) }));
    await waitFor(() => expect(screen.getByTestId('fed-empty')).toBeInTheDocument());
  });

  it('404: federation is not enabled on this deployment — no issue form', async () => {
    open(api({ list: vi.fn(() => Promise.resolve(fail(404, { error: '404 page not found' }))) }));
    await waitFor(() => expect(screen.getByTestId('fed-unavailable')).toBeInTheDocument());
    expect(screen.queryByTestId('fed-issue')).toBeNull();
  });

  it('403: says why, with the permission remedy, and offers no issue form', async () => {
    open(api({
      list: vi.fn(() => Promise.resolve(fail(403, apiFixture('ErrorResponse', {
        error: 'admin permission required on tenant tenant-x', code: 'FORBIDDEN',
      })))),
    }));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.getByTestId('fed-error').getAttribute('data-remedy')).toBe('permission');
    expect(screen.queryByTestId('fed-issue')).toBeNull();
  });

  it('401: sends the browser to sign in', async () => {
    const f = liveFetch({ GET: [{ status: 401, data: { error: 'unauthorized' } }] });
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    await waitFor(() => expect(assign).toHaveBeenCalledTimes(1));
    expect(f).toHaveBeenCalledWith('/api/v1/federation/tokens?tenant_id=tenant-x');
    expect(screen.queryByTestId('fed-error')).toBeNull();
  });

  it('401 right after signing in: stays and says it is still refused', async () => {
    window.sessionStorage.setItem(SIGN_IN_ATTEMPT_KEY, String(Date.now()));
    liveFetch({ GET: [{ status: 401, data: { error: 'unauthorized' } }] });
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByTestId('fed-error').textContent).toContain('Still refused'));
    expect(assign).not.toHaveBeenCalled();
  });

  it('a 200 that is not a list is reported, not shown as "no tokens"', async () => {
    open(api({ list: vi.fn(() => Promise.resolve(ok({ tokens: [] }))) }));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.queryByTestId('fed-empty')).toBeNull();
  });
});

describe('FederationTokensModal — issue', () => {
  it('issues a metrics token, shows it once, and reloads the list', async () => {
    const { a } = open();
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.change(screen.getByTestId('fed-description'), { target: { value: 'new one' } });
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
    expect(a.issue).toHaveBeenCalledWith({ tenant_id: 'tenant-x', description: 'new one', capability: 'metrics' });
    expect(screen.getByTestId('fed-new-token').textContent).toContain('eyJ.signed.jwt');
    expect(a.list).toHaveBeenCalledTimes(2);
  });

  it('issues a logs token when logs is picked', async () => {
    const { a } = open();
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-capability-logs'));
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(a.issue).toHaveBeenCalled());
    expect(a.issue).toHaveBeenCalledWith({ tenant_id: 'tenant-x', description: '', capability: 'logs' });
  });

  it('a description over 256 characters is refused before sending', async () => {
    const { a } = open();
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.change(screen.getByTestId('fed-description'), { target: { value: 'x'.repeat(257) } });
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(a.issue).not.toHaveBeenCalled();
  });

  it('a refused logs issue (no account registry) shows its remedy and no token', async () => {
    open(api({
      issue: vi.fn(() => Promise.resolve(fail(503, apiFixture('ErrorResponse', {
        error: 'logs federation is not configured on this server', code: 'FEDERATION_NOT_CONFIGURED',
      })))),
    }));
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-capability-logs'));
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.getByTestId('fed-error').textContent).toContain('logs federation is not configured');
    expect(screen.queryByTestId('fed-new-token')).toBeNull();
  });

  it('409 TOKEN_LIMIT_REACHED: says an existing token stands in the way', async () => {
    open(api({
      issue: vi.fn(() => Promise.resolve(fail(409, apiFixture('ErrorResponse', {
        error: 'tenant tenant-x already has 16 active federation tokens', code: 'TOKEN_LIMIT_REACHED',
      })))),
    }));
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.getByTestId('fed-error').getAttribute('data-remedy')).toBe('existing');
  });

  it('429 RATE_LIMITED: says how long to wait, from Retry-After', async () => {
    open(api({
      issue: vi.fn(() => Promise.resolve({
        ...fail(429, apiFixture('ErrorResponse', { error: 'issuance rate limit', code: 'RATE_LIMITED' })),
        retryAfter: '17',
      })),
    }));
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.getByTestId('fed-error').getAttribute('data-remedy')).toBe('retry_after');
    expect(screen.getByTestId('fed-error').textContent).toContain('17');
  });

  it('256 characters count as characters, not UTF-16 units (Go counts runes)', async () => {
    const { a } = open();
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.change(screen.getByTestId('fed-description'), { target: { value: '😀'.repeat(256) } });
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(a.issue).toHaveBeenCalled());
  });

  it('cannot be sent twice while the first is in flight', async () => {
    let resolve: (v: Answer) => void = () => {};
    const issue = vi.fn(() => new Promise<Answer>((r) => { resolve = r; }));
    open(api({ issue }));
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    fireEvent.click(screen.getByTestId('fed-issue'));
    expect(issue).toHaveBeenCalledTimes(1);
    resolve(ok(apiFixture('CreateFederationTokenResponse', { token: 't', record: record() }), 201));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
  });
});

describe('FederationTokensModal — revoke', () => {
  it('asks first, then revokes, reloads and says revocation takes a while', async () => {
    const { a } = open();
    await waitFor(() => expect(screen.getAllByTestId('fed-row')).toHaveLength(1));
    const row = screen.getAllByTestId('fed-row')[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    expect(a.revoke).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    await waitFor(() => expect(a.revoke).toHaveBeenCalledWith('tok-1'));
    await waitFor(() => expect(screen.getByTestId('fed-revoked')).toBeInTheDocument());
    expect(a.list).toHaveBeenCalledTimes(2);
  });

  it('404 on revoke: gone or not yours — the same answer, said once', async () => {
    open(api({ revoke: vi.fn(() => Promise.resolve(fail(404, { error: 'federation token not found: tok-1' }))) }));
    await waitFor(() => expect(screen.getAllByTestId('fed-row')).toHaveLength(1));
    const row = screen.getAllByTestId('fed-row')[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.queryByTestId('fed-revoked')).toBeNull();
  });
});

describe('FederationTokensModal — the one-time token is never dropped silently', () => {
  it('a 401 elsewhere on the page while the issue request is in flight does not leave', async () => {
    let answerIssue: (v: any) => void = () => {};
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (init && init.method === 'POST') return new Promise((r) => { answerIssue = r; });
      if (String(url).startsWith('/api/v1/prs')) return Promise.resolve(wire(401, { error: 'unauthorized' }));
      return Promise.resolve(wire(200, [record()]));
    }));
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect((fetch as any).mock.calls.some((c: any[]) => c[1] && c[1].method === 'POST')).toBe(true));
    // the page's background poll, answered 401 while the token is on its way
    await apiFetch('/api/v1/prs');
    expect(assign).not.toHaveBeenCalled();
    answerIssue(wire(201, TOKEN_ANSWER()));
    await waitFor(() => expect(screen.getByTestId('fed-new-token').textContent).toContain('eyJ.signed.jwt'));
    expect(assign).not.toHaveBeenCalled();
  });

  it('a 401 on the issue request itself still sends the browser to sign in', async () => {
    liveFetch({
      GET: [{ status: 200, data: [record()] }],
      POST: [{ status: 401, data: { error: 'unauthorized' } }],
    });
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(assign).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('fed-error')).toBeNull();
  });

  async function issueOne(a = api()) {
    const onClose = vi.fn();
    render(<FederationTokensModal tenantId="tenant-x" onClose={onClose} api={a} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
    return { onClose, a };
  }

  it('Close asks first while the token is shown; "close anyway" closes', async () => {
    const { onClose } = await issueOne();
    fireEvent.click(screen.getByTestId('fed-close'));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('fed-close-anyway'));
    expect(onClose).toHaveBeenCalled();
  });

  it('Esc asks first too', async () => {
    const { onClose } = await issueOne();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.getByTestId('fed-close-confirm')).toBeInTheDocument());
    expect(onClose).not.toHaveBeenCalled();
  });

  it('after "I have saved it", Close closes at once and Issue is enabled again', async () => {
    const { onClose } = await issueOne();
    expect((screen.getByTestId('fed-issue') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByTestId('fed-token-saved'));
    expect(screen.queryByTestId('fed-new-token')).toBeNull();
    expect((screen.getByTestId('fed-issue') as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByTestId('fed-close'));
    expect(onClose).toHaveBeenCalled();
  });

  it('a 401 while the token is shown does not leave for sign-in', async () => {
    liveFetch({
      GET: [{ status: 200, data: [record()] }],
      POST: [{ status: 201, data: TOKEN_ANSWER() }],
      DELETE: [{ status: 401, data: { error: 'unauthorized' } }],
    });
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
    const row = screen.getAllByTestId('fed-row')[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(assign).not.toHaveBeenCalled();
    expect(screen.getByTestId('fed-new-token').textContent).toContain('eyJ.signed.jwt');
  });
});

describe('FederationTokensModal — other states', () => {
  it('a list 401 right after signing in shows the refusal, not "Loading…" forever', async () => {
    window.sessionStorage.setItem(SIGN_IN_ATTEMPT_KEY, String(Date.now()));
    open(api({ list: vi.fn(() => Promise.resolve(fail(401, { error: 'unauthorized' }))) }));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(screen.queryByText('Loading…')).toBeNull();
  });

  it('without a tenant id it asks for one (a removed tenant has no card), then lists it', async () => {
    const a = api();
    render(<FederationTokensModal tenantId="" onClose={() => {}} api={a} />);
    expect(a.list).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId('fed-tenant-id'), { target: { value: ' gone-tenant ' } });
    fireEvent.click(screen.getByTestId('fed-tenant-open'));
    await waitFor(() => expect(a.list).toHaveBeenCalledWith('gone-tenant'));
    await waitFor(() => expect(screen.getAllByTestId('fed-row')).toHaveLength(1));
  });
});

describe('FederationTokensModal — CodeRabbit review (#3740)', () => {
  it('Close is ignored while the issue request is in flight; the token then shows', async () => {
    let resolve: (v: Answer) => void = () => {};
    const issue = vi.fn(() => new Promise<Answer>((r) => { resolve = r; }));
    const onClose = vi.fn();
    render(<FederationTokensModal tenantId="tenant-x" onClose={onClose} api={api({ issue })} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    fireEvent.click(screen.getByTestId('fed-close'));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    resolve(ok(apiFixture('CreateFederationTokenResponse', { token: 'tok-late', record: record() }), 201));
    await waitFor(() => expect(screen.getByTestId('fed-new-token').textContent).toContain('tok-late'));
  });

  it('a 401 on the reload right after issuing keeps the token and does not sign in', async () => {
    const f = liveFetch({
      GET: [{ status: 200, data: [record()] }, { status: 401, data: { error: 'unauthorized' } }],
      POST: [{ status: 201, data: TOKEN_ANSWER() }],
    });
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(f.mock.calls.filter((c) => !c[1] && !isHistoryUrl(c[0])).length).toBe(2));
    await waitFor(() => expect(screen.getByTestId('fed-error')).toBeInTheDocument());
    expect(assign).not.toHaveBeenCalled();
    expect(screen.getByTestId('fed-new-token').textContent).toContain('eyJ.signed.jwt');
    // still copyable: the copy button writes the issued token to the clipboard
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    fireEvent.click(screen.getByTestId('fed-copy-token'));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect(String(writeText.mock.calls[0][0])).toContain('eyJ.signed.jwt');
    expect(assign).not.toHaveBeenCalled();
  });

  it('holds sign-in for the whole page while the token is shown, and lets go after', async () => {
    const { unmount } = render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} api={api()} />);
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeInTheDocument());
    expect(signInHeld()).toBe(false);
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
    expect(signInHeld()).toBe(true);
    fireEvent.click(screen.getByTestId('fed-token-saved'));
    expect(signInHeld()).toBe(false);
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
    expect(signInHeld()).toBe(true);
    unmount();
    expect(signInHeld()).toBe(false);
  });
});

describe('FederationTokensModal — expiry and rotation', () => {
  const NOW = Date.parse('2026-11-10T10:00:00Z');
  const at = (days: number) => new Date(NOW + days * 86400000).toISOString().replace(/\.\d{3}Z$/, 'Z');

  function openAt(a = api()) {
    renderInShell(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} api={a} now={() => NOW} />);
    return a;
  }

  const hoursAt = (h: number) => at(h / 24);

  it('says how long each token has left, and marks one with under a third of its lifetime left', async () => {
    openAt(api({
      list: vi.fn(() => Promise.resolve(ok([
        // tenant-api's default 4h token, just issued: a whole lifetime left
        record({ token_id: 'fresh-4h', issued_at: hoursAt(-0.25), expires_at: hoursAt(3.75) }),
        // the same 4h token with 1h left (< 4h/3)
        record({ token_id: 'late-4h', issued_at: hoursAt(-3), expires_at: hoursAt(1) }),
        // a 90-day token with 80.5 days left: far from a third, so not marked
        record({ token_id: 'long', issued_at: at(-9.5), expires_at: at(80.5) }),
        // a 90-day token with 29 days left (< 30)
        record({ token_id: 'long-late', issued_at: at(-61), expires_at: at(29) }),
      ]))),
    }));
    const rows = await screen.findAllByTestId('fed-row');
    expect(within(rows[0]).getByTestId('fed-expiry').textContent).toMatch(/under a day left \(about 4 h\)/);
    expect(within(rows[0]).queryByTestId('fed-expiring')).toBeNull();
    expect(within(rows[1]).getByTestId('fed-expiring').textContent).toMatch(/^Expires soon: under a day left \(about 1 h\)/);
    expect(within(rows[2]).getByTestId('fed-expiry').textContent).toBe('80 days left');
    expect(within(rows[2]).queryByTestId('fed-expiring')).toBeNull();
    expect(within(rows[3]).getByTestId('fed-expiring').textContent).toBe('Expires soon: 29 days left');
  });

  it('a third is the boundary: exactly a third left is not marked', async () => {
    openAt(api({
      list: vi.fn(() => Promise.resolve(ok([
        record({ token_id: 'third', issued_at: hoursAt(-2), expires_at: hoursAt(1) }),
      ]))),
    }));
    const [row] = await screen.findAllByTestId('fed-row');
    expect(within(row).queryByTestId('fed-expiring')).toBeNull();
    expect(within(row).getByTestId('fed-expiry')).toBeInTheDocument();
  });

  it('an expired token is marked Expired', async () => {
    openAt(api({
      list: vi.fn(() => Promise.resolve(ok([
        record({ token_id: 'gone', issued_at: hoursAt(-5), expires_at: hoursAt(-1) }),
      ]))),
    }));
    const [row] = await screen.findAllByTestId('fed-row');
    expect(within(row).getByTestId('fed-expiring').textContent).toBe('Expired');
  });

  it('without a usable issued_at there is no lifetime to take a third of: time left shown, not marked', async () => {
    openAt(api({
      list: vi.fn(() => Promise.resolve(ok([
        record({ token_id: 'no-issued', issued_at: undefined, expires_at: hoursAt(0.5) }),
        record({ token_id: 'bad-issued', issued_at: 'not a time', expires_at: hoursAt(0.5) }),
        record({ token_id: 'issued-after', issued_at: hoursAt(2), expires_at: hoursAt(0.5) }),
      ]))),
    }));
    const rows = await screen.findAllByTestId('fed-row');
    for (const row of rows) {
      expect(within(row).queryByTestId('fed-expiring')).toBeNull();
      expect(within(row).getByTestId('fed-expiry').textContent).toMatch(/under a day left/);
    }
  });

  it('the ended section always says its record is best effort', async () => {
    openAt();
    expect(await screen.findByTestId('fed-history-note')).toHaveTextContent(/best-effort basis and is not guaranteed complete/);
    expect(await screen.findByTestId('fed-ended-empty')).toBeInTheDocument();
  });

  it('Rotate issues a token of the same kind and description, then offers to revoke the old one', async () => {
    const a = openAt(api({
      list: vi.fn(() => Promise.resolve(ok([record({ token_id: 'tok-old', capability: 'logs', description: 'loki pull', account_id: 7, expires_at: at(2) })]))),
    }));
    fireEvent.click(await screen.findByTestId('fed-rotate'));
    await screen.findByTestId('fed-new-token');
    expect(a.issue).toHaveBeenCalledWith({ tenant_id: 'tenant-x', description: 'loki pull', capability: 'logs' });
    // the old one is not touched until the new token is saved and the user says so
    expect(screen.queryByTestId('fed-revoke-old')).toBeNull();
    fireEvent.click(screen.getByTestId('fed-token-saved'));
    expect(screen.getByTestId('fed-revoke-old')).toHaveTextContent('tok-old');
    expect(a.revoke).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('fed-revoke-old-now'));
    // asked first: Cancel revokes nothing, the confirmed answer revokes it
    await answerConfirm('Cancel');
    expect(a.revoke).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('fed-revoke-old-now'));
    await answerConfirm('Revoke the old token');
    await waitFor(() => expect(a.revoke).toHaveBeenCalledWith('tok-old'));
    await screen.findByTestId('fed-revoked');
    expect(screen.queryByTestId('fed-revoke-old')).toBeNull();
  });

  it('Rotate → Revoke it later: nothing is revoked', async () => {
    const a = openAt();
    fireEvent.click(await screen.findByTestId('fed-rotate'));
    fireEvent.click(await screen.findByTestId('fed-token-saved'));
    fireEvent.click(screen.getByTestId('fed-revoke-old-later'));
    expect(screen.queryByTestId('fed-revoke-old')).toBeNull();
    expect(a.revoke).not.toHaveBeenCalled();
  });

  it('control: a plain issue offers no revocation after the token is saved', async () => {
    openAt();
    await screen.findAllByTestId('fed-row');
    fireEvent.click(screen.getByTestId('fed-issue'));
    fireEvent.click(await screen.findByTestId('fed-token-saved'));
    expect(screen.queryByTestId('fed-revoke-old')).toBeNull();
  });
});

describe('FederationTokensModal — ended tokens (#4828)', () => {
  it('lists revoked and expired tokens in the order the server sends (newest first), with who revoked', async () => {
    const a = api({
      history: vi.fn(() => Promise.resolve(ok(history([
        ended({ token_id: 'tok-r', ended_at: '2026-11-06T10:00:00Z' }),
        ended({ token_id: 'tok-e', end_reason: 'expired', capability: 'logs', account_id: 7, revoked_by: undefined, ended_at: '2026-11-05T10:00:00Z' }),
      ])))),
    });
    open(a);
    const rows = await screen.findAllByTestId('fed-ended-row');
    expect(a.history).toHaveBeenCalledWith('tenant-x');
    expect(rows.map((r) => r.getAttribute('data-end-reason'))).toEqual(['revoked', 'expired']);
    expect(rows[0].textContent).toContain('tok-r');
    expect(rows[0].textContent).toContain('Revoked');
    expect(rows[0].textContent).toContain('bob@example.com');
    expect(rows[0].textContent).toContain('2026-11-06T10:00:00Z');
    expect(rows[1].textContent).toContain('Expired');
    expect(rows[1].textContent).toContain('logs');
    expect(rows[1].textContent).not.toContain('bob@example.com');
    expect(screen.getByTestId('fed-history-note')).toHaveTextContent(/not guaranteed complete/);
  });

  it.each([
    ['503 (no history store)', () => Promise.resolve(fail(503, apiFixture('ErrorResponse', { error: 'federation token history is not available', code: 'FEDERATION_NOT_CONFIGURED' })))],
    ['404 (older tenant-api)', () => Promise.resolve(fail(404, { error: '404 page not found' }))],
    ['500', () => Promise.resolve(fail(500, apiFixture('ErrorResponse', { error: 'boom', code: 'INTERNAL_ERROR' })))],
    ['a 200 without entries', () => Promise.resolve(ok([]))],
    ['no answer', () => Promise.reject(new Error('network'))],
  ])('history %s: only the ended section says it is unavailable; issue and revoke still work', async (_name, answerHistory) => {
    const a = api({ history: vi.fn(answerHistory) });
    open(a);
    expect(await screen.findByTestId('fed-ended-unavailable')).toBeInTheDocument();
    expect(screen.queryByTestId('fed-error')).toBeNull();
    expect(screen.getAllByTestId('fed-row')).toHaveLength(1);
    expect(screen.getByTestId('fed-history-note')).toHaveTextContent(/not guaranteed complete/);
    fireEvent.click(screen.getByTestId('fed-issue'));
    await waitFor(() => expect(screen.getByTestId('fed-new-token')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('fed-token-saved'));
    const row = screen.getAllByTestId('fed-row')[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    await waitFor(() => expect(screen.getByTestId('fed-revoked')).toBeInTheDocument());
    expect(screen.queryByTestId('fed-error')).toBeNull();
  });

  it('live: a history 404 does not take the list\'s answer or send anyone to sign in', async () => {
    const f = liveFetch({ GET: [{ status: 200, data: [record()] }] });
    render(<FederationTokensModal tenantId="tenant-x" onClose={() => {}} />);
    expect(await screen.findByTestId('fed-ended-unavailable')).toBeInTheDocument();
    expect(f).toHaveBeenCalledWith('/api/v1/federation/tokens/history?tenant_id=tenant-x');
    expect(screen.getAllByTestId('fed-row')).toHaveLength(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it('reloads the ended section after a revoke', async () => {
    const a = api();
    open(a);
    await waitFor(() => expect(a.history).toHaveBeenCalledTimes(1));
    const row = (await screen.findAllByTestId('fed-row'))[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    await waitFor(() => expect(a.history).toHaveBeenCalledTimes(2));
  });
});

describe('FederationTokensModal — ended-token requests do not race or hold the controls (#4828)', () => {
  function deferred<T>() {
    let resolve!: (v: T) => void;
    let reject!: (e: unknown) => void;
    const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
  }

  it.each([
    ['succeeds', (d: ReturnType<typeof deferred<Answer>>) => d.resolve(ok(history([ended({ token_id: 'tok-stale' })])))],
    ['fails', (d: ReturnType<typeof deferred<Answer>>) => d.reject(new Error('network'))],
  ])('an older history answer that %s late does not overwrite the newer one', async (_name, settle) => {
    const first = deferred<Answer>();
    const a = api({
      history: vi.fn()
        .mockImplementationOnce(() => first.promise)
        .mockImplementation(() => Promise.resolve(ok(history([ended({ token_id: 'tok-fresh' })])))),
    });
    open(a);
    const row = (await screen.findAllByTestId('fed-row'))[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    expect((await screen.findAllByTestId('fed-ended-row'))[0].textContent).toContain('tok-fresh');
    settle(first);
    await first.promise.catch(() => {});
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByTestId('fed-ended-unavailable')).toBeNull();
    const rows = screen.getAllByTestId('fed-ended-row');
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain('tok-fresh');
  });

  it('a revoke gives the controls back without waiting for the ended section', async () => {
    const a = api({
      history: vi.fn()
        .mockImplementationOnce(() => Promise.resolve(ok(history([]))))
        .mockImplementation(() => new Promise(() => {})), // never answers
    });
    open(a);
    const row = (await screen.findAllByTestId('fed-row'))[0];
    fireEvent.click(within(row).getByTestId('fed-revoke'));
    fireEvent.click(within(row).getByTestId('fed-revoke-confirm'));
    await waitFor(() => expect(screen.getByTestId('fed-revoked')).toBeInTheDocument());
    await waitFor(() => expect(a.history).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByTestId('fed-issue')).toBeEnabled());
  });
});

describe('FederationTokensModal — write controls follow the page banner (#4828 F4)', () => {
  it.each([
    ['readonly', false],
    ['live', true],
  ])('%s: issue / rotate / revoke writable = %s', async (mode, writes) => {
    const a = api();
    function Page() {
      useReportCapability({ mode, reasons: ['why'] });
      return <FederationTokensModal tenantId="tenant-x" onClose={() => {}} api={a} />;
    }
    renderInShell(<Page />);
    const row = (await screen.findAllByTestId('fed-row'))[0];
    const controls = [screen.getByTestId('fed-issue'), within(row).getByTestId('fed-rotate'), within(row).getByTestId('fed-revoke')];
    for (const btn of controls) {
      if (writes) {
        expect(btn).toBeEnabled();
        expect(btn).not.toHaveAttribute('aria-describedby');
      } else {
        expect(btn).toBeDisabled();
        expect(btn.getAttribute('aria-describedby')).toBe(screen.getByTestId('capability-banner').id);
      }
    }
    // Reading is not writing: the list and the ended section load either way.
    expect(a.list).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(a.history).toHaveBeenCalledTimes(1));
    if (!writes) {
      for (const btn of controls) fireEvent.click(btn);
      expect(a.issue).not.toHaveBeenCalled();
      expect(a.revoke).not.toHaveBeenCalled();
      expect(screen.queryByTestId('fed-revoke-confirm')).toBeNull();
    }
  });
});

// What a screen reader says after an action is what gets the focus; when the
// pressed control is gone and nothing takes it, it falls to <body> (#4898).
describe('FederationTokensModal — where the focus goes', () => {
  const press = (testid: string) => {
    const button = screen.getByTestId(testid);
    button.focus();
    fireEvent.click(button);
  };
  const focused = (testid: string) => waitFor(() => expect(screen.getByTestId(testid)).toHaveFocus());

  it('issue → the new token, named by its warning; saved → the dialog title', async () => {
    open();
    await screen.findByTestId('fed-row');
    press('fed-issue');
    await focused('fed-new-token');
    expect(screen.getByRole('group', { name: /only time the token is shown/ })).toHaveFocus();
    press('fed-token-saved');
    await waitFor(() => expect(document.activeElement).toHaveAttribute('id', 'federation-tokens-title'));
  });

  it('a request in flight, then refused: the focus stays on Issue', async () => {
    let settle: (a: Answer) => void = () => {};
    const { a } = open(api({ issue: vi.fn(() => new Promise<Answer>((r) => { settle = r; })) }));
    await screen.findByTestId('fed-row');
    press('fed-issue');
    const issue = screen.getByTestId('fed-issue');
    await waitFor(() => expect(issue).toHaveAttribute('aria-disabled', 'true'));
    expect(issue).not.toBeDisabled();
    fireEvent.click(issue);
    expect(a.issue).toHaveBeenCalledTimes(1);
    settle(fail(403, { error: 'no', code: 'FORBIDDEN' }));
    await screen.findByTestId('fed-error');
    expect(issue).toHaveFocus();
  });

  it('Revoke asks on Cancel, inside a group that names the token; Cancel returns', async () => {
    open();
    await screen.findByTestId('fed-row');
    press('fed-revoke');
    await focused('fed-revoke-cancel');
    expect(screen.getByRole('group', { name: 'Revoke tok-1?' })).toContainElement(screen.getByTestId('fed-revoke-cancel'));
    press('fed-revoke-cancel');
    await focused('fed-revoke');
  });

  it('a revocation → its result', async () => {
    open();
    await screen.findByTestId('fed-row');
    press('fed-revoke');
    press('fed-revoke-confirm');
    await focused('fed-revoked');
  });

  it.each([
    ['refused', () => Promise.resolve(fail(403, { error: 'no', code: 'FORBIDDEN' })), 'fed-revoke'],
    ['unanswered', () => Promise.reject(new Error('down')), 'fed-revoke'],
  ])('a revocation %s → the row\'s Revoke', async (_name, revoke, target) => {
    open(api({ revoke: vi.fn(revoke) }));
    await screen.findByTestId('fed-row');
    press('fed-revoke');
    press('fed-revoke-confirm');
    await screen.findByTestId('fed-error');
    await focused(target);
  });

  it('rotate → the offer to revoke the old token; later → Issue', async () => {
    open();
    await screen.findByTestId('fed-row');
    press('fed-rotate');
    await focused('fed-new-token');
    press('fed-token-saved');
    await focused('fed-revoke-old');
    press('fed-revoke-old-later');
    await focused('fed-issue');
  });
});
