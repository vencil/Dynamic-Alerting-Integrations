/**
 * ThresholdsModal — one tenant's thresholds, over stubbed tenant-api answers.
 * The keys and their platform values are the generated rule-pack data; a test
 * that needs "a key without a platform value" takes one from there.
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, it, expect, afterEach, vi } from 'vitest';
import { screen, waitFor, fireEvent } from '@testing-library/react';
import { ThresholdsModal } from '../src/interactive/tools/tenant-manager/components/ThresholdsModal.jsx';
import { addBlockedReason, criticalNotAbove, draftProblems, thresholdSections, unprotectedRows, versionProblem } from '../src/interactive/tools/tenant-manager/utils/threshold-rows.js';
import { DECLARED_KEYS, KEY_TIERS, PACK_ORDER, RULE_PACK_DATA } from '../src/interactive/tools/_common/data/rule-packs.js';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';
import { stubFetch, wire } from './helpers/fetch-stub';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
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

/** tree() is read on every GET; batch(body) answers the POST, versions() GET /versions. */
function stub(tree: () => Tree, batch: (body: any) => Response = () => wire(500, {}), versions: () => Response = () => wire(503, {})) {
  return stubFetch((url, init) => {
    if (init?.method === 'POST') return batch(JSON.parse(String(init.body)));
    if (url.endsWith('/versions')) return versions();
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

  it('a batch refused for another tenant\'s problem does not ask for a correction here', async () => {
    stub(() => ({}), () => wire(422, apiFixture('BatchResponse', {
      status: 'rejected', summary: '1 failed', findings_compared_with_base: true, unrelated_findings_withheld: 1,
      results: [{ tenant_id: ID, status: 'error', code: 'GENERATOR_FINDINGS', message: 'refused' }],
    })));
    await open();
    type(UNSET, '40');
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('message').textContent).toMatch(/not in the tenant you changed/));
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

// A key with a critical tier, one without, and the key split by version —
// taken from the generated data, never typed.
const packOf = (key: string) => Object.keys(RULE_PACK_DATA).find((p) => key in (RULE_PACK_DATA[p] as any).defaults) as string;
const VERSIONED = Object.keys(KEY_TIERS).find((k) => (KEY_TIERS[k] as any).dimensions?.includes('version')) as string;
const WITH_CRITICAL = Object.keys(RULE_PACK_DATA[PACK].defaults).find((k) => (KEY_TIERS[k] as any)?.critical) as string;
const WITHOUT_CRITICAL = [...Object.keys(RULE_PACK_DATA[PACK].defaults), ...DECLARED_KEYS[PACK].map((r: any) => r.key)]
  .find((k) => !(KEY_TIERS[k] as any)?.critical) as string;
const V2 = `${VERSIONED}{version="v2"}`;
const button = (name: string) => screen.getByRole('button', { name });
const row = (key: string) => screen.getByTestId(`threshold-${key}`);
const versionsAnswer = (extra: any) => wire(200, apiFixture('TenantVersionsResponse', {
  metrics: [], declared: [], observed: [], orphaned: [], missing: [], version_data: 'present', truncated: false, ...extra,
}));

describe('ThresholdsModal — adding a critical tier', () => {
  it('is offered for the keys the registry gives one, not pre-filled, and saved as its own key', async () => {
    const fn = stub(() => ({}), () => wire(200, done()));
    await open();
    expect(screen.queryByRole('button', { name: `Add critical for ${WITHOUT_CRITICAL}` })).toBeNull();
    fireEvent.click(button(`Add critical for ${WITH_CRITICAL}`));
    const { key, value } = (KEY_TIERS[WITH_CRITICAL] as any).critical;
    expect(field(key).value).toBe('');
    expect(field(key)).toHaveFocus();
    expect(row(key).textContent).toContain(`Reference value ${value}`);
    expect(screen.queryByRole('button', { name: `Add critical for ${WITH_CRITICAL}` })).toBeNull();
    expect(save()).toBeDisabled();
    type(key, String(value));
    fireEvent.click(save());
    await waitFor(() => expect(posts(fn)).toHaveLength(1));
    expect(JSON.parse(posts(fn)[0][1].body).operations[0]).toEqual({ tenant_id: ID, patch: { [key]: String(value) }, unset: [] });
  });

  it('an added key can be taken back, and is no change until it has a value', async () => {
    stub(() => ({}));
    await open();
    fireEvent.click(button(`Add critical for ${WITH_CRITICAL}`));
    type(`${WITH_CRITICAL}_critical`, '90');
    expect(save()).toBeEnabled();
    fireEvent.click(button(`Do not add ${WITH_CRITICAL}_critical`));
    expect(screen.queryByTestId(`threshold-${WITH_CRITICAL}_critical`)).toBeNull();
    expect(save()).toBeDisabled();
    expect(button(`Add critical for ${WITH_CRITICAL}`)).toBeEnabled();
  });

  it.each([['disable', /is off/], ['90:critical', /already is the critical threshold/]])(
    'is refused with its reason while the base is %s', async (value, reason) => {
      stub(() => ({ own: { [WITH_CRITICAL]: value } }));
      await open();
      expect(button(`Add critical for ${WITH_CRITICAL}`)).toBeDisabled();
      expect(screen.getByTestId(`blocked-${WITH_CRITICAL}`).textContent).toMatch(reason);
      type(WITH_CRITICAL, '80');
      expect(button(`Add critical for ${WITH_CRITICAL}`)).toBeEnabled();
    });

  it('turning the base into number:critical beside a _critical key says why it cannot be saved', async () => {
    stub(() => ({ own: { [WITH_CRITICAL]: '80', [`${WITH_CRITICAL}_critical`]: '95' } }));
    await open();
    type(WITH_CRITICAL, '90:critical');
    expect(screen.getByTestId('invalid').textContent).toMatch(/keep only one/);
    expect(save()).toBeDisabled();
  });

  it('a critical value not above the warning is said, not refused', async () => {
    stub(() => ({ own: { [WITH_CRITICAL]: '80' } }));
    await open();
    fireEvent.click(button(`Add critical for ${WITH_CRITICAL}`));
    type(`${WITH_CRITICAL}_critical`, '80');
    expect(screen.getByTestId('too-low')).toBeInTheDocument();
    expect(save()).toBeEnabled();
    type(`${WITH_CRITICAL}_critical`, '81');
    expect(screen.queryByTestId('too-low')).toBeNull();
  });

  it('a read-only tenant gets no add button', async () => {
    stub(() => ({ detail: { source_hash: '' } }));
    await open();
    expect(screen.queryByRole('button', { name: /^Add/ })).toBeNull();
  });
});

describe('ThresholdsModal — version thresholds', () => {
  const kubernetes = { _expected_exporters: [PACK, packOf(VERSIONED)] };
  const versionCalls = (fn: any) => fn.mock.calls.filter(([u]: any[]) => String(u).endsWith('/versions'));

  it('adds one version\'s threshold; /versions is asked only then', async () => {
    const fn = stub(() => ({ effective: kubernetes }), () => wire(200, done()), () => versionsAnswer({ observed: ['v1', 'v2'] }));
    await open();
    expect(versionCalls(fn)).toHaveLength(0);
    fireEvent.click(button(`Add version threshold for ${VERSIONED}`));
    await waitFor(() => expect(screen.getByTestId('version-status').textContent).toContain('v1, v2'));
    const input = screen.getByLabelText(/^Version/);
    fireEvent.change(input, { target: { value: 'V2' } });
    expect(button('Add')).toBeDisabled();
    fireEvent.change(input, { target: { value: 'v22' } });
    expect(screen.getByTestId(`version-form-${VERSIONED}`).textContent).toMatch(/No pod runs v22/);
    expect(button('Add')).toBeEnabled();
    fireEvent.change(input, { target: { value: 'v2' } });
    fireEvent.click(button('Add'));
    type(V2, '60');
    // Added, not saved: already taken.
    fireEvent.click(button(`Add version threshold for ${VERSIONED}`));
    fireEvent.change(screen.getByLabelText(/^Version/), { target: { value: 'v2' } });
    expect(screen.getByTestId(`version-form-${VERSIONED}`).textContent).toMatch(/already has a threshold/);
    fireEvent.click(button('Cancel'));
    fireEvent.click(save());
    await waitFor(() => expect(posts(fn)).toHaveLength(1));
    expect(JSON.parse(posts(fn)[0][1].body).operations[0].patch).toEqual({ [V2]: '60' });
    await waitFor(() => expect(versionCalls(fn)).toHaveLength(2)); // asked again after the save
  });

  it('a version key has Remove instead of Turn off, and refuses disable', async () => {
    const fn = stub(() => ({ own: { [V2]: '60' }, effective: kubernetes }), () => wire(200, done()));
    await open();
    expect(screen.queryByRole('button', { name: `Turn off ${V2}` })).toBeNull();
    type(V2, 'disable');
    expect(row(V2).textContent).toMatch(/cannot be disabled/);
    expect(save()).toBeDisabled();
    fireEvent.click(button(`Undo ${V2}`));
    fireEvent.click(button(`Remove ${V2}`));
    fireEvent.click(save());
    await waitFor(() => expect(posts(fn)).toHaveLength(1));
    expect(JSON.parse(posts(fn)[0][1].body).operations[0]).toEqual({ tenant_id: ID, patch: {}, unset: [V2] });
  });

  it.each([
    ['a deployment with no Prometheus address', () => wire(503, { code: 'FEDERATION_NOT_CONFIGURED', error: 'x' }), /no Prometheus address/],
    ['any other 503', () => wire(503, { code: 'OVERLOADED', error: 'x' }), /^(?!.*no Prometheus address).*unknown/],
    ['more versions than listed', () => versionsAnswer({ observed: ['v1'], truncated: true }), /only some are listed/],
    ['a failed query', () => versionsAnswer({ version_data: 'prometheus_unavailable' }), /unknown/],
    ['no pod labels', () => versionsAnswer({ version_data: 'pod_labels_absent' }), /no version threshold takes effect/],
    ['unversioned pods', () => versionsAnswer({ version_data: 'pods_unversioned' }), /No pod carries/],
    ['no pods', () => versionsAnswer({ version_data: 'no_pods' }), /no pod now/],
    ['a version no pod runs', () => versionsAnswer({ observed: ['v1'], declared: ['v2'], orphaned: ['v2'], missing: ['v1'] }), /no pod runs it: v2.*own, on the value for every version: v1.*whole tenant, not for one threshold/],
  ])('says what is known: %s', async (_name, versions, text) => {
    stub(() => ({ own: { [V2]: '60' }, effective: kubernetes }), undefined, versions);
    await open();
    await waitFor(() => expect(screen.getByTestId('version-status').textContent).toMatch(text));
  });
});

describe('ThresholdsModal — what a key really does', () => {
  it('a _critical key an alert reads is not called dead, an old name included', async () => {
    stub(() => ({ own: { [WITH_CRITICAL]: '80', [`${WITH_CRITICAL}_critical`]: '95', mysql_cpu_critical: '50' } }));
    await open();
    fireEvent.click(screen.getByRole('checkbox'));
    for (const key of [`${WITH_CRITICAL}_critical`, 'mysql_cpu_critical']) expect(row(key).textContent).not.toMatch(/never fires/);
    expect(screen.queryByRole('button', { name: `Add critical for ${WITH_CRITICAL}` })).toBeNull();
  });

  it('an inherited version threshold can be left for the value of every version', async () => {
    const fn = stub(() => ({ effective: { [V2]: 60, [VERSIONED]: 80 } }), () => wire(200, done()));
    await open();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(button(`Use the value for every version for ${V2}`));
    fireEvent.click(save());
    await waitFor(() => expect(posts(fn)).toHaveLength(1));
    expect(JSON.parse(posts(fn)[0][1].body).operations[0]).toEqual({ tenant_id: ID, patch: { [V2]: 'disable' }, unset: [] });
  });

  it('a version key under a base that is off is off', async () => {
    stub(() => ({ own: { [VERSIONED]: 'disable', [V2]: 'disable' } }));
    await open();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(row(V2).textContent).toMatch(/Off/);
    expect(row(V2).textContent).not.toMatch(/does not stop/);
  });

  it.each([
    ['only a critical', { [`${UNSET}_critical`]: '90' }, UNSET, /warning alert never fires/],
    ['a _critical no alert reads', { [`${WITHOUT_CRITICAL}_critical`]: '90' }, `${WITHOUT_CRITICAL}_critical`, /it never fires/],
    ['a disabled version key', { [V2]: 'disable' }, V2, /does not stop the alert/],
  ])('%s', async (_name, own, key, text) => {
    stub(() => ({ own: own as any }));
    await open();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(row(key).textContent).toMatch(text);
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

describe('adding rules', () => {
  const rowsOf = (own: any) => thresholdSections({
    effective: { _expected_exporters: [PACK], ...PLATFORM, ...own }, ownKeys: new Set(Object.keys(own)),
  }).flatMap((s: any) => s.rows);
  const CRIT = `${WITH_CRITICAL}_critical`;

  it('a base sent as critical beside a _critical key is refused until one goes', () => {
    const rows = rowsOf({ [WITH_CRITICAL]: '80', [CRIT]: '95' });
    expect(draftProblems(rows, { [WITH_CRITICAL]: '90:critical' })).toEqual({ [WITH_CRITICAL]: 'same_series' });
    expect(draftProblems(rows, { [WITH_CRITICAL]: '90:critical', [CRIT]: 'disable' })).toEqual({});
    expect(draftProblems(rows, { [WITH_CRITICAL]: '90:critical', [CRIT]: null })).toEqual({});
    const timed = rowsOf({ [WITH_CRITICAL]: '80', [CRIT]: { default: '95', overrides: [] } });
    expect(draftProblems(timed, { [WITH_CRITICAL]: '90:critical' })).toEqual({ [WITH_CRITICAL]: 'same_series' });
    const off = rowsOf({ [WITH_CRITICAL]: '80', [CRIT]: { default: 'disable', overrides: [] } });
    expect(draftProblems(off, { [WITH_CRITICAL]: '90:critical' })).toEqual({});
    const night = rowsOf({ [WITH_CRITICAL]: '80', [CRIT]: { default: 'disable', overrides: [{ window: '01:00-02:00', value: '95' }] } });
    expect(draftProblems(night, { [WITH_CRITICAL]: '90:critical' })).toEqual({ [WITH_CRITICAL]: 'same_series' });
    const broken = rowsOf({ [WITH_CRITICAL]: '90:critical', [CRIT]: '95' });
    expect(draftProblems(broken, {})).toEqual({});
    expect(draftProblems(broken, { [CRIT]: '96' })).toEqual({ [CRIT]: 'same_series' });
  });

  it('a schedule with one critical window counts as critical', () => {
    const rows = rowsOf({ [WITH_CRITICAL]: { default: '80', overrides: [{ window: '01:00-02:00', value: '90:critical' }] } });
    const base = rows.find((r: any) => r.key === WITH_CRITICAL);
    expect(addBlockedReason(base, {}, 'critical')).toBe('base_critical');
    expect(addBlockedReason(base, {}, 'version')).toBe('');
  });

  it('criticalNotAbove compares what will be saved', () => {
    const rows = rowsOf({ [WITH_CRITICAL]: '80', [CRIT]: '95' });
    expect(criticalNotAbove(rows, {})).toEqual([]);
    expect(criticalNotAbove(rows, { [WITH_CRITICAL]: '96' })).toEqual([CRIT]);
    expect(criticalNotAbove(rows, { [WITH_CRITICAL]: '96:critical' })).toEqual([]);
    const dead = rowsOf({ [WITHOUT_CRITICAL]: '90', [`${WITHOUT_CRITICAL}_critical`]: '80' });
    expect(criticalNotAbove(dead, {})).toEqual([]);
  });

  it('a base covered only by a version key is not called critical only; either quote is read', () => {
    const rows = rowsOf({ [VERSIONED]: null, [`${VERSIONED}{version='v2'}`]: '60' });
    expect(rows.find((r: any) => r.key === VERSIONED)).toMatchObject({ state: 'covered', coveredBy: 'dimension', versions: ['v2'] });
  });

  it.each([
    ['version=v2', ['v2']], ['version="v2"', ['v2']], [" version = 'v2' ", ['v2']],
    ['version=~"v2"', []], ['version="v2", pod="a"', []],
  ])('the version of {%s} is read as the exporter reads it', (labels, versions) => {
    const rows = rowsOf({ [`${VERSIONED}{${labels}}`]: '60' });
    expect(rows.find((r: any) => r.key === VERSIONED).versions).toEqual(versions);
  });

  it('takes the versions the exporter takes', () => {
    const go = readFileSync(resolve(REPO, 'components/threshold-exporter/app/pkg/config/resolve.go'), 'utf8');
    const pattern = new RegExp((/^const versionLabelPattern = `(.+)`$/m.exec(go) as any)[1]);
    expect(go).toMatch(/case exact == "default":/);
    const js = readFileSync(resolve(REPO, 'tools/portal/src/interactive/tools/tenant-manager/utils/threshold-rows.js'), 'utf8');
    expect((/^const VERSION_PATTERN = \/(.+)\/;$/m.exec(js) as any)[1]).toBe(pattern.source);
    for (const v of ['v2', '1.27.4', '2_0-rc.1', 'V2', '-v2', '.1', 'v 2', 'v2"', '版']) {
      expect([v, versionProblem([], v)]).toEqual([v, pattern.test(v) ? '' : 'format']);
    }
    expect(versionProblem([], 'default')).toBe('reserved');
    expect(versionProblem(['v2'], 'v2')).toBe('exists');
  });
});
