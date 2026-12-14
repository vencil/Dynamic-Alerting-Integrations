---
title: "Tenant Manager — SavedViewsPanel"
purpose: |
  The saved views of tenant-api's /api/v1/views (named filter sets):
    - a dropdown that applies one; the view applied is named beside it,
      marked when the filters have since changed;
    - `?view=<id>` in the page URL applies that view once the list has
      loaded, and stays in the URL while the filters still match it (a
      reload or a shared link shows the same view);
    - save the current filters as a view (a view id already listed asks
      before it is overwritten), rename the applied view, delete a view
      (pick it, then press Delete: picking alone deletes nothing, so the
      arrow keys can move through the list; asks first; Undo puts it back
      with the same id, label, description and filters);
    - while a write is in flight every control is locked (no second save
      or delete over the first).
  Hidden when /api/v1/views is unreachable (demo mode) or refuses the
  caller (403: org-scoped rule, #3160). Write controls only with canWrite.

  A view stores filter criteria (`filters: map[string]string`), never a
  list of tenants. No per-view permissions: tenant-api has none.

  Props:
    - currentFilters: the page's view filters (useTenantFilters'
      viewFilters) — what "Save current" stores and what the applied view
      is compared with
    - onApplyView(filters): apply a view's filters
    - canWrite: writes allowed (live data, write permission)
    - savedViews: useSavedViews' return
    - onNotice(message): optional; a view named by ?view= that does not
      exist is reported here
---

import { styles } from '../styles.js';

import { useState, useMemo, useEffect, useRef, useCallback } from "react";
import { useModalFocusTrap } from "../../_common/hooks/useModalFocusTrap.js";
import { useConfirm, useUndoToast } from "../../_common/shell/shell-context.js";
const t = window.__t || ((zh, en) => en);

const VIEW_PARAM = 'view';

/**
 * Build a `View.filters` object from the orchestrator's filter state,
 * dropping empty-string entries so only set filters round-trip to
 * `_views.yaml`. Backend `validateFilters` rejects empty values.
 */
function filtersToViewMap(state) {
  const out = {};
  if (state.q && state.q.trim()) out.q = state.q.trim();
  if (state.environment) out.environment = state.environment;
  if (state.tier) out.tier = state.tier;
  if (state.operational_mode) out.operational_mode = state.operational_mode;
  if (state.domain) out.domain = state.domain;
  if (state.expected_exporters) out.expected_exporters = state.expected_exporters;
  return out;
}

/**
 * The filters to apply for a stored view. A view saved by v2.9 carries
 * `db_type`, which no filter reads any more (#4097): applied as stored, that
 * filter was dropped and the view listed every tenant. Its value is one
 * exporter kind — the same strings `expected_exporters` filters on — so it
 * is applied as that filter unless the view already has one. Read side
 * only: `db_type` is never passed on, and `filtersToViewMap` never writes it.
 */
function viewFiltersToApply(filters) {
  const { db_type: legacyKind, ...rest } = filters || {};
  if (legacyKind && !rest.expected_exporters) rest.expected_exporters = legacyKind;
  return rest;
}

function sameFilters(a, b) {
  const ka = Object.keys(a).sort();
  const kb = Object.keys(b).sort();
  return ka.length === kb.length && ka.every((k, i) => k === kb[i] && a[k] === b[k]);
}

function readViewParam() {
  try {
    return new URLSearchParams(window.location.search).get(VIEW_PARAM) || '';
  } catch (_e) {
    return '';
  }
}

// Only the `view` parameter: the filter parameters are useTenantFilters'.
function writeViewParam(id) {
  const params = new URLSearchParams(window.location.search);
  if ((params.get(VIEW_PARAM) || '') === (id || '')) return;
  if (id) params.set(VIEW_PARAM, id);
  else params.delete(VIEW_PARAM);
  const qs = params.toString();
  window.history.replaceState(window.history.state, '', window.location.pathname + (qs ? '?' + qs : '') + window.location.hash);
}

const fieldLabel = {
  display: 'block',
  fontSize: 'var(--da-font-size-xs)',
  color: 'var(--da-color-muted)',
  marginBottom: 'var(--da-space-1)',
};
const fieldInput = {
  width: '100%',
  padding: 'var(--da-space-2)',
  border: '1px solid var(--da-color-surface-border)',
  borderRadius: 'var(--da-radius-sm)',
  fontSize: 'var(--da-font-size-sm)',
};
const activeChip = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 'var(--da-space-1)',
  padding: 'var(--da-space-1) var(--da-space-2)',
  borderRadius: 'var(--da-radius-md)',
  border: '1px solid var(--da-color-accent)',
  backgroundColor: 'var(--da-color-info-soft)',
  color: 'var(--da-color-fg)',
  fontSize: 'var(--da-font-size-xs-sm)',
};

function SavedViewsPanel({ currentFilters, onApplyView, canWrite, savedViews, onNotice }) {
  const { views, loading, reachable, save, remove } = savedViews;
  const confirm = useConfirm();
  const showUndo = useUndoToast();
  // 'save' | 'rename' | null
  const [dialog, setDialog] = useState(null);
  const [newId, setNewId] = useState('');
  const [newLabel, setNewLabel] = useState('');
  const [newDescription, setNewDescription] = useState('');
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  // The view picked for deletion. Picking only selects it: the Delete
  // button starts the deletion, so moving through the list with the arrow
  // keys (which fires change on every step) deletes nothing (#4828).
  const [deleteId, setDeleteId] = useState('');
  // The view last applied (by the dropdown or ?view=).
  const [activeId, setActiveId] = useState(readViewParam);
  // ?view= applies once, after the first list arrives.
  const deepLink = useRef(readViewParam());
  // Focus moves in on open, Tab stays inside, Esc closes, focus returns to
  // the opener. Called before the early return below (hook count).
  const dialogRef = useModalFocusTrap(dialog, setDialog);

  // Sorted by view id for stable rendering. The id is the view's own
  // `id` field — never a position in the list (#3231).
  const sortedViews = useMemo(() => [...views].sort((a, b) => a.id.localeCompare(b.id)), [views]);
  const activeView = activeId ? sortedViews.find((v) => v.id === activeId) || null : null;
  const modified = Boolean(activeView)
    && !sameFilters(filtersToViewMap(currentFilters || {}), filtersToViewMap(viewFiltersToApply(activeView.filters)));

  const applyView = useCallback((view) => {
    onApplyView(viewFiltersToApply(view.filters));
    setActiveId(view.id);
  }, [onApplyView]);

  useEffect(() => {
    const id = deepLink.current;
    if (!id || loading || !reachable) return;
    deepLink.current = '';
    const view = sortedViews.find((v) => v.id === id);
    if (view) {
      applyView(view);
    } else {
      setActiveId('');
      writeViewParam('');
      if (onNotice) {
        onNotice(t(`找不到連結裡的已存視圖「${id}」（可能已被刪除）；顯示的是目前的篩選條件。`,
          `The saved view "${id}" in the link was not found (it may have been deleted); the current filters are shown.`));
      }
    }
  }, [loading, reachable, sortedViews, applyView, onNotice]);

  // The URL names the view while the filters are still that view's; a
  // pending ?view= is left alone until the list has loaded.
  useEffect(() => {
    if (deepLink.current) return;
    writeViewParam(activeView && !modified ? activeView.id : '');
  }, [activeView, modified]);

  // One write at a time: the lock is a ref (a second click in the same tick
  // sees it) and state (the controls render disabled).
  const locked = async (fn) => {
    if (busyRef.current) return undefined;
    busyRef.current = true;
    setBusy(true);
    try {
      return await fn();
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  // S#94 LL §12a discipline: hide the entire panel when the backend
  // isn't reachable (e.g. docs-site demo mode).
  if (!reachable) return null;

  const openSave = () => {
    setNewId('');
    setNewLabel('');
    setNewDescription('');
    setDialog('save');
  };
  const openRename = () => {
    if (!activeView) return;
    setNewLabel(activeView.label || '');
    setDialog('rename');
  };

  // The confirmation is asked before the lock: "Working…" is shown only
  // while tenant-api is being asked, and the dialog is modal anyway.
  const handleSaveSubmit = async () => {
    if (busyRef.current) return;
    const existing = sortedViews.find((v) => v.id === newId);
    if (existing) {
      const ok = await confirm({
        tone: 'danger',
        title: t(`覆寫視圖「${existing.label || existing.id}」？`, `Overwrite view "${existing.label || existing.id}"?`),
        body: t(`已有 ID 為 ${existing.id} 的視圖。`, `A view with the id ${existing.id} already exists.`),
        consequence: t('它的名稱、描述與篩選條件會被這次的取代，立即對所有能讀取已存視圖的人生效；舊的內容不會保留。',
          'Its label, description and filters are replaced by these, at once, for everyone who can read saved views; the old content is not kept.'),
        confirmLabel: t('覆寫視圖', 'Overwrite view'),
      });
      if (!ok) return;
    }
    await locked(async () => {
      const ok = await save(newId, newLabel, newDescription, filtersToViewMap(currentFilters));
      if (ok) {
        setDialog(null);
        setActiveId(newId);
      }
    });
  };

  const handleRenameSubmit = () => locked(async () => {
    if (!activeView) return;
    const ok = await save(activeView.id, newLabel, activeView.description || '', activeView.filters || {});
    if (ok) setDialog(null);
  });

  const handleDelete = async (id) => {
    const view = sortedViews.find((v) => v.id === id);
    if (!view || busyRef.current) return;
    const label = view.label || view.id;
    const ok = await confirm({
      tone: 'danger',
      title: t(`刪除視圖「${label}」？`, `Delete view "${label}"?`),
      body: t(`視圖 ID：${view.id}。只刪除這組已存的篩選條件，租戶不受影響。`,
        `View id: ${view.id}. Only this saved set of filters is deleted; no tenant is touched.`),
      consequence: t('立即從 tenant-api 移除，所有人都看不到它，連到它的 ?view= 連結也會失效。刪除後 10 秒內可以復原。',
        'It is removed from tenant-api at once, for everyone, and links to it with ?view= stop working. You can undo for 10 seconds.'),
      confirmLabel: t('刪除視圖', 'Delete view'),
    });
    if (!ok) return;
    if (!(await locked(() => remove(view.id)))) return;
    setDeleteId('');
    if (activeId === view.id) setActiveId('');
    showUndo({
      message: t(`已刪除視圖「${label}」。`, `View "${label}" deleted.`),
      undoneMessage: t(`已重建視圖「${label}」。`, `View "${label}" restored.`),
      failedMessage: t(`無法重建視圖「${label}」，刪除仍然有效；可以重新套用相同篩選後再存一次。`,
        `View "${label}" could not be restored, so it stays deleted; apply the same filters and save it again.`),
      // Through the same lock as every other write here: while one is in
      // flight Undo does not race it (it reports that it did not restore).
      onUndo: async () => ({
        ok: Boolean(await locked(() => save(view.id, view.label || view.id, view.description || '', view.filters || {}))),
      }),
    });
  };

  const dialogTitleId = 'saved-views-save-modal-title';
  const deleteTarget = sortedViews.some((v) => v.id === deleteId);
  // The view the Delete button would remove, for its accessible name (#4828):
  // a bare "Delete" does not say what a screen-reader user is about to delete.
  const deleteView = deleteTarget ? sortedViews.find((v) => v.id === deleteId) : null;
  const deleteName = deleteView ? (deleteView.label || deleteView.id) : '';
  const canSubmit = dialog === 'rename' ? Boolean(newLabel) && !busy : Boolean(newId && newLabel) && !busy;

  return (
    <div
      data-testid="saved-views-panel"
      aria-busy={busy || undefined}
      style={{
        display: 'flex',
        gap: 'var(--da-space-2)',
        alignItems: 'center',
        flexWrap: 'wrap',
        marginBottom: 'var(--da-space-3)',
      }}
    >
      <span style={{ fontSize: 'var(--da-font-size-sm)', color: 'var(--da-color-muted)' }}>
        {t('已存視圖', 'Saved Views')}:
      </span>

      {loading && (
        <span
          data-testid="saved-views-loading"
          style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }}
        >
          {t('載入中…', 'Loading…')}
        </span>
      )}

      {!loading && sortedViews.length === 0 && (
        <span
          data-testid="saved-views-empty"
          style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)', fontStyle: 'italic' }}
        >
          {t('尚無已存視圖', 'No saved views yet')}
        </span>
      )}

      {!loading && sortedViews.length > 0 && (
        <select
          data-testid="saved-views-select"
          aria-label={t('套用已存視圖', 'Apply saved view')}
          disabled={busy}
          onChange={(e) => {
            const id = e.target.value;
            if (!id) return;
            const view = sortedViews.find((v) => v.id === id);
            if (view) applyView(view);
            // Reset to placeholder so the same view can be re-applied.
            e.target.value = '';
          }}
          defaultValue=""
          style={{
            ...styles.button,
            ...styles.buttonSecondary,
            ...styles.buttonSmall,
            minWidth: '180px',
          }}
        >
          <option value="" disabled>
            {t('選擇視圖…', 'Select a view…')}
          </option>
          {sortedViews.map((view) => (
            <option key={view.id} value={view.id}>
              {view.label || view.id}
            </option>
          ))}
        </select>
      )}

      {activeView && (
        <span style={activeChip} data-testid="saved-views-active" data-modified={modified || undefined}>
          <span>
            {t('目前套用', 'Applied')}: <strong>{activeView.label || activeView.id}</strong>
            {modified && (
              <span data-testid="saved-views-modified">{t('（篩選已變更）', ' (filters changed since)')}</span>
            )}
          </span>
          {canWrite && (
            <button
              type="button"
              data-testid="saved-views-rename-btn"
              onClick={openRename}
              disabled={busy}
              style={{ ...styles.button, ...styles.buttonSecondary, ...styles.buttonSmall }}
            >
              {t('改名', 'Rename')}
            </button>
          )}
        </span>
      )}

      {canWrite && (
        <button
          type="button"
          data-testid="saved-views-save-btn"
          onClick={openSave}
          disabled={busy}
          style={{ ...styles.button, ...styles.buttonSecondary, ...styles.buttonSmall }}
          title={t('將目前的篩選條件存成命名視圖', 'Save current filters as a named view')}
        >
          💾 {t('存目前篩選', 'Save current')}
        </button>
      )}

      {canWrite && sortedViews.length > 0 && (
        <span style={{ display: 'inline-flex', gap: 'var(--da-space-1)', alignItems: 'center' }}>
          <select
            data-testid="saved-views-delete-select"
            aria-label={t('要刪除的已存視圖', 'Saved view to delete')}
            disabled={busy}
            value={deleteTarget ? deleteId : ''}
            onChange={(e) => setDeleteId(e.target.value)}
            style={{
              ...styles.button,
              ...styles.buttonSecondary,
              ...styles.buttonSmall,
              minWidth: '120px',
            }}
          >
            <option value="" disabled>
              {t('選擇要刪除的視圖…', 'View to delete…')}
            </option>
            {sortedViews.map((view) => (
              <option key={view.id} value={view.id}>
                {view.label || view.id}
              </option>
            ))}
          </select>
          <button
            type="button"
            data-testid="saved-views-delete-btn"
            onClick={() => handleDelete(deleteId)}
            disabled={busy || !deleteTarget}
            aria-label={deleteName ? t(`刪除視圖「${deleteName}」`, `Delete view "${deleteName}"`) : undefined}
            style={{
              ...styles.button,
              ...styles.buttonDanger,
              ...styles.buttonSmall,
              ...(busy || !deleteTarget ? styles.buttonDisabled : {}),
            }}
          >
            {t('刪除', 'Delete')}
          </button>
        </span>
      )}

      {busy && (
        <span role="status" data-testid="saved-views-busy" style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }}>
          {t('處理中…', 'Working…')}
        </span>
      )}

      {/* Save-as / rename dialog */}
      {dialog && (
        <div
          data-testid="saved-views-save-modal"
          data-mode={dialog}
          role="dialog"
          aria-modal="true"
          aria-labelledby={dialogTitleId}
          style={styles.modal}
          onClick={(e) => {
            // Click on backdrop closes; click on modalContent stops bubbling.
            if (e.target === e.currentTarget && !busy) setDialog(null);
          }}
        >
          <div ref={dialogRef} tabIndex={-1} style={styles.modalContent}>
            <div id={dialogTitleId} style={styles.modalTitle}>
              {dialog === 'rename'
                ? t('視圖改名', 'Rename view')
                : t('存目前篩選為視圖', 'Save current filters as view')}
            </div>
            {dialog === 'save' ? (
              <label style={{ display: 'block', marginBottom: 'var(--da-space-3)' }}>
                <span style={fieldLabel}>
                  {t('視圖 ID（letters / digits / dash / underscore，≤128 字元）',
                    'View ID (letters / digits / dash / underscore, ≤128 chars)')}
                </span>
                <input
                  type="text"
                  value={newId}
                  onChange={(e) => setNewId(e.target.value)}
                  data-testid="saved-views-new-id"
                  placeholder="prod-finance"
                  style={{ ...fieldInput, fontFamily: 'var(--da-font-mono)' }}
                />
                {/* The live region stays in the page; only its text comes and
                    goes (a region inserted with its text is often not read). */}
                <span role="status" data-testid="saved-views-id-status">
                  {sortedViews.some((v) => v.id === newId) && (
                    <span data-testid="saved-views-id-taken" style={{ ...fieldLabel, display: 'block', marginTop: 'var(--da-space-1)', color: 'var(--da-color-error-text)' }}>
                      {t('這個 ID 已有視圖；儲存前會先問你是否覆寫。', 'A view already has this id; saving asks before overwriting it.')}
                    </span>
                  )}
                </span>
              </label>
            ) : (
              <p style={{ ...fieldLabel, marginBottom: 'var(--da-space-3)' }}>
                {t('視圖 ID（不變）：', 'View id (unchanged): ')}<code>{activeView ? activeView.id : ''}</code>
              </p>
            )}
            <label style={{ display: 'block', marginBottom: 'var(--da-space-3)' }}>
              <span style={fieldLabel}>{t('Label（顯示名稱）', 'Label (display name)')}</span>
              <input
                type="text"
                value={newLabel}
                onChange={(e) => setNewLabel(e.target.value)}
                data-testid="saved-views-new-label"
                placeholder={t('生產環境財務', 'Production Finance')}
                style={fieldInput}
              />
            </label>
            {dialog === 'save' && (
              <>
                <label style={{ display: 'block', marginBottom: 'var(--da-space-3)' }}>
                  <span style={fieldLabel}>{t('描述（選填）', 'Description (optional)')}</span>
                  <textarea
                    value={newDescription}
                    onChange={(e) => setNewDescription(e.target.value)}
                    data-testid="saved-views-new-description"
                    rows={2}
                    style={fieldInput}
                  />
                </label>
                <div style={{ ...fieldLabel, marginBottom: 'var(--da-space-3)' }}>
                  {t('將儲存的篩選條件：', 'Filters to be saved:')}
                  <pre
                    data-testid="saved-views-preview"
                    style={{
                      marginTop: 'var(--da-space-1)',
                      padding: 'var(--da-space-2)',
                      backgroundColor: 'var(--da-color-surface-hover)',
                      borderRadius: 'var(--da-radius-sm)',
                      fontFamily: 'var(--da-font-mono)',
                      fontSize: 'var(--da-font-size-xs)',
                    }}
                  >
                    {JSON.stringify(filtersToViewMap(currentFilters), null, 2)}
                  </pre>
                </div>
              </>
            )}
            <div style={styles.buttonGroup2}>
              <button
                type="button"
                data-testid="saved-views-save-confirm"
                onClick={dialog === 'rename' ? handleRenameSubmit : handleSaveSubmit}
                disabled={!canSubmit}
                style={{ ...styles.button, ...(!canSubmit ? styles.buttonDisabled : {}) }}
              >
                {dialog === 'rename' ? t('改名', 'Rename') : t('儲存', 'Save')}
              </button>
              <button
                type="button"
                data-testid="saved-views-save-cancel"
                onClick={() => setDialog(null)}
                disabled={busy}
                style={{ ...styles.button, ...styles.buttonSecondary }}
              >
                {t('取消', 'Cancel')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export { SavedViewsPanel, filtersToViewMap };
