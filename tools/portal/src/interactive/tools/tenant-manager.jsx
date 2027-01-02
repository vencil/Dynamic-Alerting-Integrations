---
title: "Tenant Manager"
lang: en
---

import React, { useState, useMemo, useEffect, useCallback, useRef, Suspense } from 'react';

import { styles } from './tenant-manager/styles.js';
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
import { TenantGrid } from './tenant-manager/components/TenantGrid.jsx';
import { FilterBar, activeFilterChips } from './tenant-manager/components/FilterBar.jsx';
import { StatsBar } from './tenant-manager/components/StatsBar.jsx';
import { ScopeCallout, SearchStatus, PendingPRsBanner } from './tenant-manager/components/Banners.jsx';
import { capabilityOf } from './tenant-manager/utils/capability.js';
import { IdentityStrip } from './tenant-manager/components/IdentityStrip.jsx';
import { AccessScopePanel } from './tenant-manager/components/AccessScopePanel.jsx';
import { SavedViewsPanel } from './tenant-manager/components/SavedViewsPanel.jsx';
import { LifecycleHint } from './tenant-manager/components/LifecycleHint.jsx';
import { Loading } from './_common/components/Loading.jsx';
import { EmptyState } from './_common/components/EmptyState.jsx';
import { useReportCapability } from './_common/shell/shell-context.js';

// The dialogs open on a click and carry most of the page's code: each is
// its own chunk, fetched when first opened, so the first load stays small.
// A chunk that cannot be fetched (a deploy renamed it) renders a reload
// prompt in its place (tenant-manager/lazy-parts.js, #4868).
import { CustomAlertsModal, FederationTokensModal, GroupDetailPanel, OperationalModeModal, RoutingModal, ThresholdsModal } from './tenant-manager/lazy-parts.js';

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

  const { filters, debouncedQ, viewFilters, setFilter, applyView, clearFilters } = useTenantFilters();
  const {
    tenants,
    groups, setGroups,
    loading,
    searchOverflow,
    derivationNotice,
    dataSource,
    searchError,
    reload: reloadTenants,
  } = useTenantData({ setApiNotification, t, q: debouncedQ });
  const { authUser, canWrite, authState, authStatus } = useAuth();
  const { prMode, pendingPRs, prByTenant } = usePendingPRs();
  const { selected, toggle: toggleSelect, selectAll, clear: deselectAll } = useSelection();
  const savedViews = useSavedViews((message) => showNotification('error', message));
  // #3306: writes only over live data, never the offline or demo copy.
  const writable = canWrite && dataSource === 'api';
  useReportCapability(loading ? null : capabilityOf({ dataSource, authState, authStatus, canWrite }));

  const setActiveGroup = useCallback((id) => setFilter('group', id), [setFilter]);
  const { createGroup, deleteGroup, renameGroup, addMembers, removeMember, pending: groupBusy } = useGroupMutations({
    writable, selected, groups, setGroups, setActiveGroup, notify: showNotification,
  });

  // 'maintenance' | 'silent': the batch mode dialog, over the selection.
  const [modalType, setModalType] = useState(null);
  // ADR-105 §3: the live custom-alert editor, for one tenant.
  const [customAlertsTenant, setCustomAlertsTenant] = useState(null);
  const [thresholdsTenant, setThresholdsTenant] = useState(null);
  const [routingTenant, setRoutingTenant] = useState(null);
  // ADR-305 §4: federation tokens of one tenant. null = closed; '' = open,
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

  // A selection outlives a new search, which leaves `tenants` with its
  // matches only: a selected tenant keeps the row it was last seen with.
  const seenRef = useRef(new Map());
  useEffect(() => {
    for (const [name, row] of Object.entries(tenants)) seenRef.current.set(name, row);
  }, [tenants]);
  const modalTenants = () => Array.from(selected, (name) => {
    const row = tenants[name] || seenRef.current.get(name) || {};
    return {
      name,
      configError: row.config_error || '',
      pendingPR: prByTenant[name] || null,
      expired: (row.expired_modes || []).includes(modalType),
    };
  });
  // The Helm chart's direct mode (ADR-301): a write never reaches the
  // exporter, so a timed mode set here would do nothing.
  const notDelivered = Boolean(authUser && authUser.writes_not_delivered);
  const modeBlocked = !writable || notDelivered;

  // Rendered on the loading screen too: a 429 on the first load sets the
  // "retrying" warning while the page still waits for its data (#4969).
  const toast = (
    <ApiNotificationToast
      notification={apiNotification}
      onDismiss={() => setApiNotification(null)}
      t={t}
    />
  );

  if (loading) {
    return (
      <div style={{ ...styles.container, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        {toast}
        <Loading size="lg" message={t('載入租戶數據中...', 'Loading tenant data...')} />
      </div>
    );
  }

  const activeFilters = activeFilterChips(filters);
  const selectedText = t(`已選擇：${selected.size} 個租戶`, `Selected: ${selected.size} ${selected.size === 1 ? 'tenant' : 'tenants'}`);
  const activeGroup = filters.group && groups[filters.group] ? groups[filters.group] : null;

  return (
    <main role="main" className="da-tm-page" style={styles.container}>
      {toast}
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
        <SearchStatus searchError={searchError} count={filtered.length} />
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
            {/* Saved views: hidden when /api/v1/views is unreachable. */}
            <SavedViewsPanel
              currentFilters={viewFilters}
              onApplyView={applyView}
              canWrite={writable}
              savedViews={savedViews}
              onNotice={(message) => showNotification('warning', message)}
            />
          </FilterBar>

          {/* The count is announced from here, politely: the bar below comes
              with the first selection, and a live region that arrives with its
              text is not read out (#4898). */}
          <div className="sr-only" role="status" aria-atomic="true" data-testid="selection-status">
            {selected.size > 0 ? selectedText : ''}
          </div>
          {selected.size > 0 && (
            <div style={styles.actionBar} role="region" aria-label={t('批次操作', 'Batch operations')}>
              <div style={styles.actionText}>{selectedText}</div>
              <div style={styles.buttonGroup}>
                <button onClick={deselectAll} style={{ ...styles.button, ...styles.buttonSecondary }}>
                  {t('取消全選', 'Deselect All')}
                </button>
                {[['maintenance', t('維護模式', 'Maintenance mode')], ['silent', t('靜默模式', 'Silent mode')]].map(([kind, label]) => (
                  <button key={kind} onClick={() => setModalType(kind)} disabled={modeBlocked}
                    aria-describedby={modeBlocked ? 'tm-mode-why' : undefined}
                    style={{ ...styles.button, ...(modeBlocked ? styles.buttonDisabled : {}) }}>
                    {label}
                  </button>
                ))}
                {modeBlocked && (
                  <span id="tm-mode-why" style={styles.actionText}>
                    {notDelivered
                      ? t('這個部署的寫入不會送到 exporter，所以不能在這裡切換維護／靜默；請平台管理員把 tenant-api 改用 PR 模式（Helm 值 writeBack.mode）。',
                        'This deployment does not deliver writes to the exporter, so modes cannot be switched here. Ask your platform administrator to run tenant-api in a PR mode (Helm value writeBack.mode).')
                      : t('切換維護／靜默需要連上 tenant-api 並有寫入權限。', 'Switching modes needs tenant-api and write permission.')}
                  </span>
                )}
                {/* The editor reads the tenant live from tenant-api: over the
                    offline or demo copy there is nothing it could read. */}
                {selected.size === 1 && (
                  <button onClick={() => setCustomAlertsTenant(Array.from(selected)[0])}
                    style={{ ...styles.button, ...(dataSource !== 'api' ? styles.buttonDisabled : {}) }}
                    disabled={dataSource !== 'api'} aria-describedby={dataSource !== 'api' ? 'tm-ca-why' : undefined}>
                    {t('自訂告警', 'Custom Alerts')}
                  </button>
                )}
                {selected.size === 1 && dataSource !== 'api' && (
                  <span id="tm-ca-why" style={styles.actionText}>
                    {t('自訂告警要連上 tenant-api 才能讀取。', 'Custom alerts are read from tenant-api, which is not connected.')}
                  </span>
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
              <LifecycleHint />
            </div>
          )}

          <TenantGrid items={filtered} selected={selected} prByTenant={prByTenant} onToggleSelect={toggleSelect}
            onEditThresholds={dataSource === 'api' ? setThresholdsTenant : null}
            onEditRouting={dataSource === 'api' ? setRoutingTenant : null} />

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
            <Suspense fallback={null}>
              <GroupDetailPanel
                // One instance per group: its state (a rename in
                // progress, a closed load-failed prompt) belongs to
                // that group, not to the next one selected.
                key={filters.group}
                groupId={filters.group}
                group={activeGroup}
                selected={selected}
                canWrite={writable}
                busy={groupBusy}
                onRename={renameGroup}
                onAddMembers={addMembers}
                onRemoveMember={removeMember}
                onDelete={deleteGroup}
              />
            </Suspense>
          )}
        </div>
      </div>

      <Suspense fallback={<Loading message={t('載入中…', 'Loading…')} />}>
        {customAlertsTenant && (
          <CustomAlertsModal tenantId={customAlertsTenant} onClose={() => setCustomAlertsTenant(null)} />
        )}

        {thresholdsTenant && (
          <ThresholdsModal tenantId={thresholdsTenant} onClose={() => setThresholdsTenant(null)} />
        )}

        {routingTenant && (
          <RoutingModal tenantId={routingTenant} onClose={() => setRoutingTenant(null)} />
        )}

        {federationTenant !== null && authUser && (
          <FederationTokensModal tenantId={federationTenant} onClose={() => setFederationTenant(null)} />
        )}

        {modalType && (
          <OperationalModeModal kind={modalType} tenants={modalTenants()} prMode={prMode}
            onClose={() => setModalType(null)} onWritten={reloadTenants} />
        )}
      </Suspense>

      {/* Rendered from the /me answer already held: no request of its own. */}
      {scopePanelOpen && authUser && (
        <AccessScopePanel authUser={authUser} onClose={() => setScopePanelOpen(false)} />
      )}

    </main>
  );
}
