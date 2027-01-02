---
title: "Custom Alert Recipe Builder"
lang: en
---

import React, { useState, useEffect, useMemo, useRef } from 'react';
import { useDebouncedValue } from './_common/hooks/useDebouncedValue.js';
import ENUMS from './_common/data/recipe-enums.json';
import { Loading } from './_common/components/Loading.jsx';
import { apiFetch } from './_common/api/api-fetch.js';
import { holdSignIn } from './_common/auth/sign-in.js';
import { isValidTenantId, TENANT_ID_DESCRIPTION } from './_common/validation/tenant-id.js';
import {
  recipeStatus,
  formSupported,
  isValidName,
  isValidMetric,
  opOptions,
  eqBlockedByGroupBy,
  eqBlockedByReduce,
  formForRecipe, withField,
  recipeFields,
  recipeRuleError,
  windowOptions,
  windowError,
  allRequiredValid,
  recipeSummary,
  buildRecipeObject,
  initialFormState,
  yamlSnippet,
  METRIC_FIELDS,
} from './recipe-builder/engine.js';

/* ── i18n helper ───────────────────────────────────────────────────── */
const t = window.__t || ((zh, en) => en);

/* ── Custom Alert Recipe Builder (ADR-105 §3, #741) ─────────────────
 *
 * A no-PromQL "Smart Form, Dumb Handoff" component: it produces a valid
 * `_custom_alerts` recipe object and hands it off — it does NOT own the
 * write. Two exits:
 *   - onSubmit absent (standalone, GitOps persona): renders a
 *     copy-paste YAML snippet WITH the full tenants/<id>/_custom_alerts
 *     wrapper (no "where do I paste it" friction).
 *   - onSubmit present (folded into tenant-manager): hands the
 *     RecipeObject to the write authority (name-based mutation + PUT with
 *     the tenant-api write preflight).
 *
 * The recipe/validation/YAML engine (status, field model, per-field +
 * whole-recipe validation, plain-English summary, RecipeObject + YAML
 * snippet) lives in ./recipe-builder/engine.js — imported above and unit
 * tested directly. All enums derive from recipe-enums.json (generated from
 * the exporter's recipe contract, #3229) — NO hardcoded enums.
 * ─────────────────────────────────────────────────────────────────── */

/* ── default live metric fetcher (overridable for tests / tenant-manager) ─ */
function defaultFetchMetrics(tenantId, q, signal) {
  const qs = q ? `?q=${encodeURIComponent(q)}` : '';
  return apiFetch(`/api/v1/tenants/${encodeURIComponent(tenantId)}/metrics${qs}`, { signal })
    .then((r) => { if (!r.ok) throw new Error(`discovery HTTP ${r.status}`); return r.json(); })
    .then((j) => (Array.isArray(j.metrics) ? j.metrics : []));
}

/* ── default live would-fire fetcher (#657; overridable for tests) ────
 * ADR-305 §5: asks tenant-api, POST /api/v1/tenants/{id}/recipe-preview
 * (same origin, behind the login). tenant-api authorizes the caller on the
 * path's tenant and only then asks the recipe-preview container of its pod;
 * the browser never reaches that container. Returns the verdict object
 * verbatim; the panel renders it as-is (dumb handoff — the backend owns the
 * firing contract). A refusal throws with the server's text and status; a
 * 401 also sends the browser to sign in (apiFetch). */
function defaultPreviewFetch(tenantId, recipeObj, scenario, signal) {
  return apiFetch(`/api/v1/tenants/${encodeURIComponent(tenantId)}/recipe-preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ recipe: recipeObj, scenario }),
    signal,
  }).then(async (r) => {
    if (!r.ok) {
      let detail = r.statusText || `HTTP ${r.status}`;
      try { const b = await r.json(); if (b && typeof b.error === 'string') detail = b.error; } catch (_) { /* keep detail */ }
      const e = new Error(detail); e.status = r.status; throw e;
    }
    return r.json();
  });
}

/* ── MetricField — an INDEPENDENT autocomplete fetcher (review Reef 4):
 * own debounce + AbortController; ghost validation DECOUPLED from the
 * suggestion list (review Reef 3). Module-scope (jsx-loader-compat). ── */
function MetricField({ label, value, onChange, tenantId, fetchMetrics, inputClass, required, testid }) {
  // Fully controlled: the input value IS the parent's field value (no local
  // mirror state). onChange commits every keystroke, so a derived-state copy
  // would only risk going stale on an external value change (an edit opened
  // from tenant-manager / a programmatic reset). Ghost status is the only local state.
  const [suggestions, setSuggestions] = useState([]);
  const [ghost, setGhost] = useState('idle'); // idle|validating|ok|ghost|unavailable
  const debounced = useDebouncedValue(value || '', 300);
  const abortRef = useRef(null);
  const exactAbortRef = useRef(null);
  const listId = `dl-${testid || label}`;
  const badFormat = !!value && !isValidMetric(value);

  useEffect(() => {
    if (!tenantId || !debounced) { setSuggestions([]); return undefined; }
    if (abortRef.current) abortRef.current.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let live = true;
    fetchMetrics(tenantId, debounced, ctrl.signal)
      .then((names) => { if (live) setSuggestions(names.slice(0, 20)); })
      .catch((err) => { if (live && err && err.name !== 'AbortError') setSuggestions([]); });
    return () => { live = false; ctrl.abort(); };
  }, [debounced, tenantId, fetchMetrics]);

  // Abort any in-flight blur validation on unmount. React 18 makes a
  // setState-after-unmount a silent no-op (the old "memory leak" warning was
  // removed), so this is about cancelling the network request — and the
  // exactAbortRef closes a real race: a slow stale blur-validation must not
  // clobber a fresher one (we abort the previous before each new check).
  useEffect(() => () => { if (exactAbortRef.current) exactAbortRef.current.abort(); }, []);

  function validateExact(name) {
    onChange(name);
    if (exactAbortRef.current) exactAbortRef.current.abort(); // supersede a pending check
    if (!name || !tenantId) { setGhost('idle'); return; }
    setGhost('validating');
    const ctrl = new AbortController();
    exactAbortRef.current = ctrl;
    fetchMetrics(tenantId, name, ctrl.signal)
      .then((names) => setGhost(names.includes(name) ? 'ok' : 'ghost'))
      .catch((err) => { if (err && err.name !== 'AbortError') setGhost('unavailable'); });
  }

  return (
    <div className="mb-3">
      <label className="block text-sm font-medium mb-1">{label}{required ? ' *' : ''}</label>
      <input
        className={inputClass}
        value={value || ''}
        list={listId}
        aria-label={label}
        data-testid={testid}
        onChange={(e) => { setGhost('idle'); onChange(e.target.value); }}
        onBlur={(e) => validateExact(e.target.value.trim())}
      />
      <datalist id={listId}>
        {suggestions.map((s) => <option key={s} value={s} />)}
      </datalist>
      {badFormat && (
        <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]" data-testid={`${testid}-badformat`}>
          {t('指標名稱不合法（只允許 [a-zA-Z_][a-zA-Z0-9_]*）', 'invalid metric name (only [a-zA-Z_][a-zA-Z0-9_]*)')}
        </p>
      )}
      {ghost === 'validating' && (
        <p className="text-xs mt-1 text-[color:var(--da-color-muted)]">{t('驗證中…', 'Validating...')}</p>
      )}
      {ghost === 'ghost' && (
        <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-warning)] text-[color:var(--da-color-warning-text)]" data-testid={`${testid}-ghost`}>
          {t('此 metric 目前無數據，確認名稱無誤？', 'This metric has no data right now — confirm the name?')}
        </p>
      )}
      {ghost === 'unavailable' && (
        <p className="text-xs mt-1 text-[color:var(--da-color-muted)]">
          {t('指標發現暫不可用，可手動輸入', 'Discovery unavailable — manual entry is fine')}
        </p>
      )}
    </div>
  );
}

/* ── would-fire preview panel (#657): answer "will this recipe fire?" in
 * the same form. Manual button ONLY — no auto-fire (design §6 #4: ~1s promtool
 * latency). Four explicit states (never derived from is-null). The verdict is
 * shown VERBATIM: firing / inactive / error come from the backend's states[];
 * an unsupported recipe type surfaces response.warnings as an honest "coming
 * soon" (§7 — never blank, never fake-OK). This panel NEVER computes firing
 * client-side (dumb handoff — the backend owns the cross-language contract). */
const PREVIEW = { EMPTY: 'empty', LOADING: 'loading', READY: 'ready', ERROR: 'error' };

function WouldFirePanel({ recipeObj, tenantId, previewFetch, inputClass }) {
  const [value, setValue] = useState('');
  const [status, setStatus] = useState(PREVIEW.EMPTY);
  const [result, setResult] = useState(null);
  const [errorInfo, setErrorInfo] = useState(null);
  const abortRef = useRef(null);
  const resultRef = useRef(null);

  // Invalidate a stale verdict: when the recipe definition or tenant changes, a
  // previously-shown firing/inactive result no longer matches the form (e.g. the
  // user edits the threshold after a run but doesn't re-run). Reset to EMPTY and
  // drop any in-flight run — "no preview" is far safer than a wrong preview.
  useEffect(() => {
    if (abortRef.current) abortRef.current.abort();
    setStatus(PREVIEW.EMPTY);
    setResult(null);
    setErrorInfo(null);
  }, [recipeObj, tenantId]);

  const numeric = value.trim() === '' ? NaN : Number(value);
  // Absence ("fires when the metric goes silent") is PRESENCE-based — there is no
  // scenario value to enter. The backend evaluates it by simulating the metric
  // stopping, so Run is NOT gated on a numeric and no test-value input is shown.
  // (#657 / #891: the backend supports absence; the UI offers it.)
  const isAbsence = !!recipeObj && recipeObj.recipe === 'absence';
  const canRun = !!recipeObj && !!tenantId && (isAbsence || Number.isFinite(numeric)) && status !== PREVIEW.LOADING;

  // Why Run is disabled — surfaced to the user. A greyed button with no reason
  // is a dead end, and an incomplete recipe is otherwise only visible in the
  // separate summary box above this panel.
  const blocker = !tenantId
    ? t('需要 tenant id（網址帶 ?tenant_id=…）', 'tenant id required (add ?tenant_id=…)')
    : !recipeObj
      ? t('先填妥上方必填參數', 'complete the required fields above first')
      : (!isAbsence && !Number.isFinite(numeric))
        ? t('測試值需為數字', 'test value must be a number')
        : null;

  async function run() {
    if (!canRun) return;
    if (abortRef.current) abortRef.current.abort();          // supersede in-flight
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setStatus(PREVIEW.LOADING);
    setErrorInfo(null);
    // Move focus to the result so keyboard / screen-reader users land on the
    // verdict (the aria-live announcement alone doesn't move sighted focus).
    const focusResult = () => requestAnimationFrame(() => { if (resultRef.current) resultRef.current.focus(); });
    try {
      // Absence sends NO scenario value (presence-based); threshold-class recipes
      // send the test value. The backend's build_preview_test is recipe_type-aware.
      const scenario = isAbsence ? {} : { value: numeric };
      const data = await previewFetch(tenantId, recipeObj, scenario, ctrl.signal);
      if (ctrl.signal.aborted || data == null) return;       // a newer run supersedes
      setResult(data);
      setStatus(PREVIEW.READY);
      focusResult();
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      setErrorInfo({ message: err.message, status: err.status });
      setStatus(PREVIEW.ERROR);
      focusResult();
    }
  }

  // Verdict view: shape glyph (aria-hidden) + word + color, so firing / inactive
  // / error are distinguishable WITHOUT relying on colour alone (WCAG 1.4.1 / #655 /
  // #860). The glyph is decorative — the WORD is what AT announces.
  function stateView(s, i) {
    if (s.state === 'firing') {
      return (
        <div key={i} data-testid="wouldfire-firing" aria-describedby="wouldfire-scope-note"
          className="p-2 rounded border border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)] text-sm text-[color:var(--da-color-error-text)]">
          <strong><span aria-hidden="true">● </span>{t('會觸發', 'Would fire')}</strong>{s.reason ? <span> — {s.reason}</span> : null}
          {/* firing-only qualifier — the one verdict misread as "it'll page"; static chrome, not the backend verdict.
              Absence has no test value, so the "at this test value" wording would be a lie — say "simulating absence" instead. */}
          <span className="text-[color:var(--da-color-muted)]"> {isAbsence
            ? t('（模擬指標停止上報；非環境預測）', '(simulating the metric going silent; not an environment prediction)')
            : t('（此測試值下；非環境預測）', '(at this test value; not an environment prediction)')}</span>
        </div>
      );
    }
    if (s.state === 'inactive') {
      return (
        <div key={i} data-testid="wouldfire-inactive"
          className="p-2 rounded border border-[color:var(--da-color-surface-border)] text-sm text-[color:var(--da-color-muted)]">
          <strong className="text-[color:var(--da-color-fg)]"><span aria-hidden="true">○ </span>{t('不會觸發', 'Would not fire')}</strong>
          {s.reason ? <span> — {s.reason}</span>
            : <span> — {isAbsence
                ? t('模擬停報下條件未達', 'no-data condition not met in the simulation')
                : t('在此測試值下條件未達', 'condition not met at this test value')}</span>}
        </div>
      );
    }
    // 'error' (or any non-firing/inactive): the eval couldn't produce a verdict
    // (often "this scenario can't be evaluated for this recipe", not a fault).
    return (
      <div key={i} data-testid="wouldfire-eval-error"
        className="p-2 rounded border border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)] text-sm text-[color:var(--da-color-warning-text)]">
        <strong><span aria-hidden="true">▲ </span>{t('無法試算', 'Can’t preview this')}</strong>{s.reason ? <span> — {s.reason}</span> : null}
      </div>
    );
  }

  const warns = (result && Array.isArray(result.warnings)) ? result.warnings.filter(Boolean) : [];

  return (
    <div className="my-4 p-3 rounded-md border border-[color:var(--da-color-surface-border)]" data-testid="wouldfire">
      {isAbsence ? (
        <p className="block text-sm font-medium mb-1" data-testid="wouldfire-absence-label">
          {t('會不會觸發？試算這條無數據規則', 'Would it fire? Preview this no-data rule')}
        </p>
      ) : (
        <label htmlFor="wouldfire-value" className="block text-sm font-medium mb-1">
          {t('會不會觸發？填一個測試值試算', 'Would it fire? Enter a test value and preview')}
        </label>
      )}
      <div className="flex items-center gap-2 mb-1">
        {isAbsence ? (
          <span id="wouldfire-absence-hint" className="flex-1 text-sm text-[color:var(--da-color-muted)]" data-testid="wouldfire-absence-hint">
            <strong className="font-medium text-[color:var(--da-color-fg)]">{t('無需另填試算值', 'No preview value needed')}</strong>
            {t('——這條規則在指標停止上報時觸發，試算只用合成數據模擬停報。',
               ' — this rule fires when the metric stops reporting; the preview just simulates that with synthetic data.')}
          </span>
        ) : (
          <input type="number" id="wouldfire-value" inputMode="decimal" className={inputClass} value={value}
            data-testid="wouldfire-value" placeholder="1500"
            onChange={(e) => setValue(e.target.value)} />
        )}
        <button type="button" data-testid="wouldfire-run" disabled={!canRun} aria-disabled={!canRun}
          aria-describedby={isAbsence ? 'wouldfire-absence-hint' : undefined}
          title={blocker || undefined} onClick={run}
          className="px-3 py-2 rounded-md text-sm font-medium whitespace-nowrap border border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] disabled:opacity-50">
          {t('試算', 'Run preview')}
        </button>
      </div>
      {blocker && status !== PREVIEW.LOADING && (
        <p className="text-xs mb-2 text-[color:var(--da-color-muted)]" data-testid="wouldfire-blocker">{blocker}</p>
      )}
      <div ref={resultRef} tabIndex={-1} role="status" aria-live="polite" aria-atomic="true"
        className="focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)] rounded-sm">
        {status === PREVIEW.EMPTY && !blocker && (
          <p data-testid="wouldfire-state-empty" className="text-xs text-[color:var(--da-color-muted)]">
            {t('按「試算」查看會不會觸發。', 'Press Run preview to see whether it fires.')}
          </p>
        )}
        {status === PREVIEW.LOADING && (
          <Loading testid="wouldfire-state-loading" size="sm" message={t('試算中…', 'Previewing…')} />
        )}
        {status === PREVIEW.ERROR && errorInfo && (
          <div data-testid="wouldfire-state-error" role="alert"
            className="p-2 rounded border border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)] text-sm text-[color:var(--da-color-error-text)]">
            <div className="font-semibold">
              {errorInfo.status
                ? t(`連線錯誤 (HTTP ${errorInfo.status})`, `Request error (HTTP ${errorInfo.status})`)
                : t('連線錯誤', 'Request error')}
            </div>
            <div className="mt-1 break-words">{errorInfo.message}</div>
          </div>
        )}
        {status === PREVIEW.READY && result && (
          result.supported === false ? (
            <div data-testid="wouldfire-state-unsupported"
              className="p-2 rounded border border-[color:var(--da-color-surface-border)] text-sm text-[color:var(--da-color-muted)]">
              {warns.length ? warns.join(' ')
                : t('此 recipe 類型的試算即將推出。', 'Preview for this recipe type is coming soon.')}
            </div>
          ) : (
            <div data-testid="wouldfire-state-ready" className="space-y-2">
              {(result.states || []).map((s, i) => stateView(s, i))}
              {warns.length > 0 && (
                <p data-testid="wouldfire-warnings" className="text-xs text-[color:var(--da-color-warning-text)]">{warns.join(' ')}</p>
              )}
            </div>
          )
        )}
      </div>
      {/* Persistent scope note (a styled callout, not an ignorable grey footnote):
          the verdict is a RULE-LOGIC what-if on a SYNTHETIC series, not a prediction
          that an alert fires in the tenant's environment. Linked from the firing
          verdict via aria-describedby so AT hears the caveat WITH the verdict. */}
      <p id="wouldfire-scope-note" data-testid="wouldfire-scope-note"
        className="text-xs mt-2 pl-2 pr-2 py-1 rounded-sm border-l-2 border-[color:var(--da-color-info)] bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-muted)]">
        {isAbsence
          ? t('這是「規則邏輯」試算（合成數據——模擬指標停止上報），用來確認規則寫對了；不代表你的環境真的會發出告警——未計入真實數據走勢、for 持續時間與靜默／路由。',
              'A rule-logic check (synthetic data — simulating the metric going silent) to confirm the rule is written correctly. It does NOT mean your environment will actually alert — real-data trends, the for duration, and silencing/routing are not modeled.')
          : t('這是「規則邏輯」試算（測試值＋合成數據），用來確認規則寫對了；不代表你的環境真的會發出告警——未計入真實數據走勢、for 持續時間與靜默／路由。',
              'A rule-logic check (your test value + synthetic data) to confirm the rule is written correctly. It does NOT mean your environment will actually alert — real-data trends, the for duration, and silencing/routing are not modeled.')}
      </p>
    </div>
  );
}

/* ── main component ───────────────────────────────────────────────── */
export default function RecipeBuilder(props) {
  const {
    tenantId: givenTenantId = (typeof window !== 'undefined'
      ? new URLSearchParams(window.location.search).get('tenant_id') || ''
      : ''),
    fetchMetrics = defaultFetchMetrics,
    previewFetch = defaultPreviewFetch,
    onSubmit = null,
    initialValue = null,
  } = props || {};
  // A tenant id that breaks the rule (`?tenant_id=Bad_ID`) names no tenant:
  // it is not sent to tenant-api nor written into the YAML snippet, and the
  // page says why instead of answering with a 404 from metric discovery.
  const badTenantId = givenTenantId !== '' && !isValidTenantId(givenTenantId);
  const tenantId = badTenantId ? '' : givenTenantId;

  const [recipe, setRecipe] = useState((initialValue && initialValue.recipe) || 'threshold');
  const [f, setF] = useState(() => initialFormState(initialValue));
  const set = (k, v) => setF((prev) => withField(prev, k, v));

  // The draft lives only on this page: once it differs from what it opened
  // with, a 401 (metrics discovery, the preview) must not send the browser
  // to sign in and lose it — apiFetch honours the hold. Let go on unmount or
  // when the draft is back to where it started.
  const initial = useRef(null);
  if (initial.current === null) initial.current = JSON.stringify([recipe, f]);
  const draftChanged = JSON.stringify([recipe, f]) !== initial.current;
  useEffect(() => (draftChanged ? holdSignIn() : undefined), [draftChanged]);

  const fields = recipeFields(recipe, f);
  // An edit judges the op against the record it hands off: one that keeps a
  // stored group_by is not offered `==` (#3958).
  const summary = useMemo(() => recipeSummary(recipe, f, initialValue), [recipe, f, initialValue]);
  const ready = allRequiredValid(recipe, f, initialValue);
  const recipeObj = useMemo(() => (ready ? buildRecipeObject(recipe, f) : null), [ready, recipe, f]);
  // #3920: what an edit hands off — the form's fields plus the members of the
  // stored recipe the form does not own (selectors, selectors_re, group_by).
  // The caller replaces the stored recipe with it, and the would-fire preview
  // judges the same object: a preview of the recipe without its selectors is
  // a preview of a wider rule than the one that gets saved. (The YAML snippet
  // keeps recipeObj: it prints scalars only.)
  const handoffObj = useMemo(
    () => (ready ? buildRecipeObject(recipe, f, initialValue) : null), [ready, recipe, f, initialValue]);

  // Recipe lifecycle (ADR-105 §8): the existing instance's recipe (edit-flow) may
  // stay selectable even if eol, so its params remain editable (B2-wide); a NEW
  // alert can never pick an eol recipe.
  const status = recipeStatus(recipe);
  const existingRecipe = initialValue ? initialValue.recipe : null;
  // YAML-only recipe (no FIELDS_BY_RECIPE entry, e.g. slo_burn_rate): render
  // the callout instead of a wrong required-field skeleton.
  const supported = formSupported(recipe);

  const inputClass =
    'w-full px-3 py-2 text-sm border border-[color:var(--da-color-surface-border)] rounded-md '
    + 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-fg)] '
    + 'focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]';
  const labelClass = 'block text-sm font-medium mb-1';

  // `opts.held`: a value the options leave out (a stored op `==` beside a
  // group_by, #3958) is shown as a disabled option, not hidden behind the
  // first one — the select says what the record holds, and picking another
  // changes it. `opts.note` is a line under the select it describes.
  const select = (key, label, options, opts = {}) => (
    <div className="mb-3" key={key}>
      <label className={labelClass}>{label}</label>
      <select className={inputClass} value={f[key]} aria-label={label}
        aria-describedby={opts.note ? `note-${key}` : undefined}
        data-testid={`field-${key}`} onChange={(e) => set(key, e.target.value)}>
        {opts.held && f[key] && !options.includes(f[key]) && <option key={f[key]} value={f[key]} disabled>{f[key]}</option>}
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
      {opts.note && (
        <p id={`note-${key}`} className="text-xs mt-1 text-[color:var(--da-color-muted)]" data-testid={`note-${key}`}>
          {opts.note}
        </p>
      )}
    </div>
  );

  const text = (key, label) => (
    <div className="mb-3" key={key}>
      <label className={labelClass}>{label}</label>
      <input className={inputClass} value={f[key]} aria-label={label}
        data-testid={`field-${key}`} onChange={(e) => set(key, e.target.value)} />
    </div>
  );

  const LABELS = {
    op: t('比較運算子', 'Operator'), severity: t('嚴重程度', 'Severity'),
    mode: t('模式', 'Mode'), for: t('持續 (for)', 'For'),
    horizon: t('預測範圍 (horizon)', 'Horizon'), window: t('視窗 (window)', 'Window'),
    quantile: t('分位數 (quantile)', 'Quantile'),
    threshold: t('閾值（數值，嚴重程度由下拉選）', 'Threshold value (severity from the dropdown)'),
    instances: t('多個實例怎麼判斷 (instances)', 'Several instances (instances)'),
    measure: t('變化的算法 (measure)', 'Measure'),
    reduce: t('視窗內取值 (reduce)', 'Reduce over the window'),
    min_base: t('基準值下限（選填，min_base）', 'Smallest earlier value judged (optional, min_base)'),
    metric: t('指標', 'Metric'), denominator_metric: t('分母指標', 'Denominator metric'),
    capacity_metric: t('容量指標（選填，比例模式）', 'Capacity metric (optional, ratio mode)'),
  };

  // What a choice changes, under the select that makes it.
  const NOTES = {
    instances: t('per_instance_any：任一個實例越過門檻就觸發；tenant_total：先加總再比較，有 group_by 時各組分開加總，沒有就是整個租戶。',
      'per_instance_any: fires when any one instance crosses; tenant_total: summed, then compared - per group when group_by is set, otherwise over the whole tenant.'),
    measure: t('delta：與視窗前相差多少，單位同指標；percent：變化的比例，門檻寫分數（-0.3 為下降 30%）。',
      'delta: the difference from the value a window ago, in the metric\'s unit; percent: the change as a fraction (-0.3 = dropped 30%).'),
    reduce: t('last：讀當下的值，視窗不影響判斷；avg／max／min：取視窗內的平均、最大、最小值。',
      'last: reads the current value, the window changes nothing; avg / max / min: taken over the window.'),
  };

  function renderField(field) {
    if (field === 'op') {
      const note = eqBlockedByGroupBy(recipe, initialValue)
        ? t(`這筆 recipe 帶 group_by（${JSON.stringify(initialValue.group_by)}），exporter 不接受 group_by 與 == 並用，所以這裡不提供 ==。要用 ==，請先在租戶 YAML 拿掉 group_by。`,
          `This recipe has a group_by (${JSON.stringify(initialValue.group_by)}), and the exporter does not accept group_by with ==, so == is not offered here. To use ==, remove the group_by in the tenant YAML first.`)
        : eqBlockedByReduce(recipe, f.reduce)
          ? t(`reduce 為 ${f.reduce} 時不提供 ==：它只能逐筆比對當下值。要用 ==，請把 reduce 改成 ${ENUMS.reduceDefault}。`,
            `== is not offered with reduce ${f.reduce}: it compares current values one by one. To use ==, set reduce to ${ENUMS.reduceDefault}.`)
          : null;
      return select(field, LABELS[field], opOptions(recipe, initialValue, f.reduce), { held: true, note });
    }
    // A recipe whose windows the contract bounds (change) picks from them;
    // the note says why a held value, or a `for` not shorter, is refused.
    if (field === 'window' && windowOptions(recipe)) {
      return select(field, LABELS[field], windowOptions(recipe), { held: true, note: windowError(recipe, f) });
    }
    if (NOTES[field]) {
      return select(field, LABELS[field], ENUMS[field], { held: true, note: NOTES[field] });
    }
    if (['severity', 'mode', 'for', 'horizon'].includes(field)) {
      return select(field, LABELS[field], ENUMS[field]);
    }
    if (METRIC_FIELDS.includes(field)) {
      return (
        <MetricField key={field} label={LABELS[field]} value={f[field]}
          onChange={(v) => set(field, v)} tenantId={tenantId} fetchMetrics={fetchMetrics}
          inputClass={inputClass} required={field !== 'capacity_metric'} testid={`field-${field}`} />
      );
    }
    return text(field, LABELS[field]);
  }

  return (
    <div className="max-w-2xl" data-testid="recipe-builder">
      <h2 className="text-lg font-semibold mb-1">
        {t('自訂告警 Recipe Builder', 'Custom Alert Recipe Builder')}
      </h2>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('選指標、選 recipe、填參數 —— 不需寫 PromQL。', 'Pick a metric, a recipe, fill the params — no PromQL.')}
      </p>
      {badTenantId && (
        <p role="alert" data-testid="recipe-bad-tenant-id"
          className="text-sm mb-4 p-2 rounded border border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]">
          {t(`「${givenTenantId}」不是租戶 id，已忽略。`, `"${givenTenantId}" is not a tenant id and was ignored.`)} {TENANT_ID_DESCRIPTION}
        </p>
      )}

      {/* recipe select has its own handler (recipe is top-level state, not in `f`) */}
      <div className="mb-3">
        <label className={labelClass}>{t('Recipe 類型', 'Recipe type')}</label>
        <select className={inputClass} value={recipe} aria-label="recipe" data-testid="field-recipe"
          onChange={(e) => {
            const next = e.target.value;
            setRecipe(next);
            setF((prev) => formForRecipe(next, recipe, prev, initialValue));
          }}>
          {ENUMS.recipe.map((r) => {
            const st = recipeStatus(r);
            // An eol recipe can't be picked for a NEW alert; an existing instance
            // already on it keeps it selectable so its params stay editable (B2-wide).
            // Same rule for a recipe without form support (YAML-only): picking it
            // fresh would be a dead-end form, but an existing declaration must stay
            // selectable so the YAML-only callout (not a wrong form) renders.
            const noForm = !formSupported(r);
            const disabled = (st === 'eol' || noForm) && r !== existingRecipe;
            const tag = st === 'deprecated' ? ' (deprecated)'
              : st === 'eol' ? ' (EOL — retired)'
                : noForm ? t('（暫僅支援 YAML 宣告）', ' (YAML-only for now)') : '';
            return <option key={r} value={r} disabled={disabled}>{r}{tag}</option>;
          })}
        </select>
        {!supported && (
          <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-info)] bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-muted)]" data-testid="recipe-form-unsupported">
            {t('此 recipe 的表單精靈 Phase 1 支援中——請以 YAML 宣告（範例見 rule-packs/recipes/ 下的 recipe 文件）。',
               'The form wizard for this recipe is coming in Phase 1 — declare it in YAML for now (examples in the recipe docs under rule-packs/recipes/).')}
          </p>
        )}
        {status === 'deprecated' && (
          <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-warning)] text-[color:var(--da-color-warning-text)]" data-testid="recipe-deprecated">
            {t('此 recipe 已標記 deprecated（已棄用），仍可使用，建議盡早改用支援中的 recipe。',
               'This recipe is deprecated — it still works, but migrate to a supported recipe soon.')}
          </p>
        )}
        {status === 'eol' && (
          <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]" data-testid="recipe-eol">
            {t('此 recipe 已退役（EOL）：可儲存此既有告警的變更，但無法新增使用它的告警。請改用支援中的 recipe。',
               'This recipe is end-of-life (EOL): you can save changes to this existing alert, but new alerts using it are rejected. Migrate to a supported recipe.')}
          </p>
        )}
      </div>

      {/* YAML-only recipe: the callout above is the whole story — rendering the
          generic name/threshold/window skeleton would be a dead-end form
          (threshold is rejected by e.g. slo_burn_rate, window is ignored). */}
      {supported && (
        <>
          <div className="mb-3">
            <label className={labelClass}>{t('告警名稱', 'Alert name')} *</label>
            <input className={inputClass} value={f.name} aria-label="name" data-testid="field-name"
              onChange={(e) => set('name', e.target.value)} placeholder="queue_depth_high" />
            {f.name && !isValidName(f.name) && (
              <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]">
                {t(`名稱須符合 ${ENUMS.patterns.name}`, `name must match ${ENUMS.patterns.name}`)}
              </p>
            )}
          </div>

          {fields.map((field) => renderField(field))}
          {recipeRuleError(recipe, f) && (
            <p className="text-xs mt-1 pl-2 border-l-2 border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]" data-testid="recipe-rule-error">
              {recipeRuleError(recipe, f)}
            </p>
          )}

          {/* plain-English summary state machine */}
          <div className="my-4 p-3 rounded-md bg-[color:var(--da-color-accent-soft)]" data-testid="summary">
            {summary
              ? <span className="text-sm text-[color:var(--da-color-fg)]">{summary}</span>
              : <span className="text-sm text-[color:var(--da-color-muted)]">
                  {t('等待填寫必填參數以生成規則摘要…', 'Waiting for required fields to generate the rule summary...')}
                </span>}
          </div>

          {/* would-fire preview (#657): "will this fire?" answered in the same form */}
          <WouldFirePanel recipeObj={handoffObj} tenantId={tenantId}
            previewFetch={previewFetch} inputClass={inputClass} />

          {/* exit: onSubmit (tenant-manager) or YAML snippet (GitOps persona) */}
          {onSubmit ? (
            <button type="button" className="px-4 py-2 rounded-md text-sm font-medium disabled:opacity-50"
              data-testid="submit" disabled={!ready}
              onClick={() => handoffObj && onSubmit(handoffObj, initialValue ? initialValue.name : undefined)}>
              {initialValue ? t('更新此 recipe', 'Update this recipe') : t('加入此 recipe', 'Add this recipe')}
            </button>
          ) : (
            <div data-testid="yaml-output">
              <label className={labelClass}>{t('複製進你的 conf.d 租戶檔', 'Copy into your conf.d tenant file')}</label>
              <pre tabIndex={0} role="region" aria-label={t('產生的 YAML', 'Generated YAML')} className="text-xs p-3 rounded-md overflow-x-auto bg-[color:var(--da-color-surface)] border border-[color:var(--da-color-surface-border)]">
                {ready ? yamlSnippet(tenantId, recipeObj)
                  : t('填妥必填參數後在此產生 YAML。', 'Fill the required fields to generate the YAML here.')}
              </pre>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export { defaultPreviewFetch };
