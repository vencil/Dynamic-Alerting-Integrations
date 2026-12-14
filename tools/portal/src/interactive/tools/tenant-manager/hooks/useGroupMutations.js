---
title: "Tenant Manager — useGroupMutations"
purpose: |
  Create, rename, change the members of, and delete a tenant group through
  tenant-api. Create is a PUT of the group with its first members. A rename
  is a PUT of the group's label, description and filters (a field left out
  is cleared); it never carries members — tenant-api refuses members on a
  group that exists (#4839) — so it is applied to the group as tenant-api
  has it just then (GET first). A GET that fails stops the rename and says
  why. Members change one at a time: PUT or DELETE
  /api/v1/groups/{id}/members/{tenant}, idempotent, each answering the group
  as GET would show it. The list changes only once tenant-api has confirmed
  the write (2xx, or a committed STATE_RELOAD_FAILED): a refused or unsent
  write leaves it as it was, with nothing to roll back. Failures and
  warnings go to `notify` (useApiMutation reports them).

  No write over the offline or demo copy (`writable` false, #3306): the
  group shown there may be a real one, and the request would reach it.

  Deleting asks first (useConfirm, tone danger) and, once tenant-api has
  deleted it, offers Undo for 10 seconds (useUndoToast). Undo is the reverse
  request tenant-api has: PUT the same id with the label, description and
  members the group had — a create, which tenant-api refuses (and so does not
  overwrite) when someone made a group with that id in between. If that fails
  the toast says so and the deletion stands. Removing a member offers Undo the
  same way: the reverse request, PUT of that member. Every request here,
  Undo's included, counts in `pending`, so the write buttons stay off until it
  has answered.
  A group keeps at least one member: tenant-api refuses to remove the last
  one (409 GROUP_LAST_MEMBER; its message says to delete the group). That is
  judged there, not here: the members shown are only those the caller can
  read, so one shown member need not be the last.

  Optimistic concurrency (#4828): a rename and a delete send the group's
  `source_hash` as the X-DA-Base-Hash header — a rename the one its GET
  just returned, a delete the one the list showed (the version the user
  confirmed deleting). The hash covers label, description and filters, not
  members (#4839). When someone else changed those in between, tenant-api
  answers 409 CONFLICT with `current_source_hash`; nothing was written. The
  group is then read again and the same choice the custom-alerts editor
  offers is asked in the confirmation dialog, with what differs: apply this
  change to the current version (keep mine), or keep the current version and
  send nothing (take theirs — the list shows it).
---

import { useCallback, useRef, useState } from 'react';
import { apiRequest, useApiMutation } from '../../_common/api/api-request.js';
import { ERROR_CODES } from '../../_common/api/classify-error.js';
import { useConfirm, useUndoToast } from '../../_common/shell/shell-context.js';

const t = window.__t || ((zh, en) => en);

function groupPath(id) {
  return `/api/v1/groups/${encodeURIComponent(id)}`;
}

// One member of a group (#4839): PUT adds it, DELETE removes it.
function memberPath(id, tenant) {
  return `${groupPath(id)}/members/${encodeURIComponent(tenant)}`;
}

// The group as the list keeps it: label, description, members, and
// `filters` whenever the group has any.
function groupRecord(id, g) {
  const filters = g && g.filters && typeof g.filters === 'object' && Object.keys(g.filters).length ? { filters: { ...g.filters } } : {};
  return {
    label: (g && g.label) || id,
    description: (g && g.description) || '',
    members: g && Array.isArray(g.members) ? g.members : [],
    ...filters,
  };
}

// The body of a rename: what tenant-api's PUT replaces on a group that
// exists — never members (#4839). `filters` goes along whenever the group
// has any: PUT replaces them, so leaving them out clears them.
function editBody(record) {
  const { members, ...fields } = record;
  return fields;
}

const unreachable = () => t('無法連線到 tenant-api。', 'Could not reach tenant-api.');

// The X-DA-Base-Hash header for a write based on `hash` (#4828); none when
// tenant-api showed no hash.
function baseHashHeaders(hash) {
  return hash ? { 'X-DA-Base-Hash': hash } : undefined;
}

// A write refused because the group changed since `hash` was read (#4828):
// code CONFLICT naming the current hash. Matched by code, as the
// custom-alerts editor matches it — a 409 is not necessarily this race.
function isHashConflict(r) {
  return Boolean(r && !r.ok && r.reason === 'http' && r.code === ERROR_CODES.CONFLICT
    && r.data && r.data.current_source_hash);
}

// The list entry for a record tenant-api has just confirmed, with the hash
// it answered (the next write's base).
function withHash(record, hash) {
  return hash ? { ...record, source_hash: hash } : record;
}

// The list entry after a member route answered (#4839): the group it
// answered when that is usable, else `fallback` (the change applied to the
// entry as listed).
function answeredGroup(id, data, fallback) {
  if (data && Array.isArray(data.members)) return withHash(groupRecord(id, data), data.source_hash);
  return fallback;
}

// What differs between two versions of a group, in words, for the
// conflict dialog: the fields the hash covers — label, description,
// filters (#4839: members are not in it, so they never cause the 409).
function describeGroupDiff(mine, current) {
  const lines = [];
  if (mine.label !== current.label) {
    lines.push(t(`名稱：「${mine.label}」→「${current.label}」`, `Label: "${mine.label}" → "${current.label}"`));
  }
  if ((mine.description || '') !== (current.description || '')) {
    lines.push(t('說明不同', 'The description differs'));
  }
  if (JSON.stringify(mine.filters || {}) !== JSON.stringify(current.filters || {})) {
    lines.push(t('篩選條件不同', 'The filters differ'));
  }
  if (!lines.length) lines.push(t('內容相同（只有寫入順序不同）。', 'The content is the same (only the order of writes differs).'));
  return lines.join(t('；', '; '));
}

// The group as tenant-api has it now: { record, hash }; { gone: true } when
// it is not there (404); otherwise { error } with what to tell the user.
async function readGroup(id) {
  const r = await apiRequest(groupPath(id));
  if (r.ok && r.data && Array.isArray(r.data.members)) {
    return { record: groupRecord(id, r.data), hash: typeof r.data.source_hash === 'string' ? r.data.source_hash : '' };
  }
  if (!r.ok && r.status === 404) return { gone: true };
  const why = r.reason === 'network' ? unreachable() : (r.message || t('tenant-api 的回應無法使用。', 'tenant-api answered with something unusable.'));
  return { error: t(`讀不到群組目前的內容，沒有送出變更：${why}`, `Could not read the group as it is now, so nothing was sent: ${why}`) };
}

function useGroupMutations({ writable, selected, groups, setGroups, setActiveGroup, notify }) {
  const confirm = useConfirm();
  const showUndo = useUndoToast();
  const { run, pending } = useApiMutation({
    // A base-hash conflict is not reported here: the caller asks what to do.
    onError: (message, result) => { if (!isHashConflict(result)) notify('error', message); },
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
    // A PUT with members only creates: tenant-api refuses an id that is
    // taken (#4839). The sidebar refuses an id already listed before asking.
    if (known[newGroup.id]) {
      say('error', t(`群組 ID「${newGroup.id}」已存在，請改用其他 ID。`, `Group ID "${newGroup.id}" already exists. Choose a different one.`));
      return false;
    }
    const result = await run(groupPath(newGroup.id), {
      method: 'PUT',
      body: { label: newGroup.label, description: '', members },
    });
    if (!result.ok) return false;
    latest.current.setGroups((prev) => ({ ...prev, [newGroup.id]: withHash({ label: newGroup.label, description: '', members }, result.data && result.data.source_hash) }));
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
    // #4828: delete the version the user confirmed, not a later one.
    let deleted = group;
    let result = await run(groupPath(groupId), { method: 'DELETE', headers: baseHashHeaders(group.source_hash) });
    if (isHashConflict(result)) {
      const now = await track(() => readGroup(groupId));
      if (now.gone) {
        result = { ok: true };
      } else if (now.error) {
        latest.current.notify('error', now.error);
        return;
      } else {
        const again = await confirm({
          tone: 'danger',
          title: t(`群組「${label}」已被其他人更新`, `Group "${label}" was updated by someone else`),
          body: describeGroupDiff(groupRecord(groupId, group), now.record),
          consequence: t('仍要刪除，就會刪掉上面這個最新版本；取消則保留它，什麼都不刪。',
            'Deleting anyway deletes the current version described above; Cancel keeps it and deletes nothing.'),
          confirmLabel: t('刪除最新版本', 'Delete the current version'),
          cancelLabel: t('保留最新版本', 'Keep the current version'),
        });
        if (!again || !latest.current.writable) {
          latest.current.setGroups((prev) => ({ ...prev, [groupId]: withHash(now.record, now.hash) }));
          return;
        }
        deleted = now.record;
        result = await run(groupPath(groupId), { method: 'DELETE', headers: baseHashHeaders(now.hash) });
        if (isHashConflict(result)) {
          latest.current.notify('error', t('群組又被其他人更新了，沒有刪除；請重新整理頁面後再試。',
            'The group was updated again, so it was not deleted; reload the page and try again.'));
        }
      }
    }
    if (!result.ok) return;
    latest.current.setGroups((prev) => { const next = { ...prev }; delete next[groupId]; return next; });
    latest.current.setActiveGroup((prev) => (prev === groupId ? '' : prev));
    const body = groupRecord(groupId, deleted);
    showUndo({
      message: t(`已刪除群組「${label}」。`, `Group "${label}" deleted.`),
      undoneMessage: t(`已重建群組「${label}」。`, `Group "${label}" restored.`),
      failedMessage: t(`無法重建群組「${label}」，刪除仍然有效；可以用相同成員重新建立。`,
        `Group "${label}" could not be restored, so it stays deleted; you can create it again with the same members.`),
      onUndo: () => track(async () => {
        const r = await apiRequest(groupPath(groupId), { method: 'PUT', body });
        if (!r.ok) return { ok: false, message: r.reason === 'network' ? unreachable() : (r.message || '') };
        latest.current.setGroups((prev) => ({ ...prev, [groupId]: withHash(body, r.data && r.data.source_hash) }));
        return { ok: true };
      }),
    });
  }, [run, confirm, showUndo, track]);

  // PUT the group's label, description and filters with `change(record)`
  // applied to the group as tenant-api has it now. `change` returns the
  // fields to replace, or null when there is nothing to do. Returns whether
  // tenant-api took it; the list changes only then.
  const updateGroup = useCallback((groupId, change, successMessage) => track(async () => {
    const { writable: canWrite, groups: known, notify: say } = latest.current;
    if (!canWrite || !known[groupId]) return false;
    const shownBefore = known[groupId];
    const now = await readGroup(groupId);
    if (now.gone || now.error) {
      say('error', now.error || t('群組已不存在，請重新整理。', 'The group no longer exists; reload the page.'));
      return false;
    }
    let base = now;
    let delta = change(base.record);
    if (!delta) return false;
    let next = { ...base.record, ...delta };
    let result = await run(groupPath(groupId), { method: 'PUT', body: editBody(next), headers: baseHashHeaders(base.hash) });
    if (isHashConflict(result)) {
      // #4828: someone changed the group's label, description or filters
      // between the GET and the PUT.
      const fresh = await readGroup(groupId);
      if (fresh.gone || fresh.error) {
        say('error', fresh.error || t('群組已不存在，請重新整理。', 'The group no longer exists; reload the page.'));
        return false;
      }
      const label = fresh.record.label || groupId;
      const apply = await confirm({
        title: t(`群組「${label}」已被其他人更新`, `Group "${label}" was updated by someone else`),
        body: describeGroupDiff(base.record, fresh.record),
        consequence: t('套用：把你這次的變更套在上面這個最新版本上送出。保留最新版本：不送出你的變更。',
          'Apply sends your change on top of the current version described above. Keep the current version sends nothing.'),
        confirmLabel: t('套用到最新版本', 'Apply to the current version'),
        cancelLabel: t('保留最新版本', 'Keep the current version'),
      });
      if (!apply || !latest.current.writable) {
        latest.current.setGroups((prev) => ({ ...prev, [groupId]: withHash(fresh.record, fresh.hash) }));
        return false;
      }
      base = fresh;
      delta = change(base.record);
      if (!delta) {
        latest.current.setGroups((prev) => ({ ...prev, [groupId]: withHash(fresh.record, fresh.hash) }));
        return false;
      }
      next = { ...base.record, ...delta };
      result = await run(groupPath(groupId), { method: 'PUT', body: editBody(next), headers: baseHashHeaders(base.hash) });
      if (isHashConflict(result)) {
        say('error', t('群組又被其他人更新了，沒有送出；請重新整理頁面後再試。',
          'The group was updated again, so nothing was sent; reload the page and try again.'));
      }
    }
    if (!result.ok) return false;
    // The members shown become the GET's (they may hold someone else's
    // change) unless the list changed this group while the rename was out —
    // an Undo of a member removal, say: then that newer list stays, as the
    // PUT changed no member (#4839 review).
    latest.current.setGroups((prev) => {
      const cur = prev[groupId];
      const members = cur && cur !== shownBefore ? cur.members : next.members;
      return { ...prev, [groupId]: withHash({ ...next, members }, result.data && result.data.source_hash) };
    });
    if (!result.committed && successMessage) say('success', successMessage);
    return true;
  }), [run, track, confirm]);

  const renameGroup = useCallback((groupId, label) => {
    const next = (label || '').trim();
    if (!next) return Promise.resolve(false);
    return updateGroup(groupId, () => ({ label: next }), t(`群組已改名為「${next}」。`, `Group renamed to "${next}".`));
  }, [updateGroup]);

  // Adds the given tenants (those not already in it), one PUT of
  // /members/{tenant} each (#4839). Stops at the first refusal (it is
  // reported); the ones added before it stay, and the list shows them.
  const addMembers = useCallback(async (groupId, names) => {
    const { writable: canWrite, groups: known, notify: say } = latest.current;
    const group = known[groupId];
    if (!canWrite || !group) return false;
    const shown = new Set(group.members || []);
    const add = names.filter((n) => !shown.has(n));
    if (add.length === 0) return false;
    let added = 0;
    let committed = false;
    for (const name of add) {
      const result = await run(memberPath(groupId, name), { method: 'PUT' });
      if (!result.ok) break;
      added += 1;
      committed = committed || Boolean(result.committed);
      latest.current.setGroups((prev) => {
        const cur = prev[groupId] || group;
        const members = Array.isArray(cur.members) ? cur.members : [];
        const local = { ...cur, members: members.includes(name) ? members : [...members, name] };
        return { ...prev, [groupId]: answeredGroup(groupId, result.data, local) };
      });
    }
    // The refusal (or a committed STATE_RELOAD_FAILED warning) is what the
    // one notice slot keeps: a success notice only when every add went
    // through cleanly (#4839 review). The list shows the ones added.
    const all = added === add.length;
    if (all && !committed) say('success', t(`已加入 ${added} 個租戶。`, `Added ${added} ${added === 1 ? 'tenant' : 'tenants'}.`));
    return all;
  }, [run]);

  // Removes one member: DELETE /members/{tenant} (#4839). Undo is the
  // reverse request, PUT of the same member.
  const removeMember = useCallback(async (groupId, name) => {
    const { writable: canWrite, groups: known } = latest.current;
    const group = known[groupId];
    const members = (group && group.members) || [];
    // Not judged on the members shown: they are only those the caller can
    // read, and tenant-api judges the last member on the whole list
    // (409 GROUP_LAST_MEMBER, #4839 review).
    if (!canWrite || !members.includes(name)) return false;
    const result = await run(memberPath(groupId, name), { method: 'DELETE' });
    if (!result.ok) return false;
    latest.current.setGroups((prev) => {
      const cur = prev[groupId] || group;
      const local = { ...cur, members: (cur.members || []).filter((m) => m !== name) };
      return { ...prev, [groupId]: answeredGroup(groupId, result.data, local) };
    });
    const label = group.label || groupId;
    showUndo({
      message: t(`已從「${label}」移除 ${name}。`, `Removed ${name} from "${label}".`),
      undoneMessage: t(`已把 ${name} 加回「${label}」。`, `${name} is back in "${label}".`),
      failedMessage: t(`無法把 ${name} 加回「${label}」，移除仍然有效；可以選取它再加入一次。`,
        `${name} could not be added back to "${label}", so it stays removed; select it and add it again.`),
      onUndo: () => track(async () => {
        const r = await apiRequest(memberPath(groupId, name), { method: 'PUT' });
        if (!r.ok) return { ok: false, message: r.reason === 'network' ? unreachable() : (r.message || '') };
        latest.current.setGroups((prev) => {
          const cur = prev[groupId] || group;
          const ms = cur.members || [];
          const local = { ...cur, members: ms.includes(name) ? ms : [...ms, name] };
          return { ...prev, [groupId]: answeredGroup(groupId, r.data, local) };
        });
        return { ok: true };
      }),
    });
    return true;
  }, [run, showUndo, track]);

  return { createGroup, deleteGroup, renameGroup, addMembers, removeMember, pending: pending > 0 || busy > 0 };
}

export { useGroupMutations };
