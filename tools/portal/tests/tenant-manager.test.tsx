/**
 * Unit tests for the `TenantManager` orchestrator — last-mile
 * activation (wiring BUILT-but-unconnected capabilities).
 *
 * Scope (intentionally narrow — the orchestrator's data-loading,
 * 429-retry, virtualization etc. are covered by useTenantData /
 * e2e specs; here we lock the four activation fixes):
 *
 *   1. GroupSidebar actually RENDERS (was imported, never mounted →
 *      the whole group select/create/delete feature was dead).
 *   2. The domain / db-type filter dropdowns reflect the computed
 *      `filterOptions` (derived from live tenant data) instead of a
 *      hardcoded option list that drifts from reality.
 *   3. The dead "Compare Mode" toggle button is gone.
 *
 * The component fires several fetch() calls on mount (/api/v1/me,
 * /api/v1/prs, the tenants data-chain). We stub fetch to fail every
 * request so the data layer falls all the way through to the DEMO_TENANTS
 * / DEMO_GROUPS fixtures (ESM-imported by useTenantData) — a
 * deterministic, backend-free render.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, waitFor, within, fireEvent, cleanup } from '@testing-library/react';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';
import { DEMO_TENANTS, DEMO_GROUPS } from '../src/interactive/tools/tenant-manager/fixtures/demo-tenants.js';
import { apiFixture } from './helpers/api-fixture';
import { renderInShell } from './helpers/in-shell';
import { wire } from './helpers/fetch-stub';

// useTenantData ESM-imports DEMO_TENANTS / DEMO_GROUPS (TRK-230z Wave 2 — the
// former window.__DEMO_* registration is gone). Mock the fixtures module so the
// one "data-driven dropdown" test can inject a sentinel tenant per-test without
// disturbing the real fixture the other tests assert against. A `null` override
// makes the getter fall through to the real export.
const demoOverride = vi.hoisted(() => ({ tenants: null as any, groups: null as any }));
vi.mock('../src/interactive/tools/tenant-manager/fixtures/demo-tenants.js', async (importOriginal) => {
  const actual = (await importOriginal()) as any;
  return {
    get DEMO_TENANTS() { return demoOverride.tenants ?? actual.DEMO_TENANTS; },
    get DEMO_GROUPS() { return demoOverride.groups ?? actual.DEMO_GROUPS; },
  };
});

// Demo fixture distinct domains / exporter kinds, sorted — what the wired
// dropdowns should render (the old hardcoded lists happened to match
// in demo mode, but these are now derived from the data).
const EXPECTED_DOMAINS = [...new Set(Object.values(DEMO_TENANTS).map((t: any) => t.domain).filter(Boolean))].sort();
const EXPECTED_KINDS = [...new Set(Object.values(DEMO_TENANTS).flatMap((t: any) => t.expected_exporters || []))].sort();

beforeEach(() => {
  // Every fetch fails → API path returns null → platform-data.json
  // path throws → demo fallback. Keeps the test fully offline + the
  // group-read best-effort lands on DEMO_GROUPS.
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
});

afterEach(() => {
  demoOverride.tenants = null;
  demoOverride.groups = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function renderAndSettle() {
  const utils = renderInShell(<TenantManager />);
  // The orchestrator shows a <Loading> spinner until the data chain
  // resolves; wait for the real UI (the search box) to appear.
  await waitFor(() => expect(screen.getByLabelText('Search')).toBeInTheDocument());
  return utils;
}


// A live GET /api/v1/tenants/search answer (held to the swagger spec), for
// the tests that need write controls: they appear only over live data (#3306).
const LIVE_SEARCH = apiFixture('SearchResponse', {
  items: [{ id: 'prod-mariadb-01', environment: 'production' }],
  total_matched: 1,
  page_size: 500,
  next_offset: null,
});

describe('TenantManager — last-mile activation', () => {
  it('renders the GroupSidebar (group feature is no longer dead)', async () => {
    await renderAndSettle();
    // GroupSidebar is role="complementary" with its group-management label.
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    expect(sidebar).toBeInTheDocument();
    // It always renders an "All Tenants" affordance + the group-count title.
    expect(within(sidebar).getByText('All Tenants')).toBeInTheDocument();
    // Demo groups should be listed (production-dba + staging-all).
    for (const id of Object.keys(DEMO_GROUPS)) {
      const label = (DEMO_GROUPS as any)[id].label;
      expect(within(sidebar).getByText(new RegExp(label))).toBeInTheDocument();
    }
  });

  it('selecting a group filters the tenant TABLE to its members', async () => {
    await renderAndSettle();
    // Before selection a non-staging tenant is on screen.
    expect(screen.getAllByText('prod-mariadb-01').length).toBeGreaterThan(0);
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    // staging-all has exactly one member (staging-pg-01). Click it.
    const stagingBtn = within(sidebar).getByRole('button', { name: /Select group: All Staging/ });
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(stagingBtn);
    // After selecting "All Staging" the TABLE is filtered to its sole
    // member — non-members disappear. Proves the selection drives the
    // tenant filter, not just the active-group panel: if onSelectGroup
    // stopped filtering, prod-mariadb-01 would still render and this fails.
    await waitFor(() => expect(screen.queryAllByText('prod-mariadb-01').length).toBe(0));
    expect(screen.getAllByText('staging-pg-01').length).toBeGreaterThan(0);
    // …and the active-group panel still surfaces the selection.
    // (its own chunk, loaded on first use)
    expect(await screen.findByRole('region', { name: 'Group: All Staging' })).toBeInTheDocument();
  });

  it('domain dropdown options are derived from filterOptions (live data), not hardcoded', async () => {
    await renderAndSettle();
    const domainSelect = document.getElementById('filter-domain') as HTMLSelectElement;
    expect(domainSelect).not.toBeNull();
    const optionValues = Array.from(domainSelect.options)
      .map((o) => o.value)
      .filter((v) => v !== ''); // drop the leading "All Domains"
    expect(optionValues).toEqual(EXPECTED_DOMAINS);
  });

  it('expected-exporter dropdown options are derived from filterOptions (live data), not hardcoded', async () => {
    await renderAndSettle();
    const dbSelect = document.getElementById('filter-expected-exporter') as HTMLSelectElement;
    expect(dbSelect).not.toBeNull();
    const optionValues = Array.from(dbSelect.options)
      .map((o) => o.value)
      .filter((v) => v !== ''); // drop the leading "All kinds"
    expect(optionValues).toEqual(EXPECTED_KINDS);
    expect(EXPECTED_KINDS.length).toBeGreaterThan(0);
  });

  it('dropdowns are truly DATA-DRIVEN — a sentinel value absent from the old hardcoded lists appears', async () => {
    // The old hardcoded <option> lists were [finance,cache,analytics,
    // mobile,streaming] / [mariadb,redis,postgresql,mongodb,kafka] — which
    // happen to equal the demo distinct set, so the EXPECTED_* assertions
    // above cannot tell a regression-to-hardcoded apart. Override the data
    // with a SENTINEL domain/exporter kind the legacy lists never contained: only
    // a filterOptions-driven dropdown can surface it.
    demoOverride.tenants = {
      'sentinel-01': {
        environment: 'production', region: 'x', tier: 'tier-1',
        domain: 'zzz-sentinel-domain', expected_exporters: ['zzz-sentinel-db'],
        owner: 'x', routing_channel: 'x',
        operational_mode: 'normal', metric_count: 0,
        tags: [], groups: [],
      },
    };
    await renderAndSettle();
    const domainOpts = Array.from((document.getElementById('filter-domain') as HTMLSelectElement).options).map((o) => o.value);
    const dbOpts = Array.from((document.getElementById('filter-expected-exporter') as HTMLSelectElement).options).map((o) => o.value);
    expect(domainOpts).toContain('zzz-sentinel-domain');
    expect(dbOpts).toContain('zzz-sentinel-db');
    // A legacy hardcoded value cannot appear (that tenant no longer exists).
    expect(domainOpts).not.toContain('finance');
  });

  it('per-cluster entries: one option per KIND, the filter matches by kind, the card shows the entry as written (#4097)', async () => {
    const base = {
      environment: 'production', region: 'x', tier: 'tier-1', domain: 'd', owner: 'x', routing_channel: 'x',
      operational_mode: 'normal', metric_count: 0, tags: [], groups: [],
    };
    demoOverride.tenants = {
      't-both': { ...base, expected_exporters: ['mariadb@east', 'mariadb@west', 'redis'] },
      't-bare': { ...base, expected_exporters: ['mariadb'] },
      't-other': { ...base, expected_exporters: ['kafka@east'] },
    };
    await renderAndSettle();
    const select = document.getElementById('filter-expected-exporter') as HTMLSelectElement;
    const opts = Array.from(select.options).map((o) => o.value).filter((v) => v !== '');
    // kinds, each once — not `mariadb@east` / `mariadb@west` as two options
    expect(opts).toEqual(['kafka', 'mariadb', 'redis']);
    expect(screen.getAllByText('mariadb@east, mariadb@west, redis').length).toBeGreaterThan(0);
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.change(select, { target: { value: 'mariadb' } });
    await waitFor(() => expect(screen.queryAllByText('t-other').length).toBe(0));
    expect(screen.getAllByText('t-both').length).toBeGreaterThan(0);
    expect(screen.getAllByText('t-bare').length).toBeGreaterThan(0);
  });

  it('still renders the fixed-enum filters (env/tier/mode) untouched', async () => {
    await renderAndSettle();
    // These stay hardcoded by design — guard against an over-broad refactor.
    const envSelect = document.getElementById('filter-env') as HTMLSelectElement;
    expect(Array.from(envSelect.options).map((o) => o.value)).toEqual([
      '', 'production', 'staging', 'development',
    ]);
  });

  it('the dead "Compare Mode" toggle button has been removed', async () => {
    await renderAndSettle();
    expect(screen.queryByRole('button', { name: 'Compare Mode' })).toBeNull();
    expect(screen.queryByText('Compare Mode')).toBeNull();
    expect(screen.queryByText('Exit Compare Mode')).toBeNull();
  });

  it('YAML modal restores focus to the「Maintenance YAML」opener on close (TRK-335, WCAG 2.4.3)', async () => {
    await renderAndSettle();
    const { fireEvent } = await import('@testing-library/react');
    // Select tenants so the batch-action bar (with the YAML buttons) appears.
    fireEvent.click(screen.getByRole('button', { name: 'Select All Filtered' }));
    const opener = await screen.findByRole('button', { name: 'Maintenance YAML' });
    opener.focus();
    expect(document.activeElement).toBe(opener);

    fireEvent.click(opener);
    // the maintenance modal opens as a labelled dialog and steals focus into it
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));

    // Esc closes (hook → setModalType(null)) → focus returns to the opener.
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it.each([
    ['Silent Mode YAML', '_silent_mode'],
    ['Maintenance YAML', '_state_maintenance'],
  ])('%s modal is copy-only with a paste note (per-tenant fragments, #1988 / #2033)', async (opener, key) => {
    await renderAndSettle();
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(screen.getByRole('button', { name: 'Select All Filtered' }));
    fireEvent.click(await screen.findByRole('button', { name: opener }));
    const dialog = await screen.findByRole('dialog');
    const note = within(dialog).getByTestId('paste-note').textContent || '';
    // Where to paste, one block per selected tenant, replace-not-add.
    expect(note).toMatch(/tenants\.<id>:/);
    expect(note).toMatch(/several tenants selected, paste each block/);
    expect(note).toContain(`already has ${key}, replace that block instead of adding a second one`);
    expect(within(dialog).getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Download' })).toBeNull();
    expect(dialog.textContent).not.toMatch(/ConfigMap|tenant-operational-modes/);
  });
});

/**
 * LD-7 (#962): IdentityStrip — legible identity/view + soft empty-state.
 *
 * Unlike the block above (which fails EVERY fetch → demo mode → authUser
 * stays null), these tests resolve /api/v1/me with a real MeResponse so
 * `authUser` is populated, while /api/v1/prs and the tenant data-chain
 * still fall through to the offline DEMO fixtures. The stub keys on URL.
 */
describe('TenantManager — LD-7 IdentityStrip', () => {
  // Build a fetch stub that returns `meBody` (200) for /api/v1/me and
  // rejects everything else (→ DEMO fixtures + no pending PRs).
  function stubFetchWithMe(meBody: any) {
    apiFixture('MeResponse', meBody); // #2833: a /me body the API can actually send
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        const u = String(url);
        if (u.includes('/api/v1/me')) {
          return Promise.resolve(wire(200, meBody) as any);
        }
        if (u.startsWith('/api/v1/tenants/search')) {
          // #3306: write controls appear only over live data.
          return Promise.resolve(wire(200, LIVE_SEARCH) as any);
        }
        return Promise.reject(new Error('offline test'));
      })
    );
  }

  const ME_WITH_ACCESS = {
    email: 'alice@example.com',
    user: 'alice',
    groups: ['production-dba'],
    accessible_tenants: ['prod-mariadb-01'],
    accessible_environments: ['*'],
    accessible_domains: ['finance'],
    permissions: { 'production-dba': ['read', 'write'] },
  };

  const ME_EMPTY_PERMISSIONS = {
    // Real-bug shape: a mistyped group name → non-empty `groups` but the
    // RBAC lookup found nothing → empty `permissions` → maps to no tenants.
    email: 'bob@example.com',
    user: 'bob',
    groups: ['dba-typoo'],
    accessible_tenants: [],
    accessible_environments: [],
    accessible_domains: [],
    permissions: {},
  };

  it('does NOT render the identity strip in demo mode (authUser == null)', async () => {
    // Every fetch fails → no /api/v1/me body → authUser stays null.
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
    await renderAndSettle();
    expect(screen.queryByTestId('identity-strip')).toBeNull();
  });

  it('renders email + view summary when authenticated', async () => {
    stubFetchWithMe(ME_WITH_ACCESS);
    await renderAndSettle();
    const strip = await screen.findByTestId('identity-strip');
    expect(strip).toBeInTheDocument();
    // identity (email) is shown
    expect(within(strip).getByText('alice@example.com')).toBeInTheDocument();
    // current-view label is present; with no active filters/group it reads
    // "All tenants" (the neutral default, not a blank).
    expect(within(strip).getByText(/Current view:/)).toBeInTheDocument();
    expect(within(strip).getByText('All tenants')).toBeInTheDocument();
    // groups shown as a NEUTRAL fact — no "authorized"/green-check semantics.
    expect(within(strip).getByText(/Your groups:/)).toBeInTheDocument();
    expect(within(strip).queryByText(/authorized/i)).toBeNull();
    // no empty-state notice when the user has permissions
    expect(screen.queryByTestId('identity-no-access')).toBeNull();
  });

  it('empty permissions → soft warning banner, but functions stay visible (SOFT)', async () => {
    stubFetchWithMe(ME_EMPTY_PERMISSIONS);
    await renderAndSettle();
    // the advisory banner appears…
    const notice = await screen.findByTestId('identity-no-access');
    expect(notice).toBeInTheDocument();
    expect(notice.getAttribute('role')).toBe('status');
    expect(notice.textContent).toMatch(/bob@example.com/);
    // …and NOTHING is hard-hidden: the group sidebar and the search box
    // remain in the DOM (soft notice, not a lockout). NOTE: the CREATE
    // button is absent here — that's the pre-existing canWrite=false
    // gating (empty permissions), not the strip hiding anything.
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    expect(within(sidebar).getByText('All Tenants')).toBeInTheDocument();
    expect(screen.getByLabelText('Search')).toBeInTheDocument();
  });

  it('search text joins the view summary (list is narrowed → strip must say so)', async () => {
    stubFetchWithMe(ME_WITH_ACCESS);
    await renderAndSettle();
    const strip = await screen.findByTestId('identity-strip');
    expect(within(strip).getByText('All tenants')).toBeInTheDocument();

    const { fireEvent } = await import('@testing-library/react');
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'mariadb' } });

    // The strip reflects the narrowing search instead of claiming
    // "All tenants" (which would be a wrong fact about the visible list).
    expect(within(strip).getByText(/Search: "mariadb"/)).toBeInTheDocument();
    expect(within(strip).queryByText('All tenants')).toBeNull();
  });

  it('identity display does not touch canWrite — write controls follow permissions only', async () => {
    // ME_WITH_ACCESS grants write → the group-create form (canWrite-gated)
    // is available. The identity strip must not gate this either way.
    stubFetchWithMe(ME_WITH_ACCESS);
    await renderAndSettle();
    await screen.findByTestId('identity-strip');
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    // GroupSidebar shows its create affordance (aria-label "Create new
    // group") only when canWrite=true — proves write access survived.
    expect(within(sidebar).getByRole('button', { name: 'Create new group' })).toBeInTheDocument();
  });
});

/**
 * LD-6 P7 (#962): org badges + AccessScopePanel + first-visit callout.
 *
 * Same fetch-stub shape as the LD-7 block above: /api/v1/me resolves with
 * a MeResponse (now carrying the P7 `org_claim_keys` + `claims` fields),
 * everything else stays offline → DEMO fixtures. The callout persists its
 * dismissal in localStorage, so each test starts from a cleared store.
 */
describe('TenantManager — LD-6 P7 org badges / access scope / callout', () => {
  const SCOPE_CALLOUT_KEY = 'da_tm_scope_callout_v1';

  // `unchecked` skips the #2833 spec guard — ONLY for a body the current API
  // can no longer send (a pre-#962 server omitting the metadata axes).
  function stubFetchWithMe(meBody: any, { unchecked = false } = {}) {
    if (!unchecked) apiFixture('MeResponse', meBody); // #2833: a /me body the API can actually send
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        const u = String(url);
        if (u.includes('/api/v1/me')) {
          return Promise.resolve(wire(200, meBody) as any);
        }
        if (u.startsWith('/api/v1/tenants/search')) {
          // #3306: write controls appear only over live data.
          return Promise.resolve(wire(200, LIVE_SEARCH) as any);
        }
        return Promise.reject(new Error('offline test'));
      })
    );
  }

  const ME_BASE = {
    email: 'alice@example.com',
    user: 'alice',
    groups: ['production-dba'],
    accessible_tenants: ['prod-mariadb-01'],
    accessible_environments: ['*'],
    accessible_domains: ['finance'],
    permissions: { 'production-dba': ['read', 'write'] },
  };

  // The server surfaced ONE caller-relative org axis; a second verified
  // claim exists but is NOT an org axis and must never badge (the strip
  // shows org axes only — the full claims table belongs to the panel).
  const ME_WITH_ORG = {
    ...ME_BASE,
    claims: {
      'x-auth-request-team': 'payments-squad',
      'x-auth-request-region': 'apac',
    },
    org_claim_keys: ['x-auth-request-team'],
  };

  beforeEach(() => {
    window.localStorage.clear();
  });

  function orgBadgeNodes() {
    return document.querySelectorAll('[data-testid^="org-badge"]');
  }

  async function openScopePanel() {
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(await screen.findByTestId('view-access-scope'));
    return screen.findByTestId('access-scope-panel');
  }

  it('renders an org badge (org: <value>) for surfaced org axes only', async () => {
    stubFetchWithMe(ME_WITH_ORG);
    await renderAndSettle();
    const badge = await screen.findByTestId('org-badge-x-auth-request-team');
    expect(badge.textContent).toBe('org: payments-squad');
    // tooltip carries the key so the value isn't a floating mystery
    expect(badge.getAttribute('title')).toBe('x-auth-request-team: payments-squad');
    // the non-org claim must NOT badge — nor leak its value into the strip
    expect(screen.queryByTestId('org-badge-x-auth-request-region')).toBeNull();
    const strip = screen.getByTestId('identity-strip');
    expect(within(strip).queryByText(/apac/)).toBeNull();
  });

  it('org_claim_keys absent (older server / zero org rules) → no badge segment', async () => {
    stubFetchWithMe(ME_BASE);
    await renderAndSettle();
    await screen.findByTestId('identity-strip');
    expect(orgBadgeNodes().length).toBe(0);
    expect(screen.queryByTestId('org-badges-collapsed')).toBeNull();
  });

  it('org_claim_keys present but claims missing the values → no badges (no empty state)', async () => {
    stubFetchWithMe({ ...ME_BASE, org_claim_keys: ['x-auth-request-team'] });
    await renderAndSettle();
    await screen.findByTestId('identity-strip');
    expect(orgBadgeNodes().length).toBe(0);
  });

  it('a drifted prototype key in org_claim_keys resolves to nothing (own-property guard)', async () => {
    // Defense in depth: org_claim_keys is server-supplied. A key like
    // "constructor" is NOT an own property of the claims object, so it must
    // not render an inherited prototype value as a badge.
    stubFetchWithMe({ ...ME_BASE, claims: {}, org_claim_keys: ['constructor', 'toString'] });
    await renderAndSettle();
    await screen.findByTestId('identity-strip');
    expect(orgBadgeNodes().length).toBe(0);
    expect(screen.queryByTestId('org-badges-collapsed')).toBeNull();
  });

  it('more than 3 org axes collapse into a count with a full title tooltip', async () => {
    const claims: Record<string, string> = {
      'x-org-a': 'v-a', 'x-org-b': 'v-b', 'x-org-c': 'v-c', 'x-org-d': 'v-d',
    };
    stubFetchWithMe({ ...ME_BASE, claims, org_claim_keys: Object.keys(claims) });
    await renderAndSettle();
    const collapsed = await screen.findByTestId('org-badges-collapsed');
    expect(collapsed.textContent).toContain('4');
    for (const [k, v] of Object.entries(claims)) {
      expect(collapsed.getAttribute('title')).toContain(`${k}: ${v}`);
    }
    // no individual badges alongside the collapsed count
    expect(screen.queryByTestId('org-badge-x-org-a')).toBeNull();
  });

  it('「檢視存取範圍」 opens the panel rendering the full /me scope (zero extra fetches)', async () => {
    stubFetchWithMe(ME_WITH_ORG);
    await renderAndSettle();
    const fetchMock = window.fetch as ReturnType<typeof vi.fn>;
    const callsBefore = fetchMock.mock.calls.length;
    const panel = await openScopePanel();

    expect(panel.getAttribute('role')).toBe('dialog');
    expect(panel.getAttribute('aria-modal')).toBe('true');
    // permissions: rule → granted table
    const perms = within(panel).getByTestId('scope-permissions');
    expect(within(perms).getByText('production-dba')).toBeInTheDocument();
    expect(within(perms).getByText('read, write')).toBeInTheDocument();
    // accessible_tenants shown WITH the "rule patterns, not an expanded
    // list" label — the one fact users misread most.
    expect(within(panel).getByTestId('scope-tenants').textContent).toBe('prod-mariadb-01');
    expect(within(panel).getByText(/rule patterns, not an expanded tenant list/)).toBeInTheDocument();
    // #962: ["*"] environments → "All"; domains carry exact values
    expect(within(panel).getByTestId('scope-environments').textContent).toBe('All');
    expect(within(panel).getByTestId('scope-domains').textContent).toBe('finance');
    expect(within(panel).getByTestId('scope-groups').textContent).toBe('production-dba');
    // full claims table: org axis gets the pill, the other claim doesn't
    const claimsTable = within(panel).getByTestId('scope-claims');
    expect(within(claimsTable).getByText('payments-squad')).toBeInTheDocument();
    expect(within(claimsTable).getByText('apac')).toBeInTheDocument();
    expect(within(panel).getByTestId('scope-org-key-x-auth-request-team')).toBeInTheDocument();
    expect(within(panel).queryByTestId('scope-org-key-x-auth-request-region')).toBeNull();
    // everything above came from the already-fetched /me body
    expect(fetchMock.mock.calls.length).toBe(callsBefore);

    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(within(panel).getByTestId('scope-close'));
    await waitFor(() => expect(screen.queryByTestId('access-scope-panel')).toBeNull());
  });

  it('#962: [] renders「（無）」, never「全部」; a key missing (pre-#962 server) is "not reported"', async () => {
    stubFetchWithMe({ ...ME_BASE, accessible_environments: [], accessible_domains: [] });
    await renderAndSettle();
    let panel = await openScopePanel();
    expect(within(panel).getByTestId('scope-environments').textContent).toBe('(none)');
    expect(within(panel).getByTestId('scope-domains').textContent).toBe('(none)');
    cleanup();

    const { accessible_environments: _e, accessible_domains: _d, ...legacy } = ME_BASE;
    stubFetchWithMe(legacy, { unchecked: true });
    await renderAndSettle();
    panel = await openScopePanel();
    expect(within(panel).getByTestId('scope-environments').textContent).toBe('(not reported)');
    expect(within(panel).getByTestId('scope-domains').textContent).toBe('(not reported)');
  });

  it('panel traps focus (auto-focus + Tab wrap) and Esc closes it', async () => {
    stubFetchWithMe(ME_WITH_ORG);
    await renderAndSettle();
    const panel = await openScopePanel();
    const content = panel.querySelector('[tabindex="-1"]') as HTMLElement;
    await waitFor(() => expect(document.activeElement).toBe(content));

    const { fireEvent } = await import('@testing-library/react');
    // single focusable (the close button): Tab from the last focusable
    // wraps to the first — proves the trap is live on this modal
    const closeBtn = within(panel).getByTestId('scope-close');
    closeBtn.focus();
    // fireEvent returns false when the handler preventDefault'ed — the
    // trap intercepted the Tab at the edge (jsdom never moves focus on
    // its own, so asserting activeElement alone would pass vacuously).
    expect(fireEvent.keyDown(document, { key: 'Tab' })).toBe(false);
    expect(document.activeElement).toBe(closeBtn);

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('access-scope-panel')).toBeNull());
  });

  it('restores focus to the「檢視存取範圍」opener when the panel closes (TRK-335, WCAG 2.4.3)', async () => {
    stubFetchWithMe(ME_WITH_ORG);
    await renderAndSettle();
    const opener = await screen.findByTestId('view-access-scope');
    // Mirror a real click, which focuses the button before the modal opens —
    // the element the hook must return focus to on close.
    opener.focus();
    expect(document.activeElement).toBe(opener);

    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(opener);
    const panel = await screen.findByTestId('access-scope-panel');
    // the panel steals focus into its content on open
    await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));

    // Esc closes → focus returns to the launching trigger, not document.body.
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('access-scope-panel')).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it('backdrop mousedown closes; content mousedown and a stray click do not (Reef 8)', async () => {
    stubFetchWithMe(ME_WITH_ORG);
    await renderAndSettle();
    const panel = await openScopePanel();
    const { fireEvent } = await import('@testing-library/react');
    // A press that starts inside the content must not close.
    fireEvent.mouseDown(panel.querySelector('[tabindex="-1"]') as HTMLElement);
    expect(screen.getByTestId('access-scope-panel')).toBeInTheDocument();
    // A stray click on the backdrop (the mouseup of a text-selection drag that
    // began in the content) must NOT close — this is the bug the Reef-8
    // mousedown+target guard fixes.
    fireEvent.click(panel);
    expect(screen.getByTestId('access-scope-panel')).toBeInTheDocument();
    // A press that starts on the backdrop itself closes.
    fireEvent.mouseDown(panel);
    await waitFor(() => expect(screen.queryByTestId('access-scope-panel')).toBeNull());
  });

  it('first authed visit shows the callout; dismissal persists to localStorage', async () => {
    stubFetchWithMe(ME_BASE);
    await renderAndSettle();
    const callout = await screen.findByTestId('scope-callout');
    expect(callout.getAttribute('role')).toBe('status');

    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(screen.getByTestId('scope-callout-dismiss'));
    await waitFor(() => expect(screen.queryByTestId('scope-callout')).toBeNull());
    expect(window.localStorage.getItem(SCOPE_CALLOUT_KEY)).toBe('1');
  });

  it('callout is not shown again once the dismissal flag is set', async () => {
    window.localStorage.setItem(SCOPE_CALLOUT_KEY, '1');
    stubFetchWithMe(ME_BASE);
    await renderAndSettle();
    await screen.findByTestId('identity-strip');
    expect(screen.queryByTestId('scope-callout')).toBeNull();
  });

  it("callout's open button opens the panel AND dismisses the callout", async () => {
    stubFetchWithMe(ME_BASE);
    await renderAndSettle();
    await screen.findByTestId('scope-callout');
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(screen.getByTestId('scope-callout-open'));
    await screen.findByTestId('access-scope-panel');
    expect(screen.queryByTestId('scope-callout')).toBeNull();
    expect(window.localStorage.getItem(SCOPE_CALLOUT_KEY)).toBe('1');
  });

  it('opening the panel from the strip button also dismisses the callout', async () => {
    // The strip button and the callout both point at the panel; using either
    // means the callout has served its purpose, so both must dismiss it.
    stubFetchWithMe(ME_BASE);
    await renderAndSettle();
    await screen.findByTestId('scope-callout');
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(screen.getByTestId('view-access-scope'));
    await screen.findByTestId('access-scope-panel');
    expect(screen.queryByTestId('scope-callout')).toBeNull();
    expect(window.localStorage.getItem(SCOPE_CALLOUT_KEY)).toBe('1');
  });

  it('unavailable localStorage skips the callout without breaking the page', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage disabled');
    });
    stubFetchWithMe(ME_BASE);
    await renderAndSettle();
    // strip (and the rest of the page) render fine; callout silently skipped
    await screen.findByTestId('identity-strip');
    expect(screen.queryByTestId('scope-callout')).toBeNull();
  });

  it('demo mode (no authUser) renders none of it', async () => {
    // default stub from the file-level beforeEach: every fetch fails
    await renderAndSettle();
    expect(screen.queryByTestId('identity-strip')).toBeNull();
    expect(screen.queryByTestId('view-access-scope')).toBeNull();
    expect(screen.queryByTestId('scope-callout')).toBeNull();
    expect(screen.queryByTestId('access-scope-panel')).toBeNull();
    expect(orgBadgeNodes().length).toBe(0);
  });
});

/**
 * P7c follow-up #6 (#962): /api/v1/me non-ok posture → server-driven notice.
 *
 * A non-wildcard reader is authenticated but has no tenant access → the RBAC
 * middleware (PlatformAdminNonOrgScoped) answers /api/v1/me with 403. Before
 * this fix `fetchMe` only had an `if (resp.ok)` branch, so a 403 was
 * indistinguishable from demo mode: authUser stayed null AND canWrite kept its
 * demo default `true`, so write controls showed and only failed on click.
 *
 * These lock the three server-driven outcomes: 403 → "no access" notice +
 * write controls hidden (canWrite=false); 401 → unauthenticated notice; and a
 * rejected fetch (no endpoint) → demo mode UNCHANGED (no notice, canWrite
 * stays true). The stub keys on URL and returns a non-ok Response shape
 * ({ ok:false, status }) that `fetchMe` inspects — mirroring the real handler.
 */
describe('TenantManager — P7c /me access posture (#962 follow-up #6)', () => {
  // /api/v1/me answers with the given HTTP status (ok=false); everything else
  // rejects → DEMO fixtures render so the page still boots.
  function stubFetchMeStatus(status: number) {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        const u = String(url);
        if (u.includes('/api/v1/me')) {
          return Promise.resolve(wire(status, {}));
        }
        return Promise.reject(new Error('offline test'));
      })
    );
  }

  it('403 → "no access" notice + write controls hidden (canWrite=false)', async () => {
    stubFetchMeStatus(403);
    await renderAndSettle();
    // The server-driven notice appears (role=status), authenticated-but-no-access.
    const notice = await screen.findByTestId('capability-banner');
    expect(notice.getAttribute('role')).toBe('status');
    expect(notice.textContent).toMatch(/access to any tenant|沒有任何租戶的存取權限/);
    // 403 carries no identity payload → the authUser-gated IdentityStrip stays off.
    expect(screen.queryByTestId('identity-strip')).toBeNull();
    // canWrite is false → GroupSidebar's create affordance (canWrite-gated) is gone,
    // so we never dangle a write control the caller can't actually use.
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    expect(within(sidebar).queryByRole('button', { name: 'Create new group' })).toBeNull();
  });

  it('401 → unauthenticated notice (not the forbidden copy) + no write controls', async () => {
    stubFetchMeStatus(401);
    await renderAndSettle();
    const notice = await screen.findByTestId('capability-banner');
    expect(notice.getAttribute('role')).toBe('status');
    expect(notice.textContent).toMatch(/not signed in|尚未登入/);
    // must NOT show the "no tenant access" (403) copy — the two are distinct
    expect(notice.textContent).not.toMatch(/access to any tenant/);
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    expect(within(sidebar).queryByRole('button', { name: 'Create new group' })).toBeNull();
  });

  it('demo mode (fetch rejects) → NO access notice, says it is demo data, read-only (#3306)', async () => {
    // File-level beforeEach already stubs every fetch to reject → demo mode.
    await renderAndSettle();
    // One banner: the tenants are demo data; no server said 403/401, so no
    // access reason rides along…
    const banner = await screen.findByTestId('capability-banner');
    expect(screen.getAllByTestId('capability-banner')).toHaveLength(1);
    expect(banner).toHaveAttribute('data-mode', 'demo');
    expect(banner).toHaveTextContent(/Demo data/);
    expect(banner).not.toHaveTextContent(/signed in|access to any tenant/);
    // …and offers no write: nothing it wrote would reach anything.
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    expect(within(sidebar).queryByRole('button', { name: 'Create new group' })).toBeNull();
  });
});

/**
 * #2833: the pending-PR links read the URL field GET /api/v1/prs actually
 * sends (PRInfo.web_url). The body goes through apiFixture, so it can only
 * carry fields the swagger spec declares — the old `html_url` reading had
 * no API field behind it and rendered `href` absent.
 */
describe('TenantManager — pending PRs link to web_url (#2833)', () => {
  const tenant = Object.keys(DEMO_TENANTS)[0];
  const PRS = apiFixture('PRListResponse', {
    pending_prs: [
      {
        number: 101,
        title: 'tenant config update',
        head_ref: `tenant-api/update-${tenant}`,
        tenant_id: tenant,
        state: 'open',
        mergeable: '',
        created_at: '2099-01-01T00:00:00Z',
        web_url: 'https://git.example.com/org/repo/pull/101',
      },
    ],
    count: 1,
  });

  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (String(url).includes('/api/v1/prs')) {
          return Promise.resolve(wire(200, PRS) as any);
        }
        return Promise.reject(new Error('offline test'));
      }),
    );
  });

  it('the banner link and the tenant card badge both point at web_url', async () => {
    await renderAndSettle();
    const banner = await screen.findByText(/1 pending PR — config changes awaiting review/);
    const bannerBox = banner.closest('[role="status"]') as HTMLElement;
    const bannerLink = within(bannerBox).getByText('#101').closest('a');
    expect(bannerLink?.getAttribute('href')).toBe(PRS.pending_prs[0].web_url);

    const badge = await screen.findByText(/PR #101/);
    expect(badge.closest('a')?.getAttribute('href')).toBe(PRS.pending_prs[0].web_url);
  });

  // #5106: a batch PR has no tenant_id; its tenants are listed in `tenants`.
  it('a batch PR shows on the card of every tenant it covers; the newest PR wins', async () => {
    const [first, second, third] = Object.keys(DEMO_TENANTS);
    const pr = (number: number, over: object) => ({
      number,
      title: 'update',
      head_ref: `tenant-api/batch/${number}`,
      state: 'open',
      web_url: `https://git.example.com/org/repo/pull/${number}`,
      ...over,
    });
    const body = apiFixture('PRListResponse', {
      pending_prs: [
        pr(203, { tenants: [first, second] }),
        pr(202, { tenant_id: second }),
        pr(201, { tenant_id: third }),
      ],
      count: 3,
    });
    vi.stubGlobal('fetch', vi.fn((url: string) => (String(url).includes('/api/v1/prs')
      ? Promise.resolve(wire(200, body) as any)
      : Promise.reject(new Error('offline test')))));
    await renderAndSettle();
    expect(await screen.findAllByText(/PR #203/)).toHaveLength(2);
    expect(screen.getAllByText(/PR #201/)).toHaveLength(1);
    expect(screen.queryByText(/PR #202/)).toBeNull();
  });

  it('a tenant named like an Object member shows its own PR, and none without one', async () => {
    const [first] = Object.keys(DEMO_TENANTS);
    demoOverride.tenants = {
      constructor: { ...DEMO_TENANTS[first] },
      valueOf: { ...DEMO_TENANTS[first] },
    };
    const body = apiFixture('PRListResponse', {
      pending_prs: [{
        number: 204,
        title: 'update',
        head_ref: 'tenant-api/constructor/1',
        state: 'open',
        web_url: 'https://git.example.com/org/repo/pull/204',
        tenant_id: 'constructor',
      }],
      count: 1,
    });
    vi.stubGlobal('fetch', vi.fn((url: string) => (String(url).includes('/api/v1/prs')
      ? Promise.resolve(wire(200, body) as any)
      : Promise.reject(new Error('offline test')))));
    await renderAndSettle();
    expect(await screen.findAllByText(/PR #/)).toHaveLength(1);
    expect(screen.getByText(/PR #204/)).toBeTruthy();
  });
});

/**
 * #3202: the group PUT's 409 GROUP_ID_UNAVAILABLE (#3123: the id is held by a
 * group the caller cannot see) means "pick another id". apiCall used to read
 * every 409 as "updated by someone else — refresh", which can never succeed.
 */
describe('TenantManager — group write errors follow the code\'s remedy (#3202)', () => {
  const ME = {
    email: 'alice@example.com',
    user: 'alice',
    groups: ['production-dba'],
    accessible_tenants: [],
    accessible_environments: ['*'],
    accessible_domains: ['*'],
    permissions: { 'production-dba': ['read', 'write'] },
  };

  function stubFetch(groupStatus: number, groupBody: any) {
    apiFixture('MeResponse', ME);
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: any) => {
        const u = String(url);
        if (u.includes('/api/v1/me')) {
          return Promise.resolve(wire(200, ME) as any);
        }
        if (u.startsWith('/api/v1/tenants/search')) {
          // #3306: write controls appear only over live data.
          return Promise.resolve(wire(200, LIVE_SEARCH) as any);
        }
        if (u.includes('/api/v1/groups/') && opts?.method === 'PUT') {
          return Promise.resolve(wire(groupStatus, groupBody));
        }
        return Promise.reject(new Error('offline test'));
      }),
    );
  }

  async function createGroup(id: string) {
    await renderAndSettle();
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    await waitFor(() => expect(within(sidebar).getByRole('button', { name: 'Create new group' })).toBeInTheDocument());
    // a group's members are the selected tenants (PUT refuses an empty group)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select prod-mariadb-01' }));
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Create new group' }));
    fireEvent.change(within(sidebar).getByLabelText('Group ID'), { target: { value: id } });
    fireEvent.change(within(sidebar).getByLabelText('Display Label'), { target: { value: 'Taken' } });
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Create Group' }));
  }

  it('a 409 GROUP_ID_UNAVAILABLE says "choose another id", not "refresh", and reverts the group', async () => {
    stubFetch(409, apiFixture('ErrorResponse', { error: 'group id is not available', code: 'GROUP_ID_UNAVAILABLE' }));
    await createGroup('taken-id');
    const toast = await screen.findByText(/Choose a different one/);
    expect(toast.textContent).toContain('group id is not available');
    expect(document.body.textContent).not.toMatch(/updated by someone else/);
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    // the refused group is never listed (the list changes only on a confirmed write)
    expect(within(sidebar).queryByRole('button', { name: /Select group: Taken/ })).toBeNull();
  });

  it('a 503 STATE_RELOAD_FAILED (committed) keeps the new group and shows the server text (#1073)', async () => {
    stubFetch(503, apiFixture('ErrorResponse', {
      error: 'the change was saved, but this server could not load it yet',
      code: 'STATE_RELOAD_FAILED',
      committed: true,
    }));
    await createGroup('saved-id');
    const toast = await screen.findByText(/the change was saved/);
    expect(toast.textContent).not.toMatch(/temporarily busy/);
    expect(document.body.textContent).not.toMatch(/Group created successfully/);
    const sidebar = screen.getByRole('complementary', { name: 'Group management sidebar' });
    // the write is saved: the group is listed
    expect(await within(sidebar).findByRole('button', { name: /Select group: Taken/ })).toBeInTheDocument();
  });

  it('control: a 409 CONFLICT still says "refresh and try again"', async () => {
    stubFetch(409, apiFixture('ErrorResponse', { error: 'updated', code: 'CONFLICT' }));
    await createGroup('race-id');
    expect(await screen.findByText(/updated by someone else/)).toBeInTheDocument();
  });
});

/**
 * ADR-305 §4 (#1040 S6): federation tokens are reached from the batch bar,
 * for exactly one selected tenant, over live data with a signed-in user —
 * never over demo data, where there is no tenant to issue for.
 */
describe('TenantManager — federation tokens entry point', () => {
  const ME = {
    email: 'alice@example.com',
    user: 'alice',
    groups: ['production-dba'],
    accessible_tenants: ['prod-mariadb-01'],
    accessible_environments: ['*'],
    accessible_domains: ['finance'],
    permissions: { 'production-dba': ['read', 'write', 'admin'] },
  };

  function stubLive() {
    apiFixture('MeResponse', ME);
    const fetchMock = vi.fn((url: string) => {
      const u = String(url);
      if (u.includes('/api/v1/me')) {
        return Promise.resolve(wire(200, ME) as any);
      }
      if (u.startsWith('/api/v1/tenants/search')) {
        return Promise.resolve(wire(200, LIVE_SEARCH) as any);
      }
      if (u.startsWith('/api/v1/federation/tokens')) {
        return Promise.resolve(wire(200, []) as any);
      }
      return Promise.reject(new Error('offline test'));
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('live data, one tenant selected → the button opens the dialog for that tenant', async () => {
    const fetchMock = stubLive();
    await renderAndSettle();
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select prod-mariadb-01' }));
    fireEvent.click(await screen.findByTestId('open-federation-tokens'));
    await screen.findByTestId('federation-tokens-modal');
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/v1/federation/tokens?tenant_id=prod-mariadb-01'));
  });

  it('signed in but demo data (search unreachable) → no per-tenant button', async () => {
    apiFixture('MeResponse', ME);
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (String(url).includes('/api/v1/me')) {
        return Promise.resolve(wire(200, ME) as any);
      }
      return Promise.reject(new Error('offline test'));
    }));
    await renderAndSettle();
    await screen.findByTestId('open-federation-tokens-by-id'); // authUser is set
    const [first] = screen.getAllByRole('checkbox', { name: /^Select / });
    fireEvent.click(first);
    await screen.findByRole('button', { name: 'Custom Alerts' });
    expect(screen.queryByTestId('open-federation-tokens')).toBeNull();
  });

  it('signed in → "by tenant ID" opens the dialog asking for an id', async () => {
    stubLive();
    await renderAndSettle();
    fireEvent.click(await screen.findByTestId('open-federation-tokens-by-id'));
    await screen.findByTestId('fed-tenant-id');
  });

  it('custom alerts: over demo data the button is off and says why; over live data it is on', async () => {
    await renderAndSettle();
    const [first] = screen.getAllByRole('checkbox', { name: /^Select / });
    fireEvent.click(first);
    const off = await screen.findByRole('button', { name: 'Custom Alerts' });
    expect(off).toBeDisabled();
    expect(off).toHaveAccessibleDescription('Custom alerts are read from tenant-api, which is not connected.');
    cleanup();
    stubLive();
    await renderAndSettle();
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select prod-mariadb-01' }));
    const on = await screen.findByRole('button', { name: 'Custom Alerts' });
    expect(on).toBeEnabled();
    expect(on).not.toHaveAttribute('aria-describedby');
  });

  it('demo data → no button, even with one tenant selected', async () => {
    await renderAndSettle();
    const [first] = screen.getAllByRole('checkbox', { name: /^Select / });
    fireEvent.click(first);
    await screen.findByRole('button', { name: 'Custom Alerts' });
    expect(screen.queryByTestId('open-federation-tokens')).toBeNull();
    expect(screen.queryByTestId('open-federation-tokens-by-id')).toBeNull();
  });
});
