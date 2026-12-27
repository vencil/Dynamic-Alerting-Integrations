---
title: "Tenant Manager — RoutingModal"
purpose: |
  Where one tenant's alerts are sent: follow the platform's routing, write
  its own, or switch it off. Loaded on first open.

  Reads and writes /tenants/{id}/routing (ADR-203 §10). What a field left
  out falls back to, which routing profiles exist and whether a routing is
  acceptable are the route generator's answers; nothing is merged or judged
  here beyond a field left empty.

  A save writes the tenant's file. Alertmanager uses it only after its
  configuration is generated again and loaded, which this page cannot see:
  it never says a routing is in effect.

  When someone else changed the tenant meanwhile (409 CONFLICT), the only
  way on is to load their version: a kept credential is a place in the file
  that was read, and in another version that place may hold another one.

  A tenant managed in git, or one the caller may only read, is shown
  read-only.

  Props: tenantId, onClose().
---

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useModalFocusTrap } from '../../_common/hooks/useModalFocusTrap.js';
import { apiRequest } from '../../_common/api/api-request.js';
import { ERROR_CODES } from '../../_common/api/classify-error.js';
import { holdSignIn } from '../../_common/auth/sign-in.js';
import { useCapabilities, useConfirm } from '../../_common/shell/shell-context.js';
import { CLOSE_WHILE_SAVING } from '../utils/close-while-saving.js';
import { bodyText, draftProblems, inheritedOf, receiverSummary, toBody, toDraft } from '../utils/routing-form.js';
import { refusalText } from '../utils/routing-copy.js';
import { RoutingForm } from './ReceiverFields.jsx';
import { RoutingFields } from './RoutingFields.jsx';

const t = window.__t || ((zh, en) => en);

const btn = 'px-2 py-1 text-xs rounded-md border border-[color:var(--da-color-surface-border)] disabled:opacity-50';
const btnPrimary = 'px-4 py-2 text-sm font-medium rounded-md bg-[color:var(--da-color-accent)] text-[color:var(--da-color-surface)] disabled:opacity-50';
const muted = 'text-xs text-[color:var(--da-color-muted)]';
// Whole class names: Tailwind builds only the ones it can read in the source.
const BOX = {
  success: 'mb-3 p-3 text-sm rounded-md border-l-2 border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]',
  warning: 'mb-3 p-3 text-sm rounded-md border-l-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]',
  error: 'mb-3 p-3 text-sm rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]',
};

const NOT_IN_EFFECT = () => t('要等 Alertmanager 的設定重新產生並載入後才會生效。', 'It takes effect once Alertmanager\'s configuration is generated again and loaded.');

const routingPath = (tenantId) => `/api/v1/tenants/${encodeURIComponent(tenantId)}/routing`;

/** Why the routing cannot be edited here, or ''. */
function readOnlyReason(data) {
  if (data.managed_by === 'git') return t('這個租戶由 git 管理：在這裡只能看合併後的路由，要改請到 git。', 'This tenant is managed in git: see the merged routing here, change it in git.');
  if (!data.source_hash) return t('你可以看這個租戶，但沒有修改權限。', 'You may view this tenant but not change it.');
  return '';
}

/** The routing the last commit comes to, as the generator merged it. */
function Merged({ effective }) {
  if (!effective) {
    return <p className={BOX.warning} data-testid="not-explained">{t('設定庫目前有產生器讀不了的內容，所以看不到沿用的值與可選的路由設定檔。', 'The config repository holds something the route generator cannot read, so inherited values and routing profiles are not known.')}</p>;
  }
  const { final } = effective;
  if (!final || !final.receiver) {
    return <p className={BOX.warning} data-testid="merged">{t('目前的設定檔沒有替這個租戶產生路由：告警會送到 Alertmanager 的預設接收端。', 'As the files stand, this tenant has no route of its own: its alerts go to Alertmanager\'s default receiver.')}</p>;
  }
  const count = (final.overrides || []).length + (final.routes || []).length;
  return (
    <p className="mb-3 text-sm" data-testid="merged">
      {t('設定檔目前寫的是送到 ', 'As the files stand, alerts go to ')}<strong>{receiverSummary(final.receiver)}</strong>
      {count > 0 && t(`，另有 ${count} 條分流`, `, with ${count} exceptions`)}{t('。', '.')}
    </p>
  );
}

function ProfileSelect({ value, effective, disabled, onChange }) {
  const names = ((effective && effective.profiles) || []).map((p) => p.name);
  const listed = !value || names.includes(value) ? names : [value, ...names];
  if (!listed.length) return null;
  return (
    <label className="block mb-3 text-sm">
      {t('路由設定檔（平台提供的共用設定）', 'Routing profile (shared settings the platform provides)')}
      <select className="block mt-1 px-2 py-1 rounded-md border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)]"
        value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t('不使用', 'None')}</option>
        {listed.map((n) => <option key={n} value={n}>{effective && !names.includes(n) ? t(`${n}（找不到）`, `${n} (not found)`) : n}</option>)}
      </select>
    </label>
  );
}

const MODES = [
  ['inherit', () => t('跟平台一樣', 'As the platform sets it')],
  ['custom', () => t('自訂', 'Customize')],
  ['off', () => t('停用這個租戶的路由', 'Switch this tenant\'s routing off')],
];

function Refusal({ refusal }) {
  // Findings about this write first; those already there block it all the
  // same. The advice is for whoever can act on it here, so a finding about
  // another tenant shows the generator's own message alone.
  const found = [...refusal.findings].sort((a, b) => Number(Boolean(a.pre_existing)) - Number(Boolean(b.pre_existing)));
  return (
    <div role="alert" className={BOX.error} data-testid="refusal">
      <p>{refusal.text}</p>
      {found.length > 0 && (
        <ul className="list-disc pl-5 mt-1">
          {found.map((f, i) => (
            <li key={i} data-kind={f.kind}>
              {f.pre_existing && t('（儲存前就存在）', '(there before this save) ')}{f.related === false ? t('（不在這個租戶）', '(not in this tenant)') : refusalText(f.kind)}
              <span className={`block ${muted} break-words`}>{f.message}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function refusalOf(r) {
  if (r.unauthorized) {
    return { findings: [], text: t('登入已過期。修改還在畫面上：先記下來，再重新整理頁面登入。', 'Your session has expired. Your changes are still on screen: note them down, then reload the page to sign in.') };
  }
  const data = r.data || {};
  const findings = r.code === ERROR_CODES.GENERATOR_FINDINGS && Array.isArray(data.findings) ? data.findings : [];
  if (findings.some((f) => f.related !== false)) return { findings, text: t('沒有儲存，因為：', 'Not saved, because:') };
  const violations = (data.violations || []).map((v) => v.reason).filter(Boolean).join(' ');
  return { findings, text: [r.message, violations].filter(Boolean).join(' ') };
}

function RoutingModal({ tenantId, onClose }) {
  const [data, setData] = useState(null); // GET's answer, or { error }
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(''); // what the last save did
  const [refusal, setRefusal] = useState(null); // { text, findings }
  const [conflict, setConflict] = useState(false);
  const [warnings, setWarnings] = useState([]);
  const [pendingPR, setPendingPR] = useState(null);
  const liveRef = useRef(true);
  const memoryRef = useRef(new Map()); // RoutingForm's memory
  const confirm = useConfirm();
  const { canWrite, describedBy } = useCapabilities();

  const load = useCallback(async () => {
    const r = await apiRequest(routingPath(tenantId));
    if (!liveRef.current) return;
    setConflict(false);
    memoryRef.current = new Map();
    if (!r.ok) {
      setData({ error: r.message || r.reason });
      return;
    }
    setData(r.data);
    setDraft(toDraft(r.data));
  }, [tenantId]);

  useEffect(() => {
    liveRef.current = true;
    load();
    return () => { liveRef.current = false; };
  }, [load]);

  const loaded = Boolean(data && !data.error && draft);
  const readOnly = loaded ? readOnlyReason(data) : '';
  const dirty = loaded && !readOnly && !pendingPR && bodyText(draft) !== bodyText(toDraft(data));
  // A 401 must not send the browser to sign in and lose the edits.
  useEffect(() => (dirty ? holdSignIn() : undefined), [dirty]);

  async function requestClose() {
    // The request is out: closing does not take it back.
    if (saving) {
      if (await confirm(CLOSE_WHILE_SAVING)) onClose();
      return;
    }
    if (dirty && !(await confirm({
      tone: 'danger',
      title: t('放棄未儲存的變更？', 'Discard unsaved changes?'),
      consequence: t('修改還沒送出，關閉後會遺失；目前的路由不變。', 'Your changes have not been sent and are lost on close; the routing stays as it is.'),
      confirmLabel: t('放棄變更', 'Discard changes'),
      cancelLabel: t('繼續編輯', 'Keep editing'),
    }))) return;
    onClose();
  }
  const modalRef = useModalFocusTrap(true, requestClose);

  function edit(patch) {
    setSaved('');
    setRefusal(null);
    setDraft((d) => ({ ...d, ...patch }));
  }

  async function save() {
    setSaving(true);
    setSaved('');
    setRefusal(null);
    setWarnings([]);
    const r = await apiRequest(routingPath(tenantId), {
      method: 'PUT', headers: { 'X-DA-Base-Hash': data.source_hash }, body: toBody(draft),
    });
    if (!liveRef.current) return;
    if (!r.ok) {
      setSaving(false);
      if (r.code === ERROR_CODES.CONFLICT) setConflict(true);
      else setRefusal(refusalOf(r));
      return;
    }
    const answer = r.data || {};
    setWarnings(answer.warnings || []);
    if (answer.status === 'pending_review') {
      setPendingPR({ url: answer.pr_url || '', number: answer.pr_number || 0 });
      setSaving(false);
      return;
    }
    // Read again: a kept credential is named by its place in the file as saved.
    await load();
    if (!liveRef.current) return;
    setSaving(false);
    setSaved(answer.status === 'no_changes'
      ? t('設定庫裡已經是這個內容，沒有開 PR／MR。', 'The config repository already has this; no PR/MR was opened.')
      : `${t('已儲存。', 'Saved.')} ${NOT_IN_EFFECT()}`);
  }

  const problems = loaded && !readOnly ? draftProblems(draft) : {};
  const count = Object.keys(problems).length;
  const editable = Boolean(loaded && !readOnly && canWrite && !pendingPR && !saving && !conflict);
  const inherited = loaded ? inheritedOf(data.effective, draft.profile) : null;
  const git = loaded && data.managed_by === 'git';

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-auto bg-[color:rgba(0,0,0,0.4)] p-6"
      data-testid="routing-modal"
      onMouseDown={(e) => { if (e.target === e.currentTarget) requestClose(); }}
    >
      <div
        className="w-full max-w-3xl mt-8 p-4 rounded-lg bg-[color:var(--da-color-surface)] border border-[color:var(--da-color-surface-border)]"
        ref={modalRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="routing-title"
      >
        <div className="flex items-center justify-between mb-3">
          <h2 id="routing-title" className="text-lg font-semibold">
            {t('告警送到哪裡', 'Where alerts go')} — <span className="font-mono">{tenantId}</span>
          </h2>
          <button type="button" className={btn} aria-label={t('關閉視窗', 'Close')} onClick={requestClose}>✕</button>
        </div>

        {!data && <p className={muted}>{t('載入中…', 'Loading…')}</p>}
        {data && data.error && (
          <p role="alert" className={BOX.error} data-testid="load-error">{t('讀不到這個租戶的路由：', 'Could not read this tenant\'s routing: ')}{data.error}{' '}
            <button type="button" className={btn} onClick={load}>{t('重試', 'Try again')}</button>
          </p>
        )}

        {loaded && (
          <>
            {readOnly && <p className={BOX.warning} data-testid="read-only">{readOnly}</p>}
            <Merged effective={data.effective} />
            {!git && (
              <>
                <ProfileSelect value={draft.profile} effective={data.effective} disabled={!editable} onChange={(profile) => edit({ profile })} />
                <fieldset className="mb-3">
                  <legend className="text-sm font-semibold">{t('這個租戶的告警', 'This tenant\'s alerts')}</legend>
                  {MODES.map(([mode, label]) => (
                    <label key={mode} className="block text-sm">
                      <input type="radio" name="routing-mode" checked={draft.mode === mode} disabled={!editable} onChange={() => edit({ mode })} /> {label()}
                    </label>
                  ))}
                </fieldset>
                {draft.mode === 'off' && (
                  <p className={BOX.warning} data-testid="off">{t('停用後不替這個租戶產生路由，告警改送到 Alertmanager 的預設接收端。只想暫時不通知，請改用靜音。', 'With routing off, this tenant gets no route and its alerts go to Alertmanager\'s default receiver. To stop notifications for a while, silence it instead.')}</p>
                )}
                {draft.mode === 'inherit' && inherited && !inherited.receiver && (
                  <p className={BOX.warning} data-testid="nothing-inherited">{t('平台沒有設定共用的接收端：不自訂的話，告警會送到 Alertmanager 的預設接收端。', 'The platform sets no shared receiver: unless you customize, alerts go to Alertmanager\'s default receiver.')}</p>
                )}
                {draft.mode === 'custom' && (
                  <RoutingForm.Provider value={{ memory: memoryRef.current, masked: Boolean(data.masked) }}>
                    <RoutingFields keys={draft.keys} inherited={inherited} problems={problems} tenantId={tenantId} disabled={!editable}
                      onChange={(keys) => edit({ keys })} />
                  </RoutingForm.Provider>
                )}
              </>
            )}
          </>
        )}

        <div role="status">
          {pendingPR && (
            <p className={BOX.warning} data-testid="pending-review">
              {t('已開 PR／MR，還沒有儲存到主線。合併後，', 'A PR/MR was opened; nothing is saved to the main branch yet. Once merged: ')}{NOT_IN_EFFECT()}{' '}
              {pendingPR.url && (
                <a className="underline" href={pendingPR.url} target="_blank" rel="noopener noreferrer">
                  {pendingPR.number ? `PR #${pendingPR.number}` : t('開啟 PR／MR', 'Open the PR/MR')}
                </a>
              )}
            </p>
          )}
          {saved && <p className={BOX.success} data-testid="saved">{saved}</p>}
          {warnings.length > 0 && (
            <ul className={BOX.warning} data-testid="warnings">{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          )}
        </div>
        {refusal && <Refusal refusal={refusal} />}
        {conflict && (
          <div role="alert" className={BOX.warning} data-testid="conflict">
            <p>{t('沒有儲存：有人剛改了這個租戶。請先記下你的修改，再載入最新版本重新填寫。', 'Not saved: someone just changed this tenant. Note your changes down, then load the latest version and make them again.')}</p>
            <button type="button" className={`${btn} mt-2`} onClick={load}>{t('載入最新版本（會清掉我的修改）', 'Load the latest version (clears my changes)')}</button>
          </div>
        )}

        {loaded && !readOnly && !pendingPR && (
          <div className="flex items-center gap-3">
            <button type="button" className={btnPrimary} aria-describedby={describedBy} disabled={!editable || !dirty || count > 0} onClick={save}>
              {saving ? t('儲存中…', 'Saving…') : t('儲存', 'Save')}
            </button>
            {dirty && count > 0 && <span className={muted} data-testid="incomplete">{t(`還有 ${count} 個欄位要填或修正`, `${count} ${count === 1 ? 'field needs' : 'fields need'} filling in or correcting`)}</span>}
          </div>
        )}
      </div>
    </div>
  );
}

export { RoutingModal };
