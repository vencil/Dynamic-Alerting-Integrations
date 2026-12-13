---
title: "Tenant Manager — useGroupMutations"
purpose: |
  Create, rename, change the members of, and delete a tenant group through
  tenant-api. Rename and membership changes are the same PUT as create,
  carrying the group's whole record (tenant-api replaces it): label,
  description, members and filters (a field left out is cleared). Each
  change is applied to the group as tenant-api has it just then (GET
  first), so a member someone else added since the page loaded is kept.
  A GET that fails stops the change and says why: writing the page's
  older copy instead could drop what someone else changed. The list changes
  only once tenant-api has confirmed the write (2xx, or a committed
  STATE_RELOAD_FAILED): a refused or unsent write leaves it as it was,
  with nothing to roll back. Failures and warnings go to `notify`
  (useApiMutation reports them).

  No write over the offline or demo copy (`writable` false, #3306): the
  group shown there may be a real one, and the request would reach it.

  Deleting asks first (useConfirm, tone danger) and, once tenant-api has
  deleted it, offers Undo for 10 seconds (useUndoToast). Undo is the reverse
  request tenant-api has: PUT the same id with the label, description and
  members the group had. If that fails the toast says so and the deletion
  stands. Removing a member offers Undo the same way (PUT with it back).
  Every request here, Undo's included, counts in `pending`, so the write
  buttons stay off until it has answered.
  A group keeps at least one member: tenant-api refuses an empty one, so
  the last member is not removed here — the group is deleted instead.
---

import { useCallback, useRef, useState } from 'react';
import { apiRequest, useApiMutation } from '../../_common/api/api-request.js';
import { useConfirm, useUndoToast } from '../../_common/shell/shell-context.js';

const t = window.__t || ((zh, en) => en);

function groupPath(id) {
  return `/api/v1/groups/${encodeURIComponent(id)}`;
}

// The whole record tenant-api's PUT takes. `filters` goes along whenever
// the group has any: PUT replaces the record, so leaving it out clears it.
function groupRecord(id, g) {
  const filters = g && g.filters && typeof g.filters === 'object' && Object.keys(g.filters).length ? { filters: { ...g.filters } } : {};
  return {
    label: (g && g.label) || id,
    description: (g && g.description) || '',
    members: g && Array.isArray(g.members) ? g.members : [],
    ...filters,
  };
}

const unreachable = () => t('無法連線到 tenant-api。', 'Could not reach tenant-api.');

// The group as tenant-api has it now: { record }; { gone: true } when it
// is not there (404); otherwise { error } with what to tell the user.
async function readGroup(id) {
  const r = await apiRequest(groupPath(id));
  if (r.ok && r.data && Array.isArray(r.data.members)) return { record: groupRecord(id, r.data) };
  if (!r.ok && r.status === 404) return { gone: true };
  const why = r.reason === 'network' ? unreachable() : (r.message || t('tenant-api 的回應無法使用。', 'tenant-api answered with something unusable.'));
  return { error: t(`讀不到群組目前的內容，沒有送出變更：${why}`, `Could not read the group as it is now, so nothing was sent: ${why}`) };
}

function useGroupMutations({ writable, selected, groups, setGroups, setActiveGroup, notify }) {
  const confirm = useConfirm();
  const showUndo = useUndoToast();
  const { run, pending } = useApiMutation({
    onError: (message) => notify('error', message),
    onWarning: (message) => notify('warning', message),
  });
  // The latest values, so the callbacks below keep one identity.
  const latest = useRef(null);
  // Requests made outside `run` (the GET before a change, Undo's PUT).
  const [busy, setBusy] = useState(0);
  const track = useCallback(async (work) => {
    setBusy((n) => n + 1);
    try { return await work(); } finally { setBusy((n) => n - 1); }
  }, []);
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
    const { writable: canWrite, groups: known } = latest.current;
    if (!canWrite) return;
    const group = known[groupId] || {};
    const label = group.label || groupId;
    const members = Array.isArray(group.members) ? group.members : [];
    const ok = await confirm({
      tone: 'danger',
      title: t(`刪除群組「${label}」？`, `Delete group "${label}"?`),
      body: t(`群組有 ${members.length} 個成員。只刪除群組本身，租戶和它們的設定都不受影響。`,
        `The group has ${members.length} ${members.length === 1 ? 'member' : 'members'}. Only the group is deleted; the tenants and their config are not touched.`),
      consequence: t('群組會立即從 tenant-api 移除，所有人的租戶管理器都看不到它。刪除後 10 秒內可以復原。',
        'The group is removed from tenant-api at once, and nobody\'s Tenant Manager shows it any more. You can undo for 10 seconds.'),
      confirmLabel: t('刪除群組', 'Delete group'),
    });
    if (!ok || !latest.current.writable) return;
    const result = await run(groupPath(groupId), { method: 'DELETE' });
    if (!result.ok) return;
    latest.current.setGroups((prev) => { const next = { ...prev }; delete next[groupId]; return next; });
    latest.current.setActiveGroup((prev) => (prev === groupId ? '' : prev));
    const body = groupRecord(groupId, group);
    showUndo({
      message: t(`已刪除群組「${label}」。`, `Group "${label}" deleted.`),
      undoneMessage: t(`已重建群組「${label}」。`, `Group "${label}" restored.`),
      failedMessage: t(`無法重建群組「${label}」，刪除仍然有效；可以用相同成員重新建立。`,
        `Group "${label}" could not be restored, so it stays deleted; you can create it again with the same members.`),
      onUndo: () => track(async () => {
        const r = await apiRequest(groupPath(groupId), { method: 'PUT', body });
        if (!r.ok) return { ok: false, message: r.reason === 'network' ? unreachable() : (r.message || '') };
        latest.current.setGroups((prev) => ({ ...prev, [groupId]: body }));
        return { ok: true };
      }),
    });
  }, [run, confirm, showUndo, track]);

  // PUT the group's whole record with `change(record)` applied to the
  // group as tenant-api has it now. `change` returns the fields to replace,
  // or null when there is nothing to do. Returns whether tenant-api took
  // it; the list changes only then.
  const updateGroup = useCallback((groupId, change, successMessage) => track(async () => {
    const { writable: canWrite, groups: known, notify: say } = latest.current;
    if (!canWrite || !known[groupId]) return false;
    const now = await readGroup(groupId);
    if (now.gone || now.error) {
      say('error', now.error || t('群組已不存在，請重新整理。', 'The group no longer exists; reload the page.'));
      return false;
    }
    const delta = change(now.record);
    if (!delta) return false;
    const body = { ...now.record, ...delta };
    if (body.members.length === 0) return false;
    const result = await run(groupPath(groupId), { method: 'PUT', body });
    if (!result.ok) return false;
    latest.current.setGroups((prev) => ({ ...prev, [groupId]: body }));
    if (!result.committed && successMessage) say('success', successMessage);
    return true;
  }), [run, track]);

  const renameGroup = useCallback((groupId, label) => {
    const next = (label || '').trim();
    if (!next) return Promise.resolve(false);
    return updateGroup(groupId, () => ({ label: next }), t(`群組已改名為「${next}」。`, `Group renamed to "${next}".`));
  }, [updateGroup]);

  // Adds the given tenants (those not already in it).
  const addMembers = useCallback((groupId, names) => {
    const group = latest.current.groups[groupId];
    const shown = new Set((group && group.members) || []);
    const count = names.filter((n) => !shown.has(n)).length;
    if (count === 0) return Promise.resolve(false);
    return updateGroup(groupId, (g) => {
      const add = names.filter((n) => !g.members.includes(n));
      return add.length ? { members: [...g.members, ...add] } : null;
    }, t(`已加入 ${count} 個租戶。`, `Added ${count} ${count === 1 ? 'tenant' : 'tenants'}.`));
  }, [updateGroup]);

  const removeMember = useCallback(async (groupId, name) => {
    const group = latest.current.groups[groupId];
    const members = (group && group.members) || [];
    if (!members.includes(name) || members.length <= 1) return false;
    const ok = await updateGroup(groupId, (g) => (g.members.includes(name) ? { members: g.members.filter((m) => m !== name) } : null));
    if (!ok) return false;
    const label = group.label || groupId;
    showUndo({
      message: t(`已從「${label}」移除 ${name}。`, `Removed ${name} from "${label}".`),
      undoneMessage: t(`已把 ${name} 加回「${label}」。`, `${name} is back in "${label}".`),
      failedMessage: t(`無法把 ${name} 加回「${label}」，移除仍然有效；可以選取它再加入一次。`,
        `${name} could not be added back to "${label}", so it stays removed; select it and add it again.`),
      onUndo: () => track(async () => {
        const now = await readGroup(groupId);
        if (now.gone) return { ok: false, message: t('群組已不存在。', 'The group no longer exists.') };
        if (now.error) return { ok: false, message: now.error };
        const body = { ...now.record, members: [...now.record.members.filter((m) => m !== name), name] };
        const r = await apiRequest(groupPath(groupId), { method: 'PUT', body });
        if (!r.ok) return { ok: false, message: r.reason === 'network' ? unreachable() : (r.message || '') };
        latest.current.setGroups((prev) => ({ ...prev, [groupId]: body }));
        return { ok: true };
      }),
    });
    return true;
  }, [updateGroup, showUndo, track]);

  return { createGroup, deleteGroup, renameGroup, addMembers, removeMember, pending: pending > 0 || busy > 0 };
}

export { useGroupMutations };
