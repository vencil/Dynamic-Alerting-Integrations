---
title: "Tenant Manager — OperationalModeModal"
purpose: |
  Start maintenance / silent mode on the selected tenants (always with an
  end), end it early, or remove a setting that has expired. One POST
  /tenants/batch with one operation per tenant: all of them are written, or
  none. How a tenant's file is edited is tenant-api's to decide.

  Left out and listed: a tenant whose config file is unusable (#2068), one
  with a PR/MR waiting (tenant-api refuses the whole batch for it), and, for
  "remove expired", one with nothing expired.

  When tenant-api refuses the batch, the tenants it refused are listed with
  the reason, and the rest can be sent without them.

  With PR write-back (ADR-301) this opens one PR/MR; said before it is sent,
  because a mode that ends before the merge never takes effect.

  Loaded on first open (tenant-manager.jsx lazy-imports it).

  Props: kind 'maintenance' | 'silent'; tenants — the selected
  [{ name, configError, pendingPR, expired }], expired = this kind's setting
  has expired; prMode; onClose(); onWritten() after a direct write; now (tests).
---

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { styles } from '../styles.js';
import { useModalFocusTrap } from '../../_common/hooks/useModalFocusTrap.js';
import { apiRequest } from '../../_common/api/api-request.js';
import { apiErrorMessage, classifyApiError } from '../../_common/api/classify-error.js';
import { useConfirm } from '../../_common/shell/shell-context.js';
import { CLOSE_WHILE_SAVING } from '../utils/close-while-saving.js';
import { fromLocalInput, silentModeExpires, toLocalInput } from '../utils/mode-expiry.js';
import { configErrorReason } from './TenantCard.jsx';

const t = window.__t || ((zh, en) => en);

// tenant-api's limit on the operations of one batch.
const MAX_TENANTS = 1000;

const TEXT = {
  maintenance: {
    title: t('維護模式', 'Maintenance mode'),
    start: t('開始維護', 'Start maintenance'),
    end: t('提前結束維護', 'End maintenance early'),
    effect: t('期間內，閾值類與自訂告警不觸發；存活類告警照常。到時間自動恢復。', 'Threshold and custom alerts do not fire until then; liveness alerts still do. It ends by itself.'),
  },
  silent: {
    title: t('靜默模式', 'Silent mode'),
    start: t('開始靜默', 'Start silent mode'),
    end: t('提前結束靜默', 'End silent mode early'),
    effect: t('期間內仍會評估與記錄告警，只是不通知；到時間自動恢復。', 'Alerts are still evaluated and recorded but do not notify until then, and resume by themselves.'),
  },
};
const CLEAR = t('清除已到期的設定', 'Remove expired settings');
const RELOAD_NOTE = t('exporter 下一次重新載入設定後生效（預設每 30 秒）。', 'It takes effect at the exporter\'s next config reload (every 30 seconds by default).');

const segment = { display: 'flex', gap: 'var(--da-space-2)', flexWrap: 'wrap', marginBottom: 'var(--da-space-3)' };
const note = { fontSize: 'var(--da-font-size-sm-md)', marginBottom: 'var(--da-space-3)' };
const field = { display: 'block', marginBottom: 'var(--da-space-3)', fontSize: 'var(--da-font-size-sm-md)' };
const control = { ...styles.inputField, display: 'block', marginTop: 'var(--da-space-1)', marginBottom: 0 };
const list = { margin: 0, paddingLeft: 'var(--da-space-5)' };

/** Why a selected tenant is left out of `action`, or ''. */
function leftOutReason(tenant, action) {
  if (tenant.configError) return `${configErrorReason(tenant.configError)} (${tenant.configError})`;
  if (tenant.pendingPR) return t(`有待合併的 PR #${tenant.pendingPR.number}`, `PR #${tenant.pendingPR.number} is waiting to be merged`);
  if (action === 'clear_expired' && !tenant.expired) return t('沒有已到期的設定', 'nothing has expired');
  return '';
}

/** The refused operations of a 422 answer, as [{ name, reason }]. */
function refusalsOf(r) {
  const results = r.data && Array.isArray(r.data.results) ? r.data.results : [];
  return results.filter((op) => op.status === 'error').map((op) => ({
    name: op.tenant_id,
    reason: apiErrorMessage(classifyApiError(r.status, { ...r.data, code: op.code, error: op.message }), op.message),
  }));
}

function TenantReasons({ items }) {
  return (
    <ul style={list}>
      {items.map(({ name, reason }) => <li key={name}><code>{name}</code>: {reason}</li>)}
    </ul>
  );
}

/** What the answer to an accepted batch means. */
function Outcome({ answer, committed, expires }) {
  const warnings = [...(answer.warnings || []), ...(answer.results || []).flatMap((op) => op.warnings || [])];
  const pending = answer.status === 'pending_review';
  let text = t(`已套用。${RELOAD_NOTE}`, `Applied. ${RELOAD_NOTE}`);
  if (committed) text = t('已寫入；這台 tenant-api 還沒重新載入，清單暫時可能是舊的。', 'Written; this tenant-api has not reloaded yet, so the list may be out of date for a while.');
  // PR write-back, and the base branch already says this.
  else if (answer.message) text = t('base 分支上已經是這樣，沒有開 PR。', 'The base branch already says this; no PR was opened.');
  return (
    <>
      {pending ? (
        <p style={note} data-testid="pending-review">
          {expires
            ? t(`已開 PR／MR。${new Date(expires).toLocaleString()} 前沒合併，就不會生效。`, `A PR/MR was opened. It never takes effect unless it is merged before ${new Date(expires).toLocaleString()}. `)
            : t('已開 PR／MR，合併後才會生效。', 'A PR/MR was opened; it takes effect once it is merged. ')}
          {answer.pr_url && (
            <a href={answer.pr_url} target="_blank" rel="noopener noreferrer">
              {answer.pr_number ? `PR #${answer.pr_number}` : t('開啟 PR／MR', 'Open the PR/MR')}
            </a>
          )}
        </p>
      ) : <p style={note} data-testid="written">{text}</p>}
      {warnings.length > 0 && <ul style={{ ...list, ...note }} data-testid="warnings">{warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
    </>
  );
}

function OperationalModeModal({ kind, tenants, prMode, onClose, onWritten, now }) {
  const at = useMemo(() => now || new Date(), [now]);
  const [action, setAction] = useState('start');
  const [until, setUntil] = useState(() => toLocalInput(silentModeExpires(at)));
  const [target, setTarget] = useState('all');
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [refused, setRefused] = useState([]); // [{ name, reason }]: every refusal of this action so far
  const [done, setDone] = useState(null); // { answer, committed, expires }
  const liveRef = useRef(true);
  const confirm = useConfirm();
  useEffect(() => {
    liveRef.current = true;
    return () => { liveRef.current = false; };
  }, []);

  async function requestClose() {
    if (saving && !(await confirm(CLOSE_WHILE_SAVING))) return;
    onClose();
  }
  const modalRef = useModalFocusTrap(true, requestClose);

  const text = TEXT[kind];
  const leftOut = tenants.map((x) => ({ name: x.name, reason: leftOutReason(x, action) })).filter((x) => x.reason);
  const skip = new Set(leftOut.map((x) => x.name));
  const names = tenants.map((x) => x.name).filter((name) => !skip.has(name));
  const rest = names.filter((name) => !refused.some((x) => x.name === name));
  const expires = fromLocalInput(until);
  const badTime = action === 'start' && !(Date.parse(expires) > at.getTime());
  const tooMany = names.length > MAX_TENANTS;
  const blocked = badTime || tooMany || names.length === 0;
  const unavailable = { ...styles.button, ...(blocked || saving ? styles.buttonDisabled : {}) };

  // The submit button goes away with the result: the focus moves to Close
  // rather than fall to <body> (#4898). While sending it is aria-disabled,
  // not disabled, which would drop the focus it has.
  const closeRef = useRef(null);
  useLayoutEffect(() => { if (done) closeRef.current.focus(); }, [done]);

  function choose(next) {
    setAction(next);
    setError('');
    setRefused([]);
  }

  async function send(ids) {
    if (saving) return;
    setSaving(true);
    setError('');
    // tenant-api refuses in stages, so the rest may meet a new refusal: keep
    // the ones already left out.
    const before = refused.filter((x) => !ids.includes(x.name));
    setRefused(before);
    const mode = { action };
    if (action === 'start') {
      mode.expires = expires;
      if (reason.trim()) mode.reason = reason.trim();
      if (kind === 'silent') mode.target = target;
    }
    const r = await apiRequest('/api/v1/tenants/batch', {
      method: 'POST',
      body: { operations: ids.map((id) => ({ tenant_id: id, [kind]: mode })) },
    });
    if (r.ok && (r.data || {}).status !== 'pending_review') onWritten();
    if (!liveRef.current) return;
    setSaving(false);
    if (!r.ok) {
      const refusals = refusalsOf(r);
      setRefused([...before, ...refusals]);
      setError(refusals.length
        ? t('沒有寫入任何租戶，因為這些被拒絕：', 'Nothing was written, because these were refused:')
        : r.message || t('連不上 tenant-api。', 'Could not reach tenant-api.'));
      return;
    }
    setDone({ answer: r.data || {}, committed: r.committed, expires: mode.expires });
  }

  const actions = [['start', text.start], ['end', text.end]];
  if (tenants.some((x) => x.expired)) actions.push(['clear_expired', CLEAR]);

  return (
    <div style={styles.modal} onClick={requestClose} role="dialog" aria-modal="true" aria-labelledby="modal-title">
      <div ref={modalRef} style={styles.modalContent} onClick={(e) => e.stopPropagation()} tabIndex={-1}>
        <div id="modal-title" style={styles.modalTitle}>{text.title}</div>

        {!done && (
          <>
            <div role="group" aria-label={t('要做什麼', 'What to do')} style={segment}>
              {actions.map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={action === value}
                  data-testid={`mode-action-${value}`}
                  disabled={saving}
                  onClick={() => choose(value)}
                  style={{ ...styles.button, ...styles.buttonSmall, ...(action === value ? {} : styles.buttonSecondary) }}
                >
                  {label}
                </button>
              ))}
            </div>

            {action === 'start' && (
              <>
                <p style={note}>{text.effect}</p>
                <label style={field}>
                  {t('結束時間（你的時區，最多 30 天後）', 'Ends at (your time zone, at most 30 days away)')}
                  <input type="datetime-local" required value={until} min={toLocalInput(at)} disabled={saving}
                    aria-invalid={badTime} onChange={(e) => setUntil(e.target.value)} style={control} data-testid="mode-until" />
                </label>
                {badTime && <p style={note} role="alert">{t('結束時間要在現在之後。', 'The end must be in the future.')}</p>}
                {kind === 'silent' && (
                  <label style={field}>
                    {t('靜默哪些告警', 'Which alerts')}
                    <select value={target} disabled={saving} onChange={(e) => setTarget(e.target.value)} style={control}>
                      <option value="all">{t('全部', 'All')}</option>
                      <option value="warning">{t('只有 warning', 'Warning only')}</option>
                      <option value="critical">{t('只有 critical', 'Critical only')}</option>
                    </select>
                  </label>
                )}
                <label style={field}>
                  {t('原因（選填）', 'Reason (optional)')}
                  <input type="text" value={reason} maxLength={256} disabled={saving} onChange={(e) => setReason(e.target.value)} style={control} />
                </label>
              </>
            )}
            {action === 'end' && <p style={note}>{t('告警恢復正常。每週固定的維護時段會保留。', 'Alerting goes back to normal. Weekly maintenance windows are kept.')}</p>}
            {action === 'clear_expired' && <p style={note}>{t('只移除租戶檔裡已經到期、不再生效的設定，告警行為不變。', 'Only removes settings that have expired and no longer do anything; alerting does not change.')}</p>}
            {prMode && (
              <p style={note} data-testid="pr-note">
                {t('會開一支 PR／MR，合併後才生效', 'This opens one PR/MR and takes effect once it is merged')}
                {action === 'start' ? t('；在結束時間前沒合併，就不會生效。', '; if that is after the end time, it never does.') : t('。', '.')}
              </p>
            )}

            {leftOut.length > 0 && (
              <div data-testid="modal-excluded" role="note" style={styles.configErrorBox}>
                {t('以下租戶不會處理：', 'These tenants are left out:')}
                <TenantReasons items={leftOut} />
              </div>
            )}
            {tooMany && <p style={note} role="alert">{t(`一次最多 ${MAX_TENANTS} 個租戶，請縮小選取範圍。`, `At most ${MAX_TENANTS} tenants at a time; select fewer.`)}</p>}
          </>
        )}

        <div role="status">
          {error && (
            <div style={styles.configErrorBox} data-testid="mode-error">
              {error}
              {refused.length > 0 && <TenantReasons items={refused} />}
            </div>
          )}
          {done && <Outcome {...done} />}
        </div>

        <div style={styles.buttonGroup2}>
          {!done && (
            <button type="button" data-testid="mode-submit" disabled={blocked} aria-disabled={saving || undefined} onClick={() => send(names)}
              style={unavailable}>
              {saving ? t('送出中…', 'Sending…') : t(`套用到 ${names.length} 個租戶`, `Apply to ${names.length} ${names.length === 1 ? 'tenant' : 'tenants'}`)}
            </button>
          )}
          {!done && refused.length > 0 && rest.length > 0 && (
            <button type="button" data-testid="mode-submit-rest" disabled={blocked} aria-disabled={saving || undefined} onClick={() => send(rest)} style={unavailable}>
              {t(`略過被拒絕的，套用到其餘 ${rest.length} 個`, `Skip the refused, apply to the other ${rest.length}`)}
            </button>
          )}
          <button type="button" ref={closeRef} onClick={requestClose} style={{ ...styles.button, ...styles.buttonSecondary }}>{t('關閉', 'Close')}</button>
        </div>
      </div>
    </div>
  );
}

export { OperationalModeModal };
