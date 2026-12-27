---
title: "Interactive Glossary"
version: v2.9.0
lang: en
---

import React, { useState } from 'react';
// PR-portal-8: shared empty-state replaces inline "No terms" div.
// TRK-230f: ESM import — esbuild bundles it natively (TD-030z retired the jsx-loader transform).
import { EmptyState } from './_common/components/EmptyState.jsx';
// Generated from docs/glossary{,.en}.md by generate_portal_reference.py: the
// documentation page is the one place a term is written.
import GLOSSARY_DATA from './_common/data/glossary.json';

const t = window.__t || ((zh, en) => en);

const LANG = window.__DA_LANG === 'zh' ? 'zh' : 'en';
const TERMS = GLOSSARY_DATA.terms;
const CATEGORIES = Object.keys(GLOSSARY_DATA.categories);
const categoryLabel = (key) => GLOSSARY_DATA.categories[key][LANG];
const TITLE_OF = Object.fromEntries(TERMS.map(g => [g.term, g.title[LANG]]));

// The Markdown a definition uses: `code`, **bold** and [text](url).
function Inline({ text }) {
  return text.split(/(`[^`]+`|\*\*.+?\*\*|\[(?:[^\]]+)\]\([^)]+\))/).map((part, i) => {
    const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(part);
    if (link) {
      return (
        <a key={i} href={link[2]} target="_blank" rel="noopener noreferrer"
           className="text-[color:var(--da-color-accent)] underline"><Inline text={link[1]} /></a>
      );
    }
    if (part.startsWith('**') && part.length > 4) return <strong key={i}><Inline text={part.slice(2, -2)} /></strong>;
    if (part.startsWith('`') && part.length > 2) return <code key={i} className="font-mono text-xs">{part.slice(1, -1)}</code>;
    return part;
  });
}

export default function GlossaryPage() {
  const [search, setSearch] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('all');
  const [expanded, setExpanded] = useState(new Set());

  const toggle = (term) => {
    setExpanded(prev => {
      const next = new Set(prev);
      if (next.has(term)) next.delete(term); else next.add(term);
      return next;
    });
  };

  const filtered = TERMS.filter(g => {
    const q = search.toLowerCase();
    if (q && !`${g.title.zh}\n${g.title.en}\n${g.def[LANG]}`.toLowerCase().includes(q)) return false;
    if (selectedCategory !== 'all' && g.category !== selectedCategory) return false;
    return true;
  });

  return (
    <div className="min-h-screen bg-[color:var(--da-color-bg)] p-8">
      <div className="max-w-4xl mx-auto">
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('互動式術語表', 'Interactive Glossary')}</h1>
          <p className="text-[color:var(--da-color-muted)]">{t(`${TERMS.length} 個平台術語，可搜尋、可篩選`, `${TERMS.length} platform terms — searchable and filterable`)}</p>
        </div>

        <div className="flex flex-col sm:flex-row gap-3 mb-6">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t('搜尋術語...', 'Search terms...')}
            aria-label={t('搜尋術語', 'Search terms')}
            className="flex-1 px-4 py-2 rounded-lg border border-[color:var(--da-color-surface-border)] text-sm text-[color:var(--da-color-fg)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)] bg-[color:var(--da-color-surface)]"
          />
          <select
            value={selectedCategory}
            onChange={(e) => setSelectedCategory(e.target.value)}
            aria-label={t('依分類篩選', 'Filter by category')}
            className="px-3 py-2 rounded-lg border border-[color:var(--da-color-surface-border)] text-sm text-[color:var(--da-color-fg)] bg-[color:var(--da-color-surface)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]"
          >
            <option value="all">{t('所有分類', 'All Categories')}</option>
            {CATEGORIES.map(c => <option key={c} value={c}>{categoryLabel(c)}</option>)}
          </select>
        </div>

        <div className="text-xs text-[color:var(--da-color-muted)] mb-4">{filtered.length} / {TERMS.length} {t('術語', 'terms')}</div>

        <div className="space-y-2">
          {filtered.map(g => (
            <div key={g.term} className="bg-[color:var(--da-color-surface)] rounded-xl border border-[color:var(--da-color-surface-border)] overflow-hidden">
              <button
                onClick={() => toggle(g.term)}
                aria-expanded={expanded.has(g.term)}
                className="w-full text-left p-4 flex items-center justify-between hover:bg-[color:var(--da-color-surface-hover)] transition-colors"
              >
                <div className="flex items-center gap-3">
                  <span className="text-xs font-medium px-2 py-0.5 rounded bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-tag-fg)]">{categoryLabel(g.category)}</span>
                  <span className="font-semibold text-[color:var(--da-color-fg)]">{g.title[LANG]}</span>
                </div>
                <span className="text-[color:var(--da-color-muted)] text-sm">{expanded.has(g.term) ? '▲' : '▼'}</span>
              </button>
              {expanded.has(g.term) && (
                <div className="px-4 pb-4 border-t border-[color:var(--da-color-surface-border)] pt-3">
                  <p className="text-sm text-[color:var(--da-color-fg)] leading-relaxed mb-3"><Inline text={g.def[LANG]} /></p>
                  {g.related.length > 0 && (
                    <div className="mb-3">
                      <span className="text-xs font-semibold text-[color:var(--da-color-muted)]">{t('相關', 'Related')}: </span>
                      {g.related.map(r => (
                        <button
                          key={r}
                          onClick={() => { setSearch(TITLE_OF[r]); setSelectedCategory('all'); }}
                          className="text-xs text-[color:var(--da-color-accent)] hover:underline mr-2"
                        >{TITLE_OF[r]}</button>
                      ))}
                    </div>
                  )}
                  {g.tool && (
                    <a
                      href={`../assets/jsx-loader.html?component=${g.tool}`}
                      className="inline-block text-xs px-3 py-1.5 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded-lg hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
                    >
                      {t('試試看 →', 'Try it →')}
                    </a>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>

        {filtered.length === 0 && (
          <EmptyState
            icon="📖"
            title={t('沒有符合的術語', 'No terms match your search.')}
          />
        )}
      </div>
    </div>
  );
}
