---
title: "Tenant Manager — GroupDetailPanel"
purpose: |
  The group picked in the sidebar: its label and members, and — when the
  page may write — rename, add the selected tenants, remove a member and
  delete the group. Every change is a request to tenant-api
  (useGroupMutations); this only collects the input. While one is in
  flight (`busy`) the controls are off.

  A group keeps one member at least (tenant-api refuses an empty group):
  the last member has no Remove; the group is deleted instead.

  Loaded on first use (tenant-manager.jsx lazy-imports it).

  Props: groupId, group { label, description, members }, selected (Set),
  canWrite, busy, onRename(id, label) → Promise<bool>,
  onAddMembers(id, names), onRemoveMember(id, name), onDelete(id).
---

import { useEffect, useRef, useState } from 'react';
import { styles } from '../styles.js';

const t = window.__t || ((zh, en) => en);

const panel = {
  ...styles.controlsPanel,
  marginTop: 'var(--da-space-6)',
  backgroundColor: 'var(--da-color-info-soft)',
  borderLeft: 'var(--da-space-1) solid var(--da-color-accent)',
};
const row = { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--da-space-2)', flexWrap: 'wrap' };
const memberList = { listStyle: 'none', margin: 'var(--da-space-3) 0 0', padding: 0, display: 'flex', flexWrap: 'wrap', gap: 'var(--da-space-2)' };
const memberChip = {
  display: 'inline-flex', alignItems: 'center', gap: 'var(--da-space-1)',
  padding: '0 0 0 var(--da-space-2)',
  borderRadius: 'var(--da-radius-md)',
  border: '1px solid var(--da-color-surface-border)',
  backgroundColor: 'var(--da-color-surface)',
  fontFamily: 'var(--da-font-mono)',
  fontSize: 'var(--da-font-size-xs-sm)',
};
const removeBtn = {
  minWidth: '1.5rem', minHeight: '1.5rem',
  border: 'none', background: 'none', cursor: 'pointer',
  color: 'var(--da-color-muted)',
};
const hint = { marginTop: 'var(--da-space-2)', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-fg)' };

function GroupDetailPanel({ groupId, group, selected, canWrite, busy, onRename, onAddMembers, onRemoveMember, onDelete }) {
  const [renaming, setRenaming] = useState(false);
  const [label, setLabel] = useState('');
  // Opening the form puts focus in its field; closing it puts focus back
  // on Rename (the button it replaced), not on <body>.
  const inputRef = useRef(null);
  const renameRef = useRef(null);
  const opened = useRef(false);
  useEffect(() => {
    if (renaming) { opened.current = true; if (inputRef.current) inputRef.current.focus(); }
    else if (opened.current) { opened.current = false; if (renameRef.current) renameRef.current.focus(); }
  }, [renaming]);
  const members = Array.isArray(group.members) ? group.members : [];
  const memberSet = new Set(members);
  const toAdd = Array.from(selected).filter((n) => !memberSet.has(n));
  const name = group.label || groupId;

  const submitRename = async (e) => {
    e.preventDefault();
    const next = label.trim();
    if (!next || next === group.label) { setRenaming(false); return; }
    if (await onRename(groupId, next)) setRenaming(false);
  };

  return (
    <div style={panel} role="region" aria-label={`${t('群組', 'Group')}: ${name}`} data-testid="group-detail">
      <div style={row}>
        {renaming ? (
          <form onSubmit={submitRename} style={{ ...row, flex: 1 }} data-testid="group-rename-form">
            <label htmlFor="group-rename-input" className="sr-only">{t('新的顯示名稱', 'New display label')}</label>
            <input
              id="group-rename-input"
              ref={inputRef}
              style={{ ...styles.inputField, marginBottom: 0, flex: 1, minWidth: '10rem' }}
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              data-testid="group-rename-input"
            />
            <button type="submit" style={styles.button} disabled={busy || !label.trim()} data-testid="group-rename-save">
              {t('儲存名稱', 'Save label')}
            </button>
            <button type="button" style={{ ...styles.button, ...styles.buttonSecondary }} onClick={() => setRenaming(false)}>
              {t('取消', 'Cancel')}
            </button>
          </form>
        ) : (
          <div role="heading" aria-level="2" style={{ fontWeight: 'var(--da-font-weight-bold)', color: 'var(--da-color-accent)' }}>
            {name}
          </div>
        )}
        {canWrite && !renaming && (
          <div style={styles.buttonGroup}>
            <button
              type="button"
              style={{ ...styles.button, ...styles.buttonSecondary }}
              ref={renameRef}
              onClick={() => { setLabel(group.label || ''); setRenaming(true); }}
              disabled={busy}
              data-testid="group-rename"
            >
              {t('改名', 'Rename')}
            </button>
            <button
              type="button"
              style={{ ...styles.button, ...styles.buttonDanger }}
              onClick={() => onDelete(groupId)}
              disabled={busy}
            >
              {t('刪除群組', 'Delete group')}
            </button>
          </div>
        )}
      </div>
      <div style={{ marginTop: 'var(--da-space-2)', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-accent)' }}>
        {t(`${members.length} 個成員`, `${members.length} ${members.length === 1 ? 'member' : 'members'}`)}
      </div>

      <ul style={memberList} aria-label={t('成員', 'Members')}>
        {members.map((m) => (
          <li key={m} style={memberChip} data-testid={`group-member-${m}`}>
            {m}
            {canWrite && members.length > 1 ? (
              <button
                type="button"
                style={removeBtn}
                onClick={() => onRemoveMember(groupId, m)}
                disabled={busy}
                aria-label={`${t('從群組移除', 'Remove from group')}: ${m}`}
                title={t('從群組移除（租戶本身不受影響）', 'Remove from the group (the tenant itself is not touched)')}
              >
                ✕
              </button>
            ) : <span style={{ width: 'var(--da-space-2)' }} />}
          </li>
        ))}
      </ul>
      {canWrite && members.length === 1 && (
        <p style={hint} data-testid="group-last-member">
          {t('群組至少要有一個成員；要清空就刪除群組。', 'A group keeps one member at least; to empty it, delete the group.')}
        </p>
      )}

      {canWrite && (
        <div style={{ ...row, marginTop: 'var(--da-space-3)', justifyContent: 'flex-start' }}>
          <button
            type="button"
            style={{ ...styles.button, ...(toAdd.length === 0 || busy ? styles.buttonDisabled : {}) }}
            onClick={() => onAddMembers(groupId, toAdd)}
            disabled={busy || toAdd.length === 0}
            aria-describedby={toAdd.length === 0 ? 'group-add-hint' : undefined}
            data-testid="group-add-selected"
          >
            {toAdd.length === 0
              ? t('加入選取的租戶', 'Add selected tenants')
              : t(`加入選取的 ${toAdd.length} 個租戶`, `Add ${toAdd.length} selected ${toAdd.length === 1 ? 'tenant' : 'tenants'}`)}
          </button>
          {toAdd.length === 0 && (
            <span id="group-add-hint" style={{ ...hint, marginTop: 0 }}>
              {t('先切到「所有租戶」勾選要加入的租戶，再回到這個群組；勾選會保留。',
                'Switch to All Tenants, select the tenants to add, then come back to this group; the selection is kept.')}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

export { GroupDetailPanel };
