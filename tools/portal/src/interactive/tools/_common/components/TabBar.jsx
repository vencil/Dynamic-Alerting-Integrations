import React, { useState, useCallback } from 'react';

/**
 * TabBar / TabPanel / useTabParam — the tab strip of a tool that holds more
 * than one view (capacity-planner, roi-calculator, health-dashboard).
 *
 * The active tab lives in the URL as `?tab=<id>` (the default tab is left out),
 * so a link can open a given tab — jsx-loader's TOOL_ALIASES sends an old,
 * merged tool's key to its replacement with the tab that now holds it. An id
 * the tool does not have falls back to the default.
 *
 * WAI-ARIA tabs pattern: role tablist / tab / tabpanel, aria-selected,
 * roving tabIndex, Left/Right/Home/End move between tabs.
 */

function readTab(ids, fallback) {
  try {
    const v = new URLSearchParams(window.location.search).get('tab');
    return ids.includes(v) ? v : fallback;
  } catch (_e) {
    return fallback;
  }
}

function useTabParam(ids, fallback) {
  const [tab, setTab] = useState(() => readTab(ids, fallback));
  const select = useCallback((id) => {
    setTab(id);
    try {
      const url = new URL(window.location.href);
      if (id === fallback) url.searchParams.delete('tab');
      else url.searchParams.set('tab', id);
      window.history.replaceState(null, '', url.toString());
    } catch (_e) {
      // No history API (some test environments): the state change stands.
    }
  }, [fallback]);
  return [tab, select];
}

function TabBar({ tabs, active, onSelect, label }) {
  const onKeyDown = (e) => {
    const i = tabs.findIndex((tab) => tab.id === active);
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const target = tabs[(next + tabs.length) % tabs.length];
    onSelect(target.id);
    const el = document.getElementById(`tab-${target.id}`);
    if (el) el.focus();
  };
  return (
    <div role="tablist" aria-label={label} onKeyDown={onKeyDown}
      className="flex gap-1 border-b border-[color:var(--da-color-surface-border)] mb-6">
      {tabs.map((tab) => {
        const selected = tab.id === active;
        return (
          <button key={tab.id} id={`tab-${tab.id}`} type="button" role="tab"
            aria-selected={selected} aria-controls={`tabpanel-${tab.id}`} tabIndex={selected ? 0 : -1}
            onClick={() => onSelect(tab.id)}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--da-color-focus-ring)] ${
              selected
                ? 'border-[color:var(--da-color-accent)] text-[color:var(--da-color-accent)]'
                : 'border-transparent text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)]'
            }`}>
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}

function TabPanel({ id, children }) {
  return (
    <div role="tabpanel" id={`tabpanel-${id}`} aria-labelledby={`tab-${id}`}>
      {children}
    </div>
  );
}

export { TabBar, TabPanel, useTabParam };
