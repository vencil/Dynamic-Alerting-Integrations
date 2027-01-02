/**
 * Unit tests for `TenantCard` — TECH-DEBT-030b first-batch.
 *
 * Pure rendering component. Tests verify badge rendering, pending-PR
 * banner, rule pack pills, and deep-link footer.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { TenantCard } from '../src/interactive/tools/tenant-manager/components/TenantCard.jsx';
import { apiFixture } from './helpers/api-fixture';

// A pending PR exactly as GET /api/v1/prs sends it (PRInfo, #2833): the link
// is `web_url`. apiFixture rejects any field the API does not send, so the
// old hand-written `html_url` shape can no longer pass here.
const pendingPR = apiFixture('PRInfo', {
  number: 42,
  title: 'tenant config update',
  head_ref: 'tenant-api/update-t-1',
  tenant_id: 't-1',
  state: 'open',
  mergeable: '',
  created_at: '2099-01-01T00:00:00Z',
  web_url: 'https://git.example.com/org/repo/pull/42',
});

const tenantData = {
  environment: 'production',
  tier: 'tier-1',
  domain: 'finance',
  expected_exporters: ['mariadb'],
  owner: 'team-a',
  operational_mode: 'normal',
  routing_channel: '#alerts-finance',
  metric_count: 42,
};

const noopHandlers = {
  onToggleSelect: () => {},
  onHoverEnter: () => {},
  onHoverLeave: () => {},
};

const modeColors = { normal: '#0f0', silent: '#888', maintenance: '#fa0' };

describe('TenantCard', () => {
  it('renders tenant name and environment + tier badges', () => {
    render(
      <TenantCard
        name="prod-mariadb-01"
        data={tenantData}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.getByText('prod-mariadb-01')).toBeInTheDocument();
    expect(screen.getByText('PRODUCTION')).toBeInTheDocument();
    expect(screen.getByText('TIER-1')).toBeInTheDocument();
  });

  // #3771, #4097: tenant-api and platform-data.json send expected_exporters
  // as a list; a lone string is read as one kind.
  it('renders every declared exporter kind, list or string', () => {
    const { unmount } = render(
      <TenantCard
        name="multi"
        data={{ ...tenantData, expected_exporters: ['mariadb', 'redis'] }}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.getByText('mariadb, redis')).toBeInTheDocument();
    unmount();
    render(
      <TenantCard
        name="single"
        data={tenantData}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.getByText('mariadb')).toBeInTheDocument();
    expect(screen.getByText('Expected exporters')).toBeInTheDocument();
  });

  // #4097: the row reads `expected_exporters`; the removed `db_type` field
  // (a stale offline copy, an older tenant-api) is not read as a declaration.
  it('does not read the removed db_type field', () => {
    const { expected_exporters: _dropped, ...withoutKinds } = tenantData;
    render(
      <TenantCard
        name="old"
        data={{ ...withoutKinds, db_type: 'zzz-old-kind' }}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.getByText('Expected exporters')).toBeInTheDocument();
    expect(screen.queryByText(/zzz-old-kind/)).not.toBeInTheDocument();
  });

  // #4761: `last_config_commit` was HEAD when the static file was generated
  // (a branch commit a squash merge never lands), and tenant-api never sent
  // it. A stale platform-data.json mounted by hand still carries it: it is
  // not shown.
  it('does not show the removed last_config_commit stamp', () => {
    render(
      <TenantCard
        name="old"
        data={{ ...tenantData, last_config_commit: 'feedc0ffee12345' }}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.getByText('Expected exporters')).toBeInTheDocument();
    expect(screen.queryByText(/feedc0f/)).not.toBeInTheDocument();
  });

  it('renders pending-PR badge when pendingPR provided', () => {
    render(
      <TenantCard
        name="db-x"
        data={tenantData}
        isSelected={false}
        isHovered={false}
        pendingPR={pendingPR}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    const link = screen.getByText(/PR #42/);
    expect(link).toBeInTheDocument();
    // #2833: the href is the API's web_url, not a field the API never sends.
    expect(link.closest('a')?.getAttribute('href')).toBe(pendingPR.web_url);
    // White on the saturated warning was 2.15:1; this pair is measured in
    // design-token-text-contrast.test.ts.
    expect(link.closest('a')?.getAttribute('style')).toMatch(/background-color: var\(--da-color-warning-soft\); color: var\(--da-color-warning-text\)/);
  });

  it('omits pending-PR badge when pendingPR is null', () => {
    render(
      <TenantCard
        name="db-x"
        data={tenantData}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.queryByText(/PR #/)).not.toBeInTheDocument();
  });

  it('shows the declared exporter kinds, no rule-pack pills (#4141)', () => {
    // A stale offline copy may still carry rule_packs: the card shows what
    // the tenant declares (expected_exporters), never a pack list inferred for it.
    render(
      <TenantCard
        name="db-x"
        data={{ ...tenantData, rule_packs: ['packzz-one', 'packzz-two'] }}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    expect(screen.getByText('mariadb')).toBeInTheDocument();
    expect(screen.queryByText(/packzz/)).not.toBeInTheDocument();
  });

  it('emits deep-link URLs with tenant_id query param', () => {
    render(
      <TenantCard
        name="my-tenant"
        data={tenantData}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        {...noopHandlers}
      />,
    );
    const alertLink = screen.getByTestId('tenant-card-my-tenant-build-alert');
    expect(alertLink.getAttribute('href')).toContain('component=alert-builder');
    expect(alertLink.getAttribute('href')).toContain('tenant_id=my-tenant');
  });

  it('triggers onToggleSelect when checkbox toggled', () => {
    const onToggleSelect = vi.fn();
    render(
      <TenantCard
        name="db-x"
        data={tenantData}
        isSelected={false}
        isHovered={false}
        pendingPR={null}
        modeColors={modeColors}
        onToggleSelect={onToggleSelect}
        onHoverEnter={() => {}}
        onHoverLeave={() => {}}
      />,
    );
    const checkbox = screen.getByLabelText('Select db-x') as HTMLInputElement;
    checkbox.click();
    expect(onToggleSelect).toHaveBeenCalledTimes(1);
  });
});

// A mode the data does not hold is "—" with its reason, never the word
// "unknown" (the stat cards already say "—"; the card said "unknown").
describe('TenantCard — a mode the data does not hold', () => {
  const renderMode = (extra: Record<string, unknown>) => render(
    <TenantCard name="t-1" data={{ ...tenantData, ...extra }} isSelected={false}
      pendingPR={null} modeColors={modeColors} {...noopHandlers} />,
  );

  it('tenant-api could not derive it: "—" and why', () => {
    renderMode({ operational_mode: 'unknown', operational_mode_source: 'config' });
    const cell = screen.getByTestId('tenant-mode-unknown');
    expect(cell.textContent).toMatch(/^—/);
    expect(cell.textContent).toMatch(/could not read the config/);
    expect(screen.queryByText('unknown')).toBeNull();
  });

  it('the offline copy holds none: "—" and why', () => {
    renderMode({ operational_mode: 'unknown' });
    expect(screen.getByTestId('tenant-mode-unknown').textContent).toMatch(/not in the offline copy/);
  });

  it('control: a derived mode is shown as it is', () => {
    renderMode({ operational_mode: 'silent' });
    expect(screen.queryByTestId('tenant-mode-unknown')).toBeNull();
    expect(screen.getByText('silent')).toBeInTheDocument();
  });

  // What a screen reader reads (#4898): the name is a heading to jump to, the
  // tool links carry no emoji, and no label runs into its value.
  it('reads as a heading, plain link names, and labels apart from values', () => {
    render(
      <TenantCard
        name="t-1"
        data={tenantData}
        isSelected={false}
        pendingPR={null}
        modeColors={modeColors}
        onEditThresholds={() => {}}
        onEditRouting={() => {}}
        {...noopHandlers}
      />,
    );
    expect(screen.getByRole('heading', { level: 2, name: 't-1' })).toBeInTheDocument();
    for (const name of ['Thresholds', 'Notify']) expect(screen.getByRole('button', { name })).toBeInTheDocument();
    for (const name of ['Alert', 'Route', 'Preview']) expect(screen.getByRole('link', { name })).toBeInTheDocument();
    expect(screen.getByText('Domain').tagName).toBe('DIV');
    expect(screen.getByText('finance').tagName).toBe('DIV');
  });
});
