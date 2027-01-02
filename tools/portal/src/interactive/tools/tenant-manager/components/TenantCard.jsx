---
title: "Tenant Manager — TenantCard"
purpose: |
  One tenant in the grid: checkbox, environment / tier badges, the
  pending-PR badge (ADR-301), the metadata rows and links into other
  tools. A field the source does not provide shows "—", never a made-up
  value. Routing and metric count have a row only in the offline data:
  tenant-api's search gives neither.

  #2068: a degraded row (`data.config_error` set) shows a "config file
  unusable" box with the reason instead of badges and rows: those fields
  are placeholders, not the tenant's metadata.

  Memoised: a card re-renders only when its own props change. Hover and
  keyboard focus are CSS (TenantGrid.css), not props.

  Props: name, data, isSelected, pendingPR (PRInfo | null), modeColors,
  onToggleSelect(name) and onEditThresholds(name) — one function each for
  every card. onEditThresholds is null when tenant-api is not connected:
  the thresholds are read live, so there is no button then.
---

import { memo } from 'react';
import { styles } from '../styles.js';
import { expectedExportersOf } from '../utils/expected-exporters.js';

const t = window.__t || ((zh, en) => en);

// A link to another tool on this jsx-loader page, for this tenant:
// ?component=<toolKey>&tenant_id=<id>. Opened in a new tab.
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

const NONE = '—';

// The modes tenant-api derives (operational-mode.js). Anything else — the
// offline copy holds none, or tenant-api could not load the config — is not
// a mode: the card shows "—" and says why, never the word "unknown".
const KNOWN_MODES = new Set(['normal', 'silent', 'maintenance']);
function modeUnknownReason(source) {
  return source === 'config'
    ? t('tenant-api 讀不到設定，無法推算', 'tenant-api could not read the config to derive it')
    : t('離線資料不含模式', 'not in the offline copy');
}
// A value to show, or "—" when the source does not give one.
function shown(value) {
  if (value === null || value === undefined) return NONE;
  const s = String(value);
  return s === '' ? NONE : s;
}

// Metadata rows of a healthy card. #4141: no rule-pack pills — every
// tenant reported the same packs once the readers serve the built-in keys;
// what a tenant declares is its Expected exporters row (`_expected_exporters`).
// A label and its value are divs: NVDA runs adjacent spans together
// ("Domainfinance", #4898).
function TenantMetadataRows({ data, modeColors }) {
  return (
    <>
      {/* The gap below the badges the (often empty) pill row used to give. */}
      <div style={{ ...styles.row, marginTop: 'var(--da-space-3)' }}>
        <div style={styles.rowLabel}>
          {data.operational_mode_source === 'config'
            ? t('模式（依設定推算）', 'Mode (derived from config)')
            : t('模式', 'Mode')}
        </div>
        {KNOWN_MODES.has(data.operational_mode) ? (
          <div style={styles.rowValue}>
            <span style={{ ...styles.modeIndicator, backgroundColor: modeColors[data.operational_mode] }} />
            {data.operational_mode}
            {(data.expired_modes || []).length > 0 && (
              <span style={styles.rowNote} data-testid="tenant-mode-expired">{t('有已到期的設定', 'an expired setting is left')}</span>
            )}
          </div>
        ) : (
          <div style={styles.rowValue} data-testid="tenant-mode-unknown">
            {NONE}
            <span style={styles.rowNote}>{modeUnknownReason(data.operational_mode_source)}</span>
          </div>
        )}
      </div>

      <div style={styles.row}>
        <div style={styles.rowLabel}>{t('域', 'Domain')}</div>
        <div style={styles.rowValue}>{shown(data.domain)}</div>
      </div>

      <div style={styles.row}>
        <div style={styles.rowLabel}>{t('預期的 exporter', 'Expected exporters')}</div>
        <div style={styles.rowValue}>{shown(expectedExportersOf(data.expected_exporters).join(', '))}</div>
      </div>

      <div style={styles.row}>
        <div style={styles.rowLabel}>{t('所有者', 'Owner')}</div>
        <div style={styles.rowValue}>{shown(data.owner)}</div>
      </div>

      {/* Only the offline data has these two: the tenant search gives neither
          (undefined there), and a row that can only say "—" is not drawn. */}
      {data.routing_channel !== undefined && (
        <div style={styles.row}>
          <div style={styles.rowLabel}>{t('路由', 'Routing')}</div>
          {/* eslint-disable-next-line da/no-hardcoded-px -- routing value truncation width */}
          <div style={{ ...styles.rowValue, fontSize: 'var(--da-font-size-xs-sm)', maxWidth: '150px', overflow: 'hidden', textOverflow: 'ellipsis' }} title={data.routing_channel || undefined}>
            {shown(data.routing_channel)}
          </div>
        </div>
      )}

      {data.metric_count !== undefined && (
        <div style={styles.row}>
          <div style={styles.rowLabel}>{t('指標數', 'Metrics')}</div>
          <div style={styles.rowValue}>{shown(data.metric_count)}</div>
        </div>
      )}
    </>
  );
}

function TenantCard({
  name,
  data,
  isSelected,
  pendingPR,
  modeColors,
  onToggleSelect,
  onEditThresholds,
  onEditRouting,
}) {
  return (
    <article
      tabIndex={0}
      style={styles.card}
      aria-label={data.config_error
        ? `Tenant: ${name} — config error: ${data.config_error}`
        : `Tenant: ${name} — ${data.environment} ${data.operational_mode}`}
    >
      <input
        type="checkbox"
        checked={isSelected}
        onChange={() => onToggleSelect(name)}
        style={styles.cardCheckbox}
        aria-label={`Select ${name}`}
      />
      <h2 style={styles.cardTitle}>{name}</h2>

      {data.config_error && <ConfigErrorNotice name={name} code={data.config_error} />}

      <div>
        {!data.config_error && (
          <>
            <span style={{ ...styles.badge, ...styles.environmentBadge[data.environment] }}>
              {data.environment.toUpperCase()}
            </span>
            {data.tier && (
              <span style={{ ...styles.badge, ...styles.tierBadge[data.tier] }}>
                {data.tier.toUpperCase()}
              </span>
            )}
          </>
        )}
        {/* Pending PR (ADR-301) */}
        {pendingPR && (
          <a href={pendingPR.web_url} target="_blank" rel="noopener noreferrer"
            title={t('有待審核的 PR', 'Pending PR')}
            style={{
              ...styles.badge,
              backgroundColor: 'var(--da-color-warning-soft)',
              color: 'var(--da-color-warning-text)',
              border: '1px solid var(--da-color-warning)',
              textDecoration: 'none',
              fontSize: 'var(--da-font-size-xs)',
            }}>
            PR #{pendingPR.number}
          </a>
        )}
      </div>

      {!data.config_error && <TenantMetadataRows data={data} modeColors={modeColors} />}

      {/* The threshold and routing editors, then tools opened with this tenant filled in, in a new tab. */}
      <div style={styles.cardToolsRow}>
        {onEditThresholds && !data.config_error && (
          <button
            type="button"
            onClick={() => onEditThresholds(name)}
            title={t('查看與修改這個租戶的告警閾值', 'View and change this tenant\'s alert thresholds')}
            data-testid={`tenant-card-${name}-thresholds`}
            style={{ ...styles.cardToolLink, background: 'none' }}
          >
            <span aria-hidden="true">🎚️</span>{t('閾值', 'Thresholds')}
          </button>
        )}
        {onEditRouting && !data.config_error && (
          <button
            type="button"
            onClick={() => onEditRouting(name)}
            title={t('查看與修改這個租戶的告警送到哪裡', 'View and change where this tenant\'s alerts go')}
            data-testid={`tenant-card-${name}-routing`}
            style={{ ...styles.cardToolLink, background: 'none' }}
          >
            <span aria-hidden="true">📮</span>{t('通知', 'Notify')}
          </button>
        )}
        <a
          href={buildToolUrl('alert-builder', name)}
          target="_blank"
          rel="noopener noreferrer"
          title={t('用此 tenant 開告警精靈', 'Open Alert Builder pre-filled with this tenant')}
          data-testid={`tenant-card-${name}-build-alert`}
          style={styles.cardToolLink}
        >
          <span aria-hidden="true">🛠️</span>{t('告警', 'Alert')}
        </a>
        <a
          href={buildToolUrl('routing-trace', name)}
          target="_blank"
          rel="noopener noreferrer"
          title={t('用此 tenant 模擬路由', 'Trace routing with this tenant')}
          data-testid={`tenant-card-${name}-trace-routing`}
          style={styles.cardToolLink}
        >
          <span aria-hidden="true">🧭</span>{t('路由', 'Route')}
        </a>
        <a
          href={buildToolUrl('simulate-preview', name)}
          target="_blank"
          rel="noopener noreferrer"
          title={t('用此 tenant 預覽 effective config', 'Preview effective config for this tenant')}
          data-testid={`tenant-card-${name}-simulate-preview`}
          style={styles.cardToolLink}
        >
          <span aria-hidden="true">🔍</span>{t('預覽', 'Preview')}
        </a>
      </div>
    </article>
  );
}

const MemoTenantCard = memo(TenantCard);

export { MemoTenantCard as TenantCard, configErrorReason };
