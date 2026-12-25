/**
 * ThresholdsModal — one tenant's thresholds, over stubbed tenant-api answers.
 * The keys and their platform values are the generated rule-pack data; a test
 * that needs "a key without a platform value" takes one from there.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { screen, waitFor, fireEvent } from '@testing-library/react';
import { ThresholdsModal } from '../src/interactive/tools/tenant-manager/components/ThresholdsModal.jsx';
import { thresholdSections, unprotectedRows } from '../src/interactive/tools/tenant-manager/utils/threshold-rows.js';
import { DECLARED_KEYS, PACK_ORDER, RULE_PACK_DATA } from '../src/interactive/tools/_common/data/rule-packs.js';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';
import { stubFetch, wire } from './helpers/fetch-stub';

const ID = 'tenant-fixture';
const PACK = 'mariadb';
const [UNSET, UNSET_2] = DECLARED_KEYS[PACK].map((r: any) => r.key);
const [VALUED] = Object.keys(RULE_PACK_DATA[PACK].defaults);
const DECLARED_COUNT = DECLARED_KEYS[PACK].length;
// The platform's values, which tenant-api serves for every tenant.
const PLATFORM = Object.fromEntries(Object.values(RULE_PACK_DATA).flatMap(
  (p: any) => Object.entries(p.defaults || {}).map(([k, m]: any[]) => [k, m.value])));

type Tree = { own?: Record<string, string>; effective?: Record<string, any>; detail?: any; not_served?: any };

function answers({ own = {}, effective = {}, detail = {}, not_served }: Tree) {
  const lines = Object.entries(own).map(([k, v]) => `    ${k}: "${v}"\n`).join('');
  return {
    detail: apiFixture('TenantDetail', {
      id: ID, raw_yaml: `tenants:\n  ${ID}:\n${lines || '    {}\n'}`, source_hash: 'h1', managed_by: 'api', custom_alerts: [], ...detail,
    }),
    effective: apiFixture('TenantEffectiveResponse', {
      tenant_id: ID,
      effective_config: { _expected_exporters: [PACK], ...PLATFORM, ...own, ...effective },
      ...(not_served ? { not_served } : {}),
    }),
  };
}

/** tree() is read on every GET; batch(body) answers the POST. */
function stub(tree: () => Tree, batch: (body: any) => Response = () => wire(500, {})) {
  return stubFetch((url, init) => {
    if (init?.method === 'POST') return batch(JSON.parse(String(init.body)));
    const a = answers(tree());
    return wire(200, url.endsWith('/effective') ? a.effective : a.detail);
  });
}

const posts = (fn: any) => fn.mock.calls.filter(([, i]: any[]) => i?.method === 'POST');
const field = (key: string) => screen.getByLabelText(key) as HTMLInputElement;
const type = (key: string, value: string) => fireEvent.change(field(key), { target: { value } });
const save = () => screen.getByRole('button', { name: /^Save/ }) as HTMLButtonElement;

async function open(onClose = () => {}) {
  renderInShell(<ThresholdsModal tenantId={ID} onClose={onClose} />);
  await waitFor(() => expect(screen.getByTestId(`pack-${PACK}`)).toBeInTheDocument());
}

const done = (extra = {}) => apiFixture('BatchResponse', {
  status: 'completed', results: [{ tenant_id: ID, status: 'ok' }], summary: '1 succeeded', ...extra,
});

afterEach(() => { vi.unstubAllGlobals(); });

describe('ThresholdsModal — what is shown', () => {
  it('counts the declared exporter\'s keys with no value, and hides the packs it does not run', async () => {
    stub(() => ({}));
    await open();
    expect(screen.getByTestId('unprotected').textContent).toMatch(new RegExp(`^${DECLARED_COUNT} protections`));
    expect(screen.getByTestId(`threshold-${UNSET}`).dataset.state).toBe('unset');
    expect(screen.getByTestId(`threshold-${VALUED}`).dataset.state).toBe('on');
    expect(screen.queryByTestId('pack-redis')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(screen.getByTestId('pack-redis')).toBeInTheDocument();
  });

  it('a value or a disable ends the notice for that key', async () => {
    stub(() => ({ own: { [UNSET]: '40', [UNSET_2]: 'disable' } }));
    await open();
    expect(screen.getByTestId('unprotected').textContent).toMatch(new RegExp(`^${DECLARED_COUNT - 2} protections`));
    expect(screen.getByTestId(`threshold-${UNSET_2}`).dataset.state).toBe('off');
  });

  it('a tenant that declares no exporter gets every pack and no count', async () => {
    stub(() => ({ effective: { _expected_exporters: undefined } }));
    await open();
    expect(screen.getByTestId('no-exporters')).toBeInTheDocument();
    expect(screen.queryByTestId('unprotected')).toBeNull();
    expect(screen.getByTestId('pack-redis')).toBeInTheDocument();
  });

  it('an inherited value is shown as is, with no other number beside it', async () => {
    stub(() => ({ effective: { [VALUED]: 12345, [UNSET]: 678 } }));
    await open();
    for (const [key, value] of [[VALUED, '12345'], [UNSET, '678']]) {
      expect(field(key).value).toBe(value);
      expect(screen.getByTestId(`threshold-${key}`).textContent).not.toMatch(/Built-in|Reference/);
    }
  });

  it('a schedule with a bad window can only go back to the default', async () => {
    const schedule = { default: '50', overrides: [{ window: 'bad', value: '1' }] };
    stub(() => ({ own: { [UNSET]: '50' }, effective: { [UNSET]: schedule }, not_served: { [UNSET]: { reason: 'window_invalid' } } }));
    await open();
    expect(screen.getByTestId(`threshold-${UNSET}`).dataset.state).toBe('scheduled');
    expect(field(UNSET)).toBeDisabled();
    expect(screen.queryByRole('button', { name: `Turn off ${UNSET}` })).toBeNull();
    expect(screen.getByRole('button', { name: `Use the default for ${UNSET}` })).toBeEnabled();
  });

  it('never pre-fills the reference number', async () => {
    stub(() => ({}));
    await open();
    expect(field(UNSET).value).toBe('');
  });

  it.each([
    ['git-managed', { managed_by: 'git', source_hash: '', raw_yaml: '' }],
    ['no write permission', { source_hash: '' }],
  ])('%s: read-only', async (_name, detail) => {
    stub(() => ({ detail }));
    await open();
    expect(screen.getByTestId('read-only')).toBeInTheDocument();
    expect(field(VALUED)).toBeDisabled();
    expect(screen.queryByRole('button', { name: /^Save/ })).toBeNull();
  });
});

describe('ThresholdsModal — save', () => {
  it('sends only the changed keys, then shows the new state', async () => {
    let own: Record<string, string> = { [VALUED]: '70' };
    const fn = stub(() => ({ own }), () => { own = { [UNSET]: '40' }; return wire(200, done()); });
    await open();
    expect(save()).toBeDisabled();
    type(UNSET, '40');
    fireEvent.click(screen.getByRole('button', { name: `Use the default for ${VALUED}` }));
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('message').dataset.tone).toBe('success'));
    expect(JSON.parse(posts(fn)[0][1].body)).toEqual({
      operations: [{ tenant_id: ID, patch: { [UNSET]: '40' }, unset: [VALUED] }],
    });
    expect(field(VALUED).value).toBe(String(PLATFORM[VALUED]));
    expect(save()).toBeDisabled();
  });

  it('refuses text the exporter cannot read', async () => {
    stub(() => ({}));
    await open();
    type(UNSET, '40%');
    expect(screen.getByTestId('invalid')).toBeInTheDocument();
    expect(save()).toBeDisabled();
    type(UNSET, 'disable');
    expect(save()).toBeEnabled();
    type(UNSET, '');
    expect(save()).toBeDisabled();
  });

  it('PR write-back: says it waits for the merge, with the link', async () => {
    stub(() => ({}), () => wire(200, done({
      status: 'pending_review', pr_url: 'https://forge.example/pr/7', pr_number: 7,
      results: [{ tenant_id: ID, status: 'included' }],
    })));
    await open();
    type(UNSET, '40');
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('pending-review')).toBeInTheDocument());
    expect(screen.getByRole('link', { name: 'PR #7' })).toHaveAttribute('href', 'https://forge.example/pr/7');
    expect(field(UNSET)).toBeDisabled();
  });

  it('a refused batch shows the operation\'s reason and keeps the edit', async () => {
    stub(() => ({}), () => wire(422, apiFixture('BatchResponse', {
      status: 'rejected', summary: '1 failed',
      results: [{ tenant_id: ID, status: 'error', code: 'PENDING_PR_EXISTS', message: 'PR #7 is open' }],
    })));
    await open();
    type(UNSET, '40');
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('message').textContent).toContain('PR #7 is open'));
    expect(field(UNSET).value).toBe('40');
  });

  it('someone else changed the same key: nothing is sent until the user saves again', async () => {
    let own: Record<string, string> = {};
    const fn = stub(() => ({ own }), () => wire(200, done()));
    await open();
    type(UNSET, '40');
    own = { [UNSET]: '55' };
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('message').textContent).toContain(UNSET));
    expect(posts(fn)).toHaveLength(0);
    expect(field(UNSET).value).toBe('40');
    fireEvent.click(save());
    await waitFor(() => expect(posts(fn)).toHaveLength(1));
  });

  it('closing during a save says it is not cancelled', async () => {
    const onClose = vi.fn();
    let answer: (r: Response) => void = () => {};
    stub(() => ({}), () => new Promise<Response>((resolve) => { answer = resolve; }) as any);
    await open(onClose);
    type(UNSET, '40');
    fireEvent.click(save());
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect((await screen.findByTestId('confirm-dialog')).textContent).toMatch(/does not cancel/);
    await answerConfirm('Close anyway');
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    answer(wire(200, done()));
  });

  it('closing with unsent edits asks first', async () => {
    stub(() => ({}));
    const onClose = vi.fn();
    await open(onClose);
    type(UNSET, '40');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await answerConfirm('Keep editing');
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await answerConfirm('Discard changes');
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});

describe('thresholdSections', () => {
  const sections = (effective: any, extra = {}) => thresholdSections({
    effective: { _expected_exporters: [PACK], ...PLATFORM, ...effective }, ownKeys: new Set(Object.keys(effective)), ...extra,
  });
  const find = (s: any[], key: string) => s.flatMap((x) => x.rows).find((r: any) => r.key === key);

  it('a _critical or dimensional key covers its base key', () => {
    const s = sections({ [`${UNSET}_critical`]: '90', [`${UNSET_2}{db="x"}`]: '5' });
    expect(find(s, UNSET).state).toBe('covered');
    expect(find(s, UNSET_2).state).toBe('covered');
    expect(unprotectedRows(s)).toHaveLength(DECLARED_COUNT - 2);
  });

  it('a value the exporter does not use is unprotected unless the platform value is behind it', () => {
    const s = sections({ [UNSET]: 'abc', [VALUED]: 'abc' }, { notServed: { [UNSET]: { reason: 'value_unparsed_dropped' } } });
    expect(find(s, UNSET)).toMatchObject({ state: 'ignored', reason: 'value_unparsed_dropped' });
    const missing = unprotectedRows(s).map((r: any) => r.key);
    expect(missing).toContain(UNSET);
    expect(missing).not.toContain(VALUED);
  });

  // Each row: what the tenant writes, tenant-api's reasons, and whether the
  // exporter's own notice counts the key (UnsetThresholdsAt).
  it.each([
    ['a refused _critical is not counted itself', { [`${VALUED}_critical`]: '95:critical' }, { [`${VALUED}_critical`]: 'value_unparsed_dropped' }, 0],
    ['a key switched off, its _critical unused', { [UNSET]: 'disable', [`${UNSET}_critical`]: '90' }, { [`${UNSET}_critical`]: 'base_disabled' }, 1],
    ['an unreadable value beside a served _critical', { [UNSET]: 'abc', [`${UNSET}_critical`]: '90' }, { [UNSET]: 'value_unparsed_dropped' }, 1],
    ['a schedule with one bad window', { [UNSET]: { default: '50', overrides: [{ window: 'bad', value: '1' }] } }, { [UNSET]: 'window_invalid' }, 1],
    ['an unreadable value over a default of the deployment', { [UNSET]: 'abc' }, { [UNSET]: 'value_unparsed' }, 1],
  ])('counts as the exporter does: %s', (_name, own, reasons, fewer) => {
    const notServed = Object.fromEntries(Object.entries(reasons).map(([k, reason]) => [k, { reason }]));
    expect(unprotectedRows(sections(own, { notServed }))).toHaveLength(DECLARED_COUNT - fewer);
  });

  it('a schedule is shown as such, and a key no pack knows is listed last', () => {
    const s = sections({ [UNSET]: { default: '10', overrides: [] }, no_such_metric: '1', dimensions: { a: ['b'] } });
    expect(find(s, UNSET).state).toBe('scheduled');
    expect(s[s.length - 1]).toMatchObject({ pack: '', rows: [{ key: 'no_such_metric' }] });
  });

  it('keeps pack order and takes every pack that has a threshold', () => {
    const packs = sections({}).map((s: any) => s.pack);
    expect(packs).toEqual(PACK_ORDER.filter((p: string) => packs.includes(p)));
    expect(packs).toEqual(expect.arrayContaining(Object.keys(DECLARED_KEYS)));
  });
});
