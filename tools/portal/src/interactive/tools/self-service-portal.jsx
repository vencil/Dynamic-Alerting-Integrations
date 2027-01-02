---
title: "Tenant Self-Service Portal"
lang: en
---

import React, { useRef } from 'react';
import { YamlValidatorTab } from './YamlValidatorTab.jsx';
import { AlertPreviewTab } from './AlertPreviewTab.jsx';
import { RoutingTraceTab } from './RoutingTraceTab.jsx';
// Each tab gets its own boundary so a bad render in one tab doesn't crash
// the others.
import { ErrorBoundary } from './_common/components/ErrorBoundary.jsx';
import { useURLState } from './_common/hooks/useURLState.js';
import { PACK_ORDER } from './_common/data/rule-packs.js';

const t = window.__t || ((zh, en) => en);

const PACK_COUNT = PACK_ORDER.length;

/* ── Main Portal Component ── */
const TABS = [
  { id: 'validate', label: () => t('YAML 驗證', 'YAML Validation'), icon: '🔍', Component: YamlValidatorTab },
  { id: 'alerts', label: () => t('告警預覽', 'Alert Preview'), icon: '🔔', Component: AlertPreviewTab },
  { id: 'routing', label: () => t('路由追蹤', 'Routing Trace'), icon: '🌐', Component: RoutingTraceTab },
];
const DEFAULT_TAB = 'validate';

// `?tab=<id>` opens that tab (a link can point at Alert Preview or Routing
// Trace); switching tabs rewrites it. An unknown value opens the first tab.
const URL_KEYS = ['tab'];

export default function SelfServicePortal() {
  const { state: urlState, setKey } = useURLState(URL_KEYS);
  const activeTab = TABS.some(tab => tab.id === urlState.tab) ? urlState.tab : DEFAULT_TAB;
  const setActiveTab = (id) => setKey('tab', id);
  const tabRefs = useRef({});

  // WAI-ARIA tabs: Left / Right (and Home / End) move between tabs; only the
  // active tab is in the Tab order.
  const onTabKeyDown = (e) => {
    const i = TABS.findIndex(tab => tab.id === activeTab);
    let next = null;
    if (e.key === 'ArrowRight') next = TABS[(i + 1) % TABS.length];
    else if (e.key === 'ArrowLeft') next = TABS[(i - 1 + TABS.length) % TABS.length];
    else if (e.key === 'Home') next = TABS[0];
    else if (e.key === 'End') next = TABS[TABS.length - 1];
    if (!next) return;
    e.preventDefault();
    setActiveTab(next.id);
    if (tabRefs.current[next.id]) tabRefs.current[next.id].focus();
  };

  return (
    <div className="max-w-4xl mx-auto p-6">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-[color:var(--da-color-fg)]">
          {t('租戶自助入口', 'Tenant Self-Service Portal')}
        </h1>
        <p className="text-[color:var(--da-color-muted)] mt-1">
          {t(`驗證配置、預覽告警、追蹤路由 — 無需 CLI 或部署。支援 ${PACK_COUNT} 個 Rule Pack、四層路由合併 (ADR-104)、Severity Dedup。`,
             `Validate configs, preview alerts, trace routing — no CLI or deployment needed. Supports ${PACK_COUNT} Rule Packs, four-layer routing merge (ADR-104), severity dedup.`)}
        </p>
      </div>

      {/* Tabs */}
      <div
        className="flex gap-1 bg-[color:var(--da-color-surface-hover)] p-1 rounded-lg mb-6"
        role="tablist"
        aria-label={t('自助工具', 'Self-service tools')}
        onKeyDown={onTabKeyDown}
      >
        {TABS.map(tab => (
          <button
            key={tab.id}
            ref={el => { tabRefs.current[tab.id] = el; }}
            type="button"
            role="tab"
            id={`ssp-tab-${tab.id}`}
            aria-selected={activeTab === tab.id}
            aria-controls={`ssp-panel-${tab.id}`}
            tabIndex={activeTab === tab.id ? 0 : -1}
            onClick={() => setActiveTab(tab.id)}
            className={`flex-1 px-3 py-2 rounded-md text-sm font-medium transition-colors ${
              activeTab === tab.id
                ? 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-accent)] shadow-sm'
                : 'text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)]'
            }`}
          >
            <span className="mr-1" aria-hidden="true">{tab.icon}</span>
            {tab.label()}
          </button>
        ))}
      </div>

      {/* Tab content — per-tab boundaries; every
          panel stays mounted (hidden when not active), so what was typed
          in one tab survives switching to another and back. */}
      <div className="bg-[color:var(--da-color-surface)] rounded-lg border p-6">
        {TABS.map(tab => (
          <div
            key={tab.id}
            role="tabpanel"
            id={`ssp-panel-${tab.id}`}
            aria-labelledby={`ssp-tab-${tab.id}`}
            hidden={activeTab !== tab.id}
          >
            <ErrorBoundary scope={`self-service-portal/tab/${tab.id}`}>
              <tab.Component />
            </ErrorBoundary>
          </div>
        ))}
      </div>

      {/* Footer info */}
      <div className="mt-6 p-4 bg-[color:var(--da-color-info-soft)] rounded-lg border border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]">
        <h4 className="text-sm font-medium text-[color:var(--da-color-info-text)] mb-2">
          {t('提示', 'Tips')}
        </h4>
        <ul className="text-sm text-[color:var(--da-color-info-text)] space-y-1">
          <li>{t('• 此工具在瀏覽器端執行，YAML 不會送往任何伺服器。',
                 '• This tool runs entirely in your browser — YAML is never sent to any server.')}</li>
          <li>{t(`• 工具自動載入 platform-data.json 中的 ${PACK_COUNT} 個 Rule Pack metric 定義。`,
                 `• Tool auto-loads ${PACK_COUNT} Rule Pack metric definitions from platform-data.json.`)}</li>
          <li>{t('• 完整驗證請使用 CLI: da-tools validate-config --config-dir conf.d/',
                 '• For full validation use CLI: da-tools validate-config --config-dir conf.d/')}</li>
          <li>{t('• Policy-as-Code 策略需透過 CLI 評估: da-tools evaluate-policy --config-dir conf.d/',
                 '• Policy-as-Code evaluation via CLI: da-tools evaluate-policy --config-dir conf.d/')}</li>
        </ul>
      </div>
    </div>
  );
}
