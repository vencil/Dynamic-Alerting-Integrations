---
title: "Tenant Manager — GroupSidebar"
purpose: |
  Sidebar that lists tenant groups (custom_groups from platform-data /
  API), shows the active selection, and offers create/delete affordances
  when canWrite=true. Stateful only locally — keeps its own create-form
  expanded/collapsed state via useState.

  Closes over `t` (the host-page `window.__t` i18n global) and `styles`
  (an ESM import from `../styles.js` — see the import note below). Pure
  functional component otherwise — accepts props for groups + callbacks,
  doesn't reach into orchestrator state.

  Extracted from tenant-manager.jsx in PR-2d (#153). Behavior identical;
  ARIA / keyboard nav semantics preserved.
---

// TRK-233: ESM dist-bundle chunk order is non-deterministic;
// `styles` may be undefined when this module evaluates
// (the path `entry → tenant-manager.jsx → GroupSidebar.jsx` doesn't
// guarantee styles.js evaluates first under esbuild's chunk
// allocation). Import the canonical ESM export.
//
// History: PR-2d's `const styles = window.__styles;` worked under
// Babel-standalone (the legacy jsx-loader runtime) because the
// indirect-eval frame leaked `const styles` to global scope. TD-030z
// retired that runtime and TRK-230z removed the registration, so the
// ESM import below is the only correct path.
import { styles } from '../styles.js';

import { useState } from "react";  // TRK-233 ESM import

// TRK-233: `t` was previously read as a bare ambient global (jsx-loader
// leaks `t` at host-page level in the browser/dist path). That made the
// component ReferenceError the moment it's actually rendered under a
// non-leaking runtime (Vitest, or any stricter bundler) — the same
// chunk-/scope-fragility class the `styles` import above fixed. Declare
// it the same way every sibling component does (TenantCard /
// SavedViewsPanel / CustomAlertsModal): prefer the registered helper,
// fall back to English. Behavior identical in the browser.
const t = window.__t || ((zh, en) => en);

const hintStyle = {
  fontSize: 'var(--da-font-size-xs)',
  color: 'var(--da-color-muted)',
  margin: 'var(--da-space-1) 0 var(--da-space-2)',
};

function GroupSidebar({ groups, activeGroupId, onSelectGroup, onCreateGroup, onDeleteGroup, canWrite, selectedCount = 0 }) {
  const [showCreate, setShowCreate] = useState(false);
  const [newGroupId, setNewGroupId] = useState('');
  const [newGroupLabel, setNewGroupLabel] = useState('');
  const [creating, setCreating] = useState(false);

  // The id as it will be sent (the orchestrator receives this form).
  const normalizedId = newGroupId.toLowerCase().replace(/\s+/g, '-');
  // A group's members are the selected tenants, and tenant-api refuses an
  // empty group; an id already listed would be REPLACED by the PUT.
  const idTaken = normalizedId !== '' && Object.prototype.hasOwnProperty.call(groups, normalizedId);
  const canCreate = !creating && normalizedId !== '' && newGroupLabel !== '' && selectedCount > 0 && !idTaken;

  // The form clears only once the group exists; on a refusal it stays
  // filled in, so the user can correct it.
  const handleCreate = async () => {
    if (!canCreate) return;
    setCreating(true);
    let created = false;
    try {
      created = await onCreateGroup({ id: normalizedId, label: newGroupLabel });
    } finally {
      setCreating(false);
    }
    if (created) {
      setNewGroupId('');
      setNewGroupLabel('');
      setShowCreate(false);
    }
  };

  const groupEntries = Object.entries(groups);

  return (
    <div style={styles.sidebar} role="complementary" aria-label={t('群組管理側欄', 'Group management sidebar')}>
      <div style={styles.sidebarTitle}>
        <h2 style={{ margin: 0, font: 'inherit' }}>{t('群組', 'Groups')} ({groupEntries.length})</h2>
        {canWrite && (
          <button
            onClick={() => setShowCreate(!showCreate)}
            style={{ ...styles.button, ...styles.buttonSmall }}
            title={t('建立新群組 — 用於批量操作和分組篩選', 'Create new group — for batch operations and group filtering')}
            aria-label={showCreate ? t('取消建立群組', 'Cancel create group') : t('建立新群組', 'Create new group')}
            aria-expanded={showCreate}
          >
            {showCreate ? '−' : '+'}
          </button>
        )}
      </div>

      {showCreate && (
        <div style={{ marginBottom: 'var(--da-space-3)', padding: 'var(--da-space-2)', backgroundColor: 'var(--da-color-bg)', borderRadius: 'var(--da-radius-md)' }}>
          <label htmlFor="new-group-id" style={styles.formLabel}>{t('群組 ID', 'Group ID')}</label>
          <input
            id="new-group-id"
            style={styles.inputField}
            placeholder="e.g., production-dba"
            value={newGroupId}
            onChange={e => setNewGroupId(e.target.value)}
            aria-invalid={idTaken}
            aria-describedby={idTaken ? 'new-group-id-taken' : undefined}
          />
          {idTaken && (
            <div id="new-group-id-taken" role="status" data-testid="new-group-id-taken" style={hintStyle}>
              {t(`群組「${normalizedId}」已存在，請改用其他 ID。`, `Group "${normalizedId}" already exists. Choose a different ID.`)}
            </div>
          )}
          <label htmlFor="new-group-label" style={styles.formLabel}>{t('顯示名稱', 'Display Label')}</label>
          <input
            id="new-group-label"
            style={styles.inputField}
            placeholder="e.g., Production DBA"
            value={newGroupLabel}
            onChange={e => setNewGroupLabel(e.target.value)}
          />
          {selectedCount === 0 && (
            <div role="status" data-testid="new-group-no-members" style={hintStyle}>
              {t('先在列表中勾選要放進群組的租戶。', 'First select the tenants to put in the group.')}
            </div>
          )}
          <button
            type="button"
            onClick={handleCreate}
            disabled={!canCreate}
            style={{ ...styles.button, ...styles.buttonSmall, width: '100%', ...(!canCreate ? styles.buttonDisabled : {}) }}
          >
            {t('建立群組', 'Create Group')}
          </button>
        </div>
      )}

      {/* "All Tenants" entry */}
      <div
        style={{
          ...styles.groupItem,
          ...(activeGroupId === null ? styles.groupItemActive : styles.groupItemDefault),
        }}
        role="button"
        tabIndex={0}
        aria-label={t('所有租戶', 'All Tenants')}
        aria-pressed={activeGroupId === null}
        onClick={() => onSelectGroup(null)}
        onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectGroup(null); } }}
      >
        {t('所有租戶', 'All Tenants')}
      </div>

      {groupEntries.length === 0 && (
        <div style={styles.emptyState}>
          <div style={{ fontSize: 'var(--da-font-size-xl)', marginBottom: 'var(--da-space-2)' }} aria-hidden="true">📁</div>
          <div>{t('尚無群組', 'No groups yet')}</div>
          <div style={{ fontSize: 'var(--da-font-size-xs)', marginTop: 'var(--da-space-1)' }}>
            {t('建立群組以批量管理租戶', 'Create a group to batch-manage tenants')}
          </div>
        </div>
      )}

      {groupEntries.map(([id, group]) => (
        // a11y: outer row is NON-interactive (plain div); select + delete are
        // SIBLING <button>s. Was `<div role="button">` wrapping a nested
        // delete <button> → axe `nested-interactive` (WCAG 4.1.2) once this
        // sidebar started rendering. Native <button>s are keyboard-accessible
        // (drop the manual role/tabIndex/onKeyDown).
        <div
          key={id}
          style={{
            ...styles.groupItem,
            ...(activeGroupId === id ? styles.groupItemActive : styles.groupItemDefault),
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <button
            type="button"
            aria-pressed={activeGroupId === id}
            aria-label={`${t('選擇群組', 'Select group')}: ${group.label || id}`}
            onClick={() => onSelectGroup(id)}
            style={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', justifyContent: 'space-between', background: 'none', border: 'none', padding: 0, margin: 0, font: 'inherit', color: 'inherit', cursor: 'pointer', textAlign: 'left' }}
          >
            <span>
              {group.label || id}
              <span style={styles.groupMemberCount}>({(group.members || []).length})</span>
            </span>
          </button>
          {canWrite && (
            <button
              type="button"
              style={{ ...styles.chipClose, fontSize: 'var(--da-font-size-sm-md)', color: 'var(--da-color-muted)', background: 'none', border: 'none', cursor: 'pointer', padding: '2px 4px', marginLeft: 'var(--da-space-1)', flexShrink: 0, minWidth: 'var(--da-space-6)', minHeight: 'var(--da-space-6)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
              title={t('刪除此群組', 'Delete this group')}
              aria-label={`${t('刪除群組', 'Delete group')}: ${group.label || id}`}
              onClick={(e) => { e.stopPropagation(); onDeleteGroup(id); }}
            >
              ✕
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

export { GroupSidebar };
