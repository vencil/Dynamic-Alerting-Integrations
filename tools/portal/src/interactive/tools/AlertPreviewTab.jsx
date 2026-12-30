---
title: "Alert Preview Tab"
lang: en
---

import React, { useState, useMemo, useCallback, useEffect, useRef } from 'react';
// Direct ESM imports (dev-rules §S6) — the previous module-scope
// destructure of `window.__portalShared` crashed the whole bundle at
// load time: no module in the graph imported portal-shared.jsx, so
// the producer never ran.
import { RULE_PACK_DATA, getPackThresholds, isLowerBoundKey, DEFAULT_ON_PACKS } from './_common/data/rule-packs.js';
import { parseTenantYaml } from './_common/validation/yaml-parser.js';
import { fetchPageData } from './_common/api/api-fetch.js';
import { generateSampleYaml, simulateAlerts, unreadableThresholdMessage } from './_common/sim/alert-engine.js';
import { RulePackSelector } from './portal-shared.jsx';

const t = window.__t || ((zh, en) => en);

/** Where a slider starts: 10% off the threshold, on the side that does not fire. A ratio stays in 0–1. */
function startValue(key, { threshold, unit }) {
  const lower = isLowerBoundKey(key);
  if (unit === 'ratio') {
    return lower ? Math.min(1, Math.ceil(threshold * 110) / 100) : Math.floor(threshold * 90) / 100;
  }
  return lower ? Math.ceil(threshold * 1.1) : Math.round(threshold * 0.9);
}

function AlertPreviewTab() {
  // The catalog's default_on packs (#4989: was typed here as ['mariadb', 'kubernetes']).
  const [selectedPacks, setSelectedPacks] = useState(() => [...DEFAULT_ON_PACKS]);
  const [yaml, setYaml] = useState('');
  const [metrics, setMetrics] = useState({});
  const [alerts, setAlerts] = useState(null);
  const [parseErrors, setParseErrors] = useState([]);
  const [recData, setRecData] = useState(null);
  // The sample the textarea was last filled with. A pack change refills the
  // textarea only while it still holds that sample (or nothing): text the
  // user edited is kept, and a newer sample is offered instead.
  const lastSampleRef = useRef('');
  const yamlRef = useRef(yaml);
  yamlRef.current = yaml;
  const [offeredSample, setOfferedSample] = useState(null);

  // Build metric sliders from selected packs
  const packMetrics = useMemo(() => {
    const result = {};
    for (const packId of selectedPacks) {
      const pack = RULE_PACK_DATA[packId];
      if (!pack) continue;
      // Platform values and declared keys alike (#4195): a declared key's
      // reference value is a demo number here, like every slider.
      for (const [key, meta] of Object.entries(getPackThresholds(packId))) {
        result[key] = {
          current: meta.value * 0.9,
          threshold: meta.value,
          unit: meta.unit,
          packLabel: pack.label,
          packId,
        };
      }
    }
    return result;
  }, [selectedPacks]);

  // Initialize YAML and metrics when packs change
  useEffect(() => {
    const sample = generateSampleYaml(selectedPacks, false);
    const current = yamlRef.current;
    if (current === '' || current === lastSampleRef.current) {
      lastSampleRef.current = sample;
      setYaml(sample);
      setOfferedSample(null);
    } else {
      setOfferedSample(sample);
    }
    const initMetrics = {};
    for (const [key, meta] of Object.entries(packMetrics)) {
      initMetrics[key] = {
        current: startValue(key, meta),
        unit: meta.unit,
        packLabel: meta.packLabel,
      };
    }
    setMetrics(initMetrics);
    setAlerts(null);
  }, [selectedPacks]);

  // Load recommendation data on mount
  useEffect(() => {
    fetchPageData('recommendation-data.json')
      .then(res => res.json())
      .then(data => setRecData(data))
      .catch(err => console.error('Failed to load recommendation data:', err));
  }, []);

  const simulate = useCallback(() => {
    // parseTenantYaml, not parseYaml: thresholds are read from the text that
    // was written, as the exporter reads them (#3919). A file it cannot read
    // (a syntax error, a second document, #3959) is said so, not simulated as
    // an empty config: every row would read "no threshold".
    const { config, errors } = parseTenantYaml(yaml);
    setParseErrors(errors);
    setAlerts(errors.length ? null : simulateAlerts(config, metrics));
  }, [yaml, metrics]);

  const updateMetric = (key, value) => {
    setMetrics(prev => ({
      ...prev,
      [key]: { ...prev[key], current: parseFloat(value) || 0 },
    }));
  };

  // Group alerts by pack
  const groupedAlerts = useMemo(() => {
    if (!alerts) return {};
    const groups = {};
    for (const a of alerts) {
      const label = a.packLabel || t('其他', 'Other');
      if (!groups[label]) groups[label] = [];
      groups[label].push(a);
    }
    return groups;
  }, [alerts]);

  // Determine slider max based on unit
  const getSliderMax = (key, meta) => {
    if (meta.unit === '%') return 100;
    if (meta.unit === 'ratio') return 1;
    const threshold = packMetrics[key]?.threshold || 100;
    return Math.max(threshold * 2, 200);
  };

  return (
    <div>
      <h3 className="text-lg font-semibold mb-3">
        {t('多指標告警預覽', 'Multi-Metric Alert Preview')}
      </h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('選擇 Rule Pack，同時預覽所有相關 metric 的告警觸發狀態。調整 slider 觀察聯動效果。',
           'Select Rule Packs and preview all related metric alert states simultaneously. Adjust sliders to observe interactions.')}
      </p>

      {/* Rule Pack Selector */}
      <div className="mb-4 p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg border">
        <div className="text-sm font-medium text-[color:var(--da-color-fg)] mb-2">
          {t('選擇 Rule Pack', 'Select Rule Packs')}
        </div>
        <RulePackSelector selected={selectedPacks} onChange={setSelectedPacks} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* YAML config */}
        <div>
          <h4 className="text-sm font-medium text-[color:var(--da-color-fg)] mb-2">
            {t('Tenant 配置', 'Tenant Config')}
          </h4>
          {offeredSample !== null && (
            <div role="status" data-testid="alert-preview-sample-offer" className="mb-2 p-2 text-xs rounded border border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-fg)]">
              {t('Rule Pack 已變更；你編輯過的設定沒有被覆寫。', 'The Rule Packs changed; your edited config was kept.')}{' '}
              <button
                type="button"
                className="underline font-medium"
                onClick={() => {
                  lastSampleRef.current = offeredSample;
                  setYaml(offeredSample);
                  setOfferedSample(null);
                }}
              >
                {t('改用所選 Rule Pack 的範例（取代目前內容）', 'Use the sample for the selected packs (replaces it)')}
              </button>
            </div>
          )}
          <textarea
            value={yaml}
            onChange={(e) => setYaml(e.target.value)}
            className="w-full h-48 font-mono text-xs p-2 border rounded-lg bg-[color:var(--da-color-surface-hover)]"
            aria-label={t('Tenant 配置 YAML', 'Tenant Config YAML')}
          />
        </div>

        {/* Metric sliders grouped by pack */}
        <div>
          <h4 className="text-sm font-medium text-[color:var(--da-color-fg)] mb-2">
            {t('模擬指標值', 'Simulated Metrics')}
            <span className="ml-2 text-[color:var(--da-color-muted)] text-xs font-normal">
              {t(`共 ${Object.keys(metrics).length} 個指標`, `${Object.keys(metrics).length} metrics`)}
            </span>
          </h4>
          <div className="space-y-3 max-h-64 overflow-y-auto pr-1">
            {selectedPacks.map(packId => {
              const pack = RULE_PACK_DATA[packId];
              if (!pack) return null;
              const packKeys = Object.keys(getPackThresholds(packId)).filter(k => metrics[k]);
              if (packKeys.length === 0) return null;
              return (
                <div key={packId}>
                  <div className="text-xs font-medium text-[color:var(--da-color-muted)] mb-1">{pack.label}</div>
                  {packKeys.map(key => {
                    const val = metrics[key];
                    if (!val) return null;
                    const sliderMax = getSliderMax(key, val);
                    return (
                      <div key={key} className="flex items-center gap-2 mb-1">
                        <label className="text-xs font-mono w-44 text-[color:var(--da-color-muted)] truncate" title={key}>{key}</label>
                        <input
                          type="range"
                          min="0" max={sliderMax} step={val.unit === 'ratio' ? 0.01 : 1}
                          value={val.current}
                          onChange={(e) => updateMetric(key, e.target.value)}
                          className="flex-1"
                          aria-label={key}
                        />
                        <span className="text-xs font-mono w-20 text-right">
                          {val.current}{val.unit === '%' ? '%' : ` ${val.unit}`}
                        </span>
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
        </div>
      </div>

      <div className="mt-3 flex gap-2">
        <button
          onClick={simulate}
          className="px-4 py-2 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded-lg hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
        >
          {t('模擬所有告警', 'Simulate All Alerts')}
        </button>
        {recData?.recommendations && (
          <button
            onClick={() => {
              const { config } = parseTenantYaml(yaml);
              if (!config || !config.rules) {
                alert(t('無法解析 YAML 配置', 'Unable to parse YAML config'));
                return;
              }
              let updated = yaml;
              for (const [metric, rec] of Object.entries(recData.recommendations)) {
                const thresholdPattern = new RegExp(`(${metric}:\\s*)([\\d.]+)`, 'g');
                const criticalPattern = new RegExp(`(${metric}_critical:\\s*)([\\d.]+)`, 'g');
                updated = updated.replace(thresholdPattern, `$1${rec.recommended}`);
                if (recData.recommendations[`${metric}_critical`]) {
                  updated = updated.replace(criticalPattern, `$1${recData.recommendations[`${metric}_critical`].recommended}`);
                }
              }
              setYaml(updated);
            }}
            className="px-4 py-2 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded-lg hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
          >
            {t('套用推薦值', 'Apply Recommended Values')}
          </button>
        )}
      </div>

      {parseErrors.length > 0 && (
        <div className="mt-4 p-3 rounded-lg border border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)] text-sm text-[color:var(--da-color-error-text)]" data-testid="parse-errors">
          {parseErrors.map((msg) => <div key={msg}>{msg}</div>)}
        </div>
      )}

      {alerts && (
        <div className="mt-4">
          {/* Summary bar */}
          <div className="flex gap-3 mb-3 text-sm">
            <span className="px-2 py-1 bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] rounded">
              {t('觸發中', 'Firing')}: {alerts.filter(a => a.firing || a.critical_firing).length}
            </span>
            <span className="px-2 py-1 bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)] rounded">
              OK: {alerts.filter(a => a.severity === 'ok').length}
            </span>
            <span className="px-2 py-1 bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] rounded">
              {t('無閾值/已禁用', 'No threshold/Disabled')}: {alerts.filter(a => a.severity === 'no-threshold' || a.severity === 'disabled').length}
            </span>
            {alerts.some(a => a.raw !== undefined) && (
              <span className="px-2 py-1 bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] rounded" data-testid="unreadable-count">
                {t('exporter 不會讀', 'Exporter will not read')}: {alerts.filter(a => a.raw !== undefined).length}
              </span>
            )}
          </div>

          {/* Grouped alert results */}
          {Object.entries(groupedAlerts).map(([group, groupAlerts]) => (
            <div key={group} className="mb-4">
              <div className="text-sm font-medium text-[color:var(--da-color-fg)] mb-1 flex items-center gap-2">
                <span>{group}</span>
                <span className="text-xs text-[color:var(--da-color-muted)]">({groupAlerts.length} {t('指標', 'metrics')})</span>
              </div>
              {/* Scrolls sideways when narrow (200% zoom): focusable so a keyboard can scroll it (WCAG 2.1.1). */}
              <div tabIndex={0} role="region" aria-label={t(`${group} 告警`, `${group} alerts`)} className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-[color:var(--da-color-surface-hover)]">
                      <th className="px-3 py-1.5 text-left text-xs">{t('指標', 'Metric')}</th>
                      <th className="px-3 py-1.5 text-right text-xs">{t('目前值', 'Current')}</th>
                      <th className="px-3 py-1.5 text-center text-xs">{t('閾值', 'Threshold')}</th>
                      <th className="px-3 py-1.5 text-center text-xs">{t('推薦值', 'Recommended')}</th>
                      <th className="px-3 py-1.5 text-left text-xs">{t('狀態列', 'Bar')}</th>
                      <th className="px-3 py-1.5 text-center text-xs">{t('狀態', 'Status')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {groupAlerts.map((a, i) => {
                      // A threshold of 0 (Kafka URP's platform value) would divide by 0.
                      const barScale = (a.threshold || 1) * 1.5;
                      const barWidthStyle = { width: `${Math.min(100, (a.current / barScale) * 100)}%` };
                      // The bar stops at barScale, but the simulated value can go past it
                      // (the slider runs to max(threshold*2, 200)): aria-valuenow is clamped
                      // like the bar, and aria-valuetext still reads the real value.
                      const barValueNow = a.current != null ? Math.max(0, Math.min(barScale, a.current)) : undefined;
                      const barValueText = a.current != null ? `${a.current}` : undefined;
                      const thresholdMarkerStyle = { left: `${Math.min(100, (a.threshold / barScale) * 100)}%` };
                      const criticalMarkerStyle = { left: `${Math.min(100, (a.critical_threshold / barScale) * 100)}%` };
                      return (
                      <tr key={i} className={
                        a.critical_firing ? 'bg-[color:var(--da-color-error-soft)]' :
                        a.firing ? 'bg-[color:var(--da-color-warning-soft)]' : 'bg-[color:var(--da-color-surface)]'
                      }>
                        <td className="px-3 py-1.5 font-mono text-xs">{a.metric}</td>
                        <td className="px-3 py-1.5 text-right text-xs">
                          {a.current != null ? a.current : '-'}
                        </td>
                        <td className="px-3 py-1.5 text-center text-xs">
                          {a.threshold != null ? (
                            <span>
                              {a.lower_bound && (
                                <span title={t('低於這個值才告警', 'Fires below this value')} data-testid={`lower-bound-${a.metric}`}>{'< '}</span>
                              )}
                              {a.threshold}
                              {a.critical_threshold != null ? ` / ${a.critical_threshold}` : ''}
                              {a.threshold_source === 'platform' && (
                                <span className="block text-[color:var(--da-color-muted)]" data-testid={`platform-value-${a.metric}`}>
                                  {t('平台值（未設定時 exporter 送出此值）', 'Platform value (the exporter serves it when you set none)')}
                                </span>
                              )}
                              {a.raw !== undefined && (
                                <span className="block text-[color:var(--da-color-error-text)]" data-testid={`unreadable-${a.metric}`}>
                                  {unreadableThresholdMessage(a.raw)}
                                </span>
                              )}
                            </span>
                          ) : a.raw !== undefined ? (
                            <span className="text-[color:var(--da-color-error-text)]" data-testid={`unreadable-${a.metric}`}>
                              {unreadableThresholdMessage(a.raw)}
                              {a.critical_threshold != null ? ` (critical: ${a.critical_threshold})` : ''}
                            </span>
                          ) : '-'}
                          {a.critical_unreadable !== undefined && (
                            <span className="block text-[color:var(--da-color-error-text)]" data-testid={`critical-unreadable-${a.metric}`}>
                              {`${a.metric}_critical: ${unreadableThresholdMessage(a.critical_unreadable, 'critical')}`}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-1.5 text-center text-xs">
                          {recData?.recommendations?.[a.metric] ? (
                            <div className="flex items-center gap-1 justify-center">
                              <span
                                title={`P50: ${recData.recommendations[a.metric].p50}, P95: ${recData.recommendations[a.metric].p95}, P99: ${recData.recommendations[a.metric].p99}`}
                              >
                                {recData.recommendations[a.metric].recommended}
                              </span>
                              <span className={`px-1.5 py-0.5 rounded text-xs font-medium ${
                                recData.recommendations[a.metric].confidence === 'high' ? 'bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)]' :
                                recData.recommendations[a.metric].confidence === 'medium' ? 'bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]' :
                                'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]'
                              }`}>
                                {recData.recommendations[a.metric].confidence}
                              </span>
                              {a.threshold != null && Math.abs(a.threshold - recData.recommendations[a.metric].recommended) / recData.recommendations[a.metric].recommended > 0.3 && (
                                <span title={t('閾值與推薦值差異 > 30%', 'Threshold differs >30% from recommended')}><span aria-hidden="true">⚠</span>️</span>
                              )}
                            </div>
                          ) : '-'}
                        </td>
                        <td className="px-3 py-1.5">
                          {a.threshold != null && (
                            <div
                              className="relative h-3 bg-[color:var(--da-color-surface-hover)] rounded-full overflow-hidden w-32"
                              aria-label={a.metric}
                              aria-valuenow={barValueNow}
                              aria-valuetext={barValueText}
                              aria-valuemin={0}
                              aria-valuemax={barScale}
                              role="progressbar"
                            >
                              <div
                                className={`absolute top-0 left-0 h-full rounded-full transition-all ${
                                  a.critical_firing ? 'bg-[color:var(--da-color-error)]' :
                                  a.firing ? 'bg-[color:var(--da-color-warning)]' : 'bg-[color:var(--da-color-success)]'
                                }`}
                                style={barWidthStyle}
                              />
                              {/* Threshold marker */}
                              <div
                                className="absolute top-0 h-full w-0.5 bg-[color:var(--da-color-muted)]"
                                style={thresholdMarkerStyle}
                                title={`threshold: ${a.threshold}`}
                              />
                              {a.critical_threshold != null && (
                                <div
                                  className="absolute top-0 h-full w-0.5 bg-[color:var(--da-color-error-text)]"
                                  style={criticalMarkerStyle}
                                  title={`critical: ${a.critical_threshold}`}
                                />
                              )}
                              {recData?.recommendations?.[a.metric]?.recommended != null && (
                                <div
                                  className="absolute top-0 h-full w-1 bg-[color:var(--da-color-accent)] opacity-70"
                                  style={{ left: `${Math.min(100, (recData.recommendations[a.metric].recommended / barScale) * 100)}%` }}
                                  title={`${t('推薦值', 'Recommended')}: ${recData.recommendations[a.metric].recommended}`}
                                />
                              )}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-1.5 text-center">
                          {a.severity === 'critical' ? (
                            <span className="px-2 py-0.5 bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] rounded-full text-xs font-medium">CRITICAL</span>
                          ) : a.severity === 'warning' ? (
                            <span className="px-2 py-0.5 bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)] rounded-full text-xs font-medium">FIRING</span>
                          ) : a.severity === 'disabled' ? (
                            <span className="px-2 py-0.5 bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] rounded-full text-xs font-medium">DISABLED</span>
                          ) : a.severity === 'unreadable' ? (
                            <span className="px-2 py-0.5 bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] rounded-full text-xs font-medium">{t('讀不懂', 'UNREADABLE')}</span>
                          ) : a.severity === 'no-threshold' ? (
                            <span className="px-2 py-0.5 bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] rounded-full text-xs font-medium">—</span>
                          ) : (
                            <span className="px-2 py-0.5 bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)] rounded-full text-xs font-medium">OK</span>
                          )}
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ))}

          {/* Inhibit rule explanation */}
          {alerts.some(a => a.critical_firing) && (
            <div className="mt-3 p-3 rounded-lg bg-[color:var(--da-color-tag-bg)] border border-[color:var(--da-color-semantic-other)] text-xs text-[color:var(--da-color-semantic-other)]">
              <span className="font-medium">{t('Severity Dedup 生效', 'Severity Dedup Active')}:</span>{' '}
              {t('有 CRITICAL 等級觸發 — Alertmanager inhibit rule 將自動抑制對應的 WARNING 告警，通知管道只收到一次最高嚴重度。',
                 'CRITICAL severity firing — Alertmanager inhibit rules will suppress corresponding WARNING alerts. Notification channel receives only the highest severity.')}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// <!-- jsx-loader-compat: ignore -->
export { AlertPreviewTab };
