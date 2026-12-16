---
title: "Portal Shared Module"
version: v2.9.0
lang: en
---

import React, { useState, useMemo, useEffect, useRef } from 'react';

const t = window.__t || ((zh, en) => en);

/* ── Shared UI components for the Self-Service Portal tabs ──────────
 *
 * Pre-PR-portal-3 (#205) this file owned the canonical Rule Pack
 * catalog, validation constants, routing profiles, YAML parser, and
 * alert simulation engine inline; those now live as ESM modules under
 * _common/data/, _common/validation/, _common/sim/ and are imported
 * directly by the consumers (dev-rules §S6). The intermediate
 * `window.__portalShared` re-bundle (PR-portal-9) was removed: it was
 * never imported by the bundle's module graph, so the producer never
 * ran and the tabs' module-scope destructure crashed the whole tool
 * at load time.
 *
 * What remains: the 2 React UI components (MetricAutocomplete +
 * RulePackSelector), kept here because they are alert-builder-tab UI
 * only, not generic enough to live in _common/components/.
 * ──────────────────────────────────────────────────────────────────── */

import {
  RULE_PACK_DATA,
  CATEGORY_LABELS,
  getPackThresholds,
} from './_common/data/rule-packs.js';

/* ── Metric key autocomplete dropdown ── */
/* Kept inline: alert-builder-tab UI only, not generic enough for
 * _common/components/. */
function MetricAutocomplete({ allMetrics, onInsert }) {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  const filtered = useMemo(() => {
    if (!query) return allMetrics.slice(0, 15);
    const q = query.toLowerCase();
    return allMetrics.filter(m =>
      m.key.toLowerCase().includes(q) || m.label.toLowerCase().includes(q)
    ).slice(0, 15);
  }, [query, allMetrics]);

  useEffect(() => {
    const handler = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  return (
    <div ref={ref} className="relative">
      <div className="flex gap-2 items-center">
        <input
          type="text"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          placeholder={t('搜尋 metric key...', 'Search metric key...')}
          className="flex-1 text-sm px-3 py-1.5 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)] text-[color:var(--da-color-fg)] focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)] focus:border-[color:var(--da-color-accent)]"
        />
      </div>
      {open && filtered.length > 0 && (
        <div className="absolute z-10 w-full mt-1 bg-[color:var(--da-color-surface)] border rounded-lg shadow-lg max-h-48 overflow-y-auto">
          {filtered.map((m, i) => (
            <button
              key={i}
              onClick={() => { onInsert(m); setQuery(''); setOpen(false); }}
              className="w-full text-left px-3 py-2 hover:bg-[color:var(--da-color-accent-soft)] text-sm border-b border-[color:var(--da-color-surface-border)] last:border-0"
            >
              <code className="font-mono text-[color:var(--da-color-info-text)]">{m.key}</code>
              <span className="ml-2 text-[color:var(--da-color-muted)] text-xs">{m.label}</span>
              {m.desc && <span className="ml-1 text-[color:var(--da-color-muted)] text-xs">— {m.desc}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/* ── Rule Pack multi-select ── */
/* Kept inline alongside MetricAutocomplete — same alert-builder-tab
 * scope; closure over RULE_PACK_DATA + CATEGORY_LABELS imported
 * above. */
function RulePackSelector({ selected, onChange }) {
  const grouped = useMemo(() => {
    const groups = {};
    for (const [id, pack] of Object.entries(RULE_PACK_DATA)) {
      const cat = pack.category || 'other';
      if (!groups[cat]) groups[cat] = [];
      groups[cat].push({ id, ...pack });
    }
    return groups;
  }, []);

  const toggle = (id) => {
    if (RULE_PACK_DATA[id]?.required) return;
    const next = selected.includes(id)
      ? selected.filter(x => x !== id)
      : [...selected, id];
    onChange(next);
  };

  return (
    <div className="space-y-2">
      {Object.entries(grouped).map(([cat, packs]) => (
        <div key={cat}>
          <div className="text-xs font-medium text-[color:var(--da-color-muted)] uppercase tracking-wide mb-1">
            {CATEGORY_LABELS[cat] ? CATEGORY_LABELS[cat]() : cat}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {packs.map(p => {
              const isSelected = selected.includes(p.id);
              const isRequired = p.required;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => toggle(p.id)}
                  disabled={isRequired}
                  aria-pressed={isSelected}
                  className={`text-xs px-2.5 py-1 rounded-full border transition-colors ${
                    isRequired
                      ? 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] border-[color:var(--da-color-surface-border)] cursor-not-allowed'
                      : isSelected
                        ? 'bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-info-text)] border-[color:var(--da-color-info)] hover:bg-[color:var(--da-color-accent-soft)]'
                        : 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-muted)] border-[color:var(--da-color-surface-border)] hover:bg-[color:var(--da-color-surface-hover)]'
                  }`}
                  title={isRequired ? t('必選（自動啟用）', 'Required (auto-enabled)') : ''}
                >
                  {isSelected && !isRequired && <span className="mr-1">&#10003;</span>}
                  {isRequired && <span className="mr-1">&#128274;</span>}
                  {p.label}
                  {(() => {
                    // every threshold key of the pack, platform value or
                    // declared (#4195: most have no platform value)
                    const n = Object.keys(getPackThresholds(p.id)).length;
                    return n > 0 && <span className="ml-1 text-[color:var(--da-color-muted)]">({n})</span>;
                  })()}
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

// <!-- jsx-loader-compat: ignore -->
export { MetricAutocomplete, RulePackSelector };
