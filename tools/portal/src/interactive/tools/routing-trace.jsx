---
title: "Routing Trace Wizard"
version: v2.9.0
lang: en
---

import React, { useState, useMemo } from 'react';

// PR-portal-18: 4-layer route-resolution algorithm + validators + step gate
// extracted to a unit-testable module (was inline + 0%-covered, despite being
// the correctness-critical core of the tool).
import {
  isValidAlertName,
  isValidLabelKey,
  isValidTenantLabel,
  computeTrace,
  canAdvance,
} from './routing-trace/routing.js';
import { CopyButton } from './_common/components/CopyButton.jsx';
import { TENANT_ID_DESCRIPTION } from './_common/validation/tenant-id.js';

const t = window.__t || ((zh, en) => en);

// Same label-key convention (and wording) as Alert Builder: a warning, not a
// gate. A key outside it still routes in this simulator, but it is not the
// key a rule pack or a tenant label would carry.
function LabelKeyWarning({ keys, testId }) {
  if (!keys.some((k) => k && !isValidLabelKey(k))) return null;
  return (
    <p data-testid={testId} className="text-xs text-[color:var(--da-color-warning-text)]">
      <span aria-hidden="true">⚠</span> {t('Label key 慣例：[a-z][a-z0-9_]*（小寫 + 底線）', 'Label key convention: [a-z][a-z0-9_]* (lowercase + underscore)')}
    </p>
  );
}

/* ── Step definitions ─────────────────────────────────────────────────
 *
 * 4-step routing trace simulator (S#92 / C-3 PR-3):
 *
 *   1. Alert input — alertname + labels + severity
 *   2. Default route — top-level receiver + group_by
 *   3. Child routes — list of {match, receiver} (first-match-wins)
 *   4. Trace result — matched route hierarchy + final receiver
 *
 * Honest scope:
 *   - Form-driven, NO arbitrary YAML parsing (avoid vendor dep)
 *   - Equality matchers only — NO regex (`match_re` / `matchers`)
 *   - Single-level child routes — NO nested route trees
 *   - First-match-wins — NO Alertmanager `continue: true` semantics
 *   - NO timing simulation (group_wait / group_interval / repeat_interval)
 *   - NO inhibit rules (orthogonal; the Self-Service Portal's Alert Preview
 *     tab marks the warnings a firing critical inhibits)
 *
 * The wizard teaches the routing CONCEPT (label matchers → tree walk →
 * receiver) without trying to be a complete Alertmanager simulator.
 * For full simulation use alertmanager itself + amtool.
 * ─────────────────────────────────────────────────────────────────── */

const STEPS = [
  { id: 'alert', label: () => t('1. 樣本告警', '1. Sample Alert') },
  { id: 'default', label: () => t('2. 預設路由', '2. Default Route') },
  { id: 'children', label: () => t('3. 子路由', '3. Child Routes') },
  { id: 'trace', label: () => t('4. 追蹤結果', '4. Trace Result') },
];

const SEVERITY_OPTIONS = [
  { id: 'warning', label: 'warning', icon: '⚠️' },
  { id: 'critical', label: 'critical', icon: '🚨' },
  { id: 'info', label: 'info', icon: 'ℹ️' },
];

const PRESET_RECEIVERS = ['default-pager', 'team-platform', 'team-database', 'team-frontend', 'noisy-channel'];

/* ── Reusable input field ─────────────────────────────────────────── */
function Field({ label, hint, error, children }) {
  return (
    <label className="block">
      <span className="block text-sm font-medium text-[color:var(--da-color-fg)] mb-1">
        {label}
      </span>
      {children}
      {hint && !error && (
        <span className="block text-xs text-[color:var(--da-color-muted)] mt-1">
          {hint}
        </span>
      )}
      {error && (
        <span className="block text-xs font-semibold text-[color:var(--da-color-error-text)] mt-1" role="alert">
          {error}
        </span>
      )}
    </label>
  );
}

const inputClass =
  'w-full px-3 py-2 text-sm border border-[color:var(--da-color-surface-border)] rounded-md bg-[color:var(--da-color-surface)] text-[color:var(--da-color-fg)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]';

// C-4 PR-1 (S#94) — read `?tenant_id=<id>` from URL and pre-fill it
// as a `tenant` label on the seeded sample alert. Triggered from
// Tenant Manager card deep-link. Falls through silently when the
// query param is absent (standalone usage).
function getInitialAlertLabels() {
  var base = { team: 'platform', env: 'prod' };
  try {
    var params = new URLSearchParams(window.location.search);
    var tenantId = params.get('tenant_id');
    if (tenantId) base.tenant = tenantId;
  } catch (_err) {
    // window.location unavailable — keep default labels.
  }
  return base;
}

/* ── Main component ───────────────────────────────────────────────── */
export default function RoutingTrace() {
  const [step, setStep] = useState(0);
  const [state, setState] = useState({
    alert: {
      alertname: 'HighCPUUsage',
      severity: 'critical',
      labels: getInitialAlertLabels(),
    },
    defaultRoute: {
      receiver: 'default-pager',
      groupBy: 'alertname,cluster',
    },
    childRoutes: [
      { match: { severity: 'critical' }, receiver: 'team-platform' },
      { match: { team: 'database' }, receiver: 'team-database' },
    ],
  });

  const trace = useMemo(() => computeTrace(state), [state]);

  const setAlertField = (key, value) =>
    setState((s) => ({ ...s, alert: { ...s.alert, [key]: value } }));
  const setAlertLabel = (key, value) =>
    setState((s) => ({
      ...s,
      alert: { ...s.alert, labels: { ...(s.alert.labels || {}), [key]: value } },
    }));
  const removeAlertLabel = (key) =>
    setState((s) => {
      const next = { ...(s.alert.labels || {}) };
      delete next[key];
      return { ...s, alert: { ...s.alert, labels: next } };
    });
  const addAlertLabelRow = () =>
    setState((s) => {
      const labels = { ...(s.alert.labels || {}) };
      labels[`label_${Object.keys(labels).length + 1}`] = '';
      return { ...s, alert: { ...s.alert, labels } };
    });

  const setDefaultField = (key, value) =>
    setState((s) => ({ ...s, defaultRoute: { ...s.defaultRoute, [key]: value } }));

  const setChildRoute = (index, updater) =>
    setState((s) => {
      const next = [...s.childRoutes];
      next[index] = updater(next[index]);
      return { ...s, childRoutes: next };
    });
  const setChildMatch = (index, key, value) =>
    setChildRoute(index, (r) => ({
      ...r,
      match: { ...(r.match || {}), [key]: value },
    }));
  const removeChildMatch = (index, key) =>
    setChildRoute(index, (r) => {
      const next = { ...(r.match || {}) };
      delete next[key];
      return { ...r, match: next };
    });
  const addChildMatchRow = (index) =>
    setChildRoute(index, (r) => {
      const next = { ...(r.match || {}) };
      next[`label_${Object.keys(next).length + 1}`] = '';
      return { ...r, match: next };
    });
  const addChildRoute = () =>
    setState((s) => ({
      ...s,
      childRoutes: [...s.childRoutes, { match: {}, receiver: '' }],
    }));
  const removeChildRoute = (index) =>
    setState((s) => ({
      ...s,
      childRoutes: s.childRoutes.filter((_, i) => i !== index),
    }));

  const advance = () => setStep((s) => Math.min(s + 1, STEPS.length - 1));
  const retreat = () => setStep((s) => Math.max(s - 1, 0));

  const traceText = useMemo(() => {
    const lines = [];
    lines.push(t('Routing Trace Result', 'Routing Trace Result'));
    lines.push('═'.repeat(40));
    for (const reason of trace.reasons) lines.push(reason);
    lines.push('');
    lines.push(
      t(
        `Final Receiver: ${trace.receiver}`,
        `Final Receiver: ${trace.receiver}`
      )
    );
    lines.push(
      t(
        `Matched Child Route: ${trace.matchedRoute === null ? '(default fall-through)' : `#${trace.matchedRoute + 1}`}`,
        `Matched Child Route: ${trace.matchedRoute === null ? '(default fall-through)' : `#${trace.matchedRoute + 1}`}`
      )
    );
    return lines.join('\n');
  }, [trace]);

  return (
    <div className="max-w-3xl mx-auto p-6 space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[color:var(--da-color-fg)] mb-1">
          {t('告警路由追蹤精靈', 'Routing Trace Wizard')}
        </h1>
        <p className="text-sm text-[color:var(--da-color-muted)]">
          {t(
            '4 步模擬 Alertmanager 路由樹：定義樣本告警 + 預設路由 + 子路由，查看哪個 receiver 收到。',
            '4-step Alertmanager routing tree simulator: define sample alert + default route + child routes, see which receiver gets it.'
          )}
        </p>
      </div>

      {/* Step indicator */}
      <nav
        aria-label={t('精靈進度', 'Wizard progress')}
        className="flex flex-wrap gap-2"
      >
        {STEPS.map((s, i) => {
          const active = i === step;
          const done = i < step;
          return (
            <button
              key={s.id}
              type="button"
              onClick={() => i <= step && setStep(i)}
              disabled={i > step}
              data-testid={`routing-trace-step-${s.id}`}
              className={`px-3 py-1.5 text-xs font-medium rounded-full border transition-colors ${
                active
                  ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)]'
                  : done
                  ? 'border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success)]'
                  : 'border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)] text-[color:var(--da-color-muted)]'
              } disabled:opacity-60`}
            >
              {s.label()}
            </button>
          );
        })}
      </nav>

      {/* Step 0: Alert */}
      {step === 0 && (
        <div className="space-y-4 p-5 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]">
          <Field
            label={t('Alert 名稱', 'Alert Name')}
            hint={t('PascalCase；alertname label 值', 'PascalCase; alertname label value')}
            error={
              state.alert.alertname && !isValidAlertName(state.alert.alertname)
                ? t('名稱含非法字元', 'Invalid identifier')
                : null
            }
          >
            <input
              type="text"
              value={state.alert.alertname}
              onChange={(e) => setAlertField('alertname', e.target.value)}
              placeholder="HighCPUUsage"
              data-testid="routing-trace-alertname"
              className={inputClass}
            />
          </Field>
          <Field label={t('嚴重程度', 'Severity')}>
            <div className="flex gap-2 flex-wrap">
              {SEVERITY_OPTIONS.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setAlertField('severity', s.id)}
                  data-testid={`routing-trace-severity-${s.id}`}
                  className={`px-3 py-1.5 text-xs rounded border ${
                    state.alert.severity === s.id
                      ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-accent)]'
                      : 'border-[color:var(--da-color-surface-border)] text-[color:var(--da-color-muted)]'
                  }`}
                >
                  {s.icon} {s.label}
                </button>
              ))}
            </div>
          </Field>
          <Field
            label={t('額外 Labels（key=value）', 'Extra Labels (key=value)')}
            hint={t(
              '除了 alertname / severity 之外，可加 team / service / env 等標籤幫助路由匹配。',
              'Beyond alertname / severity, add team / service / env labels to help routing match.'
            )}
          >
            <div className="space-y-2">
              {Object.entries(state.alert.labels || {}).map(([k, v]) => (
                <div key={k} className="flex gap-2">
                  <input
                    type="text"
                    value={k}
                    onChange={(e) => {
                      const newKey = e.target.value;
                      setState((s) => {
                        const labels = { ...(s.alert.labels || {}) };
                        delete labels[k];
                        labels[newKey] = v;
                        return { ...s, alert: { ...s.alert, labels } };
                      });
                    }}
                    placeholder="key"
                    aria-invalid={k !== '' && !isValidLabelKey(k)}
                    className={`${inputClass} flex-1`}
                  />
                  <input
                    type="text"
                    value={v}
                    onChange={(e) => setAlertLabel(k, e.target.value)}
                    placeholder="value"
                    className={`${inputClass} flex-1`}
                  />
                  <button
                    type="button"
                    onClick={() => removeAlertLabel(k)}
                    aria-label={t('移除', 'Remove')}
                    className="px-2 text-sm font-bold text-[color:var(--da-color-error-text)]"
                  >
                    ✕
                  </button>
                </div>
              ))}
              <button
                type="button"
                onClick={addAlertLabelRow}
                className="text-sm text-[color:var(--da-color-accent)] hover:text-[color:var(--da-color-accent-hover)] underline decoration-dotted underline-offset-4"
              >
                + {t('新增 Label', 'Add Label')}
              </button>
              <LabelKeyWarning keys={Object.keys(state.alert.labels || {})} testId="routing-trace-alert-label-warning" />
              {!isValidTenantLabel(state.alert.labels) && (
                <p role="alert" data-testid="tenant-label-invalid" className="text-xs text-[color:var(--da-color-error-text)]">
                  <span aria-hidden="true">⚠</span> {t(`tenant label 不是合法的租戶 id：${TENANT_ID_DESCRIPTION}`, `The tenant label is no valid tenant id: ${TENANT_ID_DESCRIPTION}`)}
                </p>
              )}
            </div>
          </Field>
        </div>
      )}

      {/* Step 1: Default route */}
      {step === 1 && (
        <div className="space-y-4 p-5 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]">
          <Field
            label={t('預設 Receiver', 'Default Receiver')}
            hint={t(
              '當沒有任何子路由匹配時，告警送往這個 receiver。',
              'Used when no child route matches the alert.'
            )}
          >
            <input
              type="text"
              list="receivers"
              value={state.defaultRoute.receiver}
              onChange={(e) => setDefaultField('receiver', e.target.value)}
              placeholder="default-pager"
              data-testid="routing-trace-default-receiver"
              className={inputClass}
            />
            <datalist id="receivers">
              {PRESET_RECEIVERS.map((r) => (
                <option key={r} value={r} />
              ))}
            </datalist>
          </Field>
          <Field
            label={t('Group By（資訊用）', 'Group By (informational)')}
            hint={t(
              '逗號分隔的標籤名；本 wizard 不模擬 grouping，僅展示。',
              'Comma-separated label names; this wizard does not simulate grouping, displayed for completeness.'
            )}
          >
            <input
              type="text"
              value={state.defaultRoute.groupBy}
              onChange={(e) => setDefaultField('groupBy', e.target.value)}
              placeholder="alertname,cluster"
              className={inputClass}
            />
          </Field>
          <div className="p-3 border-l-4 border-[color:var(--da-color-info)] bg-[color:var(--da-color-info-soft)] rounded">
            <p className="text-xs text-[color:var(--da-color-muted)]">
              <span aria-hidden="true">⚠</span>{' '}
              {t(
                'Honest scope：本 wizard 不模擬 group_wait / group_interval / repeat_interval timing；僅模擬「哪個 receiver 收到」。',
                'Honest scope: this wizard does not simulate group_wait / group_interval / repeat_interval timing; only "which receiver receives".'
              )}
            </p>
          </div>
        </div>
      )}

      {/* Step 2: Child routes */}
      {step === 2 && (
        <div className="space-y-4">
          <p className="text-sm text-[color:var(--da-color-muted)]">
            {t(
              '由上至下評估；第一個 match 全滿足者 wins（first-match-wins，不模擬 continue: true）。',
              'Evaluated top-to-bottom; first whose match labels are ALL satisfied wins (first-match-wins; does not simulate continue: true).'
            )}
          </p>
          {state.childRoutes.map((r, i) => (
            <div
              key={i}
              className="p-4 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]"
              data-testid={`routing-trace-child-route-${i}`}
            >
              <div className="flex items-center justify-between mb-3">
                <span className="text-sm font-semibold text-[color:var(--da-color-fg)]">
                  {t(`子路由 #${i + 1}`, `Child Route #${i + 1}`)}
                </span>
                <button
                  type="button"
                  onClick={() => removeChildRoute(i)}
                  aria-label={t('移除', 'Remove')}
                  className="text-xs text-[color:var(--da-color-error-text)] hover:underline"
                >
                  ✕ {t('移除', 'Remove')}
                </button>
              </div>
              <Field label={t('Receiver', 'Receiver')}>
                <input
                  type="text"
                  list="receivers"
                  value={r.receiver}
                  onChange={(e) =>
                    setChildRoute(i, (cr) => ({ ...cr, receiver: e.target.value }))
                  }
                  placeholder="team-platform"
                  className={inputClass}
                />
              </Field>
              <Field
                label={t('Match Labels (key=value)', 'Match Labels (key=value)')}
                hint={t(
                  '所有條件必須同時成立才視為 match（AND 語意）。',
                  'All conditions must hold simultaneously to match (AND semantics).'
                )}
              >
                <div className="space-y-2">
                  {Object.entries(r.match || {}).map(([k, v]) => (
                    <div key={k} className="flex gap-2">
                      <input
                        type="text"
                        value={k}
                        onChange={(e) => {
                          const newKey = e.target.value;
                          setChildRoute(i, (cr) => {
                            const next = { ...(cr.match || {}) };
                            delete next[k];
                            next[newKey] = v;
                            return { ...cr, match: next };
                          });
                        }}
                        placeholder="key"
                        aria-invalid={k !== '' && !isValidLabelKey(k)}
                        className={`${inputClass} flex-1`}
                      />
                      <input
                        type="text"
                        value={v}
                        onChange={(e) => setChildMatch(i, k, e.target.value)}
                        placeholder="value"
                        className={`${inputClass} flex-1`}
                      />
                      <button
                        type="button"
                        onClick={() => removeChildMatch(i, k)}
                        aria-label={t('移除', 'Remove')}
                        className="px-2 text-sm font-bold text-[color:var(--da-color-error-text)]"
                      >
                        ✕
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={() => addChildMatchRow(i)}
                    className="text-xs text-[color:var(--da-color-accent)] hover:text-[color:var(--da-color-accent-hover)] underline decoration-dotted underline-offset-4"
                  >
                    + {t('新增 Match', 'Add Match')}
                  </button>
                  <LabelKeyWarning keys={Object.keys(r.match || {})} testId={`routing-trace-match-label-warning-${i}`} />
                </div>
              </Field>
            </div>
          ))}
          <button
            type="button"
            onClick={addChildRoute}
            data-testid="routing-trace-add-child-route"
            className="px-4 py-2 text-sm font-medium border border-dashed border-[color:var(--da-color-surface-border)] rounded-lg w-full hover:border-[color:var(--da-color-accent)] hover:text-[color:var(--da-color-accent)]"
          >
            + {t('新增子路由', 'Add Child Route')}
          </button>
        </div>
      )}

      {/* Step 3: Trace result */}
      {step === 3 && (
        <div className="space-y-4">
          <div
            className={`p-4 rounded-lg border-l-4 ${
              trace.matchedRoute === null
                ? 'border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]'
                : 'border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]'
            }`}
          >
            <div className="flex items-center justify-between mb-2">
              <span className="text-sm font-semibold text-[color:var(--da-color-fg)]">
                {trace.matchedRoute === null
                  ? t('預設路由 Fall-through', 'Default Route Fall-through')
                  : t(
                      `匹配子路由 #${trace.matchedRoute + 1}`,
                      `Matched Child Route #${trace.matchedRoute + 1}`
                    )}
              </span>
              <CopyButton
                text={traceText}
                labelZh="複製追蹤結果"
                labelEn="Copy Trace"
                testId="routing-trace-copy"
                className="px-3 py-1.5 text-xs font-medium rounded bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] hover:bg-[color:var(--da-color-accent-hover)]"
              />
            </div>
            <p className="text-base font-bold text-[color:var(--da-color-fg)]">
              <span className="text-xs font-normal text-[color:var(--da-color-muted)]">
                {t('最終 Receiver:', 'Final Receiver:')}
              </span>{' '}
              <span data-testid="routing-trace-receiver">{trace.receiver}</span>
            </p>
          </div>
          <div className="p-4 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-2">
              {t('追蹤步驟', 'Trace Steps')}
            </h3>
            <ol
              data-testid="routing-trace-reasons"
              className="text-xs font-mono text-[color:var(--da-color-fg)] space-y-1"
            >
              {trace.reasons.map((r, i) => (
                <li key={i} className="leading-relaxed">
                  {i + 1}. {r}
                </li>
              ))}
            </ol>
          </div>
          <div className="p-4 border-l-4 border-[color:var(--da-color-info)] bg-[color:var(--da-color-info-soft)] rounded">
            <h4 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-1">
              {t('整合提示', 'Integration tips')}
            </h4>
            <ul className="text-xs text-[color:var(--da-color-muted)] space-y-1 list-disc pl-5">
              <li>
                {t(
                  '完整 Alertmanager 模擬：用 amtool 對 alertmanager.yml 跑 routes test。',
                  'Full Alertmanager simulation: use amtool routes test against alertmanager.yml.'
                )}
              </li>
              <li>
                {t(
                  'inhibit rules：Self-Service Portal 的「告警預覽」分頁會標出 critical 觸發時被抑制的 warning。',
                  'Inhibit rules: the Self-Service Portal\'s Alert Preview tab marks the warnings a firing critical suppresses.'
                )}
              </li>
              <li>
                {t(
                  '本 wizard 教 routing 概念（label match + tree walk + receiver），不教 timing / grouping。',
                  'This wizard teaches the routing concept (label match + tree walk + receiver), not timing / grouping.'
                )}
              </li>
            </ul>
          </div>
        </div>
      )}

      {/* Navigation */}
      <div className="flex justify-between items-center pt-2">
        <button
          type="button"
          onClick={retreat}
          disabled={step === 0}
          className="px-4 py-2 text-sm text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)] disabled:opacity-40"
        >
          ← {t('上一步', 'Back')}
        </button>
        {step < STEPS.length - 1 ? (
          <button
            type="button"
            onClick={advance}
            disabled={!canAdvance(step, state)}
            data-testid="routing-trace-next"
            className="px-4 py-2 text-sm font-medium rounded bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] hover:bg-[color:var(--da-color-accent-hover)] disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {t('下一步', 'Next')} →
          </button>
        ) : (
          <span className="text-sm text-[color:var(--da-color-muted)]">
            {t('修改任何設定，trace 即時重算', 'Edit any field — trace recomputes live')}
          </span>
        )}
      </div>
    </div>
  );
}
