---
title: "Tenant Manager — useGroupMutations"
purpose: |
  Create and delete a tenant group through tenant-api. The list changes
  only once tenant-api has confirmed the write (2xx, or a committed
  STATE_RELOAD_FAILED): a refused or unsent write leaves it as it was,
  with nothing to roll back. Failures and warnings go to `notify`
  (useApiMutation reports them).

  No write over the offline or demo copy (`writable` false, #3306): the
  group shown there may be a real one, and the request would reach it.
---

import { useCallback, useRef } from 'react';
import { useApiMutation } from '../../_common/api/api-request.js';

const t = window.__t || ((zh, en) => en);

function groupPath(id) {
  return `/api/v1/groups/${encodeURIComponent(id)}`;
}

function useGroupMutations({ writable, selected, groups, setGroups, setActiveGroup, notify }) {
  const { run } = useApiMutation({
    onError: (message) => notify('error', message),
    onWarning: (message) => notify('warning', message),
  });
  // The latest values, so the callbacks below keep one identity.
  const latest = useRef(null);
  latest.current = { writable, selected, groups, setGroups, setActiveGroup, notify };

  // Returns whether the group was created (GroupSidebar keeps its form
  // filled in otherwise).
  const createGroup = useCallback(async (newGroup) => {
    const { writable: canWrite, selected: picked, groups: known, notify: say } = latest.current;
    if (!canWrite) return false;
    const members = Array.from(picked);
    // PUT refuses a group without members (#3123); the sidebar disables
    // the button then — this guards the same rule.
    if (members.length === 0) return false;
    // PUT creates OR replaces: an id already listed would overwrite that
    // group. The sidebar refuses it too.
    if (known[newGroup.id]) {
      say('error', t(`群組 ID「${newGroup.id}」已存在，請改用其他 ID。`, `Group ID "${newGroup.id}" already exists. Choose a different one.`));
      return false;
    }
    const result = await run(groupPath(newGroup.id), {
      method: 'PUT',
      body: { label: newGroup.label, description: '', members },
    });
    if (!result.ok) return false;
    latest.current.setGroups((prev) => ({ ...prev, [newGroup.id]: { label: newGroup.label, description: '', members } }));
    latest.current.setActiveGroup(newGroup.id);
    if (!result.committed) say('success', t('群組已建立。', 'Group created successfully.'));
    return true;
  }, [run]);

  const deleteGroup = useCallback(async (groupId) => {
    const { writable: canWrite, notify: say } = latest.current;
    if (!canWrite) return;
    if (!window.confirm(t('確定要刪除此群組？', 'Are you sure you want to delete this group?'))) return;
    const result = await run(groupPath(groupId), { method: 'DELETE' });
    if (!result.ok) return;
    latest.current.setGroups((prev) => { const next = { ...prev }; delete next[groupId]; return next; });
    latest.current.setActiveGroup((prev) => (prev === groupId ? '' : prev));
    if (!result.committed) say('success', t('群組已刪除。', 'Group deleted successfully.'));
  }, [run]);

  return { createGroup, deleteGroup };
}

export { useGroupMutations };
