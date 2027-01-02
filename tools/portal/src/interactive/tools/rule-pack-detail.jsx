---
title: "Rule Pack Detail Viewer"
lang: en
---

import React, { useState } from 'react';
import { RULE_PACK_DATA, PACK_ORDER, CATEGORY_LABELS } from './_common/data/rule-packs.js';
import { REPO_BASE } from './_common/data/repo-links.js';

const t = window.__t || ((zh, en) => en);

// #3681: this page no longer carries a hand-copied list of recording rules and
// alerts — that copy drifted (missing records, exprs without the maintenance
// clause, wrong counts, four packs absent) and no gate could see it. Every
// number here comes from the generated platform data (RULE_PACK_DATA); the
// rules themselves are read where they are generated: ALERT-REFERENCE (every
// alert, with its trigger and suggested action) and the pack's own YAML.

const PACK_KEYS = [
  ...PACK_ORDER.filter(key => RULE_PACK_DATA[key]),
  ...Object.keys(RULE_PACK_DATA).filter(key => !PACK_ORDER.includes(key)),
];

// Packs ALERT-REFERENCE does not cover: the platform pack's alerts are the
// platform's own, not tenant-facing. Pinned to the generated reference by
// tests/shared/test_portal_rule_pack_detail_links.py, both ways.
const NOT_IN_ALERT_REFERENCE = ['platform'];

function alertReferenceUrl() {
  // The portal's language is window.__DA_LANG (jsx-loader); <html lang> is fixed.
  return `${REPO_BASE}/rule-packs/ALERT-REFERENCE${window.__DA_LANG === 'zh' ? '' : '.en'}.md`;
}

// Read pack from URL hash
function getPackFromHash() {
  try {
    const params = new URLSearchParams(window.location.hash.slice(1));
    return params.get('pack') || null;
  } catch { return null; }
}

function categoryLabel(category) {
  const label = CATEGORY_LABELS[category];
  return label ? label() : category;
}

export default function RulePackDetail() {
  const initialPack = getPackFromHash();
  const [selectedPack, setSelectedPack] = useState(
    initialPack && RULE_PACK_DATA[initialPack] ? initialPack : PACK_KEYS[0]);

  const pack = RULE_PACK_DATA[selectedPack];

  const handlePackChange = (key) => {
    setSelectedPack(key);
    window.history.replaceState(null, '', '#pack=' + key);
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-5xl mx-auto">
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('Rule Pack 詳情', 'Rule Pack Details')}</h1>
          <p className="text-[color:var(--da-color-muted)]">{t('每個 Rule Pack 的規模與規則來源；規則本身請看生成的告警參考與 Rule Pack YAML',
            'Size and sources of each pack; the rules themselves are in the generated alert reference and the pack YAML')}</p>
        </div>

        <div className="flex gap-3 flex-wrap mb-8">
          {PACK_KEYS.map(key => (
            <button
              key={key}
              onClick={() => handlePackChange(key)}
              aria-pressed={selectedPack === key}
              className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
                selectedPack === key
                  ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] shadow-md'
                  : 'bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)]'
              }`}
            >
              {RULE_PACK_DATA[key].label || key}
            </button>
          ))}
        </div>

        {pack && (
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 mb-6">
            <div className="flex items-start justify-between flex-wrap gap-4">
              <div>
                <h2 className="text-2xl font-bold text-[color:var(--da-color-fg)]">{pack.label || selectedPack}</h2>
                <div className="mt-2 text-xs text-[color:var(--da-color-muted)]">
                  {t('分類', 'Category')}: <span className="font-medium">{categoryLabel(pack.category)}</span>
                  {pack.exporter && (<>
                    {' · '}{t('匯出器', 'Exporter')}: <code className="bg-[color:var(--da-color-surface-hover)] px-2 py-0.5 rounded">{pack.exporter}</code>
                  </>)}
                </div>
              </div>
              <div className="flex gap-4 text-center">
                <div className="bg-[color:var(--da-color-info-soft)] px-4 py-2 rounded-lg">
                  <div className="text-xl font-bold text-[color:var(--da-color-info-text)]">{pack.recordingRules ?? '—'}</div>
                  <div className="text-xs text-[color:var(--da-color-muted)]">{t('記錄規則', 'Recording')}</div>
                </div>
                <div className="bg-[color:var(--da-color-error-soft)] px-4 py-2 rounded-lg">
                  <div className="text-xl font-bold text-[color:var(--da-color-error-text)]">{pack.alertRules ?? '—'}</div>
                  <div className="text-xs text-[color:var(--da-color-muted)]">{t('告警規則', 'Alerts')}</div>
                </div>
              </div>
            </div>
            <div className="mt-6 flex flex-wrap gap-3">
              {!NOT_IN_ALERT_REFERENCE.includes(selectedPack) && (
                <a href={alertReferenceUrl()} target="_blank" rel="noopener noreferrer"
                   className="px-4 py-2 rounded-lg text-sm font-medium bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] hover:bg-[color:var(--da-color-accent-hover)]">
                  {t('告警參考（觸發條件與建議操作）', 'Alert reference (triggers and suggested actions)')}
                </a>
              )}
              <a href={`${REPO_BASE}/rule-packs/rule-pack-${selectedPack}.yaml`} target="_blank" rel="noopener noreferrer"
                 className="px-4 py-2 rounded-lg text-sm font-medium bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)]">
                {t('Rule Pack YAML（完整 PromQL）', 'Rule Pack YAML (full PromQL)')}
              </a>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
