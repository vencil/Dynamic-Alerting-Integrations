---
title: "Prometheus Query Tester"
lang: en
---

import React, { useState, useMemo } from 'react';
import { analyzeQuery, simulateResults, RECORDING_RULES } from './promql-tester/parse.js';

const t = window.__t || ((zh, en) => en);

export default function PromQLTester() {
  const [query, setQuery] = useState('rate(mysql_global_status_threads_connected[5m])');
  const [showAllRules, setShowAllRules] = useState(false);

  const analysis = useMemo(() => analyzeQuery(query), [query]);
  const simulated = useMemo(() => simulateResults(query), [query]);

  return (
    <div className="min-h-screen bg-[color:var(--da-color-bg)] text-[color:var(--da-color-fg)] p-8">
      <div className="max-w-5xl mx-auto">
        <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('PromQL 查詢測試器', 'Prometheus Query Tester')}</h1>
        <p className="text-[color:var(--da-color-muted)] mb-6">{t('輸入 PromQL 表達式，預覽模擬結果，看看 Rule Pack 是否已包含此查詢', 'Enter a PromQL expression, preview simulated results, and see if a Rule Pack recording rule already covers it')}</p>

        {/* Query input */}
        <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 mb-6">
          <label htmlFor="promql-query-input" className="text-sm font-semibold text-[color:var(--da-color-fg)] block mb-2">{t('PromQL 表達式', 'PromQL Expression')}</label>
          <div className="flex gap-3">
            <input
              id="promql-query-input"
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="rate(mysql_global_status_threads_connected[5m])"
              className="flex-1 font-mono text-sm px-4 py-3 border border-[color:var(--da-color-surface-border)] rounded-lg focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)] focus:border-[color:var(--da-color-accent)] bg-[color:var(--da-color-surface-hover)]"
              spellCheck={false}
            />
          </div>
          {/* Quick examples */}
          <div className="flex flex-wrap gap-2 mt-3">
            <span className="text-xs text-[color:var(--da-color-muted)]">{t('快速範例', 'Quick examples')}:</span>
            {[
              'redis_connected_clients',
              'rate(kube_pod_container_status_restarts_total[5m])',
              'da:mariadb_replication_lag:seconds > 5',
              'kafka_consumergroup_lag > 1000',
              'da:node_cpu_usage:percent',
            ].map((ex, i) => (
              <button key={i} onClick={() => setQuery(ex)}
                className="text-xs px-2 py-1 bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] rounded hover:bg-[color:var(--da-color-accent-soft)] hover:text-[color:var(--da-color-accent-hover)] font-mono truncate max-w-xs">
                {ex}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Analysis panel */}
          <div className="space-y-4">
            {/* Parsed components */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-5">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('解析結果', 'Query Analysis')}</h2>
              <div className="space-y-3">
                {analysis.functions.length > 0 && (
                  <div>
                    <span className="text-xs text-[color:var(--da-color-muted)]">{t('函數', 'Functions')}:</span>
                    <div className="flex flex-wrap gap-1 mt-1">
                      {analysis.functions.map((f, i) => (
                        <span key={i} className="text-xs font-mono px-2 py-0.5 bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-semantic-other)] rounded">{f}()</span>
                      ))}
                    </div>
                  </div>
                )}
                {analysis.metrics.length > 0 && (
                  <div>
                    <span className="text-xs text-[color:var(--da-color-muted)]">{t('Metrics', 'Metrics')}:</span>
                    <div className="flex flex-wrap gap-1 mt-1">
                      {analysis.metrics.map((m, i) => (
                        <span key={i} className="text-xs font-mono px-2 py-0.5 bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-info-text)] rounded">{m}</span>
                      ))}
                    </div>
                  </div>
                )}
                {analysis.labels.length > 0 && (
                  <div>
                    <span className="text-xs text-[color:var(--da-color-muted)]">{t('Labels', 'Labels')}:</span>
                    <div className="flex flex-wrap gap-1 mt-1">
                      {analysis.labels.map((l, i) => (
                        <span key={i} className="text-xs font-mono px-2 py-0.5 bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)] rounded">{l}</span>
                      ))}
                    </div>
                  </div>
                )}
                {analysis.duration && (
                  <div>
                    <span className="text-xs text-[color:var(--da-color-muted)]">{t('Range', 'Range')}:</span>
                    <span className="ml-2 text-xs font-mono px-2 py-0.5 bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)] rounded">{analysis.duration}</span>
                  </div>
                )}
              </div>
            </div>

            {/* Warnings & suggestions */}
            {(analysis.warnings.length > 0 || analysis.suggestions.length > 0) && (
              <div className="space-y-2">
                {analysis.warnings.map((w, i) => (
                  <div key={`w-${i}`} className="p-3 bg-[color:var(--da-color-warning-soft)] border border-[color:var(--da-color-warning)] rounded-lg text-xs text-[color:var(--da-color-warning-text)]">
                    <span aria-hidden="true">⚠</span>️ {w}
                  </div>
                ))}
                {analysis.suggestions.map((s, i) => (
                  <div key={`s-${i}`} className="p-3 bg-[color:var(--da-color-info-soft)] border border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)] rounded-lg text-xs text-[color:var(--da-color-info-text)]">
                    💡 {s}
                  </div>
                ))}
              </div>
            )}

            {/* Simulated results */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-5">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('模擬結果預覽', 'Simulated Results Preview')}</h2>
              {simulated ? (
                <>
                  <div className="h-32 flex gap-1">
                    {simulated.map((v, i) => {
                      const numV = typeof v === 'string' ? parseFloat(v) : v;
                      const max = Math.max(...simulated.map(x => typeof x === 'string' ? parseFloat(x) : x));
                      const pct = max > 0 ? (numV / max) * 100 : 0;
                      const barHeight = Math.max(pct, 2) + '%';
                      const barStyle = { height: barHeight };
                      const label = typeof v === 'number' ? (v > 1000 ? (v / 1000).toFixed(0) + 'K' : v > 100 ? Math.round(v) : v.toFixed ? v.toFixed(1) : v) : v;
                      return (
                        <div key={i} className="flex-1 flex flex-col items-center gap-1">
                          {/* The bar's height is a percentage, so its parent needs a height of its own. */}
                          <div className="w-full flex-1 min-h-0 flex items-end">
                            <div className="w-full bg-[color:var(--da-color-accent)] rounded-t" style={barStyle} data-testid="sim-bar"></div>
                          </div>
                          <span className="text-xs text-[color:var(--da-color-muted)] font-mono text-[8px]">
                            {label}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                  <div className="text-xs text-[color:var(--da-color-muted)] mt-2 text-center">{t(`${simulated.length} 個模擬數據點（15s 間隔）`, `${simulated.length} simulated data points (15s interval)`)}</div>
                </>
              ) : (
                <div className="text-sm text-[color:var(--da-color-muted)] text-center py-6">
                  {t('此 metric 無模擬資料。在生產環境中請使用 Prometheus UI。', 'No simulated data for this metric. Use Prometheus UI in production.')}
                </div>
              )}
            </div>
          </div>

          {/* Recording rules match panel */}
          <div className="space-y-4">
            {/* Matched rules */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-5">
              <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">
                {t('匹配的 Recording Rules', 'Matched Recording Rules')}
                <span className="ml-2 text-xs font-normal text-[color:var(--da-color-muted)]">({analysis.matchedRules.length})</span>
              </h2>
              {analysis.matchedRules.length > 0 ? (
                <div className="space-y-3">
                  {analysis.matchedRules.map((rule, i) => (
                    <div key={i} className={`p-3 rounded-lg border ${rule.matchType === 'direct' ? 'bg-[color:var(--da-color-success-soft)] border-[color:var(--da-color-success)]' : 'bg-[color:var(--da-color-info-soft)] border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]'}`}>
                      <div className="flex items-center gap-2 mb-1">
                        <span className={`text-xs px-1.5 py-0.5 rounded font-bold ${rule.matchType === 'direct' ? 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-success-text)] border border-[color:var(--da-color-success)]' : 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-info-text)] border border-[color:var(--da-color-info)]'}`}>
                          {rule.matchType === 'direct' ? t('直接使用', 'Direct') : t('底層 metric', 'Underlying')}
                        </span>
                        <span className="text-xs px-1.5 py-0.5 rounded bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-semantic-other)]">{rule.pack}</span>
                      </div>
                      <code className="text-xs font-mono font-bold text-[color:var(--da-color-fg)] block">{rule.rule}</code>
                      <p className="text-xs text-[color:var(--da-color-muted)] mt-1">{rule.desc}</p>
                      <details className="mt-2">
                        <summary className="text-xs text-[color:var(--da-color-muted)] cursor-pointer hover:text-[color:var(--da-color-fg)]">{t('查看原始表達式', 'View source expression')}</summary>
                        <code className="text-xs font-mono text-[color:var(--da-color-muted)] block mt-1 bg-[color:var(--da-color-surface-hover)] px-2 py-1 rounded break-all">{rule.expr}</code>
                      </details>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-sm text-[color:var(--da-color-muted)] text-center py-4">
                  {query.trim() ? t('無匹配的 Recording Rule', 'No matching Recording Rules') : t('輸入查詢以匹配', 'Enter a query to match')}
                </div>
              )}
            </div>

            {/* All recording rules reference */}
            <div className="bg-[color:var(--da-color-surface)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-5">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-sm font-semibold text-[color:var(--da-color-fg)]">
                  {t('所有 Recording Rules', 'All Recording Rules')}
                  <span className="ml-2 text-xs font-normal text-[color:var(--da-color-muted)]">({RECORDING_RULES.length})</span>
                </h2>
                <button onClick={() => setShowAllRules(!showAllRules)}
                  className="text-xs text-[color:var(--da-color-accent)] hover:underline">
                  {showAllRules ? t('收合', 'Collapse') : t('展開', 'Expand')}
                </button>
              </div>
              {showAllRules && (
                <div className="space-y-1 max-h-80 overflow-y-auto">
                  {RECORDING_RULES.map((rule, i) => (
                    <button key={i} onClick={() => setQuery(rule.rule)}
                      className="w-full text-left p-2 rounded-lg hover:bg-[color:var(--da-color-surface-hover)] transition-colors flex items-center gap-2">
                      <span className="text-xs px-1 py-0.5 rounded bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-semantic-other)] flex-shrink-0">{rule.pack}</span>
                      <code className="text-xs font-mono text-[color:var(--da-color-fg)] truncate">{rule.rule}</code>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
