---
title: "Tenant Manager — TenantCard"
purpose: |
  Single tenant card in the grid — checkbox, environment / tier badges,
  pending-PR indicator (ADR-011), mode + domain +
  expected exporters + owner + routing + metric_count rows, and an optional
  config-commit short-SHA footer.

  #2068: a DEGRADED row (tenant-api #1680 — `data.config_error` set)
  renders a "config file unusable" box with the reason INSTEAD of the
  badges / metadata rows: those fields are placeholders the
  hook filled in (the file could not be loaded), not the tenant's
  metadata, so showing them would read as an ordinary tenant.

  Originally inline in tenant-manager.jsx orchestrator's render
  (lines 615-711 pre-extraction). Was explicitly DEFERRED in PR #158
  Phase 2 because the props surface is wider than the other
  extractions (8 props), but at this point dogfooding the new
  scaffold tool (`make jsx-extract`) made the cost trivial — Phase 3
  is the first PR using the scaffold from PR #160.

  See `docs/internal/jsx-multi-file-pattern.md` for the multi-file split
  pattern and the gates that enforce it.

  Deps:
    - `styles`  ESM import from `../styles.js`
    - `t`       jsx-loader's `window.__t` i18n helper (host-page global)

  Props (per render):
    - name, data:      per-card (loop var from filtered)
    - isSelected:      bool — derived from orchestrator's `selected.has(name)`
    - isHovered:       bool — derived from `hoveredCard === name`
    - pendingPR:       PRInfo { web_url, number, … } | null — `prByTenant[name] || null`
    - modeColors:      { normal/silent/maintenance/unknown: cssVar } map (orchestrator-local)
    - onToggleSelect:  () => void — orchestrator's `toggleSelect(name)` curried
    - onHoverEnter:    () => void — sets `hoveredCard = name`
    - onHoverLeave:    () => void — sets `hoveredCard = null`
---

// TRK-233: ESM dist-bundle chunk order is non-deterministic;
// `styles` may be undefined when this module evaluates.
// Import the canonical export instead. See tenant-manager/styles.js.
import { styles } from '../styles.js';
import { expectedExportersOf } from '../utils/expected-exporters.js';

const t = window.__t || ((zh, en) => en);

// C-4 PR-1 (S#94) — deep-link URL builder for wizard tools.
// Forms: ?component=<toolKey>&tenant_id=<id>
// Relative to current jsx-loader.html, preserving path. Same-tab
// query replacement when used as `<a href="?...">`. We use
// target="_blank" so user keeps tenant-manager open.
function buildToolUrl(toolKey, tenantName) {
  var params = new URLSearchParams({
    component: toolKey,
    tenant_id: tenantName,
  });
  return '?' + params.toString();
}

// #2068: tenant-api TenantSummary.config_error values (#1680). An
// unrecognised value still renders — the raw code is always shown.
function configErrorReason(code) {
  switch (code) {
    case 'unreadable':
      return t('檔案無法讀取（例如斷掉的 symlink 或權限不足）', 'The file could not be read (e.g. a dangling symlink or a permission error)');
    case 'not_regular_file':
      return t('不是一般檔案（例如指向目錄的 symlink）', 'Not a regular file (e.g. a symlink to a directory)');
    case 'malformed_yaml':
      return t('內容不是合法的 YAML', 'The content is not valid YAML');
    case 'invalid_config':
      return t('YAML 語法可解析，但不是有效的租戶設定（例如結構不對或鍵重複）', 'Parses as YAML but is not a valid tenant config (e.g. wrong shape or duplicate keys)');
    default:
      return t('未知原因', 'Unknown reason');
  }
}

// #2068: the "config file unusable" box on a degraded row.
function ConfigErrorNotice({ name, code }) {
  return (
    <div role="note" style={styles.configErrorBox} data-testid={`tenant-card-${name}-config-error`}>
      <div style={{ fontWeight: 'var(--da-font-weight-semibold)' }}>
        <span aria-hidden="true">⚠️ </span>{t('設定檔無法使用', 'Config file unusable')}
      </div>
      <div>
        {configErrorReason(code)} (<code>{code}</code>)
      </div>
      <div style={{ fontSize: 'var(--da-font-size-xs)' }}>
        {t('環境、網域、模式等欄位無法得知。', 'Environment, domain, mode and the other fields are unknown.')}
      </div>
    </div>
  );
}

// Metadata rows of a healthy card. #4141: no rule-pack pills — every
// tenant reported the same packs once the readers serve the built-in keys;
// what a tenant declares is its Expected exporters row (`_expected_exporters`).
function TenantMetadataRows({ data, modeColors }) {
  return (
    <>
      {/* The gap below the badges the (often empty) pill row used to give. */}
      <div style={{ ...styles.row, marginTop: 'var(--da-space-3)' }}>
        <span style={styles.rowLabel}>
          {data.operational_mode_source === 'config'
            ? t('模式（依設定推算）', 'Mode (derived from config)')
            : t('模式', 'Mode')}
        </span>
        <span style={styles.rowValue}>
          <span style={{ ...styles.modeIndicator, backgroundColor: modeColors[data.operational_mode] }} />
          {data.operational_mode}
        </span>
      </div>

      <div style={styles.row}>
        <span style={styles.rowLabel}>{t('域', 'Domain')}</span>
        <span style={styles.rowValue}>{data.domain}</span>
      </div>

      <div style={styles.row}>
        <span style={styles.rowLabel}>{t('預期的 exporter', 'Expected exporters')}</span>
        <span style={styles.rowValue}>{expectedExportersOf(data.expected_exporters).join(', ')}</span>
      </div>

      <div style={styles.row}>
        <span style={styles.rowLabel}>{t('所有者', 'Owner')}</span>
        <span style={styles.rowValue}>{data.owner}</span>
      </div>

      <div style={styles.row}>
        <span style={styles.rowLabel}>{t('路由', 'Routing')}</span>
        {/* eslint-disable-next-line da/no-hardcoded-px -- routing value truncation width */}
        <span style={{ ...styles.rowValue, fontSize: 'var(--da-font-size-xs-sm)', maxWidth: '150px', overflow: 'hidden', textOverflow: 'ellipsis' }} title={data.routing_channel}>
          {data.routing_channel}
        </span>
      </div>

      <div style={styles.row}>
        <span style={styles.rowLabel}>{t('指標數', 'Metrics')}</span>
        <span style={styles.rowValue}>{data.metric_count}</span>
      </div>
    </>
  );
}

function TenantCard({
  name,
  data,
  isSelected,
  isHovered,
  pendingPR,
  modeColors,
  onToggleSelect,
  onHoverEnter,
  onHoverLeave,
}) {
  return (
    <article
      tabIndex={0}
      style={{
        ...styles.card,
        ...(isHovered ? styles.cardHover : {}),
      }}
      onMouseEnter={onHoverEnter}
      onMouseLeave={onHoverLeave}
      onFocus={onHoverEnter}
      onBlur={onHoverLeave}
      aria-label={data.config_error
        ? `Tenant: ${name} — config error: ${data.config_error}`
        : `Tenant: ${name} — ${data.environment} ${data.operational_mode}`}
    >
      <input
        type="checkbox"
        checked={isSelected}
        onChange={onToggleSelect}
        style={styles.cardCheckbox}
        aria-label={`Select ${name}`}
      />
      <div style={styles.cardTitle}>{name}</div>

      {data.config_error && <ConfigErrorNotice name={name} code={data.config_error} />}

      <div>
        {!data.config_error && (
          <>
            <span style={{ ...styles.badge, ...styles.environmentBadge[data.environment] }}>
              {data.environment.toUpperCase()}
            </span>
            <span style={{ ...styles.badge, ...styles.tierBadge[data.tier] }}>
              {data.tier.toUpperCase()}
            </span>
          </>
        )}
        {/* v2.6.0: Pending PR indicator (ADR-011) */}
        {pendingPR && (
          <a href={pendingPR.web_url} target="_blank" rel="noopener noreferrer"
            title={t('有待審核的 PR', 'Pending PR')}
            style={{
              ...styles.badge,
              backgroundColor: 'var(--da-color-warning)',
              color: 'white',
              textDecoration: 'none',
              fontSize: 'var(--da-font-size-xs)',
            }}>
            PR #{pendingPR.number}
          </a>
        )}
      </div>

      {!data.config_error && <TenantMetadataRows data={data} modeColors={modeColors} />}

      {!data.config_error && data.last_config_commit && (
        <div style={{ ...styles.row, borderTop: 'none' }}>
          <span style={styles.rowLabel}>{t('提交哈希', 'Config')}</span>
          <span style={{ ...styles.rowValue, fontSize: 'var(--da-font-size-xs)', fontFamily: 'monospace' }}>
            {data.last_config_commit.substring(0, 7)}
          </span>
        </div>
      )}

      {/*
        C-4 PR-1 (S#94) — wizard deep-link footer.
        Open alert-builder / routing-trace in a new tab with
        `?tenant_id=<name>` so the wizard pre-fills the `tenant`
        label automatically, saving 1-2 clicks + avoiding tenant-id
        typos. target="_blank" keeps tenant-manager open for context.
      */}
      <div style={styles.cardToolsRow}>
        <a
          href={buildToolUrl('alert-builder', name)}
          target="_blank"
          rel="noopener noreferrer"
          title={t('用此 tenant 開告警精靈', 'Open Alert Builder pre-filled with this tenant')}
          data-testid={`tenant-card-${name}-build-alert`}
          style={styles.cardToolLink}
        >
          🛠️ {t('告警', 'Alert')}
        </a>
        <a
          href={buildToolUrl('routing-trace', name)}
          target="_blank"
          rel="noopener noreferrer"
          title={t('用此 tenant 模擬路由', 'Trace routing with this tenant')}
          data-testid={`tenant-card-${name}-trace-routing`}
          style={styles.cardToolLink}
        >
          🧭 {t('路由', 'Route')}
        </a>
        {/*
          C-4 PR-2 (S#95) — extend the S#94 deep-link pattern to the new
          simulate-preview tool. Same `?tenant_id=<name>` convention so
          the widget can pre-fill the Tenant ID input on landing.
        */}
        <a
          href={buildToolUrl('simulate-preview', name)}
          target="_blank"
          rel="noopener noreferrer"
          title={t('用此 tenant 預覽 effective config', 'Preview effective config for this tenant')}
          data-testid={`tenant-card-${name}-simulate-preview`}
          style={styles.cardToolLink}
        >
          🔍 {t('預覽', 'Preview')}
        </a>
      </div>
    </article>
  );
}

export { TenantCard, configErrorReason };
