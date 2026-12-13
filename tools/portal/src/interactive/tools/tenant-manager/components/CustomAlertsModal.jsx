import React, { useState, useEffect, useRef } from 'react';
import RecipeBuilder from '../../recipe-builder.jsx';
import { useCopyToClipboard } from '../../_common/hooks/useCopyToClipboard.js';
import { useModalFocusTrap } from '../../_common/hooks/useModalFocusTrap.js';
import { ERROR_CODES, classifyApiError, apiErrorMessage } from '../../_common/api/classify-error.js';
import { apiRequest } from '../../_common/api/api-request.js';
import { holdSignIn } from '../../_common/auth/sign-in.js';
import { useCapabilities, useConfirm } from '../../_common/shell/shell-context.js';

/* ── i18n ──────────────────────────────────────────────────────────── */
const t = window.__t || ((zh, en) => en);

/* ── CustomAlertsModal (ADR-024 §3, #741) ────────────────────────
 *
 * The live editor for a tenant's `_custom_alerts`: lists existing recipes,
 * mounts <RecipeBuilder> to add/edit, and commits the whole array via
 * PUT /api/v1/tenants/{id}/custom-alerts (S6b-2a). The frontend handles
 * ONLY JSON — the backend owns the YAML round-trip on both read + write.
 *
 * The nine external-review defenses are woven into the state machine:
 *   - Reef 4: a 400 returns Violations[] → flag the offending recipe(s).
 *   - Reef 5: edit is name-based by the ORIGINAL name (rename-safe).
 *   - Reef 6: a 409 is non-destructive — keep the user's work, offer copy.
 *   - Reef 7: a strict isSubmitting lock kills the double-submit false-409.
 *   - Reef 8: a dirty-state guard intercepts backdrop / ESC / X close.
 *   - Reef 9: a Just-In-Time fresh GET on open — never the grid's stale hash.
 *
 * #3064: tenant-api edits only an API-managed tenant (its file holds that
 * tenant alone). GET marks any other tenant `managed_by: "git"` and gives no
 * custom_alerts / source_hash, and every write answers 409
 * TENANT_GIT_MANAGED — so the editor is not opened for it, and a save that
 * meets the 409 says "change it in git" instead of "refresh and retry".
 * A GET that withholds the file (raw_yaml_withheld) has no recipes to show:
 * the editor is not opened. An API-managed tenant's GET with no source_hash
 * (a caller without write permission: custom_alerts masked) lists the
 * recipes read-only — no edit, delete, add or save (a save would only be
 * refused, and there is no base_hash to send).
 *
 * #3202: a refused save is read by its code's remedy (the generated
 * tenant-api contract, _common/api/classify-error.js), not by its status.
 * Only code CONFLICT WITH a current_source_hash is the
 * Reef 6 base_hash race; a fix-in-git 409 (TENANT_DECLARED_ELSEWHERE,
 * TENANT_TREE_UNREADABLE, TENANT_FILE_AMBIGUOUS, ...) says so and offers no
 * retry, and a missing or unknown code gets a generic message.
 * ─────────────────────────────────────────────────────────────────── */

// No answer at all (network) is thrown: the callers' catch shows it.
function answered(r) {
  if (!r.ok && r.reason !== 'http') throw new Error(r.message || r.reason);
  return r;
}

function defaultFetchTenant(tenantId) {
  return apiRequest(`/api/v1/tenants/${encodeURIComponent(tenantId)}`).then(answered)
    .then((r) => { if (!r.ok) throw new Error(`load failed: HTTP ${r.status}`); return r.data; });
}

// #4800: the base hash is the required X-DA-Base-Hash header, not a body field.
function defaultSaveCustomAlerts(tenantId, payload, baseHash) {
  return apiRequest(`/api/v1/tenants/${encodeURIComponent(tenantId)}/custom-alerts`, {
    method: 'PUT',
    headers: { 'X-DA-Base-Hash': baseHash },
    body: payload,
  }).then(answered).then((r) => ({
    // Read by status: a committed STATE_RELOAD_FAILED is shown by its code.
    ok: r.status >= 200 && r.status < 300,
    status: r.status,
    data: r.data || {},
    retryAfter: r.retryAfterS == null ? null : String(r.retryAfterS),
  }));
}

function summarizeRecipe(rec) {
  const parts = [rec.recipe, rec.metric];
  if (rec.denominator_metric) parts.push(`/ ${rec.denominator_metric}`);
  if (rec.capacity_metric) parts.push(`/ ${rec.capacity_metric}`);
  if (rec.threshold) parts.push(`(${rec.threshold})`);
  return parts.filter(Boolean).join(' ');
}

function CustomAlertsModal(props) {
  const {
    tenantId,
    onClose,
    fetchTenant = defaultFetchTenant,
    fetchMetrics, // passed through to RecipeBuilder (defaults inside it)
    saveCustomAlerts = defaultSaveCustomAlerts,
  } = props || {};

  const { copy } = useCopyToClipboard();
  const [phase, setPhase] = useState('loading'); // loading | list | form | error | unloadable | gitManaged | readOnly
  const [recipes, setRecipes] = useState([]);
  const [baseHash, setBaseHash] = useState('');
  const [originalJSON, setOriginalJSON] = useState('[]');
  const [editing, setEditing] = useState(null); // the recipe being edited (null = add)
  const [isSubmitting, setIsSubmitting] = useState(false); // Reef 7
  const [violations, setViolations] = useState([]); // Reef 4
  const [conflict, setConflict] = useState(null); // Reef 6
  // #2406: the tenant file cannot be loaded as a tenant config (#2373).
  // configError comes from GET's `config_error`; notLoadable from a save
  // answered 409 TENANT_CONFIG_NOT_LOADABLE. Neither is a base_hash race, so
  // neither may be shown as the Reef 6 "refresh and retry" conflict — a
  // refresh re-reads the same unloadable file and the retry 409s again.
  const [configError, setConfigError] = useState('');
  const [notLoadable, setNotLoadable] = useState(null);
  // #3064: the reason code from GET's git_managed_reason, or a save answered
  // 409 TENANT_GIT_MANAGED ({ error, reason }).
  const [gitReason, setGitReason] = useState('');
  const [gitManagedSave, setGitManagedSave] = useState(null);
  // #1535: a save answered 409 TENANT_FILE_DIRTY ({ error }) — the tenant
  // file has uncommitted changes in the server's repository.
  const [fileDirtySave, setFileDirtySave] = useState(null);
  // #3202: any other refused save ({ remedy, message }) — the message is the
  // remedy's text from the shared table (plus the backend's), never the
  // Reef 6 "refresh and retry" unless the remedy is refresh_retry.
  const [saveError, setSaveError] = useState(null);
  // #3064: an API-managed tenant read without source_hash (no write
  // permission): the list is shown, nothing in it can be changed.
  const [readOnlyList, setReadOnlyList] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [notice, setNotice] = useState('');
  const [collision, setCollision] = useState('');
  // #1231: non-blocking advisories from a SUCCESSFUL save (deprecated
  // threshold-key alias notices). Rendered as an info/warning block, never
  // error-red — the write went through; these are migration reminders.
  const [warnings, setWarnings] = useState([]);
  const liveRef = useRef(true);

  const isDirty = JSON.stringify(recipes) !== originalJSON || phase === 'form';
  // Unsaved edits live only on this page: while there are any, a 401 from
  // any request (its own save, the page's background polls) must not send
  // the browser to sign in and lose them (apiFetch honours the hold). Let go
  // once saved, discarded or closed.
  useEffect(() => (isDirty ? holdSignIn() : undefined), [isDirty]);

  // Reef 9: Just-In-Time fresh load on open — the base_hash MUST be fresh at
  // the edit start, never the tenant grid's page-load-cached hash.
  useEffect(() => {
    liveRef.current = true;
    fetchTenant(tenantId)
      .then((d) => {
        if (!liveRef.current) return;
        // #3064: a git-managed tenant is edited in git; GET gives no
        // custom_alerts or source_hash for it, so there is nothing to edit.
        if (d && d.managed_by === 'git') {
          setGitReason(String(d.git_managed_reason || ''));
          setPhase('gitManaged');
          return;
        }
        // #2406: GET answers an unloadable file WITHOUT custom_alerts (absent,
        // not empty). Reading that as [] would offer an empty editor whose
        // save the backend refuses — so don't open the editor at all.
        if (d && d.config_error) {
          setConfigError(String(d.config_error));
          setPhase('unloadable');
          return;
        }
        // #3064: withheld (the file cannot be masked with certainty): GET
        // gives custom_alerts [] that is not the tenant's list — show none.
        if (d && d.raw_yaml_withheld === true) {
          setPhase('readOnly');
          return;
        }
        const list = Array.isArray(d.custom_alerts) ? d.custom_alerts : [];
        // No source_hash: the caller may read, not write, the tenant — the
        // (masked) list is shown read-only; a save could only be refused.
        setReadOnlyList(!(d && d.source_hash));
        setRecipes(list);
        setBaseHash(d.source_hash || '');
        setOriginalJSON(JSON.stringify(list));
        setPhase('list');
      })
      .catch((e) => { if (liveRef.current) { setLoadError(String((e && e.message) || e)); setPhase('error'); } });
    return () => { liveRef.current = false; };
  }, [tenantId, fetchTenant]);

  // Reef 8: guard any close while there are unsaved changes.
  const confirm = useConfirm();
  // The page's banner says whether writing is on (live) or why it is off;
  // Save follows it, even when this tenant's GET would allow a write.
  const { canWrite: pageWrites, describedBy } = useCapabilities();
  async function requestClose() {
    if (isDirty && !(await confirm({
      tone: 'danger',
      title: t('放棄未儲存的變更？', 'Discard unsaved changes?'),
      consequence: t('這次對自訂告警的修改還沒送出，關閉後會遺失；tenant-api 上的告警維持原樣。',
        'Your changes to the custom alerts have not been sent and are lost on close; the alerts in tenant-api stay as they are.'),
      confirmLabel: t('放棄變更', 'Discard changes'),
      cancelLabel: t('繼續編輯', 'Keep editing'),
    }))) {
      return;
    }
    onClose();
  }

  // Modal focus trap + Esc + auto-focus via the shared _common hook
  // (replaces a hand-rolled Escape-only window listener). The hook owns
  // modalRef, auto-focuses the modal on open, and traps Tab within it —
  // the two a11y behaviors the hand-rolled version lacked. Its Esc path
  // invokes the second arg, which we route through a ref so it always
  // calls the LATEST requestClose and preserves the Reef 8 unsaved-changes
  // confirm: the hook re-subscribes only when its first arg changes, and
  // we pass a constant (the modal is always "open" while mounted), so a
  // direct `requestClose` would freeze at mount (isDirty=false) and
  // silently skip the guard. The ref sidesteps that stale closure.
  const requestCloseRef = useRef(requestClose);
  useEffect(() => { requestCloseRef.current = requestClose; });
  const modalRef = useModalFocusTrap(true, () => requestCloseRef.current());

  // Reef 5: name-based mutation by ORIGINAL name (rename-safe).
  function handleRecipeSubmit(recipe, originalName) {
    setCollision('');
    if (originalName) {
      // edit: a rename must not collide with a DIFFERENT existing recipe
      if (recipe.name !== originalName && recipes.some((r) => r.name === recipe.name)) {
        setCollision(t(`已有名為 ${recipe.name} 的 recipe`, `a recipe named ${recipe.name} already exists`));
        return;
      }
      setRecipes((prev) => prev.map((r) => (r.name === originalName ? recipe : r)));
    } else {
      if (recipes.some((r) => r.name === recipe.name)) {
        setCollision(t(`已有名為 ${recipe.name} 的 recipe`, `a recipe named ${recipe.name} already exists`));
        return;
      }
      setRecipes((prev) => [...prev, recipe]);
    }
    setEditing(null);
    setPhase('list');
    setViolations([]);
  }

  function deleteRecipe(name) {
    setRecipes((prev) => prev.filter((r) => r.name !== name));
  }

  function save() {
    if (isSubmitting || !pageWrites) return; // Reef 7: ignore re-entrant clicks
    setIsSubmitting(true);
    setNotice('');
    setViolations([]);
    setConflict(null);
    setNotLoadable(null);
    setGitManagedSave(null);
    setFileDirtySave(null);
    setSaveError(null);
    setWarnings([]);
    saveCustomAlerts(tenantId, { custom_alerts: recipes }, baseHash)
      .then((res) => {
        if (!liveRef.current) return;
        setIsSubmitting(false);
        if (res.ok) {
          setBaseHash((res.data && res.data.source_hash) || baseHash);
          setOriginalJSON(JSON.stringify(recipes));
          setNotice(t('已儲存。', 'Saved.'));
          // #1231: surface the API's non-blocking advisories verbatim
          // (pass-through — the message text is owned by the backend).
          setWarnings(Array.isArray(res.data && res.data.warnings) ? res.data.warnings : []);
          return;
        }
        if (res.status === 401) {
          // The session expired; the hold above kept the page here, so the
          // edits are still on screen.
          setSaveError({
            remedy: 'permission',
            message: t('登入已過期。未儲存的變更仍在畫面上：先記下內容，再重新整理頁面登入。',
              'Your session has expired. Your unsaved changes are still on screen: note them down, then reload the page to sign in.'),
            detail: 'HTTP 401',
          });
          return;
        }
        const data = (res.data && typeof res.data === 'object') ? res.data : {};
        const classified = classifyApiError(res.status, data, { retryAfter: res.retryAfter });
        if (classified.code === ERROR_CODES.TENANT_GIT_MANAGED) {
          // #3064: the file became git-managed (e.g. shared with another
          // tenant) — not a concurrent edit: a retry cannot succeed. Keep
          // the user's work, like Reef 6.
          setGitManagedSave({ error: data.error || '', reason: data.git_managed_reason || '' });
          return;
        }
        if (classified.code === ERROR_CODES.TENANT_FILE_DIRTY) {
          // #1535: the tenant file was changed in the repository outside
          // tenant-api and not committed — not a concurrent edit: a refresh
          // and retry fails the same way until someone commits or discards
          // it. Show the backend's text; keep the user's work, like Reef 6.
          setFileDirtySave({ error: data.error || '' });
          return;
        }
        if (classified.code === ERROR_CODES.TENANT_CONFIG_NOT_LOADABLE) {
          // #2406: the tenant file itself is broken — not a concurrent edit.
          // Show the backend's reason (it owns the repair wording); keep the
          // user's work, like Reef 6.
          setNotLoadable({ error: data.error || '', configError: data.config_error || '' });
          return;
        }
        if (classified.code === ERROR_CODES.CONFLICT && data.current_source_hash) {
          // Reef 6: NON-DESTRUCTIVE — keep the user's work, don't reload.
          // Only a CONFLICT that names the current hash is the base_hash
          // race — matched by code, not by remedy, so a future code that
          // also says refresh_retry does not open this box.
          setConflict({ currentHash: data.current_source_hash });
          return;
        }
        if (res.status === 400) {
          setViolations(data.violations || [{ reason: data.error || 'invalid' }]);
          return;
        }
        // #3202: everything else — fix-in-git 409s, unknown codes, 5xx —
        // gets its remedy's message; the user's work is kept.
        setSaveError({
          remedy: classified.remedy,
          message: apiErrorMessage(classified, data.error),
          detail: `HTTP ${res.status}` + (classified.code ? ` · ${classified.code}` : ''),
        });
      })
      .catch((e) => { if (liveRef.current) { setIsSubmitting(false); setNotice(t('網路錯誤', 'network error') + ': ' + e); } });
  }

  // Reef 4: anchor each violation to a recipe by its ARRAY INDEX, not by
  // text-matching the name. The backend's ValidateTenantCustomAlerts emits
  // every violation prefixed `_custom_alerts[N] ...`, and N is the position in
  // the exact array we PUT (range-index aligned, disabled entries keep their
  // slot) — a bulletproof contract. Name-scraping the reason is fundamentally
  // ambiguous: a reason legitimately contains words like "metric"/"bad", so a
  // recipe innocently named "metric" would false-flag, and there is no text
  // rule that disambiguates. Index mapping sidesteps all of that.
  const violatedIdx = new Set();
  for (const v of violations) {
    const m = /_custom_alerts\[(\d+)\]/.exec((v && v.reason) || '');
    if (m) violatedIdx.add(Number(m[1]));
  }

  const card = 'p-4 rounded-lg bg-[color:var(--da-color-surface)] border border-[color:var(--da-color-surface-border)]';
  const btn = 'px-3 py-1.5 text-sm rounded-md border border-[color:var(--da-color-surface-border)]';
  const btnPrimary = 'px-4 py-2 text-sm font-medium rounded-md bg-[color:var(--da-color-accent)] text-[color:var(--da-color-surface)] disabled:opacity-50';

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-auto bg-[color:rgba(0,0,0,0.4)] p-6"
      data-testid="custom-alerts-modal"
      onMouseDown={(e) => { if (e.target === e.currentTarget) requestClose(); }} /* Reef 8 backdrop */
    >
      <div
        className="w-full max-w-2xl mt-8"
        ref={modalRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="custom-alerts-title"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className={card}>
          <div className="flex items-center justify-between mb-3">
            <h2 id="custom-alerts-title" className="text-lg font-semibold">
              {t('自訂告警', 'Custom Alerts')} — <span className="font-mono">{tenantId}</span>
            </h2>
            <button type="button" className={btn} data-testid="close" onClick={requestClose}>✕</button>
          </div>

          {phase === 'loading' && (
            <p className="text-sm text-[color:var(--da-color-muted)]" data-testid="loading">{t('載入中…', 'Loading…')}</p>
          )}
          {phase === 'error' && (
            <p className="text-sm pl-2 border-l-2 border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]" data-testid="load-error">
              {t('載入失敗：', 'Load failed: ')}{loadError}
            </p>
          )}

          {phase === 'unloadable' && (
            <div className="p-3 rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]" data-testid="config-not-loadable">
              <p className="text-sm font-semibold">
                {t('此租戶的設定檔無法載入為租戶設定', 'This tenant\'s config file cannot be loaded as a tenant config')}
                {' '}(<span className="font-mono">config_error: {configError}</span>)
              </p>
              <p className="text-sm mt-1">
                {t('threshold-exporter 會整份略過這個檔案，所以這裡讀不到它的自訂告警，也不開放編輯（寫入會被後端拒絕）。請先修復租戶設定檔本身。',
                  'threshold-exporter skips this file whole, so its custom alerts cannot be read here and editing is disabled (the backend refuses the write). Repair the tenant file itself first.')}
              </p>
            </div>
          )}

          {phase === 'gitManaged' && (
            <div className="p-3 rounded-md border-l-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]" data-testid="git-managed">
              <p className="text-sm font-semibold">
                {t('此租戶由 git 管理', 'This tenant is managed in git')}
                {gitReason && <>{' '}(<span className="font-mono">{gitReason}</span>)</>}
              </p>
              <p className="text-sm mt-1">
                {t('它的設定檔不是 tenant-api 能管理的形狀（例如與其他租戶共用、檔名與租戶不符、含多份 document 或頂層 YAML anchor／alias），tenant-api 不提供原文，也不接受從這裡寫入。請直接在 git 修改設定檔。',
                  'Its config file is not in a shape tenant-api manages (for example shared with other tenants, named differently from the tenant, several documents, or top-level YAML anchors/aliases), so tenant-api neither shows nor writes it. Edit the config file in git.')}
              </p>
            </div>
          )}

          {phase === 'readOnly' && (
            <div className="p-3 rounded-md border-l-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]" data-testid="read-only">
              <p className="text-sm">
                {t('這個租戶的設定檔無法安全地遮罩顯示，所以不顯示 recipe，也不開放編輯。',
                  'This tenant\'s config file cannot be masked safely, so its recipes are not shown and editing is disabled.')}
              </p>
            </div>
          )}

          {gitManagedSave && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]" data-testid="git-managed-save">
              <p className="text-sm font-semibold">
                {t('寫入被拒：此租戶由 git 管理，重整重試不會成功。你的編輯已保留，請到 git 修改。',
                  'Write refused: this tenant is managed in git, so refreshing and retrying will not help. Your edits are kept; make the change in git.')}
              </p>
              <p className="text-xs mt-1">{gitManagedSave.error || gitManagedSave.reason}</p>
              <button type="button" className={btn + ' mt-2'} data-testid="copy-backup"
                onClick={() => copy(JSON.stringify(recipes, null, 2))}>
                {t('複製目前 recipe 備份', 'Copy current recipes')}
              </button>
            </div>
          )}

          {fileDirtySave && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]" data-testid="file-dirty-save">
              <p className="text-sm font-semibold">
                {t('寫入被拒：此租戶的設定檔在伺服器的 repo 裡有未 commit 的修改，重整重試不會成功。你的編輯已保留，請先請管理者 commit 或捨棄那份修改。',
                  'Write refused: this tenant\'s config file has uncommitted changes in the server\'s repository, so refreshing and retrying will not help. Your edits are kept; ask an operator to commit or discard those changes first.')}
              </p>
              <p className="text-xs mt-1">{fileDirtySave.error}</p>
              <button type="button" className={btn + ' mt-2'} data-testid="copy-backup"
                onClick={() => copy(JSON.stringify(recipes, null, 2))}>
                {t('複製目前 recipe 備份', 'Copy current recipes')}
              </button>
            </div>
          )}

          {notLoadable && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]" data-testid="not-loadable">
              <p className="text-sm font-semibold">
                {t('寫入被拒：此租戶的設定檔無法載入為租戶設定，重整重試不會成功。你的編輯已保留。',
                  'Write refused: this tenant\'s config file cannot be loaded as a tenant config, so refreshing and retrying will not help. Your edits are kept.')}
              </p>
              <p className="text-xs mt-1">{notLoadable.error || ('config_error: ' + notLoadable.configError)}</p>
              <button type="button" className={btn + ' mt-2'} data-testid="copy-backup"
                onClick={() => copy(JSON.stringify(recipes, null, 2))}>
                {t('複製目前 recipe 備份', 'Copy current recipes')}
              </button>
            </div>
          )}

          {saveError && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]" data-testid="save-error" data-remedy={saveError.remedy}>
              <p className="text-sm">{saveError.message}</p>
              <p className="text-sm mt-1">{t('你的編輯已保留。', 'Your edits are kept.')}</p>
              <p className="text-xs mt-1 font-mono">{saveError.detail}</p>
              <button type="button" className={btn + ' mt-2'} data-testid="copy-backup"
                onClick={() => copy(JSON.stringify(recipes, null, 2))}>
                {t('複製目前 recipe 備份', 'Copy current recipes')}
              </button>
            </div>
          )}

          {conflict && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]" data-testid="conflict">
              <p className="text-sm">
                {t('遠端設定已被其他人更新。你的編輯已保留 —— 請先複製備份，再重整頁面重試。',
                  'The remote config was updated by someone else. Your edits are kept — copy a backup, then refresh and retry.')}
              </p>
              <button type="button" className={btn + ' mt-2'} data-testid="copy-backup"
                onClick={() => copy(JSON.stringify(recipes, null, 2))}>
                {t('複製目前 recipe 備份', 'Copy current recipes')}
              </button>
            </div>
          )}
          {notice && <p className="mb-3 text-sm pl-2 border-l-2 border-[color:var(--da-color-success)] text-[color:var(--da-color-success)]" data-testid="notice">{notice}</p>}
          {warnings.length > 0 && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-warning)] bg-[color:var(--da-color-warning-soft)]" data-testid="deprecation-warnings">
              <p className="text-sm font-semibold">
                {t('已儲存；後端提醒以下設定建議更新：', 'Saved. The backend flagged these advisories:')}
              </p>
              <ul className="text-xs mt-1 list-disc pl-5">
                {warnings.map((w, i) => <li key={i}>{w}</li>)}
              </ul>
            </div>
          )}
          {violations.length > 0 && (
            <div className="mb-3 p-3 rounded-md border-l-2 border-[color:var(--da-color-error)] bg-[color:var(--da-color-error-soft)]" data-testid="violations">
              <p className="text-sm font-semibold">
                {t('寫入被擋（可能含既有的無效 recipe）：', 'Write blocked (may include a pre-existing invalid recipe):')}
              </p>
              <ul className="text-xs mt-1 list-disc pl-5">
                {violations.map((v, i) => <li key={i}>{v.reason || JSON.stringify(v)}</li>)}
              </ul>
            </div>
          )}

          {phase === 'list' && (
            <div data-testid="recipe-list">
              {readOnlyList && (
                <p className="mb-3 text-sm pl-2 border-l-2 border-[color:var(--da-color-warning)]" data-testid="read-only-list">
                  {t('你沒有這個租戶的寫入權限：只能檢視（憑證已遮罩），不開放編輯。',
                    'You lack write permission on this tenant: view only (credentials masked), editing is disabled.')}
                </p>
              )}
              {recipes.length === 0 && (
                <p className="text-sm text-[color:var(--da-color-muted)] mb-3">{t('尚無自訂告警。', 'No custom alerts yet.')}</p>
              )}
              {recipes.map((r, idx) => (
                <div key={r.name} className={'mb-2 flex items-center justify-between ' + card
                  + (violatedIdx.has(idx) ? ' border-[color:var(--da-color-error)]' : '')}
                  data-testid={`recipe-${r.name}`}>
                  <div>
                    <div className="text-sm font-medium">{r.name}
                      {violatedIdx.has(idx) && <span className="ml-2 text-xs px-1 rounded border border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]">{t('無效', 'invalid')}</span>}
                    </div>
                    <div className="text-xs text-[color:var(--da-color-muted)]">{summarizeRecipe(r)}</div>
                  </div>
                  {!readOnlyList && <div className="flex gap-2">
                    <button type="button" className={btn} data-testid={`edit-${r.name}`}
                      onClick={() => { setEditing(r); setPhase('form'); setCollision(''); }}>{t('編輯', 'Edit')}</button>
                    <button type="button" className={btn} data-testid={`delete-${r.name}`}
                      onClick={() => deleteRecipe(r.name)}>{t('刪除', 'Delete')}</button>
                  </div>}
                </div>
              ))}
              {!readOnlyList && <div className="flex gap-2 mt-4">
                <button type="button" className={btn} data-testid="add"
                  onClick={() => { setEditing(null); setPhase('form'); setCollision(''); }}>
                  + {t('新增 recipe', 'Add recipe')}
                </button>
                <button type="button" className={btnPrimary} data-testid="save" disabled={isSubmitting || !pageWrites}
                  aria-describedby={describedBy} onClick={save}>
                  {isSubmitting ? t('儲存中…', 'Saving…') : t('儲存並提交', 'Save & commit')}
                </button>
              </div>}
            </div>
          )}

          {phase === 'form' && (
            <div data-testid="recipe-form">
              {collision && (
                <p className="mb-2 text-sm pl-2 border-l-2 border-[color:var(--da-color-error)] text-[color:var(--da-color-error-text)]" data-testid="collision">{collision}</p>
              )}
              <RecipeBuilder tenantId={tenantId} fetchMetrics={fetchMetrics}
                onSubmit={handleRecipeSubmit} initialValue={editing} />
              <button type="button" className={btn + ' mt-3'} data-testid="form-cancel"
                onClick={() => { setEditing(null); setPhase('list'); setCollision(''); }}>
                {t('取消', 'Cancel')}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export { CustomAlertsModal };
