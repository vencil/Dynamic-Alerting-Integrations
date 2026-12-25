---
title: "Tenant Manager — ThresholdsModal"
purpose: |
  One tenant's alert thresholds: what is in effect, what is not switched
  on, and a field to change each. Loaded on first open.

  Reads GET /tenants/{id} (who may write it, and which keys its own file
  writes) and GET /tenants/{id}/effective (the values in effect). Save sends
  only the changed keys, as one operation of POST /tenants/batch: `patch`
  sets a key, `unset` removes the tenant's own line so the inherited value
  is back. tenant-api keeps every other line and comment of the file.

  A key the tenant has not written yet is added beside its base key: the
  critical tier and, for the keys split by version, one version's threshold
  (ThresholdAdd.jsx). Nothing is written until it has a value and is saved.
  GET /tenants/{id}/versions is asked only once a version threshold is on
  screen or being added.

  Before it sends, Save reads the tenant again: when someone else changed
  one of the same keys meanwhile, nothing is sent and the new values are
  shown beside the edits.

  With PR write-back (ADR-301) a save opens a PR/MR and nothing changes
  until it is merged: said as that, with its link.

  A tenant managed in git, or one the caller may only read, is shown
  read-only.

  Props: tenantId, onClose().
---

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useModalFocusTrap } from '../../_common/hooks/useModalFocusTrap.js';
import { apiRequest } from '../../_common/api/api-request.js';
import { apiErrorMessage, classifyApiError } from '../../_common/api/classify-error.js';
import { holdSignIn } from '../../_common/auth/sign-in.js';
import { useCapabilities, useConfirm } from '../../_common/shell/shell-context.js';
import { isPlainMap, parseTenantYaml } from '../../_common/validation/yaml-parser.js';
import { counterexampleComment, getValueCounterexample } from '../../_common/data/rule-packs.js';
import { AddThreshold, VersionStatus } from './ThresholdAdd.jsx';
import { addedRow, criticalNotAbove, draftProblems, thresholdSections, unprotectedRows } from '../utils/threshold-rows.js';

const t = window.__t || ((zh, en) => en);

const DISABLE = 'disable';

/** The threshold keys the tenant's own file writes. */
function ownKeysOf(rawYaml, tenantId) {
  const { config } = parseTenantYaml(rawYaml || '', { schedules: false });
  const block = config.tenants && config.tenants[tenantId];
  return new Set(isPlainMap(block) ? Object.keys(block) : []);
}

/** Why the tenant cannot be edited here, or ''. */
function readOnlyReason(detail) {
  if (detail.managed_by === 'git') {
    return t('這個租戶由 git 管理：在這裡只能看，要改請到 git。', 'This tenant is managed in git: view it here, change it in git.');
  }
  if (!detail.source_hash || detail.raw_yaml_withheld === true) {
    return t('你可以看這個租戶，但沒有修改權限。', 'You may view this tenant but not change it.');
  }
  return '';
}

const tenantPath = (tenantId) => `/api/v1/tenants/${encodeURIComponent(tenantId)}`;

async function loadTenant(tenantId) {
  const path = tenantPath(tenantId);
  const [detail, effective] = await Promise.all([apiRequest(path), apiRequest(`${path}/effective`)]);
  const failed = [detail, effective].find((r) => !r.ok);
  if (failed) return { error: failed.message || failed.reason };
  const values = effective.data.effective_config || {};
  return {
    values,
    sections: thresholdSections({
      effective: values,
      ownKeys: ownKeysOf(detail.data.raw_yaml, tenantId),
      notServed: effective.data.not_served,
    }),
    declares: Array.isArray(values._expected_exporters) && values._expected_exporters.length > 0,
    readOnly: readOnlyReason(detail.data),
  };
}

const STATE_LABEL = {
  on: null,
  added: () => t('新增，還沒儲存', 'New, not saved yet'),
  critical_only: () => t('只有 critical，warning 告警不會響', 'Critical only: its warning alert never fires'),
  no_alert: () => t('沒有對應的 critical 告警，寫了也不會響', 'No critical alert reads this key: it never fires'),
  version_off: () => t('disable 關不掉版本閾值的告警：這個版本改用不分版本的值', 'disable does not stop the alert: this version uses the value for every version'),
  unset: () => t('未啟用', 'Not enabled'),
  covered: () => t('只有下方列出的部分有閾值', 'Only what is listed below has a threshold'),
  off: () => t('已關閉', 'Off'),
  scheduled: () => t('依時段設定', 'Set per time window'),
  ignored: () => t('有寫但沒有生效', 'Written but not used'),
};

/** The STATE_LABEL key for a row: its state, or what that state hides. */
function labelOf(row) {
  if (row.added) return 'added';
  if (row.state === 'covered' && row.coveredBy === 'critical') return 'critical_only';
  if (row.version && row.state === 'off' && !row.baseOff) return 'version_off';
  if (row.noAlert && (row.state === 'on' || row.state === 'scheduled')) return 'no_alert';
  return row.state;
}
const WARNING_LABELS = ['unset', 'ignored', 'critical_only', 'no_alert', 'version_off'];

const PROBLEM = {
  number: () => t('請填數字，或填 disable 關閉。', 'Enter a number, or disable to turn it off.'),
  disable_version: () => t('版本閾值不能用 disable：不需要就移除它，這個版本會改用平台設的值；平台沒設就用不分版本的值。',
    'A version threshold cannot be disabled: remove it instead, and this version uses the platform\'s value for it, or else the value for every version.'),
  same_series: () => t('基本鍵寫成「數字:critical」時，不能同時有 _critical 鍵：兩個是同一個閾值，只留一個。',
    'A base key written as "number:critical" and a _critical key are the same threshold: keep only one of them.'),
};

const btn = 'px-2 py-1 text-xs rounded-md border border-[color:var(--da-color-surface-border)] disabled:opacity-50';
const btnPrimary = 'px-4 py-2 text-sm font-medium rounded-md bg-[color:var(--da-color-accent)] text-[color:var(--da-color-surface)] disabled:opacity-50';
const muted = 'text-xs text-[color:var(--da-color-muted)]';
// Whole class names: Tailwind builds only the ones it can read in the source.
const BOX = {
  success: 'mb-3 p-3 text-sm rounded-md border-l-2 border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]',
  warning: 'mb-3 p-3 text-sm rounded-md border-l-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]',
  error: 'mb-3 p-3 text-sm rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]',
};

function sourceLabel(row) {
  if (row.own) return t('租戶自訂', 'Set by the tenant');
  if (row.state === 'on') return t('沿用預設', 'Inherited');
  return '';
}

function ThresholdRow({ row, draft, problem, tooLow, editable, onEdit, onDrop, children }) {
  const changed = draft !== undefined;
  const removing = changed && draft === null;
  const shown = changed ? (draft || '') : row.text;
  const label = labelOf(row);
  const state = STATE_LABEL[label];
  const caveat = row.reference === null || row.inherited ? null : counterexampleComment(getValueCounterexample(row.key));
  const canType = editable && !row.structured;
  return (
    <li className="py-2 border-b border-[color:var(--da-color-surface-border)]" data-testid={`threshold-${row.key}`} data-state={row.state}>
      <div className="flex flex-wrap items-center gap-2">
        <label className="basis-full sm:basis-0 grow min-w-0 text-sm font-mono break-all" htmlFor={`th-${row.key}`}>{row.key}</label>
        {state && (
          <span className={WARNING_LABELS.includes(label)
            ? 'text-xs text-[color:var(--da-color-warning-text)]' : muted}>
            {state()}{row.reason && <> (<code>{row.reason}</code>)</>}
          </span>
        )}
        {!changed && sourceLabel(row) && <span className={muted}>{sourceLabel(row)}</span>}
        <input
          id={`th-${row.key}`}
          className="w-32 px-2 py-1 text-sm font-mono rounded-md border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)]"
          value={shown}
          placeholder={removing ? t('回到預設', 'Back to default') : undefined}
          disabled={!canType}
          aria-invalid={Boolean(problem) || undefined}
          aria-describedby={`th-${row.key}-hint`}
          onChange={(e) => onEdit(row, e.target.value)}
        />
        {canType && !changed && !row.version && row.state !== 'off' && (
          <button type="button" className={btn} aria-label={t(`關閉 ${row.key}`, `Turn off ${row.key}`)} onClick={() => onEdit(row, DISABLE)}>
            {t('關閉', 'Turn off')}
          </button>
        )}
        {canType && !changed && row.version && !row.own && !row.added && row.state === 'on' && (
          <button type="button" className={btn} aria-label={t(`${row.key} 改用不分版本的值`, `Use the value for every version for ${row.key}`)} onClick={() => onEdit(row, DISABLE)}>
            {t('改用不分版本的值', 'Use the value for every version')}
          </button>
        )}
        {editable && !changed && row.own && (
          <button type="button" className={btn} aria-label={row.version ? t(`移除 ${row.key}`, `Remove ${row.key}`) : t(`${row.key} 用回預設`, `Use the default for ${row.key}`)} onClick={() => onEdit(row, null)}>
            {row.version ? t('移除', 'Remove') : t('用回預設', 'Use default')}
          </button>
        )}
        {editable && row.added && (
          <button type="button" className={btn} aria-label={t(`不加 ${row.key}`, `Do not add ${row.key}`)} onClick={() => onDrop(row)}>
            {t('不加了', 'Do not add')}
          </button>
        )}
        {changed && !row.added && (
          <button type="button" className={btn} aria-label={t(`復原 ${row.key}`, `Undo ${row.key}`)} onClick={() => onEdit(row, undefined)}>
            {t('復原', 'Undo')}
          </button>
        )}
      </div>
      <p id={`th-${row.key}-hint`} className={`${muted} mt-1`}>
        {row.unit && <>{t('單位', 'Unit')}: {row.unit}. </>}
        {!row.inherited && row.builtInValue !== null && t(`產品內建值 ${row.builtInValue}；你的平台可能設了別的預設值。`,
          `Built-in value ${row.builtInValue}; your platform may set another default. `)}
        {!row.inherited && row.reference !== null && t(`參考值 ${row.reference}，請依你的環境調整。`, `Reference value ${row.reference}; adjust it to your environment. `)}
        {caveat}
        {tooLow && (
          <span className="text-[color:var(--da-color-warning-text)]" data-testid="too-low">
            {t('critical 沒有高於 warning 的值，兩個告警會同時響或 critical 先響。', 'Critical is not above the warning value, so both fire together or critical fires first. ')}
          </span>
        )}
        {problem && (
          <span className="text-[color:var(--da-color-error-text)]" data-testid="invalid">{PROBLEM[problem]()}</span>
        )}
      </p>
      {children}
    </li>
  );
}

function Summary({ data, showAll, onShowAll }) {
  const missing = unprotectedRows(data.sections).length;
  const hidden = data.sections.some((s) => !s.shown);
  return (
    <div className="mb-3 text-sm">
      {!data.declares && (
        <p data-testid="no-exporters">
          {t('這個租戶沒有宣告 exporter（_expected_exporters），所以列出全部 Rule Pack。宣告後才算得出哪些保護沒有啟用。',
            'This tenant declares no exporter (_expected_exporters), so every rule pack is listed. Declare them to see which protections are not enabled.')}
        </p>
      )}
      {data.declares && (missing > 0 ? (
        <p className={BOX.warning} data-testid="unprotected">
          {t(`有 ${missing} 項保護未啟用：填了值，對應的告警才會響。不需要的可以按「關閉」。`,
            `${missing} ${missing === 1 ? 'protection is' : 'protections are'} not enabled: an alert fires only once its threshold has a value. Turn off the ones you do not need.`)}
        </p>
      ) : (
        <p data-testid="all-set">{t('你宣告的 exporter，閾值都已設定。', 'Every threshold of the exporters you declare is set.')}</p>
      ))}
      {hidden && (
        <label className="inline-flex items-center gap-2">
          <input type="checkbox" checked={showAll} onChange={(e) => onShowAll(e.target.checked)} />
          {t('也列出其他 Rule Pack', 'Also list the other rule packs')}
        </label>
      )}
    </div>
  );
}

/** The sections with each added row after its base key's other rows. */
function withAdded(sections, added) {
  if (!added.length) return sections;
  return sections.map((s) => ({
    ...s,
    rows: s.rows.flatMap((row, i) => {
      const next = s.rows[i + 1];
      if (next && next.base === row.base) return [row];
      const mine = added.filter((r) => r.base === row.base && !s.rows.some((x) => x.key === r.key));
      return [row, ...mine];
    }),
  })).map((s) => ({
    ...s,
    // What was just added can no longer be added.
    rows: s.rows.map((row) => {
      const mine = added.filter((r) => r.base === row.key);
      if (!mine.length || !(row.addCritical || row.versions)) return row;
      return {
        ...row,
        addCritical: mine.some((r) => row.addCritical && r.key === row.addCritical.key) ? undefined : row.addCritical,
        versions: row.versions && [...new Set([...row.versions, ...mine.map((r) => r.version).filter(Boolean)])],
      };
    }),
  }));
}

/** What a save that was not refused did, for the notice. */
function savedNotice(r) {
  if (r.committed) {
    return t('已儲存；這台 tenant-api 還沒重新載入，暫時可能讀到舊值。', 'Saved; this tenant-api has not reloaded yet, so it may show the old values for a while.');
  }
  // PR write-back, and the base branch already holds these values.
  if (r.data.message) return t('base 分支上已經是這些值，沒有開 PR。', 'The base branch already has these values; no PR was opened.');
  return t('已儲存。', 'Saved.');
}

function refusedMessage(r) {
  if (r.unauthorized) {
    return t('登入已過期。修改還在畫面上：先記下來，再重新整理頁面登入。', 'Your session has expired. Your changes are still on screen: note them down, then reload the page to sign in.');
  }
  // A refused batch (422) carries the reason on its one operation.
  const op = r.data && Array.isArray(r.data.results) ? r.data.results[0] : null;
  if (!op) return r.message;
  return apiErrorMessage(classifyApiError(r.status, { code: op.code, error: op.message }), op.message);
}

function ThresholdsModal({ tenantId, onClose }) {
  const [data, setData] = useState(null); // loadTenant's answer
  const [drafts, setDrafts] = useState({}); // key → new text, or null = remove the tenant's own line
  const [added, setAdded] = useState([]); // rows of keys the tenant has not written yet
  const [versions, setVersions] = useState(null); // GET /versions' answer
  const [askedVersions, setAskedVersions] = useState(false);
  const [saves, setSaves] = useState(0);
  const [showAll, setShowAll] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null); // { tone, text }
  const [warnings, setWarnings] = useState([]);
  const [pendingPR, setPendingPR] = useState(null); // the PR/MR the save opened
  const [focusKey, setFocusKey] = useState(''); // the added key whose field takes the focus
  const liveRef = useRef(true);
  const confirm = useConfirm();
  const { canWrite, describedBy } = useCapabilities();

  const reload = useCallback(async () => {
    const next = await loadTenant(tenantId);
    if (liveRef.current && !next.error) setData(next);
    return next;
  }, [tenantId]);

  useEffect(() => {
    liveRef.current = true;
    loadTenant(tenantId).then((next) => { if (liveRef.current) setData(next); });
    return () => { liveRef.current = false; };
  }, [tenantId]);

  const sections = data && !data.error ? withAdded(data.sections, added) : [];
  const rows = sections.flatMap((s) => s.rows);
  const wantVersions = askedVersions || rows.some((row) => row.version);
  useEffect(() => {
    if (!wantVersions) return undefined;
    const controller = new AbortController();
    apiRequest(`${tenantPath(tenantId)}/versions`, { signal: controller.signal })
      .then((r) => { if (r.reason !== 'aborted') setVersions(r.ok ? { data: r.data } : { code: r.code, message: r.message }); });
    return () => controller.abort();
  }, [tenantId, wantVersions, saves]);
  const observed = versions && versions.data && versions.data.version_data === 'present' && !versions.data.truncated ? versions.data.observed : null;

  const changedKeys = Object.keys(drafts);
  const dirty = changedKeys.length > 0 && !pendingPR;
  // A 401 must not send the browser to sign in and lose the edits.
  useEffect(() => (dirty ? holdSignIn() : undefined), [dirty]);

  useEffect(() => {
    if (!focusKey) return;
    const el = document.getElementById(`th-${focusKey}`);
    if (el) el.focus();
    setFocusKey('');
  }, [focusKey]);

  async function requestClose() {
    // The request is out: closing does not take it back.
    if (saving) {
      if (await confirm({
        title: t('還在儲存', 'Still saving'),
        consequence: t('關閉視窗不會取消儲存，修改仍可能生效。', 'Closing does not cancel the save; your changes may still be applied.'),
        confirmLabel: t('仍要關閉', 'Close anyway'),
        cancelLabel: t('等它完成', 'Wait'),
      })) onClose();
      return;
    }
    if (dirty && !(await confirm({
      tone: 'danger',
      title: t('放棄未儲存的變更？', 'Discard unsaved changes?'),
      consequence: t('修改還沒送出，關閉後會遺失；目前生效的閾值不變。', 'Your changes have not been sent and are lost on close; the thresholds in effect stay as they are.'),
      confirmLabel: t('放棄變更', 'Discard changes'),
      cancelLabel: t('繼續編輯', 'Keep editing'),
    }))) return;
    onClose();
  }
  const modalRef = useModalFocusTrap(true, requestClose);

  // text: the new value, null to remove the tenant's own line, undefined to
  // drop the edit. An emptied field is the same as not writing the key.
  function edit(row, text) {
    setMessage(null);
    setDrafts((prev) => {
      const { [row.key]: _dropped, ...next } = prev;
      let value = text;
      if (text === '') value = row.own ? null : undefined;
      if (value === row.text) value = undefined;
      return value === undefined ? next : { ...next, [row.key]: value };
    });
  }

  function add(base, key) {
    setMessage(null);
    setAdded((prev) => (prev.some((r) => r.key === key) ? prev : [...prev, addedRow(base, key)]));
    setFocusKey(key);
  }

  function drop(row) {
    edit(row, undefined);
    setAdded((prev) => prev.filter((r) => r.key !== row.key));
  }

  async function save() {
    setSaving(true);
    setMessage(null);
    setWarnings([]);
    const before = data.values;
    const now = await reload();
    if (!liveRef.current) return;
    const fail = (text) => { setSaving(false); setMessage({ tone: 'error', text }); };
    if (now.error) { fail(now.error); return; }
    if (now.readOnly) { fail(now.readOnly); return; }
    const clash = changedKeys.filter((k) => JSON.stringify(before[k]) !== JSON.stringify(now.values[k]));
    if (clash.length) {
      const names = clash.join(', ');
      fail(t(`有人剛改了 ${names}，所以還沒送出。畫面已更新成最新狀態、你的修改仍在；確認後再按一次「儲存」。`,
        `Someone just changed ${names}, so nothing was sent. The page now shows the latest state and keeps your edits; check them, then save again.`));
      return;
    }
    const patch = Object.fromEntries(Object.entries(drafts).filter(([, v]) => v !== null));
    const unset = changedKeys.filter((k) => drafts[k] === null);
    const r = await apiRequest('/api/v1/tenants/batch', {
      method: 'POST',
      body: { operations: [{ tenant_id: tenantId, patch, unset }] },
    });
    if (!liveRef.current) return;
    if (!r.ok) { fail(refusedMessage(r)); return; }
    const answer = r.data || {};
    const op = (answer.results && answer.results[0]) || {};
    setWarnings([...(answer.warnings || []), ...(op.warnings || [])]);
    if (answer.status === 'pending_review') {
      setPendingPR({ url: answer.pr_url || '', number: answer.pr_number || 0 });
      setSaving(false);
      return;
    }
    await reload();
    if (!liveRef.current) return;
    setDrafts({});
    setAdded((prev) => prev.filter((r) => drafts[r.key] === undefined));
    setSaves((n) => n + 1);
    setSaving(false);
    setMessage({ tone: 'success', text: savedNotice({ ...r, data: answer }) });
  }

  const problems = draftProblems(rows, drafts);
  const invalid = Object.keys(problems).length > 0;
  const tooLow = criticalNotAbove(rows, drafts);
  const editable = Boolean(data && !data.error && !data.readOnly && canWrite && !pendingPR && !saving);

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-auto bg-[color:rgba(0,0,0,0.4)] p-6"
      data-testid="thresholds-modal"
      onMouseDown={(e) => { if (e.target === e.currentTarget) requestClose(); }}
    >
      <div
        className="w-full max-w-3xl mt-8 p-4 rounded-lg bg-[color:var(--da-color-surface)] border border-[color:var(--da-color-surface-border)]"
        ref={modalRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="thresholds-title"
      >
        <div className="flex items-center justify-between mb-3">
          <h2 id="thresholds-title" className="text-lg font-semibold">
            {t('告警閾值', 'Alert thresholds')} — <span className="font-mono">{tenantId}</span>
          </h2>
          <button type="button" className={btn} aria-label={t('關閉視窗', 'Close')} onClick={requestClose}>✕</button>
        </div>

        {!data && <p className={muted}>{t('載入中…', 'Loading…')}</p>}
        {data && data.error && (
          <p role="alert" className={BOX.error} data-testid="load-error">
            {t('讀不到這個租戶的閾值：', 'Could not read this tenant\'s thresholds: ')}{data.error}
          </p>
        )}

        {data && !data.error && (
          <>
            {data.readOnly && <p className={BOX.warning} data-testid="read-only">{data.readOnly}</p>}
            <Summary data={data} showAll={showAll} onShowAll={setShowAll} />
            {sections.filter((s) => s.shown || showAll).map((s) => (
              <section key={s.pack} className="mb-4" data-testid={`pack-${s.pack || 'other'}`}>
                <h3 className="text-sm font-semibold">{s.label || t('其他鍵', 'Other keys')}</h3>
                <ul>
                  {s.rows.map((row) => (
                    <ThresholdRow key={row.key} row={row} draft={drafts[row.key]} problem={problems[row.key]}
                      tooLow={tooLow.includes(row.key)} editable={editable} onEdit={edit} onDrop={drop}>
                      {editable && <AddThreshold row={row} drafts={drafts} observed={observed} onAdd={add} onOpenVersions={() => setAskedVersions(true)} />}
                    </ThresholdRow>
                  ))}
                </ul>
                {wantVersions && s.rows.some((row) => row.versions) && <VersionStatus versions={versions} />}
              </section>
            ))}

            <div role="status">
              {pendingPR && (
                <p className={BOX.warning} data-testid="pending-review">
                  {t('已開 PR／MR，合併後才會生效。', 'A PR/MR was opened; the change takes effect once it is merged. ')}
                  {pendingPR.url && (
                    <a className="underline" href={pendingPR.url} target="_blank" rel="noopener noreferrer">
                      {pendingPR.number ? `PR #${pendingPR.number}` : t('開啟 PR／MR', 'Open the PR/MR')}
                    </a>
                  )}
                </p>
              )}
              {message && <p className={BOX[message.tone]} data-testid="message" data-tone={message.tone}>{message.text}</p>}
              {warnings.length > 0 && (
                <ul className={BOX.warning} data-testid="warnings">
                  {warnings.map((w) => <li key={w}>{w}</li>)}
                </ul>
              )}
            </div>

            {!data.readOnly && !pendingPR && (
              <button type="button" className={btnPrimary} aria-describedby={describedBy}
                disabled={!editable || !dirty || invalid} onClick={save}>
                {saving ? t('儲存中…', 'Saving…') : t(`儲存${dirty ? `（${changedKeys.length} 項變更）` : ''}`, `Save${dirty ? ` (${changedKeys.length} changed)` : ''}`)}
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export { ThresholdsModal };
