---
title: "Tenant Manager — useTenantFilters"
purpose: |
  Every filter of the tenant list in one reducer, and in the URL, so a
  link or a reload shows the same list. Keys are the saved-view filter
  names (`q`, `environment`, `tier`, `operational_mode`, `domain`,
  `expected_exporters`) plus `group`, the group picked in the sidebar.

  The URL is read once, on mount, and written with history.replaceState
  (no history entry per keystroke). `q` reaches the URL — and the API, as
  `debouncedQ` — 300 ms after typing stops; the others at once.
  Back / forward does not rewrite the filters on this page.
---

import { useCallback, useEffect, useMemo, useReducer } from 'react';
import { useDebouncedValue } from '../../_common/hooks/useDebouncedValue.js';

// The saved-view keys (SavedViewsPanel's currentFilters / applySavedView).
const VIEW_KEYS = ['q', 'environment', 'tier', 'operational_mode', 'domain', 'expected_exporters'];
const FILTER_KEYS = [...VIEW_KEYS, 'group'];
const Q_DEBOUNCE_MS = 300;

function emptyFilters() {
  return Object.fromEntries(FILTER_KEYS.map((k) => [k, '']));
}

function readURL() {
  const params = new URLSearchParams(window.location.search);
  const out = emptyFilters();
  for (const k of FILTER_KEYS) out[k] = params.get(k) || '';
  return out;
}

function writeURL(filters) {
  const params = new URLSearchParams(window.location.search);
  for (const k of FILTER_KEYS) {
    if (filters[k]) params.set(k, filters[k]);
    else params.delete(k);
  }
  const qs = params.toString();
  const next = window.location.pathname + (qs ? '?' + qs : '') + window.location.hash;
  if (next !== window.location.pathname + window.location.search + window.location.hash) {
    window.history.replaceState(window.history.state, '', next);
  }
}

function filtersReducer(state, action) {
  switch (action.type) {
    case 'set': {
      if (!FILTER_KEYS.includes(action.key)) return state;
      // A function is an updater of the current value (as with useState).
      const value = typeof action.value === 'function' ? action.value(state[action.key]) : action.value;
      const v = value == null ? '' : String(value);
      return state[action.key] === v ? state : { ...state, [action.key]: v };
    }
    case 'applyView': {
      // A view's map holds only the keys it sets: the rest are cleared.
      // The sidebar's group is not part of a view and stays.
      const f = action.filters || {};
      const next = { ...state };
      for (const k of VIEW_KEYS) next[k] = typeof f[k] === 'string' ? f[k] : '';
      return next;
    }
    case 'clearFilters': {
      const next = { ...state };
      for (const k of VIEW_KEYS) next[k] = '';
      return next;
    }
    default:
      return state;
  }
}

function useTenantFilters() {
  const [filters, dispatch] = useReducer(filtersReducer, undefined, readURL);
  const debouncedQ = useDebouncedValue(filters.q, Q_DEBOUNCE_MS);

  useEffect(() => {
    writeURL({ ...filters, q: debouncedQ });
  }, [filters, debouncedQ]);

  const setFilter = useCallback((key, value) => dispatch({ type: 'set', key, value }), []);
  const applyView = useCallback((viewFilters) => dispatch({ type: 'applyView', filters: viewFilters }), []);
  const clearFilters = useCallback(() => dispatch({ type: 'clearFilters' }), []);

  // The map a saved view stores (SavedViewsPanel).
  const viewFilters = useMemo(
    () => Object.fromEntries(VIEW_KEYS.map((k) => [k, filters[k]])),
    [filters],
  );

  return { filters, debouncedQ, viewFilters, setFilter, applyView, clearFilters };
}

export { useTenantFilters };
