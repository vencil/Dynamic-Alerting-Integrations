/**
 * RoutingModal — one tenant's routing, over stubbed tenant-api answers
 * (fixtures held to the generated OpenAPI spec), and the draft it edits.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { screen, waitFor, fireEvent, within } from '@testing-library/react';
import { RoutingModal } from '../src/interactive/tools/tenant-manager/components/RoutingModal.jsx';
import { FORM, bodyText, draftProblems, toBody, toDraft } from '../src/interactive/tools/tenant-manager/utils/routing-form.js';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell, answerConfirm } from './helpers/in-shell';
import { stubFetch, wire } from './helpers/fetch-stub';

const ID = 'tenant-fixture';
const INHERITED = { receiver: { type: 'slack', api_url: '<masked>', channel: '#platform' }, group_wait: '30s', overrides: [{ alertname: 'A', receiver: { type: 'teams' } }] };
const answer = (extra: Record<string, unknown> = {}) => apiFixture('TenantRouting', {
  tenant_id: ID, managed_by: 'api', source_hash: 'h1', profile: null, routing: null,
  effective: {
    final: INHERITED, inherited: INHERITED,
    profiles: [{ name: 'team-a', inherited: { receiver: { type: 'email', to: ['a@example.com'] } } }],
  },
  ...extra,
});
const SAVED = apiFixture('PartialWriteResponse', { status: 'ok', tenant_id: ID });

/** get() answers GET, put(body, headers) the PUT. */
function stub(get: () => unknown, put: (body: any) => Response = () => wire(200, SAVED)) {
  return stubFetch((_url, init) => (init?.method === 'PUT' ? put(JSON.parse(String(init.body))) : wire(200, get())));
}
const puts = (fn: any) => fn.mock.calls.filter(([, i]: any[]) => i?.method === 'PUT');
const sent = (fn: any) => JSON.parse(puts(fn).at(-1)[1].body);
const save = () => screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement;
const mode = (name: RegExp) => screen.getByRole('radio', { name });
const click = (name: string | RegExp, at: any = screen) => fireEvent.click(at.getByRole('button', { name }));
const fill = (label: string | RegExp, value: string, at: any = screen) => fireEvent.change(at.getByLabelText(label), { target: { value } });

async function open(onClose = () => {}) {
  renderInShell(<RoutingModal tenantId={ID} onClose={onClose} />);
  await waitFor(() => expect(screen.getByTestId('merged')).toBeInTheDocument());
}

afterEach(() => { vi.unstubAllGlobals(); });

describe('what is shown', () => {
  it('a tenant that writes nothing follows the platform, and nothing is to be saved', async () => {
    stub(() => answer());
    await open();
    expect(mode(/platform/)).toBeChecked();
    expect(screen.getByTestId('merged').textContent).toContain('slack · #platform');
    expect(save().disabled).toBe(true);
  });

  it('each key not written shows what it inherits, from the chosen profile', async () => {
    stub(() => answer());
    await open();
    fireEvent.click(mode(/Customize/));
    expect(screen.getByTestId('routing-receiver').textContent).toContain('Inherited: slack · #platform');
    expect(screen.getByTestId('routing-group_wait').textContent).toContain('Inherited: 30s');
    expect(screen.getByTestId('routing-overrides').textContent).toContain('Inherited: 1');
    fill(/Routing profile/, 'team-a');
    expect(screen.getByTestId('routing-receiver').textContent).toContain('Inherited: email · a@example.com');
    expect(screen.getByTestId('routing-group_wait').textContent).toContain('Inherited: not set');
  });

  it('a stored credential is said to be set, never shown', async () => {
    stub(() => answer({ routing: { receiver: { type: 'webhook', url: { kept: '/receiver/url' }, http_config: { kept: '/receiver/http_config' } } } }));
    await open();
    expect(screen.getByTestId('stored-url').textContent).toContain('Set (not shown)');
    expect(screen.getByTestId('stored-http_config')).toBeInTheDocument();
    expect(document.body.textContent).not.toContain('/receiver/');
  });

  it.each([
    ['git', { managed_by: 'git', git_managed_reason: 'tenant_count', source_hash: undefined }],
    ['no write permission', { source_hash: undefined, masked: true, routing: { receiver: { type: 'webhook', url: '<masked: write permission required>' } } }],
  ])('%s: read-only, with no Save', async (_name, extra) => {
    stub(() => JSON.parse(JSON.stringify(answer(JSON.parse(JSON.stringify(extra)))).replace('"source_hash":"h1",', '')));
    await open();
    expect(screen.getByTestId('read-only')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
    expect(document.body.textContent).not.toContain('<masked');
  });

  it('a tree the generator cannot read: says so, and inherited values are unknown', async () => {
    stub(() => answer({ effective: null, routing: {} }));
    renderInShell(<RoutingModal tenantId={ID} onClose={() => {}} />);
    await waitFor(() => expect(screen.getByTestId('not-explained')).toBeInTheDocument());
    expect(screen.getByTestId('routing-receiver').textContent).toContain('not known');
  });
});

describe('a save', () => {
  it('writes a receiver with a Secret reference, on the hash that was read, and never says it is in effect', async () => {
    const fn = stub(() => answer());
    await open();
    fireEvent.click(mode(/Customize/));
    click('Customize Receiver');
    expect(save().disabled).toBe(true);
    fill('Send to', 'slack');
    fill(/Slack webhook URL.*: Secret key/, 'slack-url');
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('saved')).toBeInTheDocument());
    expect(sent(fn)).toEqual({ profile: null, routing: { receiver: { type: 'slack', api_url: { secret: { key: 'slack-url' } } } } });
    expect(new Headers(puts(fn)[0][1].headers).get('X-DA-Base-Hash')).toBe('h1');
    expect(screen.getByTestId('saved').textContent).toMatch(/once Alertmanager's configuration is generated again and loaded/);
  });

  it('only a field the generator takes in the clear offers a plain value', async () => {
    stub(() => answer({ routing: { receiver: { type: 'webhook' } } }));
    await open();
    expect(screen.getByRole('radio', { name: 'Write it here' })).toBeInTheDocument();
    fill('Send to', 'rocketchat');
    expect(screen.queryByRole('radio', { name: 'Write it here' })).toBeNull();
  });

  it('sends a stored credential\'s marker back beside an edit, wherever its entry moved', async () => {
    const entry = (n: number) => ({ match: { team: `t${n}` }, receiver: { type: 'webhook', url: { kept: `/routes/${n}/receiver/url` } } });
    const fn = stub(() => answer({ routing: { routes: [entry(0), entry(1)] } }));
    await open();
    click('Move entry 2 up');
    fireEvent.click(save());
    await waitFor(() => expect(puts(fn)).toHaveLength(1));
    expect(sent(fn).routing.routes).toEqual([entry(1), entry(0)]);
  });

  it('off and back to the platform write disable and null', async () => {
    let routing: unknown = { receiver: { type: 'webhook', url: { kept: '/receiver/url' } } };
    const fn = stub(() => answer({ routing }), (body) => { routing = body.routing; return wire(200, SAVED); });
    await open();
    fireEvent.click(mode(/off/));
    expect(screen.getByTestId('off')).toBeInTheDocument();
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('saved')).toBeInTheDocument());
    expect(sent(fn).routing).toBe('disable');
    fireEvent.click(mode(/platform/));
    fireEvent.click(save());
    await waitFor(() => expect(puts(fn)).toHaveLength(2));
    expect(sent(fn).routing).toBeNull();
  });

  it('PR mode: a PR/MR was opened, not saved', async () => {
    stub(() => answer(), () => wire(200, apiFixture('PartialWriteResponse', { status: 'pending_review', tenant_id: ID, pr_url: 'https://git.example/7', pr_number: 7 })));
    await open();
    fill(/Routing profile/, 'team-a');
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByTestId('pending-review')).toBeInTheDocument());
    expect(screen.getByRole('link', { name: 'PR #7' })).toHaveAttribute('href', 'https://git.example/7');
    expect(screen.queryByTestId('saved')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
  });
});

describe('nothing is lost unseen', () => {
  const STORED = { receiver: { type: 'webhook', url: { kept: '/receiver/url' }, http_config: { kept: '/receiver/http_config' } } };

  it('a message template keeps its lines', async () => {
    const fn = stub(() => answer({ routing: { receiver: { type: 'slack', api_url: { kept: '/receiver/api_url' }, title: 'a\nb', text: 'one\ntwo\n' } } }));
    await open();
    for (const name of ['title', 'text']) {
      const el = screen.getByTestId('routing-receiver').querySelector(`[data-field="${name}"] textarea`) as HTMLTextAreaElement;
      fireEvent.change(el, { target: { value: `${el.value}!` } });
    }
    fireEvent.click(save());
    await waitFor(() => expect(puts(fn)).toHaveLength(1));
    expect(sent(fn).routing.receiver).toMatchObject({ title: 'a\nb!', text: 'one\ntwo\n!' });
  });

  it('after a conflict, what was typed is still on screen to note down', async () => {
    stub(() => answer({ routing: { receiver: { type: 'webhook' } } }), () => wire(409, apiFixture('ErrorResponse', { code: 'CONFLICT', error: 'changed', current_source_hash: 'h2' })));
    await open();
    fill('URL *', 'https://typed.example.com');
    fireEvent.click(save());
    await screen.findByTestId('conflict');
    expect(screen.getByLabelText('URL *')).toHaveValue('https://typed.example.com');
  });

  it('a credential taken out is said to go, and can be put back', async () => {
    stub(() => answer({ routing: STORED }));
    await open();
    click('Remove HTTP client settings');
    expect(screen.getByText(/removed when you save/)).toBeInTheDocument();
    expect(save().disabled).toBe(false);
    click('Keep the stored HTTP client settings');
    expect(screen.getByTestId('stored-http_config')).toBeInTheDocument();
    expect(save().disabled).toBe(true);
  });

  it('another type and back, or inherit and back, is no change', async () => {
    stub(() => answer({ routing: STORED }));
    await open();
    fill('Send to', 'slack');
    fill('Send to', 'webhook');
    expect(save().disabled).toBe(true);
    click('Inherit Receiver');
    expect(save().disabled).toBe(false);
    click('Customize Receiver');
    expect(save().disabled).toBe(true);
  });

  it('a value taken out is not offered back once the file was read again', async () => {
    let routing: any = STORED;
    stub(() => answer({ routing }), (body) => { routing = body.routing; return wire(200, SAVED); });
    await open();
    click('Remove HTTP client settings');
    fireEvent.click(save());
    await screen.findByTestId('saved');
    expect(screen.queryByRole('button', { name: /Keep the stored/ })).toBeNull();
  });

  it('odd values are shown as they are', async () => {
    stub(() => answer({ routing: {
      receiver: { type: 'webhook', url: { kept: '/receiver/url' }, send_resolved: 'no', http_config: null },
      overrides: [{ alertname: 'A', metric_group: 'g', receiver: { type: 'webhook', url: { kept: '/overrides/0/receiver/url' } } }],
      routes: [{ match: { token: { kept: '/routes/0/match/token' } }, receiver: { type: 'webhook', url: { kept: '/routes/0/receiver/url' } } }],
    } }));
    await open();
    expect(screen.getByRole('option', { name: 'no (not a valid value)' })).toBeInTheDocument();
    expect(screen.queryByTestId('stored-http_config')).toBeNull();
    expect(screen.getByLabelText('Label value')).toHaveValue('Set (not shown)');
    const entry = screen.getByTestId('overrides-0');
    expect(within(entry).getByDisplayValue('A')).toBeInTheDocument();
    expect(within(entry).getByDisplayValue('g')).toBeInTheDocument();
    fireEvent.click(within(entry).getAllByRole('button', { name: /^Remove (Alert|Metric)/ })[1]);
    expect(within(entry).queryByDisplayValue('g')).toBeNull();
    expect(save().disabled).toBe(false);
  });
});

describe('a refused save', () => {
  it('says why in plain words, with the generator\'s own, and keeps the edits', async () => {
    stub(() => answer(), () => wire(422, apiFixture('ErrorResponse', {
      code: 'GENERATOR_FINDINGS', error: 'refused', findings_compared_with_base: true,
      findings: [
        { kind: 'an_unknown_kind', message: 'older problem', pre_existing: true },
        { kind: 'receiver_domain_not_allowed', message: 'evil.example is not allowed', pre_existing: false },
      ],
    })));
    await open();
    fill(/Routing profile/, 'team-a');
    fireEvent.click(save());
    const box = await screen.findByTestId('refusal');
    const items = within(box).getAllByRole('listitem');
    expect(items[0].textContent).toMatch(/platform does not allow this domain.*evil\.example is not allowed/);
    expect(items[1].textContent).toMatch(/there before this save.*older problem/);
    expect(screen.getByLabelText(/Routing profile/)).toHaveValue('team-a');
    expect(save().disabled).toBe(false);
  });

  it('a problem of another tenant is not explained as this form\'s to fix', async () => {
    const other = { kind: 'receiver_domain_not_allowed', message: 'other-tenant: evil.example is not allowed', related: false, pre_existing: true };
    stub(() => answer(), () => wire(422, apiFixture('ErrorResponse', {
      code: 'GENERATOR_FINDINGS', error: 'refused', findings_compared_with_base: true, findings: [other],
    })));
    await open();
    fill(/Routing profile/, 'team-a');
    fireEvent.click(save());
    const box = await screen.findByTestId('refusal');
    expect(box).toHaveTextContent(/not in the tenant you changed/);
    expect(box).toHaveTextContent(/not in this tenant.*other-tenant: evil\.example is not allowed/);
    expect(box).not.toHaveTextContent(/Use an allowed one/);
  });

  it('a conflict offers only the latest version: a kept marker may name another credential there', async () => {
    let profile: string | null = null;
    const fn = stub(() => answer({ profile, source_hash: profile ? 'h2' : 'h1' }), () => {
      profile = 'team-a';
      return wire(409, apiFixture('ErrorResponse', { code: 'CONFLICT', error: 'changed', current_source_hash: 'h2' }));
    });
    await open();
    fireEvent.click(mode(/off/));
    fireEvent.click(save());
    await screen.findByTestId('conflict');
    expect(save().disabled).toBe(true);
    click(/Load the latest/);
    await waitFor(() => expect(screen.getByLabelText(/Routing profile/)).toHaveValue('team-a'));
    expect(mode(/platform/)).toBeChecked();
    expect(puts(fn)).toHaveLength(1);
  });

  it('closing with edits asks first', async () => {
    const onClose = vi.fn();
    stub(() => answer());
    await open(onClose);
    fireEvent.click(mode(/off/));
    click('Close');
    await answerConfirm(/Keep editing/);
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe('the draft', () => {
  const FULL = {
    receiver: { type: 'email', to: ['a@example.com', 'b@example.com'], smarthost: 'smtp.example.com:587', from: 'x@example.com', headers: { 'X-A': '1' }, send_resolved: true },
    group_by: ['alertname'], group_wait: null, repeat_interval: '4h',
    overrides: [{ alertname: 'A', receiver: { type: 'pagerduty', routing_key: { secret: { shared: 'corp', key: 'k' } } }, group_by: ['tenant'] }, 'not an entry'],
    routes: [{ match: { severity: 'critical' }, receiver: { type: 'teams', webhook_url: { kept: '/routes/0/receiver/webhook_url' } }, group_wait: '1m' }],
    a_key_the_form_does_not_know: { x: 1 },
  };

  it.each([
    ['everything', { profile: 'p', routing: FULL }], ['nothing', { profile: null, routing: null }],
    ['off, as it was written', { profile: null, routing: 'disabled' }],
  ])('%s goes out as it came in', (_name, got) => {
    expect(toBody(toDraft(got as any))).toEqual(got);
  });

  it('a null and an inherited key are different', () => {
    expect(toBody(toDraft({ profile: null, routing: { overrides: null } } as any)).routing).toEqual({ overrides: null });
  });

  it('the order of the keys is not a change', () => {
    const d = toDraft({ profile: null, routing: { group_wait: '1m', repeat_interval: '4h' } } as any);
    expect(bodyText({ ...d, keys: { repeat_interval: '4h', group_wait: '1m' } })).toBe(bodyText(d));
  });

  it('finds each thing left empty or misshapen', () => {
    const custom = (routing: any) => Object.values(draftProblems(toDraft({ profile: null, routing })));
    expect(custom(FULL)).toEqual([]);
    expect(custom({ receiver: null })).toEqual(['required']);
    expect(custom({ receiver: { type: 'a_type_the_form_does_not_know' } })).toEqual([]);
    expect(custom({ receiver: { type: 'email', to: [], smarthost: 'no-port', from: 'x' } })).toEqual(['required', 'format']);
    expect(custom({ receiver: { type: 'pagerduty' } })).toEqual(['exactly_one']);
    expect(custom({ receiver: { type: 'pagerduty', routing_key: { secret: { key: 'a' } }, service_key: { secret: { key: 'b' } } } })).toEqual(['exactly_one']);
    expect(custom({ receiver: { type: 'slack', api_url: { secret: { key: 'a b', shared: 'UP' } } } })).toEqual(['secret_key', 'secret_shared']);
    expect(custom({ group_wait: '1.5h', repeat_interval: '' })).toEqual(['duration', 'required']);
    expect(custom({ overrides: [{ receiver: { type: 'slack', api_url: { kept: '/x' } } }] })).toEqual(['exactly_one']);
    expect(custom({ routes: [{ match: { '1x': '' }, receiver: { type: 'slack', api_url: { kept: '/x' } } }] })).toEqual(['label', 'required']);
  });

  it('every receiver type with nothing filled in is incomplete, and is drawn', async () => {
    stub(() => answer({ routing: { receiver: { type: '' } } }));
    await open();
    for (const [type, spec] of Object.entries(FORM.receivers) as any) {
      fill('Send to', type);
      const section = screen.getByTestId('routing-receiver');
      expect(within(section).getAllByTestId('invalid').length).toBeGreaterThan(0);
      for (const f of spec.fields) {
        if (f.kind !== 'opaque') expect(section.querySelector(`[data-field="${f.name}"]`), `${type}.${f.name}`).not.toBeNull();
      }
    }
  });
});
