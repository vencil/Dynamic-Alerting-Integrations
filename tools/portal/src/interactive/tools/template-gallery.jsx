---
title: "Config Template Gallery"
lang: en
---

import React, { useState, useMemo, useEffect } from 'react';
// TRK-232e fix: import the named ESM export. The entry imports
// TemplateGallery directly (not Loading), so the pre-TD-030z global
// lookup returned undefined and React threw #130 on first render.
// That global-registration path is gone entirely (TRK-230z).
import { Loading } from './_common/components/Loading.jsx';
import { fetchPageData } from './_common/api/api-fetch.js';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
import { annotateCounterexamples, RULE_PACK_DATA, REQUIRED_PACKS } from './_common/data/rule-packs.js';
import { SELECTABLE_PACKS } from './_common/data/pack-catalog.js';
import { resolveTemplateData } from './template-gallery/placeholders.js';

const t = window.__t || ((zh, en) => en);

/* ── The selectable Rule Packs (id + label), from the pack catalog ──
 * Every pack a tenant opts into, in pack order, with the catalog's label
 * (pack-catalog.js, read from platform-data or its generated fallback).
 * This used to be a typed 13-pack list here plus a second copy in
 * template-data.json's `packs` (#4989); the required packs are always on
 * and need no template, so they are not in it. */
const ALL_PACKS = SELECTABLE_PACKS;
const REQUIRED_LABELS = REQUIRED_PACKS.map((id) => RULE_PACK_DATA[id]?.label || id);

/* Convert bilingual JSON object { zh, en } to localized string */
function tText(obj) {
  if (!obj) return '';
  if (typeof obj === 'string') return obj;
  return t(obj.zh || '', obj.en || '');
}

/* Transform raw JSON template into runtime format with t() accessors */
/**
 * ⛔ The caveat is attached HERE, at the data boundary, so `tpl.yaml` is the
 * annotated text everywhere downstream — preview, Copy button, and anything
 * added later. Annotating per use-site is what let the first version diverge:
 * the preview called the annotator and the Copy handler did not have to, so a
 * one-line "simplification" would have shown a reader the caveat and then put
 * a bare threshold on their clipboard. That is worse than never annotating,
 * because the reader believes they checked (blind review, #1344).
 */
function hydrateTemplate(raw) {
  return {
    ...raw,
    yaml: annotateCounterexamples(raw.yaml),
    name: () => tText(raw.name),
    desc: () => tText(raw.desc),
  };
}

/* ── Pack badge colors ──
 * One colour per pack *category* (the dependency graph's node palette), so a
 * new pack gets its colour from platform-data and both themes are covered. */
const CATEGORY_COLORS = {
  database: 'bg-[color:var(--da-color-dep-database-light)] text-[color:var(--da-color-dep-database-text)]',
  messaging: 'bg-[color:var(--da-color-dep-middleware-light)] text-[color:var(--da-color-dep-middleware-text)]',
  runtime: 'bg-[color:var(--da-color-dep-runtime-light)] text-[color:var(--da-color-dep-runtime-text)]',
  webserver: 'bg-[color:var(--da-color-dep-custom-light)] text-[color:var(--da-color-dep-custom-text)]',
  infrastructure: 'bg-[color:var(--da-color-dep-infra-light)] text-[color:var(--da-color-dep-infra-text)]',
};

const PackBadge = ({ id, allPacks }) => {
  const pack = allPacks.find(p => p.id === id);
  if (!pack) return null;
  return (
    <span className={`inline-block px-2 py-0.5 text-xs font-medium rounded ${CATEGORY_COLORS[pack.category] || CATEGORY_COLORS.webserver}`}>
      {pack.label}
    </span>
  );
};

export default function TemplateGallery() {
  const [selected, setSelected] = useState(null);
  const { copiedKey, copy } = useCopyToClipboard();
  const [filter, setFilter] = useState('');
  const [packFilter, setPackFilter] = useState(null);
  const [viewMode, setViewMode] = useState('scenarios'); // 'scenarios' | 'quickstart' | 'all'
  const [templateData, setTemplateData] = useState(null);
  const [loadError, setLoadError] = useState(null);

  /* ── Load template data from external JSON ── */
  useEffect(() => {
    fetchPageData('template-data.json')
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      // Placeholders ({{expires:+24h}}) are resolved HERE, once, before any
      // preview or copy can see the data (#2033). A bad placeholder throws
      // into the catch below, so the gallery shows an error instead of
      // handing a reader the raw token.
      .then(data => setTemplateData(resolveTemplateData(data, new Date())))
      .catch(err => {
        console.error('[TemplateGallery] Failed to load template-data.json:', err);
        setLoadError(err.message);
      });
  }, []);

  /* Derive TEMPLATES from loaded data (the pack list is the catalog's) */
  const TEMPLATES = useMemo(() => {
    if (!templateData || !templateData.templates) return [];
    return templateData.templates.map(hydrateTemplate);
  }, [templateData]);

  const filtered = useMemo(() => {
    return TEMPLATES.filter(tpl => {
      // View mode filter — use category field from JSON
      if (viewMode === 'scenarios' && tpl.category !== 'scenario') return false;
      if (viewMode === 'quickstart' && tpl.category !== 'quickstart') return false;

      // Pack filter
      if (packFilter && !tpl.packs.includes(packFilter)) return false;

      // Text search
      if (!filter) return true;
      const q = filter.toLowerCase();
      return tpl.name().toLowerCase().includes(q) ||
             tpl.desc().toLowerCase().includes(q) ||
             tpl.packs.some(p => p.toLowerCase().includes(q));
    });
  }, [filter, packFilter, viewMode, TEMPLATES]);

  const copyYaml = (tpl) => copy(tpl.yaml, tpl.id);

  // Coverage stats
  const coveredPacks = useMemo(() => {
    const set = new Set();
    TEMPLATES.forEach(tpl => tpl.packs.forEach(p => set.add(p)));
    return set;
  }, [TEMPLATES]);

  /* ── Loading state ── PR-portal-8: shared <Loading> swap. */
  if (!templateData && !loadError) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8 flex items-center justify-center">
        <Loading message={t('載入模板資料...', 'Loading template data...')} />
      </div>
    );
  }

  /* ── Error state ── */
  if (loadError && TEMPLATES.length === 0) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8 flex items-center justify-center">
        <div className="text-center bg-[color:var(--da-color-error-soft)] border border-[color:var(--da-color-error)] rounded-xl p-6 max-w-md">
          <p className="text-[color:var(--da-color-error-text)] font-medium mb-2">{t('載入失敗', 'Failed to Load')}</p>
          <p className="text-[color:var(--da-color-error-text)] text-sm">{t('無法載入 template-data.json', 'Could not load template-data.json')}: {loadError}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-5xl mx-auto">
        <div className="mb-6">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('配置模板庫', 'Config Template Gallery')}</h1>
          <p className="text-[color:var(--da-color-muted)]">
            {t(`${TEMPLATES.length} 個模板覆蓋全部 ${coveredPacks.size} 個 Rule Pack — 場景模板多 Pack 組合，快速入門模板單 Pack 開箱即用`,
               `${TEMPLATES.length} templates covering all ${coveredPacks.size} Rule Packs — scenario templates combine multiple packs, quick-start templates for single-pack setup`)}
          </p>
        </div>

        {/* View mode toggle */}
        <div className="flex gap-1 bg-[color:var(--da-color-card-bg)] p-1 rounded-lg border border-[color:var(--da-color-surface-border)] mb-4">
          {[
            { id: 'all', label: () => t('全部', 'All') },
            { id: 'scenarios', label: () => t('場景模板', 'Scenarios') },
            { id: 'quickstart', label: () => t('快速入門', 'Quick Start') },
          ].map(mode => (
            <button
              key={mode.id}
              onClick={() => setViewMode(mode.id)}
              className={`flex-1 px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${
                viewMode === mode.id ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)]' : 'text-[color:var(--da-color-muted)] hover:bg-[color:var(--da-color-surface-hover)]'
              }`}
            >
              {mode.label()}
            </button>
          ))}
        </div>

        {/* Pack filter chips */}
        <div className="flex flex-wrap gap-1.5 mb-4">
          <button
            onClick={() => setPackFilter(null)}
            className={`text-xs px-2.5 py-1 rounded-full border transition-colors ${
              !packFilter ? 'bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-info-text)] border-[color:var(--da-color-accent-border-soft)]' : 'bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-muted)] border-[color:var(--da-color-surface-border)] hover:bg-[color:var(--da-color-surface-hover)]'
            }`}
          >
            {t('全部 Pack', 'All Packs')}
          </button>
          {ALL_PACKS.map(p => (
            <button
              key={p.id}
              onClick={() => setPackFilter(packFilter === p.id ? null : p.id)}
              className={`text-xs px-2.5 py-1 rounded-full border transition-colors ${
                packFilter === p.id
                  ? (CATEGORY_COLORS[p.category] || CATEGORY_COLORS.webserver) + ' border-current'
                  : 'bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-muted)] border-[color:var(--da-color-surface-border)] hover:bg-[color:var(--da-color-surface-hover)]'
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>

        <input
          type="text"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder={t('搜尋模板或技術棧...', 'Search templates or stack...')}
          className="w-full px-4 py-3 rounded-xl border border-[color:var(--da-color-surface-border)] text-sm focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)] mb-6 bg-[color:var(--da-color-card-bg)]"
        />

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {filtered.map(tpl => (
            <div
              key={tpl.id}
              className={`bg-[color:var(--da-color-card-bg)] rounded-xl border transition-all hover:shadow-md cursor-pointer ${
                selected === tpl.id ? 'border-[color:var(--da-color-accent)] shadow-md' : 'border-[color:var(--da-color-surface-border)]'
              }`}
              onClick={() => setSelected(selected === tpl.id ? null : tpl.id)}
            >
              <div className="p-5">
                <div className="flex items-start gap-3 mb-3">
                  <span className="text-2xl">{tpl.icon}</span>
                  <div className="flex-1">
                    <h3 className="font-semibold text-[color:var(--da-color-fg)]">{tpl.name()}</h3>
                    <p className="text-xs text-[color:var(--da-color-muted)] mt-1">{tpl.desc()}</p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {tpl.packs.map(p => <PackBadge key={p} id={p} allPacks={ALL_PACKS} />)}
                </div>
              </div>
              {selected === tpl.id && (
                <div className="border-t border-[color:var(--da-color-surface-border)] p-5">
                  <pre tabIndex={0} role="region" aria-label={t('範本 YAML', 'Template YAML')} className="bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-fg)] p-4 rounded-lg text-xs overflow-x-auto font-mono max-h-56 overflow-y-auto mb-3">
                    {tpl.yaml}
                  </pre>
                  <div className="flex gap-2">
                    <button
                      onClick={(e) => { e.stopPropagation(); copyYaml(tpl); }}
                      className={`flex-1 px-3 py-2 rounded-lg text-xs font-medium transition-colors ${
                        copiedKey === tpl.id
                          ? 'bg-[color:var(--da-color-success)] text-[color:var(--da-color-accent-fg)]'
                          : 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-fg)] hover:bg-[color:var(--da-color-accent-soft)]'
                      }`}
                    >
                      {copiedKey === tpl.id ? <><span aria-hidden="true">✓</span> {t('已複製', 'Copied')}</> : t('複製 YAML', 'Copy YAML')}
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>

        {filtered.length === 0 && (
          <div className="text-center text-[color:var(--da-color-muted)] py-12">
            {t('沒有符合的模板', 'No templates match your search.')}
          </div>
        )}

        {/* Coverage summary */}
        <div className="mt-8 p-4 bg-[color:var(--da-color-card-bg)] rounded-xl border border-[color:var(--da-color-surface-border)]">
          <h4 className="text-sm font-medium text-[color:var(--da-color-fg)] mb-2">
            {t('Rule Pack 覆蓋率', 'Rule Pack Coverage')}
          </h4>
          <div className="flex flex-wrap gap-1.5">
            {ALL_PACKS.map(p => (
              <span
                key={p.id}
                className={`text-xs px-2 py-0.5 rounded ${
                  coveredPacks.has(p.id) ? (CATEGORY_COLORS[p.category] || CATEGORY_COLORS.webserver) : 'bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-tag-fg)]'
                }`}
              >
                {coveredPacks.has(p.id) ? <span aria-hidden="true">✓</span> : <span aria-hidden="true">✗</span>} {p.label}
              </span>
            ))}
          </div>
          <div className="mt-2 text-xs text-[color:var(--da-color-muted)]">
            {t(`${coveredPacks.size} / ${ALL_PACKS.length} selectable Rule Packs 有模板（${REQUIRED_LABELS.join('、')} 自動啟用，無需 tenant 配置）`,
               `${coveredPacks.size} / ${ALL_PACKS.length} selectable Rule Packs have templates (${REQUIRED_LABELS.join(', ')} are auto-enabled, no tenant config needed)`)}
          </div>
        </div>
      </div>
    </div>
  );
}
