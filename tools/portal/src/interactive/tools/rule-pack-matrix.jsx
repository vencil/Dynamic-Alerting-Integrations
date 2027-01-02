---
title: "Rule Pack Comparison Matrix"
lang: en
---

import React, { useState, useMemo } from 'react';
import { RULE_PACK_DATA, PACK_ORDER } from './_common/data/rule-packs.js';

const t = window.__t || ((zh, en) => en);

// Category display name mapping
const CAT_DISPLAY = { database: 'Database', messaging: 'Messaging', runtime: 'Runtime', webserver: 'Web Server', infrastructure: 'Infra' };

// Rule Pack rows from the canonical accessor (canonicalize PR-3). Online this
// resolves to window.__PLATFORM_DATA.rulePacks; offline to the baked-in mirror
// in _common/data/rule-packs.js. Either way the counts come from ONE catalog
// that rule-packs-fallback-drift.test.ts pins to platform-data.json — this file
// used to bake its own table, which had drifted to a v2.7.0 snapshot.
const PACKS = PACK_ORDER
  .filter(key => RULE_PACK_DATA[key])
  .map(key => {
    const p = RULE_PACK_DATA[key];
    return {
      key,
      label: p.label,
      cat: CAT_DISPLAY[p.category] || p.category,
      rec: p.recordingRules,
      alert: p.alertRules,
      exporter: p.exporter,
      metrics: p.metrics || [],
      ...(p.required && { required: true }),
    };
  });

const CATEGORIES = [...new Set(PACKS.map(p => p.cat))];

export default function RulePackMatrix() {
  const [filterCat, setFilterCat] = useState('all');
  const [sortBy, setSortBy] = useState('alert');
  const [search, setSearch] = useState('');

  const filtered = useMemo(() => {
    let result = PACKS;
    if (filterCat !== 'all') result = result.filter(p => p.cat === filterCat);
    if (search) {
      const q = search.toLowerCase();
      result = result.filter(p => p.label.toLowerCase().includes(q) || p.exporter.toLowerCase().includes(q) || p.metrics.some(m => m.includes(q)));
    }
    if (sortBy === 'alert') result = [...result].sort((a, b) => b.alert - a.alert);
    else if (sortBy === 'rec') result = [...result].sort((a, b) => b.rec - a.rec);
    else if (sortBy === 'name') result = [...result].sort((a, b) => a.label.localeCompare(b.label));
    return result;
  }, [filterCat, sortBy, search]);

  const totalRec = filtered.reduce((s, p) => s + p.rec, 0);
  const totalAlert = filtered.reduce((s, p) => s + p.alert, 0);

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-6xl mx-auto">
        <div className="mb-6">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('Rule Pack 比較矩陣', 'Rule Pack Comparison Matrix')}</h1>
          <p className="text-[color:var(--da-color-muted)]">{t(`所有 ${PACKS.length} 個 Rule Pack 並排比較`, `All ${PACKS.length} Rule Packs compared side by side`)}</p>
        </div>

        <div className="flex flex-wrap gap-3 mb-6">
          <input
            type="text" value={search} onChange={(e) => setSearch(e.target.value)}
            placeholder={t('搜尋...', 'Search...')}
            className="px-3 py-2 rounded-lg border border-[color:var(--da-color-surface-border)] text-sm bg-[color:var(--da-color-card-bg)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)]"
          />
          <select value={filterCat} onChange={(e) => setFilterCat(e.target.value)}
            aria-label={t('依分類篩選', 'Filter by category')}
            className="px-3 py-2 rounded-lg border border-[color:var(--da-color-surface-border)] text-sm bg-[color:var(--da-color-card-bg)]">
            <option value="all">{t('所有分類', 'All')}</option>
            {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
          </select>
          <select value={sortBy} onChange={(e) => setSortBy(e.target.value)}
            aria-label={t('排序方式', 'Sort by')}
            className="px-3 py-2 rounded-lg border border-[color:var(--da-color-surface-border)] text-sm bg-[color:var(--da-color-card-bg)]">
            <option value="alert">{t('按告警數排序', 'Sort by Alerts')}</option>
            <option value="rec">{t('按記錄數排序', 'Sort by Recording')}</option>
            <option value="name">{t('按名稱排序', 'Sort by Name')}</option>
          </select>
        </div>

        {/* Summary */}
        <div className="flex gap-4 mb-6">
          <div className="bg-[color:var(--da-color-card-bg)] rounded-lg border border-[color:var(--da-color-surface-border)] px-4 py-2">
            <span className="text-xs text-[color:var(--da-color-muted)]">{t('顯示', 'Showing')}: </span>
            <span className="font-bold text-[color:var(--da-color-accent)]">{filtered.length}</span>
            <span className="text-xs text-[color:var(--da-color-muted)]"> packs</span>
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-lg border border-[color:var(--da-color-surface-border)] px-4 py-2">
            <span className="text-xs text-[color:var(--da-color-muted)]">{t('記錄規則', 'Recording')}: </span>
            <span className="font-bold text-[color:var(--da-color-success)]">{totalRec}</span>
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-lg border border-[color:var(--da-color-surface-border)] px-4 py-2">
            <span className="text-xs text-[color:var(--da-color-muted)]">{t('告警規則', 'Alerts')}: </span>
            <span className="font-bold text-[color:var(--da-color-error-text)]">{totalAlert}</span>
          </div>
        </div>

        {/* Matrix Table */}
        {/* Scrolls sideways on a narrow window, so the keyboard must reach it. */}
        <div tabIndex={0} role="region" aria-label={t('Rule Pack 比較表', 'Rule Pack comparison table')}
          className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-[color:var(--da-color-surface-hover)] border-b border-[color:var(--da-color-surface-border)]">
                <th className="text-left px-4 py-3 font-semibold text-[color:var(--da-color-fg)]">{t('名稱', 'Name')}</th>
                <th className="text-left px-4 py-3 font-semibold text-[color:var(--da-color-fg)]">{t('分類', 'Category')}</th>
                <th className="text-center px-4 py-3 font-semibold text-[color:var(--da-color-fg)]">{t('記錄', 'Rec.')}</th>
                <th className="text-center px-4 py-3 font-semibold text-[color:var(--da-color-fg)]">{t('告警', 'Alert')}</th>
                <th className="text-left px-4 py-3 font-semibold text-[color:var(--da-color-fg)]">Exporter</th>
                <th className="text-left px-4 py-3 font-semibold text-[color:var(--da-color-fg)]">{t('涵蓋指標', 'Metrics Covered')}</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map(p => (
                <tr key={p.key} className={`border-b border-[color:var(--da-color-surface-border)] hover:bg-[color:var(--da-color-bg)] ${p.required ? 'bg-[color:var(--da-color-bg)]' : ''}`}>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-[color:var(--da-color-fg)]">{p.label}</span>
                      {p.required && <span className="text-xs bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-info-text)] px-1.5 py-0.5 rounded font-medium">required</span>}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-xs text-[color:var(--da-color-muted)]">{p.cat}</td>
                  <td className="px-4 py-3 text-center font-mono font-bold text-[color:var(--da-color-success)]">{p.rec}</td>
                  <td className="px-4 py-3 text-center font-mono font-bold text-[color:var(--da-color-error-text)]">{p.alert}</td>
                  <td className="px-4 py-3"><code className="text-xs bg-[color:var(--da-color-surface-hover)] px-2 py-0.5 rounded">{p.exporter}</code></td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1">
                      {p.metrics.map(m => (
                        <span key={m} className="text-xs bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] px-1.5 py-0.5 rounded">{m}</span>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
