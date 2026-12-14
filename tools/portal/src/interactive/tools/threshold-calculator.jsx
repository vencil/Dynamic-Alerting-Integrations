---
title: "Threshold Calculator"
version: v2.9.0
lang: en
---

import React, { useState, useMemo } from 'react';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
// Suggestion math + metric profiles live in the sibling engine module
// (threshold-calculator/calc.js), extracted in portal ROI wave 6 so the
// percentile→threshold heuristic and YAML emitter are unit-testable without
// React. This component is a pure orchestrator: state + render.
import { METRIC_PROFILES, PERCENTILES, suggestThreshold, generateYAML } from './threshold-calculator/calc.js';

const t = window.__t || ((zh, en) => en);

const card = { background: 'var(--da-color-surface)', borderColor: 'var(--da-color-surface-border)' };
const field = { background: 'var(--da-color-surface)', color: 'var(--da-color-fg)', borderColor: 'var(--da-color-surface-border)' };
// A choice (metric, percentile) and the chosen one.
const choice = { background: 'var(--da-color-tag-bg)', color: 'var(--da-color-tag-fg)' };
const chosen = { background: 'var(--da-color-accent)', color: 'var(--da-color-accent-fg)' };

export default function ThresholdCalculator() {
  const [selectedMetric, setSelectedMetric] = useState('mysql_connection_usage_percent');
  const [selectedPercentile, setSelectedPercentile] = useState('p90');
  const [customValues, setCustomValues] = useState({});
  const [basket, setBasket] = useState([]);
  const { copy } = useCopyToClipboard();

  const profile = METRIC_PROFILES[selectedMetric];
  const thresholds = useMemo(
    () => suggestThreshold(profile, selectedPercentile, customValues),
    [selectedMetric, selectedPercentile, customValues]
  );

  const updateCustomValue = (pct, val) => {
    setCustomValues(prev => ({ ...prev, [pct]: val === '' ? undefined : Number(val) }));
  };

  const addToBasket = () => {
    const existing = basket.findIndex(b => b.metric === selectedMetric);
    const entry = { metric: selectedMetric, label: profile.label, warning: thresholds.warning, critical: thresholds.critical };
    if (existing >= 0) {
      setBasket(prev => prev.map((b, i) => i === existing ? entry : b));
    } else {
      setBasket(prev => [...prev, entry]);
    }
  };

  const removeFromBasket = (metric) => {
    setBasket(prev => prev.filter(b => b.metric !== metric));
  };

  const yaml = useMemo(() => basket.length > 0 ? generateYAML(basket) : '', [basket]);

  const copyYAML = () => copy(yaml);

  // Colours are design tokens (ADR-015), so the page follows the light and
  // dark themes; Tailwind classes are for layout only. Each text colour is
  // the token meant for the background it sits on (e.g. warning-text on
  // warning-soft), which keeps every pair at AA contrast in both themes.
  return (
    <div className="min-h-screen p-4 sm:p-8" style={{ background: 'var(--da-color-bg)', color: 'var(--da-color-fg)' }}>
      <div className="max-w-5xl mx-auto">
        <div className="mb-8">
          <h1 className="text-3xl font-bold mb-2" style={{ color: 'var(--da-color-fg)' }}>{t('閾值計算器', 'Threshold Calculator')}</h1>
          <p style={{ color: 'var(--da-color-muted)' }}>{t('根據工作負載統計數據計算建議閾值', 'Calculate recommended thresholds based on workload statistics')}</p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          <div className="lg:col-span-2 space-y-6 min-w-0">
            {/* Metric Selection */}
            <div className="rounded-xl shadow-sm border p-4 sm:p-6" style={card}>
              <h3 className="text-sm font-semibold mb-3" style={{ color: 'var(--da-color-fg)' }}>{t('選擇指標', 'Select Metric')}</h3>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {Object.entries(METRIC_PROFILES).map(([key, m]) => (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={selectedMetric === key}
                    onClick={() => { setSelectedMetric(key); setCustomValues({}); }}
                    className={`text-left px-3 py-2 rounded-lg text-sm transition-colors ${selectedMetric === key ? 'font-medium' : ''}`}
                    style={selectedMetric === key ? chosen : choice}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
              <p className="text-sm mt-3" style={{ color: 'var(--da-color-muted)' }}>{profile.desc}</p>
            </div>

            {/* Percentile Sliders */}
            <div className="rounded-xl shadow-sm border p-4 sm:p-6" style={card}>
              <h3 className="text-sm font-semibold mb-4" style={{ color: 'var(--da-color-fg)' }}>
                {t('百分位數值（可自訂）', 'Percentile Values (customizable)')}
              </h3>
              <div className="space-y-4">
                {PERCENTILES.map(pct => {
                  const val = customValues[pct] !== undefined ? customValues[pct] : profile.typical[pct];
                  return (
                    <div key={pct} className="flex items-center gap-2 sm:gap-4">
                      <span
                        className="w-10 shrink-0 text-sm font-mono font-semibold"
                        style={{ color: pct === selectedPercentile ? 'var(--da-color-accent)' : 'var(--da-color-muted)' }}
                      >{pct}</span>
                      <input
                        type="range"
                        min={profile.typical.min}
                        max={profile.typical.max}
                        value={val}
                        onChange={(e) => updateCustomValue(pct, e.target.value)}
                        aria-label={t('百分位數', 'Percentile') + ` ${pct} (${t('滑桿', 'slider')})`}
                        className="flex-1 min-w-0 h-2 rounded-lg cursor-pointer"
                        style={{ accentColor: 'var(--da-color-accent)' }}
                      />
                      <input
                        type="number"
                        value={val}
                        onChange={(e) => updateCustomValue(pct, e.target.value)}
                        aria-label={t('百分位數', 'Percentile') + ` ${pct} (${t('精確值', 'exact value')})`}
                        className="w-20 shrink-0 text-right text-sm border rounded-lg px-2 py-1"
                        style={field}
                      />
                      <span className="shrink-0 text-xs sm:w-20" style={{ color: 'var(--da-color-muted)' }}>{profile.unit}</span>
                    </div>
                  );
                })}
              </div>

              <div className="mt-4">
                <h4 className="text-sm font-semibold mb-2" style={{ color: 'var(--da-color-fg)' }}>{t('目標百分位', 'Target Percentile')}</h4>
                <div className="flex flex-wrap gap-2">
                  {PERCENTILES.map(pct => (
                    <button
                      key={pct}
                      type="button"
                      aria-pressed={selectedPercentile === pct}
                      onClick={() => setSelectedPercentile(pct)}
                      className="px-4 py-2 rounded-lg text-sm font-medium transition-colors"
                      style={selectedPercentile === pct ? chosen : choice}
                    >
                      {pct}
                    </button>
                  ))}
                </div>
                <p className="text-xs mt-2" style={{ color: 'var(--da-color-muted)' }}>
                  {t('閾值基於所選百分位 + 安全餘量（warning +15%, critical +40%；百分比單位上限 100%）', 'Thresholds based on selected percentile + safety margin (warning +15%, critical +40%; percentage units cap at 100%)')}
                </p>
              </div>
            </div>

            {/* Calculated Thresholds */}
            <div className="rounded-xl shadow-sm border p-4 sm:p-6" style={card}>
              <h3 className="text-sm font-semibold mb-4" style={{ color: 'var(--da-color-fg)' }}>{t('計算結果', 'Calculated Thresholds')}</h3>
              <div className="grid grid-cols-2 gap-4">
                <div className="border rounded-lg p-4 text-center" style={{ background: 'var(--da-color-warning-soft)', borderColor: 'var(--da-color-warning)', color: 'var(--da-color-warning-text)' }}>
                  <div className="text-3xl font-bold">{thresholds.warning}</div>
                  <div className="text-xs mt-1 font-medium">WARNING</div>
                  <div className="text-xs">{profile.unit}</div>
                </div>
                <div className="border rounded-lg p-4 text-center" style={{ background: 'var(--da-color-error-soft)', borderColor: 'var(--da-color-error)', color: 'var(--da-color-error-text)' }}>
                  <div className="text-3xl font-bold">{thresholds.critical}</div>
                  <div className="text-xs mt-1 font-medium">CRITICAL</div>
                  <div className="text-xs">{profile.unit}</div>
                </div>
              </div>
              <button
                type="button"
                onClick={addToBasket}
                className="mt-4 w-full px-4 py-2 rounded-lg text-sm font-medium transition-colors"
                style={chosen}
              >
                {basket.some(b => b.metric === selectedMetric)
                  ? t('更新到配置', 'Update in Config')
                  : t('加入配置', 'Add to Config')}
              </button>
            </div>
          </div>

          {/* Right: YAML Output */}
          <div className="lg:col-span-1 min-w-0">
            <div className="sticky top-8 space-y-4">
              <div className="rounded-xl shadow-sm border p-4 sm:p-6" style={card}>
                <h3 className="text-lg font-semibold mb-3" style={{ color: 'var(--da-color-fg)' }}>{t('配置預覽', 'Config Preview')}</h3>
                {basket.length === 0 ? (
                  <p className="text-sm italic" style={{ color: 'var(--da-color-muted)' }}>{t('尚未加入任何指標', 'No metrics added yet. Calculate thresholds and click "Add to Config".')}</p>
                ) : (
                  <>
                    <div className="space-y-2 mb-4">
                      {basket.map(b => (
                        <div key={b.metric} className="flex items-center justify-between gap-2 text-sm">
                          <span className="min-w-0" style={{ color: 'var(--da-color-fg)' }}>{b.label}</span>
                          <div className="flex items-center gap-2 shrink-0">
                            <span className="font-mono text-xs" style={{ color: 'var(--da-color-warning-text)' }}>{b.warning}</span>
                            <span aria-hidden="true" style={{ color: 'var(--da-color-muted)' }}>/</span>
                            <span className="font-mono text-xs" style={{ color: 'var(--da-color-error-text)' }}>{b.critical}</span>
                            <button
                              type="button"
                              onClick={() => removeFromBasket(b.metric)}
                              aria-label={t(`移除 ${b.label}`, `Remove ${b.label}`)}
                              className="text-xs ml-1 px-1"
                              style={{ color: 'var(--da-color-muted)' }}
                            ><span aria-hidden="true">✕</span></button>
                          </div>
                        </div>
                      ))}
                    </div>
                    {/* Scrolls when long: focusable so a keyboard can scroll it (WCAG 2.1.1). */}
                    <pre tabIndex={0} aria-label={t('YAML 預覽', 'YAML preview')} className="p-4 rounded-lg text-xs overflow-x-auto font-mono max-h-48 overflow-y-auto" style={{ background: 'var(--da-color-surface-hover)', color: 'var(--da-color-fg)', border: '1px solid var(--da-color-surface-border)' }}>
                      {yaml}
                    </pre>
                    <div className="flex gap-2 mt-3">
                      <button
                        type="button"
                        onClick={copyYAML}
                        className="flex-1 px-3 py-2 rounded-lg text-xs font-medium"
                        style={choice}
                      >
                        {t('複製 YAML', 'Copy YAML')}
                      </button>
                      <a
                        href={`../assets/jsx-loader.html?component=../playground.jsx#yaml=${btoa(unescape(encodeURIComponent(yaml)))}`}
                        className="flex-1 px-3 py-2 rounded-lg text-xs font-medium text-center"
                        style={chosen}
                      >
                        {t('在 Playground 驗證', 'Validate in Playground')}
                      </a>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
