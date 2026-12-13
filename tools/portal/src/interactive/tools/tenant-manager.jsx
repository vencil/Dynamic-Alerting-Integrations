---
title: "Tenant Manager"
version: v2.9.0
lang: en
---

import React, { useState, useMemo, useEffect, useCallback, useRef, lazy, Suspense } from 'react';

import { styles } from './tenant-manager/styles.js';
import { generateMaintenanceYaml, generateSilentModeYaml } from './tenant-manager/utils/yaml-generators.js';
import { useTenantData } from './tenant-manager/hooks/useTenantData.js';
import { useAuth } from './tenant-manager/hooks/useAuth.js';
import { usePendingPRs } from './tenant-manager/hooks/usePendingPRs.js';
import { useTenantFilters } from './tenant-manager/hooks/useTenantFilters.js';
import { useSelection } from './tenant-manager/hooks/useSelection.js';
import { useGroupMutations } from './tenant-manager/hooks/useGroupMutations.js';
import { useSavedViews } from './tenant-manager/hooks/useSavedViews.js';
import { expectedExporterKindsOf, declaresExporter } from './tenant-manager/utils/expected-exporters.js';
import { GroupSidebar } from './tenant-manager/components/GroupSidebar.jsx';
import { ApiNotificationToast } from './tenant-manager/components/ApiNotificationToast.jsx';
import { OverflowBanner } from './tenant-manager/components/OverflowBanner.jsx';
import { ConfigDerivationBanner } from './tenant-manager/components/ConfigDerivationBanner.jsx';
import { configErrorReason } from './tenant-manager/components/TenantCard.jsx';
import { TenantGrid } from './tenant-manager/components/TenantGrid.jsx';
import { FilterBar, activeFilterChips } from './tenant-manager/components/FilterBar.jsx';
import { StatsBar } from './tenant-manager/components/StatsBar.jsx';
import { ScopeCallout, SearchErrorNotice, PendingPRsBanner } from './tenant-manager/components/Banners.jsx';
import { capabilityOf } from './tenant-manager/utils/capability.js';
import { IdentityStrip } from './tenant-manager/components/IdentityStrip.jsx';
import { AccessScopePanel } from './tenant-manager/components/AccessScopePanel.jsx';
import { SavedViewsPanel } from './tenant-manager/components/SavedViewsPanel.jsx';
import { useModalFocusTrap } from './_common/hooks/useModalFocusTrap.js';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
import { Loading } from './_common/components/Loading.jsx';
import { EmptyState } from './_common/components/EmptyState.jsx';
import { useReportCapability } from './_common/shell/shell-context.js';

// The two editors open on a click and carry most of the page's code: each is
// its own chunk, fetched when first opened, so the first load stays small.
const CustomAlertsModal = lazy(() => import('./tenant-manager/components/CustomAlertsModal.jsx')
  .then((m) => ({ default: m.CustomAlertsModal })));
const FederationTokensModal = lazy(() => import('./tenant-manager/components/FederationTokensModal.jsx')
  .then((m) => ({ default: m.FederationTokensModal })));

// `t` is a host-page global (jsx-loader.html), English when absent.
const t = window.__t || ((zh, en) => en);

// First-visit callout dismissal flag. Versioned key: a later copy or
// behavior change bumps _v1 so users who dismissed it see the new one once.
const SCOPE_CALLOUT_STORAGE_KEY = 'da_tm_scope_callout_v1';

// How long a success / warning toast stays; an error stays until dismissed.
const NOTIFICATION_MS = 6000;

// Over live data the API has already applied `q`; the offline / demo copy
// is searched here.
function matchesSearch(name, data, q) {
  if (!q) return true;
  const needle = q.toLowerCase();
  return name.toLowerCase().includes(needle) ||
    (data.owner || '').toLowerCase().includes(needle) ||
    (data.routing_channel || '').toLowerCase().includes(needle) ||
    (data.tags || []).some((tag) => tag.toLowerCase().includes(needle));
}

/** The tenants the filters keep, as [name, data] pairs. */
function filterTenants(tenants, groups, filters, dataSource) {
  const group = filters.group ? groups[filters.group] : null;
  // A Set: membership is one lookup per tenant, not a scan of the members.
  const members = group && Array.isArray(group.members) ? new Set(group.members) : null;
  return Object.entries(tenants).filter(([name, data]) => {
    if (members && !members.has(name)) return false;
    if (dataSource !== 'api' && !matchesSearch(name, data, filters.q)) return false;
    // #2068: a degraded row's environment / mode are placeholders, so it
    // matches no env / mode filter — the same rows the stat cards count.
    if (filters.environment && (data.config_error || data.environment !== filters.environment)) return false;
    if (filters.tier && data.tier !== filters.tier) return false;
    if (filters.operational_mode && (data.config_error || data.operational_mode !== filters.operational_mode)) return false;
    if (filters.domain && data.domain !== filters.domain) return false;
    if (filters.expected_exporters && !declaresExporter(data.expected_exporters, filters.expected_exporters)) return false;
    return true;
  });
}

export default function TenantManager() {
  // One toast at a time, one timer: a new toast (or a dismissal) cancels the
  // previous toast's timer, so an old timer never clears a newer toast.
  const [apiNotification, setApiNotificationState] = useState(null);
  const notificationTimerRef = useRef(null);
  const setApiNotification = useCallback((notification) => {
    if (notificationTimerRef.current) {
      clearTimeout(notificationTimerRef.current);
      notificationTimerRef.current = null;
    }
    setApiNotificationState(notification);
  }, []);
  const showNotification = useCallback((type, message) => {
    setApiNotification({ type, message });
    if (type !== 'error') {
      notificationTimerRef.current = setTimeout(() => {
        notificationTimerRef.current = null;
        setApiNotificationState(null);
      }, NOTIFICATION_MS);
    }
  }, [setApiNotification]);
  useEffect(() => () => clearTimeout(notificationTimerRef.current), []);

  const { copy } = useCopyToClipboard();
  const { filters, debouncedQ, viewFilters, setFilter, applyView, clearFilters } = useTenantFilters();
  const {
    tenants,
    groups, setGroups,
    loading,
    searchOverflow,
    derivationNotice,
    dataSource,
    searchError,
  } = useTenantData({ setApiNotification, t, q: debouncedQ });
  const { authUser, canWrite, authState, authStatus } = useAuth();
  const { pendingPRs, prByTenant } = usePendingPRs();
  const { selected, toggle: toggleSelect, selectAll, clear: deselectAll } = useSelection();
  const savedViews = useSavedViews((message) => showNotification('error', message));
  // #3306: writes only over live data, never the offline or demo copy.
  const writable = canWrite && dataSource === 'api';
  useReportCapability(loading ? null : capabilityOf({ dataSource, authState, authStatus, canWrite }));

  const setActiveGroup = useCallback((id) => setFilter('group', id), [setFilter]);
  const { createGroup, deleteGroup } = useGroupMutations({
    writable, selected, groups, setGroups, setActiveGroup, notify: showNotification,
  });

  const [modalType, setModalType] = useState(null);
  const [modalData, setModalData] = useState('');
  const [modalExcluded, setModalExcluded] = useState([]); // #2068: [{name, code}] left out of the YAML
  // ADR-024 §3: the live custom-alert editor, for one tenant.
  const [customAlertsTenant, setCustomAlertsTenant] = useState(null);
  // ADR-027 §4: federation tokens of one tenant. null = closed; '' = open,
  // asking for a tenant id (a tenant already removed from conf.d has no
  // card to select — the offboarding runbook's orphan case).
  const [federationTenant, setFederationTenant] = useState(null);
  const [scopePanelOpen, setScopePanelOpen] = useState(false);
  const [showScopeCallout, setShowScopeCallout] = useState(false);

  // The first-visit callout, for a signed-in user who has not dismissed it.
  // Storage that cannot be read (private mode) skips it.
  useEffect(() => {
    if (!authUser) return;
    try {
      if (!window.localStorage.getItem(SCOPE_CALLOUT_STORAGE_KEY)) setShowScopeCallout(true);
    } catch (_e) {
      // storage unavailable — skip the callout
    }
  }, [authUser]);

  const dismissScopeCallout = useCallback(() => {
    setShowScopeCallout(false);
    try {
      window.localStorage.setItem(SCOPE_CALLOUT_STORAGE_KEY, '1');
    } catch (_e) {
      // storage unavailable — dismissal just won't persist
    }
  }, []);
  const openScopePanel = useCallback(() => {
    setScopePanelOpen(true);
    dismissScopeCallout();
  }, [dismissScopeCallout]);

  const filtered = useMemo(
    () => filterTenants(tenants, groups, filters, dataSource),
    [tenants, groups, filters, dataSource],
  );

  const filterOptions = useMemo(() => {
    const domains = new Set();
    const exporterKinds = new Set();
    for (const tenant of Object.values(tenants)) {
      if (tenant.domain) domains.add(tenant.domain);
      // By kind (#4097): mariadb@east and mariadb@west are one option, mariadb.
      expectedExporterKindsOf(tenant.expected_exporters).forEach((d) => exporterKinds.add(d));
    }
    return { domains: [...domains].sort(), exporterKinds: [...exporterKinds].sort() };
  }, [tenants]);

  // #2068: a degraded row's file is unusable, so a fragment pasted into it
  // would not take effect — leave it out and list it in the modal instead.
  const openYamlModal = (type) => {
    const usable = [];
    const excluded = [];
    for (const name of selected) {
      const code = tenants[name]?.config_error;
      if (code) excluded.push({ name, code });
      else usable.push(name);
    }
    setModalData(type === 'maintenance' ? generateMaintenanceYaml(usable) : generateSilentModeYaml(usable));
    setModalExcluded(excluded);
    setModalType(type);
  };
  const copyToClipboard = () => copy(modalData);

  // Called above the loading return: the hook count must not change
  // between renders.
  const modalRef = useModalFocusTrap(modalType, setModalType);

  if (loading) {
    return (
      <div style={{ ...styles.container, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Loading size="lg" message={t('載入租戶數據中...', 'Loading tenant data...')} />
      </div>
    );
  }

  const activeFilters = activeFilterChips(filters);
  const activeGroup = filters.group && groups[filters.group] ? groups[filters.group] : null;

  return (
    <main role="main" className="da-tm-page" style={styles.container}>
      {/* Below 48rem the group sidebar stacks above the list and the page
          padding shrinks: a phone-width screen never scrolls sideways. */}
      <style>{`
@media (max-width: 48rem) {
  .da-tm-page { padding: var(--da-space-3) !important; }
  .da-tm-layout { grid-template-columns: minmax(0, 1fr) !important; }
  .da-tm-layout > [role="complementary"] { position: static !important; }
}
`}</style>
      <ApiNotificationToast
        notification={apiNotification}
        onDismiss={() => setApiNotification(null)}
        t={t}
      />
      <div style={styles.header}>
        <div style={styles.title}>{t('租戶管理器', 'Tenant Manager')}</div>
        <div style={styles.subtitle}>{t('查看、搜尋和批量操作多租戶配置', 'View, search, and batch-operate tenant configurations')}</div>
      </div>

      <IdentityStrip
        authUser={authUser}
        activeFilters={activeFilters}
        searchText={filters.q}
        activeGroupLabel={activeGroup ? activeGroup.label : null}
        onViewScope={openScopePanel}
      />

      {authUser && showScopeCallout && <ScopeCallout onOpen={openScopePanel} onDismiss={dismissScopeCallout} />}

      <div style={styles.layoutNoSidebar}>
        <StatsBar tenants={tenants} dataSource={dataSource} />
        <OverflowBanner overflow={searchOverflow} t={t} />
        <SearchErrorNotice searchError={searchError} />
        <ConfigDerivationBanner notice={derivationNotice} t={t} />
        <PendingPRsBanner pendingPRs={pendingPRs} />
      </div>

      <div className="da-tm-layout" style={styles.layout}>
        <GroupSidebar
          groups={groups}
          activeGroupId={filters.group || null}
          onSelectGroup={setActiveGroup}
          onCreateGroup={createGroup}
          onDeleteGroup={deleteGroup}
          canWrite={writable}
          selectedCount={selected.size}
        />

        <div>
          <FilterBar filters={filters} options={filterOptions} onChange={setFilter} onClear={clearFilters}>
            {/* Saved views (S#100): hidden when /api/v1/views is unreachable. */}
            <SavedViewsPanel
              currentFilters={viewFilters}
              onApplyView={applyView}
              canWrite={writable}
              savedViews={savedViews}
            />
          </FilterBar>

          {selected.size > 0 && (
            <div style={styles.actionBar} role="region" aria-label={t('批次操作', 'Batch operations')}>
              {/* Only the count is announced (politely), not the whole bar. */}
              <div style={styles.actionText} role="status" aria-live="polite" aria-atomic="true">
                {t('已選擇', 'Selected')}: {selected.size} {t('租戶', 'tenant(s)')}
              </div>
              <div style={styles.buttonGroup}>
                <button onClick={deselectAll} style={{ ...styles.button, ...styles.buttonSecondary }}>
                  {t('取消全選', 'Deselect All')}
                </button>
                <button onClick={() => openYamlModal('maintenance')} style={styles.button}>
                  {t('生成維護模式 YAML', 'Maintenance YAML')}
                </button>
                <button onClick={() => openYamlModal('silent')} style={styles.button}>
                  {t('生成靜默模式 YAML', 'Silent Mode YAML')}
                </button>
                {selected.size === 1 && (
                  <button onClick={() => setCustomAlertsTenant(Array.from(selected)[0])} style={styles.button}>
                    {t('自訂告警', 'Custom Alerts')}
                  </button>
                )}
                {selected.size === 1 && authUser && dataSource === 'api' && (
                  <button onClick={() => setFederationTenant(Array.from(selected)[0])} style={styles.button} data-testid="open-federation-tokens">
                    {t('Federation token', 'Federation tokens')}
                  </button>
                )}
              </div>
            </div>
          )}

          {!selected.size && (
            <div style={{ ...styles.controlsPanel, backgroundColor: 'var(--da-color-bg)' }}>
              <div style={styles.buttonGroup}>
                <button onClick={() => selectAll(filtered.map(([name]) => name))} style={styles.button}>
                  {t('全選過濾的租戶', 'Select All Filtered')}
                </button>
                {authUser && (
                  <button onClick={() => setFederationTenant('')} style={styles.button} data-testid="open-federation-tokens-by-id">
                    {t('Federation token（依租戶 ID）', 'Federation tokens by tenant ID')}
                  </button>
                )}
              </div>
            </div>
          )}

          <TenantGrid items={filtered} selected={selected} prByTenant={prByTenant} onToggleSelect={toggleSelect} />

          {filtered.length === 0 && (
            // The "create group" action only when nothing is filtered: the
            // view is empty, not over-filtered.
            <EmptyState
              icon="🔍"
              title={t('未找到符合條件的租戶', 'No tenants match your filters')}
              actionLabel={!activeFilters.length && !filters.q ? t('建立群組', 'Create Group') : undefined}
              onAction={!activeFilters.length && !filters.q ? () => setActiveGroup('') : undefined}
            />
          )}

          {activeGroup && (
            <div
              style={{
                ...styles.controlsPanel,
                marginTop: 'var(--da-space-6)',
                backgroundColor: 'var(--da-color-info-soft)',
                borderLeft: '4px solid var(--da-color-accent)',
              }}
              role="region"
              aria-label={`Group: ${activeGroup.label}`}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div role="heading" aria-level="2" style={{ fontWeight: 'var(--da-font-weight-bold)', color: 'var(--da-color-accent)' }}>
                  {activeGroup.label}
                </div>
                {writable && (
                  <button onClick={() => deleteGroup(filters.group)} style={{ ...styles.button, ...styles.buttonDanger }}>
                    {t('刪除群組', 'Delete Group')}
                  </button>
                )}
              </div>
              <div style={{ marginTop: 'var(--da-space-2)', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-accent)' }}>
                {activeGroup.members.length} {t('個成員', 'member(s)')}
              </div>
            </div>
          )}
        </div>
      </div>

      <Suspense fallback={<Loading message={t('載入中…', 'Loading…')} />}>
        {customAlertsTenant && (
          <CustomAlertsModal tenantId={customAlertsTenant} onClose={() => setCustomAlertsTenant(null)} />
        )}

        {federationTenant !== null && authUser && (
          <FederationTokensModal tenantId={federationTenant} onClose={() => setFederationTenant(null)} />
        )}
      </Suspense>

      {/* Rendered from the /me answer already held: no request of its own. */}
      {scopePanelOpen && authUser && (
        <AccessScopePanel authUser={authUser} onClose={() => setScopePanelOpen(false)} />
      )}

      {modalType && (
        <div
          style={styles.modal}
          onClick={() => setModalType(null)}
          role="dialog"
          aria-modal="true"
          aria-labelledby="modal-title"
        >
          <div
            ref={modalRef}
            style={{
              ...styles.modalContent,
              animation: 'fadeIn 0.3s ease-in-out',
            }}
            onClick={(e) => e.stopPropagation()}
            tabIndex={-1}
          >
            <div id="modal-title" style={styles.modalTitle}>
              {modalType === 'maintenance'
                ? t('生成維護模式 YAML', 'Generate Maintenance YAML')
                : t('生成靜默模式 YAML', 'Generate Silent Mode YAML')}
            </div>
            <p data-testid="paste-note" style={{ marginBottom: 'var(--da-space-3)' }}>
              {/* #2068: every selected row was degraded → no fragment at all. */}
              {!modalData ? t('沒有可產生片段的租戶', 'No tenants to generate a fragment for') : (() => {
                const key = modalType === 'maintenance' ? '_state_maintenance' : '_silent_mode';
                return t(`每段以 # <id> 標示租戶；選了多個租戶時，請把每段分別貼到各自租戶既有檔案的 tenants.<id>: 之下。若該租戶已有 ${key}，請取代原有區塊，不要再新增一個（重複的鍵會讓檔案無法解析）。`,
                  `Each block is headed by # <id>. With several tenants selected, paste each block under tenants.<id>: in that tenant's own existing file. If the tenant already has ${key}, replace that block instead of adding a second one (a duplicate key makes the file fail to parse).`);
              })()}
            </p>
            {modalExcluded.length > 0 && (
              <div data-testid="modal-excluded" role="note" style={styles.configErrorBox}>
                <div>
                  {t('以下租戶的設定檔無法使用，已排除（片段貼上也不會生效）：',
                    'These tenants were left out because their config file is unusable (a pasted block would not take effect):')}
                </div>
                <ul style={{ margin: 0, paddingLeft: 'var(--da-space-5)' }}>
                  {modalExcluded.map(({ name, code }) => (
                    <li key={name}>
                      <code>{name}</code>: {configErrorReason(code)} (<code>{code}</code>)
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div style={styles.codeBlock}>{modalData}</div>
            <div style={styles.buttonGroup2}>
              {/* Both outputs are per-tenant fragments, not a file (#1988, #2033): copy only. */}
              <button onClick={copyToClipboard} disabled={!modalData}
                style={{ ...styles.button, ...(!modalData ? styles.buttonDisabled : {}) }}>
                {t('複製到剪貼板', 'Copy')}
              </button>
              <button onClick={() => setModalType(null)} style={{ ...styles.button, ...styles.buttonSecondary }}>
                {t('關閉', 'Close')}
              </button>
            </div>
          </div>
          <style>
            {`
              @keyframes fadeIn {
                from {
                  opacity: 0;
                  transform: scale(0.95);
                }
                to {
                  opacity: 1;
                  transform: scale(1);
                }
              }
            `}
          </style>
        </div>
      )}
    </main>
  );
}
