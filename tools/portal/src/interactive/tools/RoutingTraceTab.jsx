---
title: "Routing Trace Tab"
version: v2.9.0
lang: en
---

import React, { useState, useCallback, useEffect } from 'react';
// Direct ESM imports (dev-rules §S6) — the previous module-scope
// destructure of `window.__portalShared` crashed the whole bundle at
// load time: no module in the graph imported portal-shared.jsx, so
// the producer never ran.
import { DOMAIN_POLICIES } from './_common/data/routing-profiles.js';
import { parseTenantYaml } from './_common/validation/yaml-parser.js';
import { readThresholdRow, isCriticalKey } from './_common/validation/threshold-value.js';
import { generateSampleYaml, resolveRoutingLayers, unreadableThresholdMessage } from './_common/sim/alert-engine.js';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';

const t = window.__t || ((zh, en) => en);

function RoutingTraceTab() {
  const [yaml, setYaml] = useState('');
  const [traceMetric, setTraceMetric] = useState('mysql_connection_usage_percent');
  const [traceSeverity, setTraceSeverity] = useState('warning');
  const [result, setResult] = useState(null);
  const [parseErrors, setParseErrors] = useState([]);
  const { copied, copy } = useCopyToClipboard();

  useEffect(() => {
    if (!yaml) {
      setYaml(generateSampleYaml(['mariadb', 'kubernetes'], true));
    }
  }, []);

  const visualize = useCallback(() => {
    // parseTenantYaml hands a threshold over as the text that was written,
    // and readThresholdRow reads it as the exporter does (#3957): parseFloat
    // read `0x1F` as 31, `70:high` as 70 and `1_000` as 1, values the
    // exporter refuses. `_` keys (`_routing` among them) are typed as
    // parseYaml types them, so the routing layers read what they did.
    // A file the exporter cannot read (a syntax error, a second document,
    // #3959) is said so, not traced as an empty config.
    const { config, errors } = parseTenantYaml(yaml);
    setParseErrors(errors);
    if (errors.length) { setResult(null); return; }
    const routingResult = resolveRoutingLayers(config);

    // Build alert trace. A `_critical` key's whole value is its number
    // (tier 'critical'): `80:critical` there is no critical tier, so it
    // inhibits nothing. A base switched off takes its critical tier with it
    // (the exporter's familyHeadOff). A `_` key is no threshold (the
    // exporter's baseRowsSkipKey), and parseTenantYaml types it as parseYaml
    // does, which the reader must not be handed.
    const isKey = !traceMetric.startsWith('_');
    // A traced `<base>_critical` key is read as one (criticalRowBase), and,
    // as resolveCriticalRows does after reading it, is not served when its
    // base is switched off (familyHeadOff); an unreadable value is still
    // reported as such.
    const tracedCritical = isCriticalKey(traceMetric);
    const tracedRow = isKey ? readThresholdRow(config[traceMetric], tracedCritical ? 'critical' : 'base') : { kind: 'absent' };
    const tracedHeadOff = tracedCritical
      && readThresholdRow(config[traceMetric.slice(0, -'_critical'.length)]).kind === 'disabled';
    const baseRow = tracedHeadOff && tracedRow.kind === 'number' ? { kind: 'disabled' } : tracedRow;
    const critRow = isKey ? readThresholdRow(config[`${traceMetric}_critical`], 'critical') : { kind: 'absent' };
    const threshold = baseRow.kind === 'number' ? baseRow.number : null;
    // `70:critical` on the base key is a critical-severity row, not a warning one.
    const thresholdSeverity = baseRow.kind === 'number' ? baseRow.severity : null;
    const critThreshold = critRow.kind === 'number' && baseRow.kind !== 'disabled' ? critRow.number : null;
    const hasCritical = critThreshold !== null;
    const unreadable = [
      baseRow.kind === 'unreadable' && { key: traceMetric, msg: unreadableThresholdMessage(baseRow.raw, tracedCritical ? 'critical' : 'base') },
      critRow.kind === 'unreadable' && { key: `${traceMetric}_critical`, msg: unreadableThresholdMessage(critRow.raw, 'critical') },
    ].filter(Boolean);

    // Determine inhibit effect
    const isInhibited = traceSeverity === 'warning' && hasCritical;

    // Check domain policy violations
    const resolvedReceiver = routingResult.resolved.receiver_type;
    const policyViolations = [];
    for (const [domain, policy] of Object.entries(DOMAIN_POLICIES)) {
      const c = policy.constraints || {};
      if (c.forbidden_receiver_types?.includes(resolvedReceiver)) {
        policyViolations.push({ domain, reason: t(`禁止使用 ${resolvedReceiver}`, `${resolvedReceiver} forbidden`) });
      }
    }

    setResult({
      ...routingResult,
      trace: {
        metric: traceMetric,
        severity: traceSeverity,
        threshold,
        thresholdSeverity,
        criticalThreshold: critThreshold,
        hasCritical,
        isInhibited,
        unreadable,
        policyViolations,
      },
    });
  }, [yaml, traceMetric, traceSeverity]);

  const layerColors = {
    platform: 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-fg)] border-[color:var(--da-color-surface-border)]',
    profile: 'bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-info-text)] border-[color:var(--da-color-info)]',
    tenant: 'bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)] border-[color:var(--da-color-warning)]',
    enforced: 'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)] border-[color:var(--da-color-error)]',
    skip: 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)] border-[color:var(--da-color-surface-border)]',
  };

  const ROUTING_KEYS = ['receiver_type', 'group_by', 'group_wait', 'group_interval', 'repeat_interval', 'webhook_url', 'email_to'];

  return (
    <div>
      <h3 className="text-lg font-semibold mb-3">
        {t('告警路由追蹤', 'Alert Routing Trace')}
      </h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('輸入 tenant YAML 與要追蹤的 metric，顯示告警從觸發到通知的完整路徑，包括四層路由合併、platform enforced route、inhibit rule 抑制效果。',
           'Enter tenant YAML and select a metric to trace. Shows the complete alert path from firing to notification, including four-layer routing merge, platform enforced routes, and inhibit rule suppression.')}
      </p>

      {/* Trace controls */}
      <div className="flex flex-wrap gap-3 mb-4 p-3 bg-[color:var(--da-color-accent-soft)] rounded-lg border border-[color:var(--da-color-accent-border-soft)]">
        <div className="flex-1 min-w-48">
          <label htmlFor="rt-trace-metric" className="text-xs font-medium text-[color:var(--da-color-info-text)] block mb-1">
            {t('追蹤 Metric', 'Trace Metric')}
          </label>
          <input
            id="rt-trace-metric"
            type="text"
            value={traceMetric}
            onChange={(e) => setTraceMetric(e.target.value)}
            className="w-full text-sm px-2 py-1.5 border border-[color:var(--da-color-surface-border)] rounded bg-[color:var(--da-color-surface)] text-[color:var(--da-color-fg)] focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]"
            placeholder="mysql_connection_usage_percent"
          />
        </div>
        <div>
          <label htmlFor="rt-trace-severity" className="text-xs font-medium text-[color:var(--da-color-info-text)] block mb-1">
            {t('嚴重度', 'Severity')}
          </label>
          <select
            id="rt-trace-severity"
            value={traceSeverity}
            onChange={(e) => setTraceSeverity(e.target.value)}
            className="text-sm px-2 py-1.5 border border-[color:var(--da-color-surface-border)] rounded bg-[color:var(--da-color-surface)] text-[color:var(--da-color-fg)] focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]"
          >
            <option value="warning">warning</option>
            <option value="critical">critical</option>
          </select>
        </div>
      </div>

      <div className="flex gap-2 mb-2">
        <button
          onClick={() => setYaml(generateSampleYaml(['mariadb', 'kubernetes'], false))}
          className="text-xs px-2 py-1 bg-[color:var(--da-color-surface-hover)] hover:bg-[color:var(--da-color-accent-soft)] rounded"
        >{t('範例：直接 routing', 'Example: Direct routing')}</button>
        <button
          onClick={() => setYaml(generateSampleYaml(['mariadb', 'kubernetes'], true))}
          className="text-xs px-2 py-1 bg-[color:var(--da-color-surface-hover)] hover:bg-[color:var(--da-color-accent-soft)] rounded"
        >{t('範例：Routing Profile', 'Example: Routing Profile')}</button>
      </div>

      <textarea
        value={yaml}
        onChange={(e) => setYaml(e.target.value)}
        className="w-full h-40 font-mono text-xs p-2 border rounded-lg bg-[color:var(--da-color-surface-hover)]"
        aria-label={t('Routing Profile YAML', 'Routing Profile YAML')}
      />

      <button
        onClick={visualize}
        className="mt-3 px-4 py-2 bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] rounded-lg hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
      >
        {t('追蹤告警路徑', 'Trace Alert Path')}
      </button>

      {parseErrors.length > 0 && (
        <div className="mt-4 p-3 rounded-lg border border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)] text-sm text-[color:var(--da-color-error-text)]" data-testid="trace-parse-errors">
          {parseErrors.map((msg) => <div key={msg}>{msg}</div>)}
        </div>
      )}

      {result && (
        <div className="mt-4">
          {/* Alert origin */}
          <div className="p-4 rounded-lg border-2 border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] mb-0">
            <div className="flex items-center gap-2 mb-2">
              <span className="w-6 h-6 rounded-full bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] flex items-center justify-center text-xs font-bold">!</span>
              <span className="font-semibold text-sm text-[color:var(--da-color-info-text)]">
                {t('告警觸發', 'Alert Fires')}
              </span>
            </div>
            <div className="text-xs font-mono bg-[color:var(--da-color-surface)] rounded p-2 space-y-0.5">
              <div><span className="text-[color:var(--da-color-muted)]">metric:</span> <span className="font-bold">{result.trace.metric}</span></div>
              <div><span className="text-[color:var(--da-color-muted)]">severity:</span> <span className={`font-bold ${result.trace.severity === 'critical' ? 'text-[color:var(--da-color-error-text)]' : 'text-[color:var(--da-color-warning-text)]'}`}>{result.trace.severity}</span></div>
              {result.trace.threshold !== null && (
                <div>
                  <span className="text-[color:var(--da-color-muted)]">threshold:</span> {result.trace.threshold}
                  {result.trace.thresholdSeverity === 'critical' && <span className="ml-1 text-[color:var(--da-color-error-text)]">(critical)</span>}
                  {result.trace.hasCritical && <span className="ml-2 text-[color:var(--da-color-muted)]">critical: {result.trace.criticalThreshold}</span>}
                </div>
              )}
              {result.trace.unreadable.map(({ key, msg }) => (
                <div key={key} data-testid={`trace-unreadable-${key}`} className="text-[color:var(--da-color-error-text)] font-sans">
                  {key}: {msg}
                </div>
              ))}
            </div>
          </div>

          {/* Inhibit check */}
          <div className="flex justify-center py-1">
            <div className="w-px h-4 bg-[color:var(--da-color-surface-border)]"></div>
          </div>
          <div className={`p-3 rounded-lg border-2 ${
            result.trace.isInhibited
              ? 'border-[color:var(--da-color-semantic-other)] bg-[color:var(--da-color-tag-bg)]'
              : 'border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface-hover)]'
          }`}>
            <div className="flex items-center gap-2 text-sm">
              <span className={`w-5 h-5 rounded-full flex items-center justify-center text-xs ${
                result.trace.isInhibited ? 'bg-[color:var(--da-color-semantic-other)] text-[color:var(--da-color-surface)]' : 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)]'
              }`}>
                {result.trace.isInhibited ? '!' : <span aria-hidden="true">✓</span>}
              </span>
              <span className="font-medium">
                {t('Inhibit Rule 檢查', 'Inhibit Rule Check')}
              </span>
            </div>
            <div className="mt-1 text-xs">
              {result.trace.isInhibited ? (
                <span className="text-[color:var(--da-color-semantic-other)]">
                  {t(`⚠ WARNING 被抑制 — 同時存在 ${result.trace.metric}_critical 閾值。Alertmanager inhibit rule 將抑制此 WARNING，只發送 CRITICAL。此告警不會到達通知管道。`,
                     `⚠ WARNING suppressed — ${result.trace.metric}_critical threshold exists. Alertmanager inhibit rule will suppress this WARNING, sending only CRITICAL. This alert will NOT reach the notification channel.`)}
                </span>
              ) : result.trace.hasCritical && result.trace.severity === 'critical' ? (
                <span className="text-[color:var(--da-color-success-text)]">
                  <><span aria-hidden="true">✓</span> {t('CRITICAL 直通 — 同時會抑制對應的 WARNING 告警', 'CRITICAL passes through — also suppresses corresponding WARNING alert')}</>
                </span>
              ) : (
                <span className="text-[color:var(--da-color-muted)]">
                  <><span aria-hidden="true">✓</span> {t('通過 — 無 inhibit 規則影響此告警', 'Pass — no inhibit rules affect this alert')}</>
                </span>
              )}
            </div>
          </div>

          {/* If inhibited, show stop */}
          {result.trace.isInhibited ? (
            <div className="mt-2 p-3 rounded-lg border-2 border-dashed border-[color:var(--da-color-semantic-other)] bg-[color:var(--da-color-tag-bg)] text-center">
              <span className="text-[color:var(--da-color-semantic-other)] text-sm font-medium">
                {t('🛑 告警在此被抑制，不繼續路由', '🛑 Alert suppressed here, routing stops')}
              </span>
            </div>
          ) : (
            <>
              {/* Four-layer routing cascade */}
              <div className="flex justify-center py-1">
                <div className="w-px h-4 bg-[color:var(--da-color-surface-border)]"></div>
              </div>

              <div className="p-3 rounded-lg border bg-[color:var(--da-color-surface-hover)] mb-0">
                <div className="text-sm font-medium text-[color:var(--da-color-fg)] mb-2">
                  {t('四層路由合併 (ADR-007)', 'Four-Layer Routing Merge (ADR-007)')}
                </div>

                <div className="space-y-0">
                  {result.layers.map((layer, i) => {
                    const isSkip = layer.source === 'skip';
                    const hasOverrides = Object.keys(layer.overrides).length > 0;
                    return (
                      <div key={i}>
                        {i > 0 && (
                          <div className="flex justify-center py-0.5">
                            <div className="w-px h-3 bg-[color:var(--da-color-surface-border)]"></div>
                          </div>
                        )}
                        <div className={`p-3 rounded-lg border ${layerColors[layer.source]} ${isSkip ? 'border-dashed' : ''}`}>
                          <div className="flex items-center justify-between mb-1">
                            <div className="flex items-center gap-2">
                              <span className={`w-5 h-5 rounded-full flex items-center justify-center text-xs font-bold ${
                                isSkip ? 'bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-muted)]' : 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-fg)]'
                              }`}>{layer.layer}</span>
                              <span className="font-semibold text-xs">{layer.label}</span>
                            </div>
                            <code className="text-xs font-mono px-1.5 py-0.5 bg-[color:var(--da-color-surface)] rounded">
                              {layer.name}
                            </code>
                          </div>
                          {hasOverrides && (
                            <div className="mb-1 space-y-0.5">
                              {Object.entries(layer.overrides).map(([key, change]) => (
                                <div key={key} className="text-xs flex items-center gap-1">
                                  <span className="font-mono font-medium">{key}:</span>
                                  <span className="line-through text-[color:var(--da-color-muted)]">{String(change.from || t('（未設）', '(unset)'))}</span>
                                  <span className="mx-1">&rarr;</span>
                                  <span className="font-bold">{String(change.to)}</span>
                                </div>
                              ))}
                            </div>
                          )}
                          {isSkip && (
                            <div className="text-xs italic">
                              {t('本層未配置，繼承上層值', 'Not configured, inherits from above')}
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Policy check */}
              {result.trace.policyViolations.length > 0 && (
                <>
                  <div className="flex justify-center py-1">
                    <div className="w-px h-4 bg-[color:var(--da-color-surface-border)]"></div>
                  </div>
                  <div className="p-3 rounded-lg border-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]">
                    <div className="text-sm font-medium text-[color:var(--da-color-warning-text)] mb-1">
                      <><span aria-hidden="true">⚠</span> {t('Domain Policy 警告', 'Domain Policy Warnings')}</>
                    </div>
                    {result.trace.policyViolations.map((v, i) => (
                      <div key={i} className="text-xs text-[color:var(--da-color-warning-text)]">
                        <span className="font-mono">{v.domain}</span>: {v.reason}
                      </div>
                    ))}
                  </div>
                </>
              )}

              {/* Final resolved route */}
              <div className="flex justify-center py-1">
                <div className="w-px h-4 bg-[color:var(--da-color-surface-border)]"></div>
              </div>
              <div className="p-4 rounded-lg border-2 border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]">
                <div className="flex items-center gap-2 mb-2">
                  <span className="w-6 h-6 rounded-full bg-[color:var(--da-color-success)] text-[color:var(--da-color-surface)] flex items-center justify-center text-xs font-bold"><span aria-hidden="true">✓</span></span>
                  <span className="text-[color:var(--da-color-success-text)] font-bold text-sm">
                    {t('通知送達', 'Notification Delivered')}
                  </span>
                </div>
                <div className="text-xs font-mono bg-[color:var(--da-color-surface)] rounded p-2 space-y-0.5">
                  {ROUTING_KEYS.map(k => {
                    const v = result.resolved[k];
                    if (v === undefined) return null;
                    return (
                      <div key={k}>
                        {k}: {Array.isArray(v) ? `[${v.join(', ')}]` : String(v)}
                      </div>
                    );
                  })}
                </div>
                <div className="mt-2 text-xs text-[color:var(--da-color-success-text)]">
                  {t(
                    `告警 ${result.trace.metric} (severity=${result.trace.severity}) 透過 ${result.resolved.receiver_type} 送達通知管道。`,
                    `Alert ${result.trace.metric} (severity=${result.trace.severity}) delivered via ${result.resolved.receiver_type} channel.`
                  )}
                </div>
              </div>

              {/* Platform enforced (NOC) duplicate notification note */}
              <div className="flex justify-center py-1">
                <div className="w-px h-4 bg-[color:var(--da-color-surface-border)]"></div>
              </div>
              <div className="p-3 rounded-lg border-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]">
                <div className="flex items-center gap-2 mb-1">
                  <span className="w-5 h-5 rounded-full bg-[color:var(--da-color-error-text)] text-[color:var(--da-color-surface)] flex items-center justify-center text-xs font-bold">4</span>
                  <span className="text-[color:var(--da-color-error-text)] font-semibold text-xs">
                    {t('平台強制路由 (NOC) — 同步副本', 'Platform Enforced Route (NOC) — Parallel Copy')}
                  </span>
                </div>
                <div className="text-xs text-[color:var(--da-color-error-text)]">
                  {t(
                    '_routing_enforced 路由獨立於 tenant 路由，平台 NOC 團隊永遠會收到所有告警的副本（使用 platform_summary 雙視角 annotation）。此機制確保平台團隊具有全局告警可見性。',
                    '_routing_enforced operates independently from tenant routing. Platform NOC team always receives a copy of all alerts (using platform_summary dual-perspective annotations). This ensures platform-wide alert visibility.'
                  )}
                </div>
              </div>
            </>
          )}

          {/* Export trace result as JSON */}
          <div className="mt-3 flex justify-end">
            <button
              className="text-xs px-3 py-1 rounded border border-[color:var(--da-color-surface-border)] text-[color:var(--da-color-muted)] hover:bg-[color:var(--da-color-surface-hover)]"
              onClick={() => copy(JSON.stringify(result, null, 2))}
            >
              {t('複製 JSON', 'Copy JSON')} <span className="ml-1 text-[color:var(--da-color-success-text)]">{copied && t('已複製', 'Copied!')}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// <!-- jsx-loader-compat: ignore -->
export { RoutingTraceTab };
