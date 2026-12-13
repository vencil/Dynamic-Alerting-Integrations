---
title: "Tenant Manager"
version: v2.9.0
lang: en
dependencies: [
  "tenant-manager/fixtures/demo-tenants.js",
  "tenant-manager/styles.js",
  "tenant-manager/utils/yaml-generators.js",
  "tenant-manager/hooks/useTenantData.js",
  "_common/hooks/useModalFocusTrap.js",
  "_common/hooks/useCopyToClipboard.js",
  "tenant-manager/components/GroupSidebar.jsx",
  "tenant-manager/components/ApiNotificationToast.jsx",
  "tenant-manager/components/OverflowBanner.jsx",
  "tenant-manager/components/ConfigDerivationBanner.jsx",
  "tenant-manager/utils/operational-mode.js",
  "tenant-manager/components/TenantCard.jsx",
  "tenant-manager/components/CustomAlertsModal.jsx",
  "tenant-manager/components/FederationTokensModal.jsx",
  "tenant-manager/components/IdentityStrip.jsx",
  "tenant-manager/components/AccessScopePanel.jsx",
  "_common/hooks/useDebouncedValue.js",
  "_common/hooks/useURLState.js",
  "_common/hooks/useVirtualGrid.js",
  "tenant-manager/hooks/useSavedViews.js",
  "tenant-manager/components/SavedViewsPanel.jsx",
  "_common/components/Loading.jsx",
  "_common/components/EmptyState.jsx"
]
---

import React, { useState, useMemo, useEffect, useCallback, useRef } from 'react';

// TRK-230 (Option C): orchestrator deps via ESM imports. esbuild bundles
// them natively into docs/assets/dist/tenant-manager.js, which the host
// jsx-loader.html page loads as a single `<script type="module">`
// (TD-030z retired the old in-browser import-transform path).
import { styles } from './tenant-manager/styles.js';
import { generateMaintenanceYaml, generateSilentModeYaml } from './tenant-manager/utils/yaml-generators.js';
import { useTenantData } from './tenant-manager/hooks/useTenantData.js';
import { expectedExporterKindsOf, declaresExporter, exporterFilterOptions } from './tenant-manager/utils/expected-exporters.js';
import { apiFetch, ApiPathError } from './_common/api/api-fetch.js';
import { useSavedViews } from './tenant-manager/hooks/useSavedViews.js';
import { GroupSidebar } from './tenant-manager/components/GroupSidebar.jsx';
import { ApiNotificationToast } from './tenant-manager/components/ApiNotificationToast.jsx';
import { OverflowBanner } from './tenant-manager/components/OverflowBanner.jsx';
import { ConfigDerivationBanner } from './tenant-manager/components/ConfigDerivationBanner.jsx';
import { TenantCard, configErrorReason } from './tenant-manager/components/TenantCard.jsx';
import { CustomAlertsModal } from './tenant-manager/components/CustomAlertsModal.jsx';
import { FederationTokensModal } from './tenant-manager/components/FederationTokensModal.jsx';
import { IdentityStrip } from './tenant-manager/components/IdentityStrip.jsx';
import { AccessScopePanel } from './tenant-manager/components/AccessScopePanel.jsx';
import { SavedViewsPanel } from './tenant-manager/components/SavedViewsPanel.jsx';
import { useDebouncedValue } from './_common/hooks/useDebouncedValue.js';
import { useModalFocusTrap } from './_common/hooks/useModalFocusTrap.js';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
import { useURLState } from './_common/hooks/useURLState.js';
import { useVirtualGrid } from './_common/hooks/useVirtualGrid.js';
import { Loading } from './_common/components/Loading.jsx';
import { EmptyState } from './_common/components/EmptyState.jsx';
import { classifyApiError, apiErrorMessage, ERROR_CODES } from './_common/api/classify-error.js';

// `t` and `__DA_LANG` stay as window globals (jsx-loader.html injects
// them at host-page level; the dist bundle inherits these from the host
// page that loaded it).
const t = window.__t || ((zh, en) => en);
// PR-2b: tracked URL params. Module-level const so identity stays
// stable across renders — passing `['q']` inline as a literal would
// create a new array each render and trigger useURLState's internal
// useCallback churn (functionally a no-op but messes with dep arrays
// downstream and triggers unnecessary effect firings).
const TENANT_MANAGER_URL_KEYS = ['q'];

// PR-2c: virtualization tuning constants. Module-level for the same
// stable-identity reason as TENANT_MANAGER_URL_KEYS — useVirtualGrid's
// internal useMemo depends on rowHeight/columnCount, and inline
// literals would invalidate the memo every render.
//   - THRESHOLD: only virtualize once the rendered card count exceeds
//     this. Below threshold the auto-fill CSS grid is fast enough
//     and gives nicer responsive behavior than fixed columns.
//   - ROW_HEIGHT: tallest realistic TenantCard (~360px) + 20px gap.
//     Cards shorter than this just have whitespace below; nothing
//     gets clipped because each card sits at row.top with its own
//     natural height.
//   - COLUMN_COUNT: matches the auto-fill 300px-min behavior at
//     typical desktop widths (~960px+ container). v2 will compute
//     this from container width.
const VIRTUAL_GRID_THRESHOLD = 50;
const VIRTUAL_GRID_ROW_HEIGHT = 380;
const VIRTUAL_GRID_COLUMN_COUNT = 3;

// LD-6 P7 (#962): first-visit callout dismissal flag. Versioned key — a
// future copy/behavior change bumps _v1 so previously-dismissed users see
// the new callout once.
const SCOPE_CALLOUT_STORAGE_KEY = 'da_tm_scope_callout_v1';

// How long a success / warning toast stays; an error stays until dismissed.
const NOTIFICATION_MS = 6000;
// Pending-PR poll interval.
const PR_POLL_MS = 30000;

export default function TenantManager() {
  // PR-2d Phase 2 (#153): apiNotification owned by orchestrator (shared
  // with bulk-action / group-create / group-delete handlers below) but
  // useTenantData also writes it for the 429 retry toast.
  const [apiNotification, setApiNotificationState] = useState(null);
  const { copy } = useCopyToClipboard();
  // One toast at a time, one timer: a new toast (or a dismissal) cancels the
  // previous toast's timer, so an old timer never clears a newer toast.
  // Success / warning toasts leave after NOTIFICATION_MS; an error stays
  // until it is dismissed or replaced — it says something did not happen.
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

  // PR-2b: URL state sync — bookmarkable filter state. Reads `?q=`
  // from URL on mount; setter writes back via history.replaceState
  // (no scroll jump, no back-button-per-keystroke).
  const urlState = useURLState(TENANT_MANAGER_URL_KEYS);

  // Local UI state for the search input (immediate / un-debounced).
  // Initialized from URL so a refresh / share-link preserves filter.
  const [searchText, setSearchText] = useState(() => urlState.state.q);

  // Server-side `q` param: debounced version of `searchText` so we
  // don't re-fetch on every keystroke. 300ms is the standard "feels
  // instant but doesn't hammer the API" window.
  const debouncedQ = useDebouncedValue(searchText, 300);

  // Sync debouncedQ → URL whenever it stabilizes. ONE-WAY (search-input
  // → URL only); back-button popstate updates `urlState.state.q` but
  // doesn't push back into `searchText`. Honest scope (PR-2b v1):
  // bookmark-sharing works (URL captures filter), refresh works
  // (initial searchText seeds from URL), but back-button-while-typing
  // doesn't reset the input. Future PR can add popstate→searchText
  // sync if anyone actually hits the limitation.
  useEffect(() => {
    if (debouncedQ !== urlState.state.q) {
      urlState.setKey('q', debouncedQ);
    }
    // Intentionally [debouncedQ] only — adding urlState.setKey or
    // urlState.state.q would either no-op (setKey stable thanks to
    // TENANT_MANAGER_URL_KEYS module-const) or fire on popstate
    // (which would push searchText changes back to the URL,
    // re-fighting the user's nav).
  }, [debouncedQ]);

  // Data-loading state machine extracted to useTenantData hook (#153
  // Phase 2). Owns the 3-tier priority chain (API → platform-data →
  // DEMO) + 429 retry. Returns setters too because group create/delete
  // handlers below mutate `groups` optimistically.
  // PR-2b: pass `q` so the API mode can server-side filter; non-API
  // modes ignore q (client-side `filtered` useMemo still applies).
  const {
    tenants,
    groups, setGroups,
    loading,
    searchOverflow,
    derivationNotice,
    dataSource,
    searchError,
  } = useTenantData({ setApiNotification, t, q: debouncedQ });

  const [filterEnv, setFilterEnv] = useState('');
  const [filterTier, setFilterTier] = useState('');
  const [filterMode, setFilterMode] = useState('');
  const [filterDomain, setFilterDomain] = useState('');
  const [filterExporter, setFilterExporter] = useState('');

  // C-6 Smart Views (S#100) — pass `setApiNotification` so CRUD errors
  // surface as toasts. Hook is a no-op in demo mode (`reachable: false`)
  // and the SavedViewsPanel hides itself accordingly.
  const savedViews = useSavedViews((message) => showNotification('error', message));

  // Apply a view's filter map back into orchestrator setters. Backend
  // `filters: map[string]string` only contains set keys — empty / unset
  // dimensions resolve to '' (clear that filter).
  const applySavedView = useCallback((filters) => {
    const f = filters || {};
    setSearchText(f.q || '');
    setFilterEnv(f.environment || '');
    setFilterTier(f.tier || '');
    setFilterMode(f.operational_mode || '');
    setFilterDomain(f.domain || '');
    setFilterExporter(f.expected_exporters || '');
  }, []);
  const [selected, setSelected] = useState(new Set());
  const [modalType, setModalType] = useState(null);
  const [modalData, setModalData] = useState('');
  const [modalExcluded, setModalExcluded] = useState([]); // #2068: [{name, code}] left out of the YAML
  // ADR-024 §3: the live custom-alert editor opens for one tenant.
  const [customAlertsTenant, setCustomAlertsTenant] = useState(null);
  // ADR-027 §4 (#1040 S6): federation tokens of one tenant. null = closed;
  // '' = open, asking for a tenant id (a tenant already removed from conf.d
  // has no card to select — the offboarding runbook's orphan case).
  const [federationTenant, setFederationTenant] = useState(null);
  const [hoveredCard, setHoveredCard] = useState(null);
  const [activeGroupId, setActiveGroupId] = useState(null);
  // Auth state
  const [authUser, setAuthUser] = useState(null);
  // Write controls appear only when /api/v1/me says the caller may write —
  // and only over live data (writable, below): never on the offline or demo
  // copy, whose writes would not reach anything (#3306).
  const [canWrite, setCanWrite] = useState(false);
  // #3306: writes only over live data.
  const writable = canWrite && dataSource === 'api';
  // P7c follow-up #6 (#962): server-driven auth posture from /api/v1/me.
  // 'unknown' until the fetch settles, then one of:
  //   'ok'             — 200 with an identity payload (authUser set). Since
  //                      #2520 a caller no rule matches also gets 200, with
  //                      empty permissions: IdentityStrip says so
  //                      (identity-no-access), and canWrite stays false.
  //   'forbidden'      — 403: a proxy in front refused the signed-in caller
  //                      (tenant-api itself answers /me with 200 or 401)
  //   'unauthenticated'— 401: not signed in (oauth2-proxy should redirect)
  //   'unavailable'    — any other status: identity unknown, read-only
  //   'demo'           — no /me endpoint reachable (offline / try-local)
  const [authState, setAuthState] = useState('unknown');
  const [authStatus, setAuthStatus] = useState(null); // HTTP status behind 'unavailable'
  // v2.6.0: Pending PR tracking (ADR-011)
  const [pendingPRs, setPendingPRs] = useState([]);
  const [prByTenant, setPrByTenant] = useState({});
  // LD-6 P7 (#962): access-scope panel (opened from the IdentityStrip
  // button) + first-visit callout pointing at it.
  const [scopePanelOpen, setScopePanelOpen] = useState(false);
  const [showScopeCallout, setShowScopeCallout] = useState(false);

  // Fetch user identity from /api/v1/me (auth-aware)
  useEffect(() => {
    const fetchMe = async () => {
      try {
        const resp = await apiFetch('/api/v1/me');
        if (resp.ok) {
          const data = await resp.json();
          setAuthUser(data);
          // Check if user has any write permissions
          const hasWrite = Object.values(data.permissions || {}).some(
            perms => perms.includes('write') || perms.includes('admin')
          );
          setCanWrite(hasWrite);
          setAuthState('ok');
        } else if (resp.status === 403) {
          // Authenticated but no tenant access — RBAC / PlatformAdminNonOrgScoped
          // returns 403. This carries NO identity payload, so we deliberately do
          // NOT setAuthUser (authUser-gated UI must stay off). We degrade exactly
          // as the server said: no write access, show a "no access" notice.
          setCanWrite(false);
          setAuthState('forbidden');
        } else if (resp.status === 401) {
          // ADR-027 §5: oauth2-proxy answers /api/ without a session with
          // 401 (--api-route); apiFetch has sent the browser to sign in,
          // coming back here — unless it was a 401 right after signing in,
          // when the page stays and shows the refusal banner instead of
          // looping through the IdP.
          setCanWrite(false);
          setAuthState('unauthenticated');
        } else {
          // Any other status (5xx, 404 from a proxy, ...): who the caller is
          // is unknown, so no writes — and the page says why.
          setCanWrite(false);
          setAuthStatus(resp.status);
          setAuthState('unavailable');
        }
      } catch (e) {
        // No auth endpoint available — demo mode, read-only (#3306).
        setAuthState('demo');
        console.info('No /api/v1/me endpoint — running in demo mode');
      }
    };
    fetchMe();
  }, []);

  // LD-6 P7: first-visit callout — only for an authed user (demo mode
  // never shows it) who hasn't dismissed it before. localStorage access
  // is wrapped: an unavailable store (private mode / storage disabled)
  // silently skips the callout rather than breaking the page.
  useEffect(() => {
    if (!authUser) return;
    try {
      if (!window.localStorage.getItem(SCOPE_CALLOUT_STORAGE_KEY)) {
        setShowScopeCallout(true);
      }
    } catch (e) {
      // storage unavailable — skip the callout
    }
  }, [authUser]);

  const dismissScopeCallout = useCallback(() => {
    setShowScopeCallout(false);
    try {
      window.localStorage.setItem(SCOPE_CALLOUT_STORAGE_KEY, '1');
    } catch (e) {
      // storage unavailable — dismissal just won't persist
    }
  }, []);

  // v2.6.0: Fetch pending PRs (ADR-011 PR-based write-back). /prs exists
  // only when tenant-api runs PR-based write-back (routes.go registers it
  // with a PR tracker): a 404 means direct-write mode, and polling stops.
  // A hidden tab skips its polls and catches up when it is shown again.
  useEffect(() => {
    let stopped = false;
    let interval = null;
    const stop = () => {
      stopped = true;
      if (interval) clearInterval(interval);
    };
    const fetchPRs = async () => {
      if (stopped || document.hidden) return;
      try {
        const resp = await apiFetch('/api/v1/prs');
        if (resp.status === 404) {
          stop();
          return;
        }
        if (resp.ok) {
          const data = await resp.json();
          setPendingPRs(data.pending_prs || []);
          const byTenant = {};
          for (const pr of (data.pending_prs || [])) {
            if (pr.tenant_id) byTenant[pr.tenant_id] = pr;
          }
          setPrByTenant(byTenant);
        }
      } catch (e) {
        // Network error (or no API at all): try again at the next tick.
      }
    };
    const onVisibility = () => { if (!document.hidden) fetchPRs(); };
    fetchPRs();
    interval = setInterval(fetchPRs, PR_POLL_MS);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);


  // Filter tenants: by active group membership AND search/filters
  const filtered = useMemo(() => {
    return Object.entries(tenants).filter(([name, data]) => {
      // Group filter
      if (activeGroupId) {
        const group = groups[activeGroupId];
        if (group && group.members && !group.members.includes(name)) {
          return false;
        }
      }
      // PR-2b: in API mode the server already did the `q` substring
      // filter via /api/v1/tenants/search?q=..., so skip the
      // client-side search-text match (else we double-filter and
      // potentially hide rows that DID match server-side but happen
      // to not match the client-side variant — e.g. server matches
      // tags via tag-array contains, client matches via case-insensitive
      // string-contains-substring; the two could disagree on edge
      // cases like multi-word matches).
      const matchSearch = dataSource === 'api'
        ? true
        : (!searchText ||
            name.toLowerCase().includes(searchText.toLowerCase()) ||
            data.owner?.toLowerCase().includes(searchText.toLowerCase()) ||
            data.routing_channel?.toLowerCase().includes(searchText.toLowerCase()) ||
            (data.tags || []).some(tag => tag.toLowerCase().includes(searchText.toLowerCase())));
      // #2068: a degraded row's environment / mode are placeholders, so it
      // matches no env / mode filter — the same rows the stat cards count.
      const matchEnv = !filterEnv || (!data.config_error && data.environment === filterEnv);
      const matchTier = !filterTier || data.tier === filterTier;
      const matchMode = !filterMode || (!data.config_error && data.operational_mode === filterMode);
      const matchDomain = !filterDomain || data.domain === filterDomain;
      const matchExporter = !filterExporter || declaresExporter(data.expected_exporters, filterExporter);
      return matchSearch && matchEnv && matchTier && matchMode && matchDomain && matchExporter;
    });
  }, [tenants, groups, activeGroupId, dataSource, searchText, filterEnv, filterTier, filterMode, filterDomain, filterExporter]);

  const stats = useMemo(() => {
    const envCounts = {};
    const modeCounts = {};
    let configErrorCount = 0;
    Object.values(tenants).forEach(t => {
      // #2068: a degraded row's environment / mode are placeholders, not
      // "unlabeled" — count it on its own, not in the unknown buckets.
      if (t.config_error) {
        configErrorCount += 1;
        return;
      }
      envCounts[t.environment] = (envCounts[t.environment] || 0) + 1;
      modeCounts[t.operational_mode] = (modeCounts[t.operational_mode] || 0) + 1;
    });
    return { envCounts, modeCounts, configErrorCount };
  }, [tenants]);

  // Collect unique filter values
  const filterOptions = useMemo(() => {
    const domains = new Set();
    const exporterKinds = new Set();
    Object.values(tenants).forEach(t => {
      if (t.domain) domains.add(t.domain);
      // By kind (#4097): a tenant declaring mariadb@east and mariadb@west is one option, mariadb.
      expectedExporterKindsOf(t.expected_exporters).forEach(d => exporterKinds.add(d));
    });
    return {
      domains: [...domains].sort(),
      exporterKinds: [...exporterKinds].sort(),
    };
  }, [tenants]);

  const toggleSelect = useCallback((name) => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(name)) {
        next.delete(name);
      } else {
        next.add(name);
      }
      return next;
    });
  }, []);

  const selectAll = () => {
    setSelected(new Set(filtered.map(([name]) => name)));
  };

  const deselectAll = () => {
    setSelected(new Set());
  };

  // #2068: a degraded row's file is unusable, so a fragment pasted into it
  // would not take effect — leave it out and list it in the modal instead.
  const splitSelectedByConfigError = () => {
    const usable = [];
    const excluded = [];
    Array.from(selected).forEach(name => {
      const code = tenants[name]?.config_error;
      if (code) excluded.push({ name, code });
      else usable.push(name);
    });
    return { usable, excluded };
  };

  const openMaintenanceModal = () => {
    const { usable, excluded } = splitSelectedByConfigError();
    setModalData(generateMaintenanceYaml(usable));
    setModalExcluded(excluded);
    setModalType('maintenance');
  };

  const openSilentModal = () => {
    const { usable, excluded } = splitSelectedByConfigError();
    setModalData(generateSilentModeYaml(usable));
    setModalExcluded(excluded);
    setModalType('silent');
  };

  const copyToClipboard = () => copy(modalData);

  // Helper: call tenant-api with error handling (409 conflict, 403 forbidden, etc.)
  const apiCall = async (url, options = {}) => {
    try {
      const resp = await apiFetch(url, {
        headers: { 'Content-Type': 'application/json', ...options.headers },
        ...options,
      });
      if (resp.ok) return { ok: true, data: await resp.json().catch(() => ({})) };
      const body = await resp.json().catch(() => ({ error: resp.statusText }));
      // #1073: STATE_RELOAD_FAILED is a write that WAS saved (committed:
      // true) and that reads show once this server reloads it. Not a failure
      // to undo: the caller keeps its optimistic state, and the toast is the
      // server's own text, not the generic advice of its remedy (refresh).
      if (body && body.code === ERROR_CODES.STATE_RELOAD_FAILED && body.committed === true) {
        showNotification('warning', body.error);
        return { ok: true, committed: true, data: {} };
      }
      // #3202: the message follows the code's remedy in the generated
      // contract, not the status — a 409 GROUP_ID_UNAVAILABLE means "pick
      // another id", not "someone else updated it, refresh"; a missing or
      // unknown code gets the generic message, never "refresh and retry".
      // The backend text is kept (TENANT_FILE_DIRTY / TENANT_GIT_MANAGED
      // say there what to do).
      const classified = classifyApiError(resp.status, body, {
        retryAfter: resp.headers && resp.headers.get ? resp.headers.get('Retry-After') : null,
      });
      showNotification('error', apiErrorMessage(classified, body && body.error));
      return { ok: false, status: resp.status, error: body.error, remedy: classified.remedy };
    } catch (e) {
      // A refused path is a bug, not a missing API: never report it as a
      // local-only success.
      if (e instanceof ApiPathError) {
        showNotification('error', e.message);
        return { ok: false, error: e.message };
      }
      // Network error: the request never reached tenant-api, so nothing
      // was written — say so, never report it as done.
      showNotification('error', t('無法連線到 tenant-api，變更沒有送出。', 'Could not reach tenant-api; the change was not sent.'));
      return { ok: false, error: e && e.message };
    }
  };

  // Group writes change the list only once tenant-api has confirmed them
  // (200, or a committed STATE_RELOAD_FAILED): a refused or unsent write
  // leaves it as it was, with nothing to roll back.
  // Returns whether the group was created (GroupSidebar keeps its form
  // filled in otherwise).
  const handleCreateGroup = async (newGroup) => {
    // #3306: no write over the offline or demo copy.
    if (!writable) return false;
    const members = Array.from(selected);
    // PUT requires at least one member (#3123); the sidebar disables the
    // button with none selected — this guards the same rule.
    if (members.length === 0) return false;
    // PUT creates OR replaces: an id already in the list would overwrite
    // that group (its label and members). The sidebar refuses it too.
    if (groups[newGroup.id]) {
      showNotification('error', t(`群組 ID「${newGroup.id}」已存在，請改用其他 ID。`, `Group ID "${newGroup.id}" already exists. Choose a different one.`));
      return false;
    }
    const result = await apiCall(`/api/v1/groups/${encodeURIComponent(newGroup.id)}`, {
      method: 'PUT',
      body: JSON.stringify({ label: newGroup.label, description: '', members }),
    });
    if (!result.ok) return false;
    setGroups(prev => ({
      ...prev,
      [newGroup.id]: { label: newGroup.label, description: '', members },
    }));
    setActiveGroupId(newGroup.id);
    if (!result.committed) {
      showNotification('success', t('群組已建立。', 'Group created successfully.'));
    }
    return true;
  };

  const handleDeleteGroup = async (groupId) => {
    // #3306: no delete over the offline or demo copy — the group shown may
    // be a real one, and the DELETE would reach it.
    if (!writable) return;
    if (!window.confirm(t('確定要刪除此群組？', 'Are you sure you want to delete this group?'))) return;
    const result = await apiCall(`/api/v1/groups/${encodeURIComponent(groupId)}`, { method: 'DELETE' });
    if (!result.ok) return;
    setGroups(prev => { const next = { ...prev }; delete next[groupId]; return next; });
    setActiveGroupId(prev => (prev === groupId ? null : prev));
    if (!result.committed) {
      showNotification('success', t('群組已刪除。', 'Group deleted successfully.'));
    }
  };

  // Modal focus trap + Esc + auto-focus extracted to useModalFocusTrap
  // hook (PR-2d Phase 2 #153). The hook is hoisted above the early
  // return to preserve the Rules-of-Hooks fix from PR #150 (commit
  // 2caddc2): hook count must be identical across renders, so the
  // useRef inside `useModalFocusTrap` is unconditionally invoked here
  // even when the `loading` path early-returns below.
  const modalRef = useModalFocusTrap(modalType, setModalType);

  // PR-2c: grid virtualization. Hooks invoked unconditionally above
  // the `loading` early return (same Rules-of-Hooks
  // discipline as `modalRef`). The result is *used* conditionally
  // below — when `filtered.length <= VIRTUAL_GRID_THRESHOLD` we ignore
  // `virtualGrid` entirely and fall back to the plain auto-fill CSS
  // grid, but the hook still runs so React's internal state slot
  // count stays stable across renders.
  // The grid container is not in the first render (loading screen), so the
  // hook hands back a callback ref that binds scroll tracking when it mounts.
  const virtualGrid = useVirtualGrid({
    items: filtered,
    rowHeight: VIRTUAL_GRID_ROW_HEIGHT,
    columnCount: VIRTUAL_GRID_COLUMN_COUNT,
  });
  const enableVirtualization = filtered.length > VIRTUAL_GRID_THRESHOLD;

  if (loading) {
    // PR-portal-8: replaced inline 48px hourglass + muted text with
    // shared <Loading> from _common/components/. Wrapper preserves
    // the full-screen centred layout the original gave.
    return (
      <div style={{ ...styles.container, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Loading size="lg" message={t('載入租戶數據中...', 'Loading tenant data...')} />
      </div>
    );
  }

  const activeFilters = [
    filterEnv && { label: `Environment: ${filterEnv}`, key: 'env' },
    filterTier && { label: `Tier: ${filterTier}`, key: 'tier' },
    filterMode && { label: `Mode: ${filterMode}`, key: 'mode' },
    filterDomain && { label: `Domain: ${filterDomain}`, key: 'domain' },
    filterExporter && { label: `Expected exporter: ${filterExporter}`, key: 'exporter' },
  ].filter(Boolean);

  const modeColors = {
    normal: 'var(--da-color-mode-normal)',
    silent: 'var(--da-color-mode-silent)',
    maintenance: 'var(--da-color-mode-maintenance)',
    unknown: 'var(--da-color-muted)',
  };

  return (
    <main role="main" style={styles.container}>
      {/* API notification toast — extracted to ApiNotificationToast (PR-2d Phase 2 #153). */}
      <ApiNotificationToast
        notification={apiNotification}
        onDismiss={() => setApiNotification(null)}
        t={t}
      />
      <div style={styles.header}>
        <div style={styles.title}>{t('租戶管理器', 'Tenant Manager')}</div>
        <div style={styles.subtitle}>{t('查看、搜尋和批量操作多租戶配置', 'View, search, and batch-operate tenant configurations')}</div>
      </div>

      {/* LD-7 (#962): legible identity + view summary + soft empty-state
          notice on the authed surface. Renders nothing in demo mode
          (authUser == null). `activeGroupLabel` is derived here from the
          already-in-scope activeGroupId/groups — the strip stays purely
          presentational and reaches into no orchestrator state itself. */}
      <IdentityStrip
        authUser={authUser}
        activeFilters={activeFilters}
        searchText={searchText}
        activeGroupLabel={
          activeGroupId && groups[activeGroupId]
            ? groups[activeGroupId].label
            : null
        }
        onViewScope={() => { setScopePanelOpen(true); dismissScopeCallout(); }}
      />

      {/* #3306: any source but the live API is said so, every time — the
          list looks the same otherwise. Writes are off there (writable). */}
      {dataSource && dataSource !== 'api' && (
        <div
          role="status"
          data-testid="offline-data-notice"
          style={{
            maxWidth: '1600px',
            margin: '0 auto var(--da-space-4)',
            backgroundColor: 'var(--da-color-warning-soft)',
            border: '1px solid var(--da-color-warning)',
            borderRadius: 'var(--da-radius-md)',
            padding: 'var(--da-space-3) var(--da-space-4)',
            fontSize: 'var(--da-font-size-sm-md)',
            color: 'var(--da-color-fg)',
          }}
        >
          {dataSource === 'demo'
            ? t('示範資料：這些租戶不存在，無法寫入。', 'Demo data: these tenants do not exist, and nothing can be written.')
            : t('離線資料：來自 platform-data.json，不是即時狀態，無法寫入。', 'Offline data: from platform-data.json, not live, and nothing can be written.')}
        </div>
      )}

      {/* P7c follow-up #6 (#962): server-driven access notice. A non-wildcard
          reader who is authenticated but has NO tenant access gets a 403 from
          /api/v1/me (RBAC / PlatformAdminNonOrgScoped); a bare 401 means
          unauthenticated. This is shown ONLY because the SERVER said so
          (403/401) — never a client-side guess — and by then canWrite is
          already false, so no write controls render. Demo mode (no /me
          endpoint → authState 'demo') never reaches this branch, so the
          one-click try-local experience is unchanged. */}
      {(authState === 'forbidden' || authState === 'unauthenticated' || authState === 'unavailable') && (
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          data-testid="access-forbidden-notice"
          style={{
            maxWidth: '1600px',
            margin: '0 auto var(--da-space-4)',
            backgroundColor: 'var(--da-color-warning-soft)',
            border: '1px solid var(--da-color-warning)',
            borderRadius: 'var(--da-radius-md)',
            padding: 'var(--da-space-3) var(--da-space-4)',
            display: 'flex',
            alignItems: 'center',
            gap: 'var(--da-space-2)',
            fontSize: 'var(--da-font-size-sm-md)',
            color: 'var(--da-color-fg)',
          }}
        >
          <span style={{ fontSize: 'var(--da-font-size-md)' }} aria-hidden="true">{'🔒'}</span>
          <span style={{ fontWeight: 'var(--da-font-weight-medium)' }}>
            {authState === 'forbidden'
              ? t(
                  '您已登入，但沒有任何租戶的存取權限——請聯絡平台管理員。',
                  'You are signed in, but you do not have access to any tenant. Please contact your platform administrator.'
                )
              : authState === 'unavailable'
                ? t(
                    `無法確認你的身分（/api/v1/me 回應 HTTP ${authStatus}），寫入功能已停用。請稍後重新整理。`,
                    `Your identity could not be checked (/api/v1/me answered HTTP ${authStatus}), so writing is off. Refresh later.`
                  )
                : t(
                    '您尚未登入——請重新登入以存取租戶。',
                    'You are not signed in. Please sign in again to access tenants.'
                  )}
          </span>
        </div>
      )}

      {/* LD-6 P7: first-visit callout — points a newly-authed user at the
          access-scope panel before they wonder why the list looks the way
          it does. Advisory only (role=status), dismissible, never shown
          in demo mode (authUser gate) or after dismissal (localStorage). */}
      {authUser && showScopeCallout && (
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          data-testid="scope-callout"
          style={{
            maxWidth: '1600px',
            margin: '0 auto var(--da-space-4)',
            backgroundColor: 'var(--da-color-info-soft)',
            border: '1px solid var(--da-color-accent)',
            borderRadius: 'var(--da-radius-md)',
            padding: 'var(--da-space-3) var(--da-space-4)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 'var(--da-space-3)',
            fontSize: 'var(--da-font-size-sm-md)',
            color: 'var(--da-color-fg)',
          }}
        >
          <span>
            {t(
              '第一次使用？先檢視自己的身分與存取範圍（/me），了解你能看到與操作哪些租戶。',
              'First time here? Start by reviewing your identity and access scope (/me) to see which tenants you can view and manage.'
            )}
          </span>
          <span style={{ display: 'flex', alignItems: 'center', gap: 'var(--da-space-2)', flexShrink: 0 }}>
            <button
              type="button"
              style={styles.button}
              data-testid="scope-callout-open"
              onClick={() => { setScopePanelOpen(true); dismissScopeCallout(); }}
            >
              {t('檢視存取範圍', 'View access scope')}
            </button>
            <button
              type="button"
              style={{ ...styles.button, ...styles.buttonSecondary }}
              aria-label={t('關閉提示', 'Dismiss notice')}
              data-testid="scope-callout-dismiss"
              onClick={dismissScopeCallout}
            >
              ✕
            </button>
          </span>
        </div>
      )}

      {/* Page-level context (stats + banners) spans the full centred
          width above the sidebar/table split below. */}
      <div style={styles.layoutNoSidebar}>
        <div style={styles.statsBar}>
          <div style={styles.statCard}>
            <div style={styles.statValue}>{Object.keys(tenants).length}</div>
            <div style={styles.statLabel}>{t('總租戶數', 'Total Tenants')}</div>
          </div>
          {Object.entries(stats.envCounts).map(([env, count]) => (
            <div key={env} style={styles.statCard}>
              <div style={styles.statValue}>{count}</div>
              <div style={styles.statLabel}>{env}</div>
            </div>
          ))}
          {Object.entries(stats.modeCounts).map(([mode, count]) => (
            <div key={mode} style={styles.statCard}>
              <div style={styles.statValue}>{count}</div>
              <div style={styles.statLabel}>{mode}</div>
            </div>
          ))}
          {/* #2068: like the env / mode cards, shown only when non-zero. */}
          {stats.configErrorCount > 0 && (
            <div style={styles.statCard}>
              <div style={{ ...styles.statValue, color: 'var(--da-color-error-text)' }}>{stats.configErrorCount}</div>
              <div style={styles.statLabel}>{t('設定錯誤', 'Config errors')}</div>
            </div>
          )}
        </div>

        {/* Search-result overflow banner — extracted to OverflowBanner (PR-2d Phase 2 #153). */}
        <OverflowBanner overflow={searchOverflow} t={t} />
        {/* A later search that failed: the list below is the last result,
            still live and writable — not the offline copy. */}
        {searchError && (
          <div role="status" data-testid="search-error-notice" style={{
            backgroundColor: 'var(--da-color-warning-soft)',
            border: '1px solid var(--da-color-warning)',
            borderRadius: 'var(--da-radius-md)',
            padding: 'var(--da-space-3) var(--da-space-4)',
            marginBottom: 'var(--da-space-4)',
            fontSize: 'var(--da-font-size-sm-md)',
            color: 'var(--da-color-fg)',
          }}>
            {searchError.status
              ? t(`搜尋失敗（HTTP ${searchError.status}），下方仍是上一次的結果。`, `The search failed (HTTP ${searchError.status}); the list below is still the previous result.`)
              : t('搜尋失敗（無法連線），下方仍是上一次的結果。', 'The search failed (could not connect); the list below is still the previous result.')}
          </div>
        )}
        <ConfigDerivationBanner notice={derivationNotice} t={t} />

        {/* v2.6.0: Pending PRs banner (ADR-011) */}
        {pendingPRs.length > 0 && (
          <div role="status" aria-live="polite" aria-atomic="true" style={{
            backgroundColor: 'var(--da-color-warning-soft)',
            border: '1px solid var(--da-color-warning)',
            borderRadius: 'var(--da-radius-md)',
            padding: 'var(--da-space-3) var(--da-space-4)',
            marginBottom: 'var(--da-space-4)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            fontSize: 'var(--da-font-size-sm-md)',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--da-space-2)' }}>
              <span style={{ fontSize: 'var(--da-font-size-md)' }} aria-hidden="true">{'\uD83D\uDD04'}</span>
              <span style={{ color: 'var(--da-color-fg)', fontWeight: 'var(--da-font-weight-medium)' }}>
                {t(
                  `${pendingPRs.length} 個待審核 PR — 配置變更尚未生效`,
                  `${pendingPRs.length} pending PR${pendingPRs.length > 1 ? 's' : ''} — config changes awaiting review`
                )}
              </span>
            </div>
            <div style={{ display: 'flex', gap: 'var(--da-space-2)', flexWrap: 'wrap' }}>
              {pendingPRs.slice(0, 3).map(pr => (
                <a key={pr.number} href={pr.web_url} target="_blank" rel="noopener noreferrer"
                  style={{
                    padding: '2px 8px', borderRadius: 'var(--da-radius-sm)',
                    backgroundColor: 'var(--da-color-warning)', color: 'white',
                    fontSize: 'var(--da-font-size-xs)', textDecoration: 'none',
                    fontWeight: 'var(--da-font-weight-medium)',
                  }}>
                  #{pr.number}
                </a>
              ))}
              {pendingPRs.length > 3 && (
                <span style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }}>
                  +{pendingPRs.length - 3} {t('更多', 'more')}
                </span>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Working area: group sidebar + main tenant table/content.
          GroupSidebar is the sole source of onSelectGroup/create/delete
          (wired to the existing handlers + activeGroupId state). */}
      <div style={styles.layout}>
        <GroupSidebar
          groups={groups}
          activeGroupId={activeGroupId}
          onSelectGroup={setActiveGroupId}
          onCreateGroup={handleCreateGroup}
          onDeleteGroup={handleDeleteGroup}
          canWrite={writable}
          selectedCount={selected.size}
        />

        <div>
          <div style={styles.controlsPanel}>
          {/* C-6 Smart Views (S#100) — saved view selector + save/delete
              controls. Hidden when /api/v1/views unreachable (demo mode)
              or when canWrite=false hides the write controls. */}
          <SavedViewsPanel
            currentFilters={{
              q: searchText,
              environment: filterEnv,
              tier: filterTier,
              operational_mode: filterMode,
              domain: filterDomain,
              expected_exporters: filterExporter,
            }}
            onApplyView={applySavedView}
            canWrite={writable}
            savedViews={savedViews}
          />

          <label style={styles.formLabel} htmlFor="search-tenants">
            {t('搜尋租戶', 'Search')}
          </label>
          <input
            id="search-tenants"
            type="text"
            placeholder={t('搜尋租戶名稱、所有者或路由通道...', 'Search tenant name, owner, or routing channel...')}
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            style={styles.searchInput}
          />
          {searchText && (
            <button
              onClick={() => setSearchText('')}
              style={{
                padding: '8px 12px',
                marginLeft: 'var(--da-space-2)',
                backgroundColor: 'var(--da-color-tag-bg)',
                border: '1px solid var(--da-color-surface-border)',
                borderRadius: '6px',
                cursor: 'pointer',
              }}
              aria-label="Clear search"
            >
              ✕
            </button>
          )}

          <div style={styles.filterRow}>
            <label style={styles.formLabel} htmlFor="filter-env">
              {t('環境', 'Environment')}
            </label>
            <select
              id="filter-env"
              value={filterEnv}
              onChange={(e) => setFilterEnv(e.target.value)}
              style={styles.filterSelect}
            >
              <option value="">{t('所有環境', 'All Environments')}</option>
              <option value="production">{t('生產環境', 'Production')}</option>
              <option value="staging">{t('預發布環境', 'Staging')}</option>
              <option value="development">{t('開發環境', 'Development')}</option>
            </select>

            <label style={styles.formLabel} htmlFor="filter-tier">
              {t('等級', 'Tier')}
            </label>
            <select
              id="filter-tier"
              value={filterTier}
              onChange={(e) => setFilterTier(e.target.value)}
              style={styles.filterSelect}
            >
              <option value="">{t('所有等級', 'All Tiers')}</option>
              <option value="tier-1">{t('一級 (重要)', 'Tier 1 (Critical)')}</option>
              <option value="tier-2">{t('二級 (中等)', 'Tier 2 (Standard)')}</option>
              <option value="tier-3">{t('三級 (低級)', 'Tier 3 (Dev)')}</option>
            </select>

            <label style={styles.formLabel} htmlFor="filter-mode">
              {t('狀態', 'Mode')}
            </label>
            <select
              id="filter-mode"
              value={filterMode}
              onChange={(e) => setFilterMode(e.target.value)}
              style={styles.filterSelect}
            >
              <option value="">{t('所有狀態', 'All Modes')}</option>
              <option value="normal">{t('正常', 'Normal')}</option>
              <option value="silent">{t('靜默', 'Silent')}</option>
              <option value="maintenance">{t('維護中', 'Maintenance')}</option>
              <option value="unknown">{t('無法推算', 'Unknown')}</option>
            </select>

            <label style={styles.formLabel} htmlFor="filter-domain">
              {t('域', 'Domain')}
            </label>
            <select
              id="filter-domain"
              value={filterDomain}
              onChange={(e) => setFilterDomain(e.target.value)}
              style={styles.filterSelect}
            >
              <option value="">{t('所有域', 'All Domains')}</option>
              {filterOptions.domains.map(domain => (
                <option key={domain} value={domain}>{domain}</option>
              ))}
            </select>

            <label style={styles.formLabel} htmlFor="filter-expected-exporter">
              {t('預期的 exporter', 'Expected exporters')}
            </label>
            <select
              id="filter-expected-exporter"
              value={filterExporter}
              onChange={(e) => setFilterExporter(e.target.value)}
              style={styles.filterSelect}
            >
              <option value="">{t('所有種類', 'All kinds')}</option>
              {/* the value in effect is always listed: a saved view may carry a whole entry (mariadb@east) */}
              {exporterFilterOptions(filterOptions.exporterKinds, filterExporter).map(option => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
          </div>

          {activeFilters.length > 0 && (
            <>
              <div style={styles.chipContainer}>
                {activeFilters.map(filter => (
                  <div key={filter.key} style={styles.chip}>
                    {filter.label}
                    <button
                      aria-label={`Remove ${filter.label} filter`}
                      style={styles.chipClose}
                      onClick={() => {
                        if (filter.key === 'env') setFilterEnv('');
                        if (filter.key === 'tier') setFilterTier('');
                        if (filter.key === 'mode') setFilterMode('');
                        if (filter.key === 'domain') setFilterDomain('');
                        if (filter.key === 'exporter') setFilterExporter('');
                      }}
                    >
                      ✕
                    </button>
                  </div>
                ))}
              </div>
              <button
                onClick={() => {
                  setFilterEnv('');
                  setFilterTier('');
                  setFilterMode('');
                  setFilterDomain('');
                  setFilterExporter('');
                  setSearchText('');
                }}
                style={{ ...styles.button, ...styles.buttonSecondary }}
              >
                {t('清除所有篩選', 'Clear all filters')}
              </button>
            </>
          )}
        </div>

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
              <button onClick={openMaintenanceModal} style={styles.button}>
                {t('生成維護模式 YAML', 'Maintenance YAML')}
              </button>
              <button onClick={openSilentModal} style={styles.button}>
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
              <button onClick={selectAll} style={styles.button}>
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

        {enableVirtualization ? (
          // PR-2c: virtualized path — only > VIRTUAL_GRID_THRESHOLD
          // items rendered. Inner `<div>` is the spacer at full grid
          // height so the scrollbar represents the whole list; cards
          // are absolute-positioned at row.top inside it.
          // `data-testid="tenant-grid-virtual"` so e2e tests can assert
          // virtualization actually engaged for large sets.
          <div
            ref={virtualGrid.containerRef}
            data-testid="tenant-grid-virtual"
            data-virtual-row-count={virtualGrid.endRow - virtualGrid.startRow + 1}
            style={{
              height: '70vh',
              overflowY: 'auto',
              position: 'relative',
              marginBottom: 'var(--da-space-6)',
              border: '1px solid var(--da-color-surface-border)',
              borderRadius: 'var(--da-radius-lg)',
            }}
            role="region"
            aria-label={t('租戶列表', 'Tenant list')}
          >
            <div style={{ position: 'relative', height: virtualGrid.totalHeight, width: '100%' }}>
              {virtualGrid.visibleItems.map(({ item: [name, data], top, left }) => (
                <div
                  key={name}
                  style={{
                    position: 'absolute',
                    top,
                    left,
                    width: (100 / VIRTUAL_GRID_COLUMN_COUNT).toFixed(4) + '%',
                    padding: 'var(--da-space-2)',
                    boxSizing: 'border-box',
                  }}
                >
                  <TenantCard
                    name={name}
                    data={data}
                    isSelected={selected.has(name)}
                    isHovered={hoveredCard === name}
                    pendingPR={prByTenant[name] || null}
                    modeColors={modeColors}
                    onToggleSelect={() => toggleSelect(name)}
                    onHoverEnter={() => setHoveredCard(name)}
                    onHoverLeave={() => setHoveredCard(null)}
                  />
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div style={styles.grid} role="region" aria-label={t('租戶列表', 'Tenant list')}>
            {filtered.map(([name, data]) => (
              <TenantCard
                key={name}
                name={name}
                data={data}
                isSelected={selected.has(name)}
                isHovered={hoveredCard === name}
                pendingPR={prByTenant[name] || null}
                modeColors={modeColors}
                onToggleSelect={() => toggleSelect(name)}
                onHoverEnter={() => setHoveredCard(name)}
                onHoverLeave={() => setHoveredCard(null)}
              />
            ))}
          </div>
        )}

        {filtered.length === 0 && (
          // PR-portal-8: replaced inline 🔍 + muted text + conditional
          // CTA with shared <EmptyState>. The CTA only appears when
          // there are no active filters AND no search — i.e. the user
          // genuinely has no tenants in this view, not because they
          // over-filtered.
          <EmptyState
            icon="🔍"
            title={t('未找到符合條件的租戶', 'No tenants match your filters')}
            actionLabel={
              !activeFilters.length && !searchText
                ? t('建立群組', 'Create Group')
                : undefined
            }
            onAction={
              !activeFilters.length && !searchText
                ? () => setActiveGroupId(null)
                : undefined
            }
          />
        )}

        {activeGroupId && groups[activeGroupId] && (
          <div
            style={{
              ...styles.controlsPanel,
              marginTop: 'var(--da-space-6)',
              backgroundColor: 'var(--da-color-info-soft)',
              borderLeft: '4px solid var(--da-color-accent)',
            }}
            role="region"
            aria-label={`Group: ${groups[activeGroupId].label}`}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div role="heading" aria-level="2" style={{ fontWeight: 'var(--da-font-weight-bold)', color: 'var(--da-color-accent)' }}>
                {groups[activeGroupId].label}
              </div>
              {writable && <button
                onClick={() => handleDeleteGroup(activeGroupId)}
                style={{ ...styles.button, ...styles.buttonDanger }}
              >
                {t('刪除群組', 'Delete Group')}
              </button>}
            </div>
            <div style={{ marginTop: 'var(--da-space-2)', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-accent)' }}>
              {groups[activeGroupId].members.length} {t('個成員', 'member(s)')}
            </div>
          </div>
        )}
        </div>
      </div>

      {customAlertsTenant && (
        <CustomAlertsModal
          tenantId={customAlertsTenant}
          onClose={() => setCustomAlertsTenant(null)}
        />
      )}

      {federationTenant !== null && authUser && (
        <FederationTokensModal
          tenantId={federationTenant}
          onClose={() => setFederationTenant(null)}
        />
      )}

      {/* LD-6 P7: access-scope panel — renders entirely from the /me body
          fetched on mount (zero fetches of its own). The authUser guard is
          belt-and-braces: the only opening entry points are authUser-gated. */}
      {scopePanelOpen && authUser && (
        <AccessScopePanel
          authUser={authUser}
          onClose={() => setScopePanelOpen(false)}
        />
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
