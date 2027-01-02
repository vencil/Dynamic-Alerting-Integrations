import React, { useState, useEffect, useLayoutEffect, useRef, useCallback } from 'react';
import { styles } from '../styles.js';
import { useCopyToClipboard } from '../../_common/hooks/useCopyToClipboard.js';
import { useModalFocusTrap } from '../../_common/hooks/useModalFocusTrap.js';
import { classifyApiError, apiErrorMessage } from '../../_common/api/classify-error.js';
import { holdSignIn, leavingForSignIn, redirectToSignIn } from '../../_common/auth/sign-in.js';
import { apiRequest } from '../../_common/api/api-request.js';
import { useConfirm, useCapabilities } from '../../_common/shell/shell-context.js';

/* ── i18n ──────────────────────────────────────────────────────────── */
const t = window.__t || ((zh, en) => en);

/* ── FederationTokensModal (ADR-305 §4, #1040 S6) ────────────────────
 *
 * Issue, list and revoke a tenant's federation tokens — a tenant admin's
 * human operation, done here rather than with curl against tenant-api
 * (the API is reachable only through the login, ADR-305 §2).
 *
 * Backend (components/tenant-api/internal/handler/federation/handlers.go;
 * spec in components/tenant-api/docs/swagger.json):
 *   GET    /api/v1/federation/tokens?tenant_id=X → FederationTokenRecord[]
 *   POST   /api/v1/federation/tokens             → 201 {token, record}
 *   DELETE /api/v1/federation/tokens/{id}        → 200 {status, …}
 *   GET    /api/v1/federation/tokens/history?tenant_id=X
 *                                                 → {entries, best_effort}
 * All four need admin on the tenant. The routes exist only when the
 * server has a signing key: a 404 on the list means "not enabled here".
 * A DELETE 404 means "no such token, or not yours" — the server keeps the
 * two identical on purpose (#3123), and so does this page.
 *
 * The signed token is in the POST answer only and cannot be read back:
 * it is shown once, with a copy button, and nothing drops it silently —
 * closing the dialog (button, Esc, backdrop) asks first, a 401 while it is
 * on screen does not leave for sign-in, and no second token is issued over
 * it until the user says it is saved ("I have saved it").
 *
 * Each row says how long the token has left; one with less than a third of
 * its lifetime (issued_at → expires_at) left is marked — a ratio, as
 * cert-manager renews, not a fixed number of days: tenant-api's default
 * lifetime is hours, so a fixed week would mark every token from the moment
 * it is issued. A token whose issued_at is missing, unreadable or not before
 * expires_at has no lifetime to take a third of, and is not marked (its time
 * left is still shown; an expired one is still marked).
 *
 * Rotate issues a new token of the same kind and description (there
 * is no rotate endpoint: it is POST, then — once the new token is saved — an
 * offer to revoke the old one, which stays valid until revoked). The list
 * holds unexpired, unrevoked tokens only.
 *
 * Ended tokens (revoked or expired) are listed below it from the history
 * endpoint (#4828, ADR-406). That history is best effort — kept for a
 * limited time and count, written after the fact, and possibly missing
 * entries — and the section says so every time. It is a separate request:
 * when it fails (503: no history store on this deployment; 404: an older
 * tenant-api without the route; anything else) only that section says it
 * is unavailable, and issuing, listing and revoking work as before.
 *
 * Write controls (issue, rotate, revoke) follow the page's capability
 * banner: disabled, and pointing at the banner, unless the page may write.
 *
 * Every action here removes or disables the control it was started from, so
 * each says where the focus goes next (focusNext): the new token, the offer
 * to revoke the old one, the revocation result, or the control again when it
 * was refused. Without it the focus falls to <body>, and a screen reader says
 * nothing of the outcome (#4898, heard with NVDA). While a request is in
 * flight the controls are aria-disabled, not disabled: run() drops a second
 * press, and a disabled control would lose the focus it has.
 *
 * Without a tenantId the dialog first asks for one: the offboarding
 * runbook revokes the tokens of a tenant already removed from conf.d
 * (tenant_api_federation_orphaned_tokens), which has no card to select.
 * ─────────────────────────────────────────────────────────────────── */

const ENDPOINT = '/api/v1/federation/tokens';
const DESCRIPTION_MAX = 256; // characters (Go validate max counts runes)
const DAY_MS = 24 * 60 * 60 * 1000;
// A token is "expiring soon" once less than this share of its lifetime is left.
const SOON_LIFETIME_SHARE = 1 / 3;

// How long a token has left, from its issued_at and expires_at (RFC3339)
// and now (ms).
function expiryOf(issuedAt, expiresAt, now) {
  const at = Date.parse(expiresAt);
  if (Number.isNaN(at)) return { label: '', soon: false, expired: false };
  const left = at - now;
  if (left <= 0) return { label: t('已過期', 'Expired'), soon: true, expired: true };
  const days = Math.floor(left / DAY_MS);
  const hours = Math.ceil(left / (60 * 60 * 1000));
  const label = days >= 1
    ? t(`剩 ${days} 天`, `${days} day${days === 1 ? '' : 's'} left`)
    : t(`剩不到 1 天（約 ${hours} 小時）`, `under a day left (about ${hours} h)`);
  const from = Date.parse(issuedAt);
  const lifetime = at - from;
  const soon = Number.isFinite(lifetime) && lifetime > 0 && left < lifetime * SOON_LIFETIME_SHARE;
  return { label, soon, expired: false };
}

// An answer as the dialog reads it; no answer at all (network) is thrown,
// and the callers' catch shows NETWORK_ERROR.
function answer(r) {
  if (!r.ok && r.reason !== 'http') throw new Error(r.message || r.reason);
  return {
    ok: r.status >= 200 && r.status < 300,
    status: r.status,
    data: r.data,
    retryAfter: r.retryAfterS == null ? null : String(r.retryAfterS),
  };
}

const defaultApi = {
  list: (tenantId) => apiRequest(`${ENDPOINT}?tenant_id=${encodeURIComponent(tenantId)}`).then(answer),
  issue: (body) => apiRequest(ENDPOINT, { method: 'POST', body }).then(answer),
  revoke: (tokenId) => apiRequest(`${ENDPOINT}/${encodeURIComponent(tokenId)}`, { method: 'DELETE' }).then(answer),
  history: (tenantId) => apiRequest(`${ENDPOINT}/history?tenant_id=${encodeURIComponent(tenantId)}`).then(answer),
};

// An ended-token history entry is shown only when it has the fields a row needs.
function isHistoryEntry(e) {
  return Boolean(e) && typeof e.token_id === 'string' && typeof e.ended_at === 'string'
    && (e.end_reason === 'revoked' || e.end_reason === 'expired');
}

function failureMessage(res) {
  const classified = classifyApiError(res.status, res.data, { retryAfter: res.retryAfter });
  const server = res.data && typeof res.data.error === 'string' ? res.data.error : '';
  return { remedy: classified.remedy, text: apiErrorMessage(classified, server || `HTTP ${res.status}`) };
}

const NETWORK_ERROR = () => ({
  remedy: 'unknown',
  text: t('無法連到 tenant-api。', 'Could not reach tenant-api.'),
});

const monoStyle = { fontFamily: 'var(--da-font-mono)', wordBreak: 'break-all' };
const tableStyle = { width: '100%', borderCollapse: 'collapse', fontSize: 'var(--da-font-size-sm-md)', marginTop: 'var(--da-space-2)' };
const cellStyle = { textAlign: 'left', padding: 'var(--da-space-1) var(--da-space-2)', borderBottom: '1px solid var(--da-color-surface-border)', verticalAlign: 'top' };
const noteStyle = { fontSize: 'var(--da-font-size-sm-md)', color: 'var(--da-color-muted)', margin: 'var(--da-space-2) 0' };
const soonStyle = {
  display: 'inline-block',
  marginTop: 'var(--da-space-1)',
  padding: '0 var(--da-space-1)',
  borderRadius: 'var(--da-radius-sm)',
  border: '1px solid var(--da-color-warning)',
  backgroundColor: 'var(--da-color-warning-soft)',
  color: 'var(--da-color-fg)',
  fontSize: 'var(--da-font-size-xs)',
};
const errorStyle = { color: 'var(--da-color-error-text)', fontSize: 'var(--da-font-size-sm-md)', margin: 'var(--da-space-2) 0' };

function FederationTokensModal(props) {
  const { tenantId: givenTenant, onClose, api = defaultApi, now = Date.now } = props || {};
  const [tenantId, setTenantId] = useState(givenTenant || '');
  const [tenantDraft, setTenantDraft] = useState('');
  const { copy, copied } = useCopyToClipboard();
  const confirm = useConfirm();
  const { canWrite, describedBy } = useCapabilities();

  // ask | loading | list | unavailable | refused
  const [phase, setPhase] = useState(givenTenant ? 'loading' : 'ask');
  const [confirmClose, setConfirmClose] = useState(false);
  const [records, setRecords] = useState([]);
  const [error, setError] = useState(null);
  const [capability, setCapability] = useState('metrics');
  const [description, setDescription] = useState('');
  const [newToken, setNewToken] = useState(null);
  const [revoked, setRevoked] = useState(null);
  const [confirming, setConfirming] = useState(null);
  // Rotation: the old token id, until the new token is saved (then the
  // offer to revoke it is shown) and answered.
  const [rotatedFrom, setRotatedFrom] = useState(null);
  const [revokeOld, setRevokeOld] = useState(null);
  // Ended tokens: loading | list | unavailable (any failure; never blocks the rest)
  const [historyPhase, setHistoryPhase] = useState('loading');
  const [historyEntries, setHistoryEntries] = useState([]);
  const busy = useRef(false);
  const [busyView, setBusyView] = useState(false);
  // The one-time token on screen, for the callbacks below (state is stale
  // there). Set and cleared synchronously with the token (showToken /
  // dropToken), never a render later, and with it a hold on leaving for
  // sign-in: a 401 from any request on the page cannot navigate away.
  const tokenShown = useRef(false);
  const releaseHold = useRef(null);
  const showToken = (tok) => {
    tokenShown.current = true;
    if (!releaseHold.current) releaseHold.current = holdSignIn();
    setNewToken(tok);
  };
  const dropToken = () => {
    tokenShown.current = false;
    if (releaseHold.current) { releaseHold.current(); releaseHold.current = null; }
    setNewToken(null);
  };
  useEffect(() => () => { if (releaseHold.current) releaseHold.current(); }, []);
  // An issue request in flight: its answer may be the one-time token.
  const issuing = useRef(false);

  const requestClose = () => {
    if (issuing.current) return; // the token the request may return has nowhere to go
    if (tokenShown.current) {
      setConfirmClose(true);
      return;
    }
    onClose();
  };
  // Esc calls the requestClose of the latest render (the hook reads it
  // through a ref, #4928), so it calls the latest onClose prop.
  const modalRef = useModalFocusTrap(true, requestClose);

  // Where the focus goes once the next render is on screen: a selector in the
  // dialog, or the dialog itself when nothing enabled matches. A layout
  // effect, so the focus has moved before the browser drops it.
  const nextFocus = useRef(null);
  const focusNext = (selector) => { nextFocus.current = selector; };
  useLayoutEffect(() => {
    const dialog = modalRef.current;
    if (!nextFocus.current || !dialog) return;
    const target = dialog.querySelector(nextFocus.current);
    nextFocus.current = null;
    (target && !target.disabled ? target : dialog).focus();
  });
  const rowButton = (testid, tokenId) => `[data-testid="${testid}"][data-token-id=${JSON.stringify(tokenId)}]`;

  // true when the answer was a 401 (handled here). apiFetch has already sent
  // the browser to sign in, unless the hold above (a one-time token on
  // screen: leaving would lose it) or the retry window kept it here.
  const handleUnauthorized = useCallback((res) => {
    if (res.status !== 401) return false;
    if (tokenShown.current) {
      setError({
        remedy: 'permission',
        text: t('登入已過期。先複製上面的 token，再重新整理頁面登入。',
          'Your session has expired. Copy the token above first, then reload the page to sign in.'),
      });
      return true;
    }
    // Not left yet: the 401 may have come while this dialog held sign-in
    // for an issue request in flight (released by now), so try once more.
    if (!leavingForSignIn() && !redirectToSignIn()) {
      setError({ remedy: 'permission', text: t('登入後仍被拒絕。', 'Still refused after signing in.') });
      return 'refused';
    }
    return true;
  }, []);

  const load = useCallback(async () => {
    if (!tenantId) return;
    let res;
    try {
      res = await api.list(tenantId);
    } catch (_e) {
      setError(NETWORK_ERROR());
      setPhase('refused');
      return;
    }
    const unauthorized = handleUnauthorized(res);
    if (unauthorized) {
      if (unauthorized === 'refused') setPhase('refused');
      return;
    }
    if (res.status === 404) {
      setPhase('unavailable');
      return;
    }
    if (!res.ok) {
      setError(failureMessage(res));
      setPhase('refused');
      return;
    }
    if (!Array.isArray(res.data)) {
      setError({ remedy: 'unknown', text: t('回應不是 token 清單。', 'The response is not a list of tokens.') });
      setPhase('refused');
      return;
    }
    setRecords(res.data);
    setPhase('list');
  }, [api, tenantId, handleUnauthorized]);

  // The history is best effort: any failure (no route, no store, refused,
  // a malformed answer, no answer) only marks this section unavailable. A
  // 401 here does not navigate: the list request decides that. Only the
  // latest request may write: an older answer that arrives late is dropped,
  // whether it succeeded or failed.
  const historyGen = useRef(0);
  const loadHistory = useCallback(async () => {
    const gen = ++historyGen.current;
    if (!tenantId || !api.history) { setHistoryPhase('unavailable'); return; }
    let res;
    try {
      res = await api.history(tenantId);
    } catch (_e) {
      if (gen === historyGen.current) setHistoryPhase('unavailable');
      return;
    }
    if (gen !== historyGen.current) return;
    if (!res.ok || !res.data || !Array.isArray(res.data.entries)) {
      setHistoryPhase('unavailable');
      return;
    }
    setHistoryEntries(res.data.entries.filter(isHistoryEntry));
    setHistoryPhase('list');
  }, [api, tenantId]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (phase === 'list') loadHistory(); }, [phase, loadHistory]);

  const run = async (fn) => {
    if (busy.current) return;
    busy.current = true;
    setBusyView(true);
    try {
      await fn();
    } finally {
      busy.current = false;
      setBusyView(false);
    }
  };

  const issue = () => issueWith({ description, capability });
  const rotate = (rec) => issueWith({
    description: rec.description || '',
    capability: rec.capability === 'logs' ? 'logs' : 'metrics',
    rotating: rec.token_id,
  });

  const issueWith = ({ description, capability, rotating = null }) => run(async () => {
    if (!canWrite) return; // the page may not write (capability banner)
    setError(null);
    setRevoked(null);
    setRevokeOld(null);
    if (newToken) return; // the shown token must be acknowledged first
    if ([...description].length > DESCRIPTION_MAX) {
      setError({ remedy: 'fix_request', text: t(`說明最多 ${DESCRIPTION_MAX} 個字元。`, `The description is at most ${DESCRIPTION_MAX} characters.`) });
      return;
    }
    let res;
    issuing.current = true;
    // Its answer may be the one-time token: a 401 from any other request on
    // the page must not navigate away while it is in flight.
    const releaseIssueHold = holdSignIn();
    try {
      res = await api.issue({ tenant_id: tenantId, description, capability });
    } catch (_e) {
      setError(NETWORK_ERROR());
      return;
    } finally {
      issuing.current = false;
      releaseIssueHold();
    }
    if (handleUnauthorized(res)) return;
    if (!res.ok || !res.data || typeof res.data.token !== 'string') {
      setError(res.ok
        ? { remedy: 'unknown', text: t('回應裡沒有 token。', 'The response carries no token.') }
        : failureMessage(res));
      return;
    }
    showToken({ token: res.data.token, record: res.data.record || {} });
    setRotatedFrom(rotating);
    focusNext('[data-testid="fed-new-token"]');
    if (!rotating) setDescription('');
    await load();
  });

  const revoke = (tokenId) => run(async () => {
    if (!canWrite) return; // the page may not write (capability banner)
    setError(null);
    setRevoked(null);
    let res;
    try {
      res = await api.revoke(tokenId);
    } catch (_e) {
      res = null;
    }
    // Answered: only now do the controls that asked for it go away.
    setConfirming(null);
    setRevokeOld(null);
    focusNext(rowButton('fed-revoke', tokenId));
    if (!res) {
      setError(NETWORK_ERROR());
      return;
    }
    if (handleUnauthorized(res)) return;
    if (res.status === 404) {
      setError({
        remedy: 'not_found',
        text: t('找不到這個 token，或你沒有撤銷它的權限。', 'No such token, or you may not revoke it.'),
      });
      // The list read again may not have this row.
      focusNext('#federation-tokens-title');
      await load();
      return;
    }
    if (!res.ok) {
      setError(failureMessage(res));
      return;
    }
    setRevoked(tokenId);
    focusNext('[data-testid="fed-revoked"]');
    await load();
    // Not awaited: the history is best effort and must not hold the
    // controls disabled while it answers.
    loadHistory();
  });

  return (
    <div
      style={styles.modal}
      onMouseDown={(e) => { if (e.target === e.currentTarget) requestClose(); }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="federation-tokens-title"
      data-testid="federation-tokens-modal"
    >
      <div ref={modalRef} style={styles.modalContent} tabIndex={-1}>
        <div id="federation-tokens-title" tabIndex={-1} style={styles.modalTitle}>
          {t('Federation token', 'Federation tokens')}{tenantId ? <> — <span style={monoStyle}>{tenantId}</span></> : null}
        </div>
        <p style={noteStyle}>
          {t('租戶以 federation token 拉取自己的指標（metrics）或 log（logs）。簽發、列出、撤銷都需要這個租戶的 admin 權限。',
            'A tenant pulls its own metrics or logs with a federation token. Issuing, listing and revoking need admin on this tenant.')}
        </p>

        {phase === 'ask' && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const id = tenantDraft.trim();
              if (!id) return;
              setTenantId(id);
              setPhase('loading');
              focusNext('#federation-tokens-title');
            }}
          >
            <label htmlFor="fed-tenant-id" style={styles.formLabel}>{t('租戶 ID', 'Tenant ID')}</label>
            <input
              id="fed-tenant-id"
              style={styles.inputField}
              value={tenantDraft}
              onChange={(e) => setTenantDraft(e.target.value)}
              data-testid="fed-tenant-id"
            />
            <p style={noteStyle}>
              {t('已從 conf.d 移除的租戶也可以在這裡撤銷它留下的 token（需要對它的 admin 權限）。',
                'A tenant already removed from conf.d can be opened here too, to revoke the tokens it left behind (needs admin on it).')}
            </p>
            <button type="submit" style={styles.button} data-testid="fed-tenant-open">{t('開啟', 'Open')}</button>
          </form>
        )}

        {phase === 'loading' && <p style={noteStyle}>{t('載入中…', 'Loading…')}</p>}

        {phase === 'unavailable' && (
          <p style={noteStyle} data-testid="fed-unavailable">
            {t('這個部署沒有啟用 federation token（tenant-api 未設定簽章金鑰）。',
              'Federation tokens are not enabled on this deployment (tenant-api has no signing key).')}
          </p>
        )}

        {error && (
          <p role="alert" style={errorStyle} data-testid="fed-error" data-remedy={error.remedy}>{error.text}</p>
        )}

        {newToken && (
          <div data-testid="fed-new-token" role="group" tabIndex={-1} aria-labelledby="fed-new-token-note">
            <p id="fed-new-token-note" style={noteStyle}>
              {t('這是唯一一次顯示這個 token，關閉後無法再取得，請現在複製保存。',
                'This is the only time the token is shown; it cannot be read back after you close this dialog. Copy it now.')}
            </p>
            <pre style={{ ...styles.codeBlock, ...monoStyle, whiteSpace: 'pre-wrap' }}>{newToken.token}</pre>
            <div style={styles.buttonGroup}>
              <button data-testid="fed-copy-token" style={styles.button} onClick={() => copy(newToken.token)}>
                {copied ? t('已複製', 'Copied') : t('複製 token', 'Copy token')}
              </button>
              <button
                style={{ ...styles.button, ...styles.buttonSecondary }}
                onClick={() => {
                  dropToken();
                  setConfirmClose(false);
                  // Rotation: the old token is still valid — offer to revoke it.
                  if (rotatedFrom) { setRevokeOld(rotatedFrom); setRotatedFrom(null); }
                  // Not Issue: it is enabled by this same render, and NVDA
                  // would still read it as unavailable (#4898).
                  focusNext(rotatedFrom ? '[data-testid="fed-revoke-old"]' : '#federation-tokens-title');
                }}
                data-testid="fed-token-saved"
              >
                {t('我已保存', 'I have saved it')}
              </button>
            </div>
          </div>
        )}

        {confirmClose && newToken && (
          <div role="alert" data-testid="fed-close-confirm">
            <p style={errorStyle}>
              {t('token 還在畫面上，關閉後就無法再取得。仍要關閉？', 'The token is still on screen and cannot be read back after closing. Close anyway?')}
            </p>
            <div style={styles.buttonGroup}>
              <button style={{ ...styles.button, ...styles.buttonDanger }} onClick={onClose} data-testid="fed-close-anyway">
                {t('仍要關閉', 'Close anyway')}
              </button>
              <button style={{ ...styles.button, ...styles.buttonSecondary }} onClick={() => { setConfirmClose(false); focusNext('[data-testid="fed-new-token"]'); }}>
                {t('返回', 'Back')}
              </button>
            </div>
          </div>
        )}

        {revokeOld && (
          <div role="group" tabIndex={-1} aria-labelledby="fed-revoke-old-note" data-testid="fed-revoke-old" style={{ ...noteStyle, color: 'var(--da-color-fg)' }}>
            <p id="fed-revoke-old-note" style={{ margin: '0 0 var(--da-space-2)' }}>
              {t(`新 token 已簽發。舊的 ${revokeOld} 在撤銷前仍然有效；確認使用端都換成新 token 後再撤銷。`,
                `The new token is issued. The old one, ${revokeOld}, stays valid until revoked; revoke it once every client uses the new token.`)}
            </p>
            <div style={styles.buttonGroup}>
              <button
                style={{ ...styles.button, ...styles.buttonDanger }}
                // Revoking cannot be undone: asked first, as each row's Revoke is.
                onClick={async () => {
                  const old = revokeOld;
                  const yes = await confirm({
                    tone: 'danger',
                    title: t(`撤銷舊 token ${old}？`, `Revoke the old token ${old}?`),
                    consequence: t('撤銷後無法復原：仍在使用它的端點會在約 2 分鐘內被拒。',
                      'This cannot be undone: a client still using it is refused within about 2 minutes.'),
                    confirmLabel: t('撤銷舊 token', 'Revoke the old token'),
                  });
                  if (yes) revoke(old);
                }}
                disabled={!canWrite}
                aria-disabled={busyView || undefined}
                aria-describedby={describedBy}
                data-testid="fed-revoke-old-now"
              >
                {t('撤銷舊 token', 'Revoke the old token')}
              </button>
              <button
                style={{ ...styles.button, ...styles.buttonSecondary }}
                onClick={() => { setRevokeOld(null); focusNext('[data-testid="fed-issue"]'); }}
                data-testid="fed-revoke-old-later"
              >
                {t('稍後再撤銷', 'Revoke it later')}
              </button>
            </div>
          </div>
        )}

        {revoked && (
          <p style={noteStyle} tabIndex={-1} data-testid="fed-revoked">
            {t(`已撤銷 ${revoked}；約 1–2 分鐘後 gateway 才會拒絕它。`,
              `Revoked ${revoked}; the gateway starts refusing it within about 1–2 minutes.`)}
          </p>
        )}

        {phase === 'list' && (
          <>
            {records.length === 0 ? (
              <p style={noteStyle} data-testid="fed-empty">{t('目前沒有未過期的 token。', 'No unexpired tokens.')}</p>
            ) : (
              <table style={tableStyle}>
                <thead>
                  <tr>
                    <th scope="col" style={cellStyle}>{t('Token ID', 'Token ID')}</th>
                    <th scope="col" style={cellStyle}>{t('類型', 'Type')}</th>
                    <th scope="col" style={cellStyle}>{t('說明', 'Description')}</th>
                    <th scope="col" style={cellStyle}>{t('簽發者', 'Issued by')}</th>
                    <th scope="col" style={cellStyle}>{t('到期', 'Expires')}</th>
                    <th scope="col" style={cellStyle}><span className="sr-only">{t('操作', 'Actions')}</span></th>
                  </tr>
                </thead>
                <tbody>
                  {records.map((rec) => (
                    <tr key={rec.token_id} data-testid="fed-row">
                      <td style={{ ...cellStyle, ...monoStyle }}>{rec.token_id}</td>
                      <td style={cellStyle}>{rec.capability === 'logs' ? 'logs' : 'metrics'}</td>
                      <td style={cellStyle}>{rec.description || '—'}</td>
                      <td style={cellStyle}>{rec.issued_by}</td>
                      <td style={cellStyle}>
                        {rec.expires_at}
                        {(() => {
                          const left = expiryOf(rec.issued_at, rec.expires_at, now());
                          if (!left.label) return null;
                          return left.soon
                            ? <><br /><span style={soonStyle} data-testid="fed-expiring">{left.expired ? left.label : `${t('即將到期', 'Expires soon')}: ${left.label}`}</span></>
                            : <><br /><span style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }} data-testid="fed-expiry">{left.label}</span></>;
                        })()}
                      </td>
                      <td style={cellStyle}>
                        {confirming === rec.token_id ? (
                          // Its name is the question: the focus enters it on Cancel.
                          <div key="confirm" role="group" aria-label={t(`撤銷 ${rec.token_id}？`, `Revoke ${rec.token_id}?`)}>
                            <button
                              style={{ ...styles.button, ...styles.buttonDanger }}
                              onClick={() => revoke(rec.token_id)}
                              disabled={!canWrite}
                              aria-disabled={busyView || undefined}
                              aria-describedby={describedBy}
                              data-testid="fed-revoke-confirm"
                            >
                              {t('確認撤銷', 'Confirm revoke')}
                            </button>
                            <button
                              style={{ ...styles.button, ...styles.buttonSecondary }}
                              onClick={() => { setConfirming(null); focusNext(rowButton('fed-revoke', rec.token_id)); }}
                              data-testid="fed-revoke-cancel"
                            >
                              {t('取消', 'Cancel')}
                            </button>
                          </div>
                        ) : (
                          <div key="actions">
                            <button
                              style={{ ...styles.button, ...styles.buttonSecondary }}
                              onClick={() => rotate(rec)}
                              disabled={Boolean(newToken) || !canWrite}
                              aria-disabled={busyView || undefined}
                              aria-describedby={describedBy}
                              data-testid="fed-rotate"
                              title={t('簽發同類型、同說明的新 token，再決定何時撤銷這個', 'Issue a new token of the same kind and description, then choose when to revoke this one')}
                            >
                              {t('輪替', 'Rotate')}
                            </button>
                            <button
                              style={{ ...styles.button, ...styles.buttonSecondary }}
                              onClick={() => {
                                if (busy.current) return;
                                setConfirming(rec.token_id);
                                focusNext('[data-testid="fed-revoke-cancel"]');
                              }}
                              disabled={!canWrite}
                              aria-disabled={busyView || undefined}
                              aria-describedby={describedBy}
                              data-token-id={rec.token_id}
                              data-testid="fed-revoke"
                            >
                              {t('撤銷', 'Revoke')}
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            <section data-testid="fed-ended" aria-labelledby="fed-ended-title" style={{ marginTop: 'var(--da-space-4)' }}>
              <div id="fed-ended-title" style={styles.formLabel}>{t('已結束', 'Ended')}</div>
              <p style={noteStyle} data-testid="fed-history-note">
                {t('已撤銷或已過期的 token。這份紀錄盡力保存，不保證完整：只保留一段時間與有限筆數，也可能漏記。',
                  'Revoked and expired tokens. This record is kept on a best-effort basis and is not guaranteed complete: it is kept for a limited time and count, and entries may be missing.')}
              </p>
              {historyPhase === 'loading' && <p style={noteStyle}>{t('載入中…', 'Loading…')}</p>}
              {historyPhase === 'unavailable' && (
                <p style={noteStyle} data-testid="fed-ended-unavailable">
                  {t('無法取得已結束 token 的紀錄（這個部署可能沒有啟用它）；簽發、列出與撤銷不受影響。',
                    'The record of ended tokens is not available (this deployment may not keep one); issuing, listing and revoking are unaffected.')}
                </p>
              )}
              {historyPhase === 'list' && historyEntries.length === 0 && (
                <p style={noteStyle} data-testid="fed-ended-empty">{t('紀錄裡沒有已結束的 token。', 'No ended tokens on record.')}</p>
              )}
              {historyPhase === 'list' && historyEntries.length > 0 && (
                <table style={tableStyle}>
                  <thead>
                    <tr>
                      <th scope="col" style={cellStyle}>{t('Token ID', 'Token ID')}</th>
                      <th scope="col" style={cellStyle}>{t('類型', 'Type')}</th>
                      <th scope="col" style={cellStyle}>{t('結束原因', 'Ended because')}</th>
                      <th scope="col" style={cellStyle}>{t('結束時間', 'Ended at')}</th>
                      <th scope="col" style={cellStyle}>{t('撤銷者', 'Revoked by')}</th>
                      <th scope="col" style={cellStyle}>{t('簽發者', 'Issued by')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {historyEntries.map((e) => (
                      <tr key={`${e.token_id}:${e.end_reason}`} data-testid="fed-ended-row" data-end-reason={e.end_reason}>
                        <td style={{ ...cellStyle, ...monoStyle }}>{e.token_id}</td>
                        <td style={cellStyle}>{e.capability === 'logs' ? 'logs' : 'metrics'}</td>
                        <td style={cellStyle}>{e.end_reason === 'revoked' ? t('已撤銷', 'Revoked') : t('已過期', 'Expired')}</td>
                        <td style={cellStyle}>{e.ended_at}</td>
                        <td style={cellStyle}>{e.end_reason === 'revoked' && e.revoked_by ? e.revoked_by : '—'}</td>
                        <td style={cellStyle}>{e.issued_by || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <fieldset style={{ border: 'none', padding: 0, marginTop: 'var(--da-space-4)' }}>
              <legend style={styles.formLabel}>{t('簽發新 token', 'Issue a new token')}</legend>
              <label style={{ marginRight: 'var(--da-space-3)' }}>
                <input
                  type="radio"
                  name="fed-capability"
                  checked={capability === 'metrics'}
                  onChange={() => setCapability('metrics')}
                  data-testid="fed-capability-metrics"
                />{' '}metrics
              </label>
              <label>
                <input
                  type="radio"
                  name="fed-capability"
                  checked={capability === 'logs'}
                  onChange={() => setCapability('logs')}
                  data-testid="fed-capability-logs"
                />{' '}logs
              </label>
              <div style={{ marginTop: 'var(--da-space-2)' }}>
                <label htmlFor="fed-description" style={styles.formLabel}>{t('說明（選填）', 'Description (optional)')}</label>
                <input
                  id="fed-description"
                  style={styles.inputField}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  data-testid="fed-description"
                />
              </div>
              <button
                style={{ ...styles.button, marginTop: 'var(--da-space-2)' }}
                onClick={issue}
                disabled={Boolean(newToken) || !canWrite}
                aria-disabled={busyView || undefined}
                aria-describedby={describedBy}
                data-testid="fed-issue"
              >
                {t('簽發', 'Issue')}
              </button>
            </fieldset>
          </>
        )}

        <div style={{ ...styles.buttonGroup, marginTop: 'var(--da-space-4)', justifyContent: 'flex-end' }}>
          <button style={{ ...styles.button, ...styles.buttonSecondary }} onClick={requestClose} data-testid="fed-close">
            {t('關閉', 'Close')}
          </button>
        </div>
      </div>
    </div>
  );
}

export { FederationTokensModal };
