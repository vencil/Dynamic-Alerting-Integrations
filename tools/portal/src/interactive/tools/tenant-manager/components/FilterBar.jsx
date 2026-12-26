---
title: "Tenant Manager — FilterBar"
purpose: |
  Search box, the five metadata selects, a chip per active filter and
  "Clear all filters". Pure: the values come from `filters` (the
  useTenantFilters map) and every change goes out through onChange(key,
  value) / onClear. `children` render first, inside the same panel (the
  saved-views selector).
---

import { styles } from '../styles.js';
import { exporterFilterOptions } from '../utils/expected-exporters.js';

const t = window.__t || ((zh, en) => en);

const clearSearchStyle = {
  padding: 'var(--da-space-2) var(--da-space-3)',
  marginLeft: 'var(--da-space-2)',
  backgroundColor: 'var(--da-color-tag-bg)',
  border: '1px solid var(--da-color-surface-border)',
  borderRadius: 'var(--da-radius-md)',
  cursor: 'pointer',
};
const secondaryButton = { ...styles.button, ...styles.buttonSecondary };

// The metadata filters, in the order shown: [filters key, chip label].
const CHIP_LABELS = [
  ['environment', 'Environment'],
  ['tier', 'Tier'],
  ['operational_mode', 'Mode'],
  ['domain', 'Domain'],
  ['expected_exporters', 'Expected exporter'],
];

/** The active metadata filters as chips: [{ key, label }]. */
function activeFilterChips(filters) {
  return CHIP_LABELS.filter(([key]) => filters[key]).map(([key, name]) => ({ key, label: `${name}: ${filters[key]}` }));
}

function Select({ id, label, value, onChange, children }) {
  return (
    // One grid cell of filterRow: the label stays above its select.
    <div>
      <label style={styles.formLabel} htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} style={styles.filterSelect}>
        {children}
      </select>
    </div>
  );
}

function FilterBar({ filters, options, onChange, onClear, children }) {
  const chips = activeFilterChips(filters);
  return (
    <div style={styles.controlsPanel}>
      {children}

      <label style={styles.formLabel} htmlFor="search-tenants">{t('搜尋租戶', 'Search')}</label>
      <input
        id="search-tenants"
        type="text"
        placeholder={t('搜尋租戶名稱、所有者或路由通道...', 'Search tenant name, owner, or routing channel...')}
        value={filters.q}
        onChange={(e) => onChange('q', e.target.value)}
        style={styles.searchInput}
      />
      {filters.q && (
        <button onClick={() => onChange('q', '')} style={clearSearchStyle} aria-label="Clear search">✕</button>
      )}

      <div style={styles.filterRow}>
        <Select id="filter-env" label={t('環境', 'Environment')} value={filters.environment} onChange={(v) => onChange('environment', v)}>
          <option value="">{t('所有環境', 'All Environments')}</option>
          <option value="production">{t('生產環境', 'Production')}</option>
          <option value="staging">{t('預發布環境', 'Staging')}</option>
          <option value="development">{t('開發環境', 'Development')}</option>
        </Select>
        <Select id="filter-tier" label={t('等級', 'Tier')} value={filters.tier} onChange={(v) => onChange('tier', v)}>
          <option value="">{t('所有等級', 'All Tiers')}</option>
          <option value="tier-1">{t('一級 (重要)', 'Tier 1 (Critical)')}</option>
          <option value="tier-2">{t('二級 (中等)', 'Tier 2 (Standard)')}</option>
          <option value="tier-3">{t('三級 (低級)', 'Tier 3 (Dev)')}</option>
        </Select>
        <Select id="filter-mode" label={t('狀態', 'Mode')} value={filters.operational_mode} onChange={(v) => onChange('operational_mode', v)}>
          <option value="">{t('所有狀態', 'All Modes')}</option>
          <option value="normal">{t('正常', 'Normal')}</option>
          <option value="silent">{t('靜默', 'Silent')}</option>
          <option value="maintenance">{t('維護中', 'Maintenance')}</option>
          <option value="unknown">{t('無法推算', 'Unknown')}</option>
        </Select>
        <Select id="filter-domain" label={t('域', 'Domain')} value={filters.domain} onChange={(v) => onChange('domain', v)}>
          <option value="">{t('所有域', 'All Domains')}</option>
          {options.domains.map((domain) => <option key={domain} value={domain}>{domain}</option>)}
        </Select>
        <Select
          id="filter-expected-exporter"
          label={t('預期的 exporter', 'Expected exporters')}
          value={filters.expected_exporters}
          onChange={(v) => onChange('expected_exporters', v)}
        >
          <option value="">{t('所有種類', 'All kinds')}</option>
          {/* the value in effect is always listed: a saved view or a link may carry a whole entry (mariadb@east) */}
          {exporterFilterOptions(options.exporterKinds, filters.expected_exporters).map((option) => (
            <option key={option} value={option}>{option}</option>
          ))}
        </Select>
      </div>

      {chips.length > 0 && (
        <>
          <div style={styles.chipContainer}>
            {chips.map((chip) => (
              <div key={chip.key} style={styles.chip}>
                {chip.label}
                <button aria-label={`Remove ${chip.label} filter`} style={styles.chipClose} onClick={() => onChange(chip.key, '')}>
                  ✕
                </button>
              </div>
            ))}
          </div>
          <button onClick={onClear} style={secondaryButton}>{t('清除所有篩選', 'Clear all filters')}</button>
        </>
      )}
    </div>
  );
}

export { FilterBar, activeFilterChips };
