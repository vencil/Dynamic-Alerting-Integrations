---
title: "Tenant Manager — useTenantData hook"
purpose: |
  Owns the data-loading state machine: priority chain
  /api/v1/tenants/search → platform-data.json → DEMO_TENANTS (ADR-009).
  A 401 from the API sends the browser to sign in instead (ADR-027 §5);
  the offline and demo sources are never mixed (#3306), and the page marks
  any source but the API as offline and read-only.
  Extracted from tenant-manager.jsx in PR-2d Phase 2 (#153).

  Owns the state internally (tenants / groups / loading / searchOverflow /
  dataSource / derivationNotice / searchError) and exposes the `groups`
  setter so the orchestrator can apply a group write once tenant-api has
  confirmed it.

  Only the FIRST load walks the fallback chain. Once the live API has
  answered, a later search (`q` changed) re-queries the API alone: a failed
  search keeps the last result and the live, writable state, and reports
  itself through `searchError` — it never drops the page to the offline
  copy. An older search still in flight is aborted, so its answer cannot
  overwrite a newer one. Groups are read once, with the first API answer,
  not on every search. Over the offline / demo copy a search changes
  nothing here (the orchestrator filters client-side).

  The search endpoint returns at most 500 per page: every page is read,
  following `next_offset`, so a fleet larger than one page is shown whole.

  Closure dependencies (received via params):
    - setApiNotification:  shared with parent + handleCreateGroup +
                            handleDeleteGroup; this hook only writes
                            (warning toast on 429 retry, then clears).
    - t:                    i18n helper (window.__t alias). Used in
                            the 429 toast message.

  Behavior contract (regression-locked by 3 e2e tests in
  tests/e2e/tenant-manager.spec.ts from PR #150):
    - happy-path API: items → tenants{} map keyed by id; loading flips
      false on success
    - overflow banner: total_matched > items.length surfaces
      searchOverflow={totalMatched, shown}
    - 429 retry: parses Retry-After (RFC 7231 integer seconds),
      caps wait at 30s, single retry, surfaces warning toast during
      wait, clears toast on retry outcome.

  Closure semantics: helpers are inner functions of the useEffect
  callback (not extracted further) so they close over the setters.
  Same shape as the inline version pre-PR-2d-Phase-2.
---

import { useState, useEffect, useRef } from "react";  // TRK-233 ESM import
import { DEMO_TENANTS, DEMO_GROUPS } from '../fixtures/demo-tenants.js';
import { apiFetch, fetchPageData, leftForSignIn } from '../../_common/api/api-fetch.js';
import { operationalModeFromSummary, derivationNoticeFromSearch } from '../utils/operational-mode.js';

// The search endpoint's maximum page size (tenant_search.go maxPageSize).
const SEARCH_PAGE_SIZE = 500;
// 100 pages = 50,000 tenants: far above the supported fleet size; only a
// server whose next_offset never ends reaches it.
const MAX_SEARCH_PAGES = 100;

function useTenantData({ setApiNotification, t, q = '' }) {
  const [tenants, setTenants] = useState({});
  const [groups, setGroups] = useState({});
  const [loading, setLoading] = useState(true);
  const [searchOverflow, setSearchOverflow] = useState(null); // {totalMatched: N} | null
  const [dataSource, setDataSource] = useState(null);         // 'api' | 'static' | 'demo'
  const [derivationNotice, setDerivationNotice] = useState(null); // #1988: search's config_derivation | null
  const [searchError, setSearchError] = useState(null);       // a later search that failed | null
  // The source the first load settled on; later searches read it (a ref, not
  // the state, so the effect below does not re-run when it is set).
  const sourceRef = useRef(null);

  useEffect(() => {
    // One controller per run: the cleanup aborts this run's requests when
    // `q` changes again (or the page unmounts), and every state write below
    // checks it, so a stale answer is dropped.
    const controller = new AbortController();
    const { signal } = controller;

    // A later search over live data: the API alone, never the fallback chain.
    const searchAgain = async () => {
      let apiData = null;
      try {
        apiData = await fetchTenantsFromAPI();
      } catch (e) {
        apiData = null;
      }
      if (signal.aborted) return;
      if (apiData && apiData.unauthenticated) return; // apiFetch is sending the page to sign in
      if (!apiData || apiData.failed) {
        setSearchError({ status: apiData && apiData.status ? apiData.status : null });
        return;
      }
      setTenants(apiData.tenants);
      setSearchOverflow(apiData.overflow);
      setDerivationNotice(apiData.derivationNotice);
      setSearchError(null);
    };

    const loadData = async () => {
      // ---- Step 1: try the live API ----
      try {
        const apiData = await fetchTenantsFromAPI();
        if (signal.aborted) return;
        if (apiData && apiData.unauthenticated) {
          // ADR-027 §5: signed out — sign in, never fall back to the
          // offline or demo data (#3306). loading stays true while the page
          // leaves (apiFetch sent it to sign in); when it does not (a 401
          // right after signing in, see redirectToSignIn) it shows no
          // tenants, and the /api/v1/me refusal banner says why.
          if (!apiData.leftForSignIn) setLoading(false);
          return;
        }
        if (apiData && !apiData.failed) {
          sourceRef.current = 'api';
          setTenants(apiData.tenants);
          setSearchOverflow(apiData.overflow);
          setDerivationNotice(apiData.derivationNotice);
          setDataSource('api');
          // Seed groups for the group filter: prefer the live API (GET
          // /api/v1/groups) so a PUT-created group survives reload, then
          // platform-data.json, else none (see loadGroupsBestEffort).
          await loadGroupsBestEffort();
          return;
        }
      } catch (e) {
        console.warn('[tenant-manager] live API unavailable, falling back to platform-data.json:', e?.message || e);
      }
      if (signal.aborted) return;

      // A notice from an earlier API answer does not describe fallback data.
      setDerivationNotice(null);

      // ---- Step 2: fall back to platform-data.json ----
      try {
        const response = await fetchPageData('platform-data.json');
        const data = await response.json();
        if (signal.aborted) return;
        if (data.tenant_metadata && Object.keys(data.tenant_metadata).length > 0) {
          // #3306: the offline copy is shown as it is — demo tenants are
          // never mixed into it, and a tenant's missing fields stay empty
          // rather than invented.
          const offline = {};
          for (const [name, meta] of Object.entries(data.tenant_metadata)) {
            offline[name] = {
              environment: meta.environment || '',
              region: meta.region || '',
              tier: meta.tier || '',
              domain: meta.domain || '',
              expected_exporters: meta.expected_exporters || [],
              owner: meta.owner || '',
              routing_channel: meta.routing_channel || '',
              // #4109: the offline copy holds no operational mode — a state
              // at one instant (silences, maintenance and its `recurring:`
              // windows) is tenant-api's config_derived, derived when asked.
              // 'unknown', never 'normal': a tenant in maintenance must not
              // read as normal because the API is down.
              operational_mode: 'unknown',
              metric_count: meta.metric_count || 0,
              tags: meta.tags || [],
              groups: meta.groups || [],
            };
          }
          sourceRef.current = 'static';
          setTenants(offline);
          setGroups(data.custom_groups || {});
          setDataSource('static');
          return;
        }
        // Empty static file → fall through to demo path.
        sourceRef.current = 'demo';
        setTenants(DEMO_TENANTS);
        setGroups(DEMO_GROUPS);
        setDataSource('demo');
      } catch (e) {
        if (signal.aborted) return;
        console.warn('Failed to load platform-data.json, using demo data:', e);
        sourceRef.current = 'demo';
        setTenants(DEMO_TENANTS);
        setGroups(DEMO_GROUPS);
        setDataSource('demo');
      }
    };

    // ---- API client helpers (defined inside the effect so they
    //      close over setApiNotification for the 429 toast). ----

    // fetchTenantsFromAPI reads every page of the search. Returns
    //   {tenants, overflow, derivationNotice} on success;
    //   {unauthenticated, leftForSignIn} on a 401;
    //   {failed: true, status} when the API answered with another error;
    //   null when it could not be reached at all (network / no API here).
    // The first load reads `failed` and null alike as "no live API here" and
    // falls back to the offline copy; a later search reports them instead.
    async function fetchTenantsFromAPI() {
      // PR-2b: server-side `q` param lets the caller (orchestrator)
      // delegate free-text search to the API instead of doing
      // client-side substring scan. Empty q is omitted (cleaner URL +
      // matches C-1's TrimSpace handling).
      const apiTenants = {};
      let shown = 0;
      let totalMatched = null;
      let derivationNotice = null;
      let offset = 0;
      // Every page, following next_offset. The guard stops a server whose
      // next_offset does not advance from looping the page forever.
      for (let page = 0; page < MAX_SEARCH_PAGES; page++) {
        const params = new URLSearchParams({ page_size: String(SEARCH_PAGE_SIZE) });
        if (q) params.set('q', q);
        if (offset > 0) params.set('offset', String(offset));
        const url = '/api/v1/tenants/search?' + params.toString();
        let resp;
        try {
          resp = await fetchWithRateLimitRetry(url);
        } catch (e) {
          return null; // network error / aborted / total failure
        }
        if (resp && resp.status === 401) {
          // ADR-027 §5: oauth2-proxy answers /api/ without a session with
          // 401 (--api-route); apiFetch has sent the browser to sign in.
          return { unauthenticated: true, leftForSignIn: leftForSignIn(resp) };
        }
        if (!resp || !resp.ok) {
          // Other 4xx / 5xx (403/404 — no access, or no API on this host).
          return { failed: true, status: resp ? resp.status : null };
        }
        let body;
        try {
          body = await resp.json();
        } catch (e) {
          return { failed: true, status: resp.status };
        }
        const items = Array.isArray(body.items) ? body.items : [];
        for (const summary of items) addSummary(apiTenants, summary);
        shown += items.length;
        if (typeof body.total_matched === 'number') totalMatched = body.total_matched;
        if (page === 0) derivationNotice = derivationNoticeFromSearch(body);
        const next = body.next_offset;
        if (typeof next !== 'number' || next <= offset) break;
        offset = next;
      }
      // Only when the pages stopped short of the matched set (the guard
      // above) is anything missing.
      const overflow = (totalMatched !== null && totalMatched > shown)
        ? { totalMatched, shown }
        : null;
      return { tenants: apiTenants, overflow, derivationNotice };
    }

    // addSummary coerces one TenantSummary (id + metadata only) into the
    // rich shape the render path expects, defaulting fields the API doesn't
    // surface. routing_channel / metric_count / etc. are docs-time
    // decorations from platform-data.json — empty in the live API path.
    function addSummary(apiTenants, summary) {
      apiTenants[summary.id] = {
        environment: summary.environment || 'unknown',
        region: summary.region || '',
        tier: summary.tier || '',
        domain: summary.domain || '',
        expected_exporters: summary.expected_exporters || [],
        owner: summary.owner || '',
        routing_channel: '',
        // operational_mode is the UI's mode column. #1988: read from
        // config_derived (derived with the exporter's own load,
        // 「依設定推算」), never from the raw silent_mode /
        // maintenance file values — `disable` is non-empty.
        operational_mode: operationalModeFromSummary(summary),
        operational_mode_source: 'config',
        metric_count: 0,
        tags: summary.tags || [],
        groups: summary.groups || [],
        // #2068: a DEGRADED row (#1680) carries only id + config_error;
        // the defaults above are then placeholders, not its metadata.
        // Carried through so the card can say the file is unusable.
        config_error: summary.config_error || '',
      };
    }

    // fetchWithRateLimitRetry handles 429 by parsing Retry-After
    // (seconds) and retrying ONCE. Surface a toast so the user
    // knows a retry is happening rather than thinking the page
    // hung. A second 429 falls through to the caller (which
    // returns null → static fallback path).
    async function fetchWithRateLimitRetry(url) {
      let resp = await apiFetch(url, { signal });
      if (resp.status !== 429) return resp;

      const retryAfterRaw = resp.headers.get('Retry-After');
      const retrySec = parseRetryAfterSeconds(retryAfterRaw);
      if (retrySec === null) return resp; // malformed Retry-After → don't retry

      // Cap the wait so a hostile server can't hang the page.
      const waitMs = Math.min(retrySec, 30) * 1000;
      setApiNotification({
        type: 'warning',
        message: t(
          `達到 API 速率上限，將於 ${Math.ceil(waitMs / 1000)} 秒後重試…`,
          `API rate limit hit, retrying in ${Math.ceil(waitMs / 1000)}s…`
        ),
      });
      // The toast is cleared however the wait ends — retried, failed, or
      // aborted by a newer search — or it would stay up with no timer.
      try {
        await new Promise(r => setTimeout(r, waitMs));
        if (signal.aborted) throw new DOMException('aborted', 'AbortError');
        // Single retry — if this 429s too, return that response and
        // the caller falls through to static-data path.
        return await apiFetch(url, { signal });
      } finally {
        setApiNotification(null);
      }
    }

    // parseRetryAfterSeconds accepts the integer-seconds form
    // (RFC 7231) — the HTTP-date form is rare for rate limits and
    // not worth implementing in v1. Returns null when malformed.
    function parseRetryAfterSeconds(raw) {
      if (!raw) return null;
      const n = parseInt(raw.trim(), 10);
      if (Number.isNaN(n) || n < 0) return null;
      return n;
    }

    // loadGroupsBestEffort seeds `groups` in API mode. Priority:
    //   1. live API GET /api/v1/groups (ListGroups) — so a group
    //      created via PUT survives a refresh (closes the
    //      read/write asymmetry: groups were WRITTEN to the API but
    //      previously READ only from the static path, so a created
    //      group vanished on reload in live mode).
    //   2. platform-data.json's custom_groups block.
    //   3. none — live tenants are never shown with demo groups (#3306).
    // Falls through on any failure so the static docs-site path
    // (no backend) still works.
    async function loadGroupsBestEffort() {
      // ---- 1: live API ----
      // A reachable backend returns its real group set — including an
      // empty {} when it has zero groups (or RBAC-filtered to zero),
      // which is truthy, so we intentionally show NO groups rather than
      // falling through to demo (a live empty backend must not fake demo
      // groups). Only null (network error / no backend / non-array body)
      // falls through to the static path below.
      const apiGroups = await fetchGroupsFromAPI();
      if (signal.aborted) return;
      if (apiGroups && apiGroups.unauthenticated) {
        // The session ended between the tenant search and this call:
        // apiFetch has sent the browser to sign in; never fill in groups
        // from the offline copy (#3306).
        setGroups({});
        return;
      }
      if (apiGroups) {
        setGroups(apiGroups);
        return;
      }
      // ---- 2 + 3: static platform-data.json, else none ----
      try {
        const resp = await fetchPageData('platform-data.json');
        const data = resp.ok ? await resp.json() : null;
        if (signal.aborted) return;
        setGroups(data?.custom_groups || {});
      } catch (_e) {
        if (!signal.aborted) setGroups({});
      }
    }

    // fetchGroupsFromAPI reads GET /api/v1/groups (ListGroups). The
    // endpoint returns a JSON ARRAY of GroupResponse
    // ({id,label,description,filters,members}); the orchestrator's
    // `groups` state is a keyed-by-id object ({[id]:{label,...}}), so
    // coerce array → map here. Returns null on any failure (404 /
    // network / non-array body) so the caller falls back to the
    // static path — same silent-fallthrough idiom as
    // fetchTenantsFromAPI (a static docs site with no backend must
    // NOT surface a console-error or empty group list).
    async function fetchGroupsFromAPI() {
      let resp;
      try {
        resp = await apiFetch('/api/v1/groups', { signal });
      } catch (_e) {
        return null; // network error / no backend
      }
      if (resp && resp.status === 401) return { unauthenticated: true };
      if (!resp || !resp.ok) return null;
      let body;
      try {
        body = await resp.json();
      } catch (_e) {
        return null;
      }
      if (!Array.isArray(body)) return null;
      const keyed = {};
      for (const g of body) {
        if (!g || !g.id) continue;
        keyed[g.id] = {
          label: g.label || g.id,
          description: g.description || '',
          members: Array.isArray(g.members) ? g.members : [],
          // Preserve filters if present (ADR-010); the current UI
          // doesn't consume them but round-tripping avoids silently
          // dropping server state on a later create/delete merge.
          ...(g.filters ? { filters: g.filters } : {}),
        };
      }
      return keyed;
    }

    if (sourceRef.current === null) {
      // First load (or one whose first attempt was aborted): the fallback chain.
      loadData().finally(() => { if (!signal.aborted) setLoading(false); });
    } else if (sourceRef.current === 'api') {
      // PR-2b: re-query when `q` changes (debounced upstream).
      searchAgain();
    }
    // Over the offline / demo copy there is nothing to re-read: the
    // orchestrator's client-side filter applies `q`.
    return () => controller.abort();
  }, [q]);

  return {
    tenants, setTenants,
    groups, setGroups,
    loading,
    searchOverflow,
    derivationNotice,
    dataSource,
    searchError,
  };
}

export { useTenantData };
