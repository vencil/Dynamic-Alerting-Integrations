---
title: "Tenant Manager — usePendingPRs"
purpose: |
  Open write-back PRs/MRs (ADR-301), polled from GET /api/v1/prs.
  /prs exists only when tenant-api runs PR-based write-back: a 404 means
  direct-write mode, and polling stops. A hidden tab skips its polls and
  catches up when it is shown again; a failed poll tries again next tick.
  A batch PR names its tenants in `tenants` (`tenant_id` is empty) and maps to
  each of them; when a tenant has several open PRs the newest number wins, as
  in tenant-api. prMode: /prs has answered, so writes open a PR/MR.
---

import { useEffect, useState } from 'react';
import { apiRequest } from '../../_common/api/api-request.js';

const PR_POLL_MS = 30000;
// prByTenant has no prototype: `constructor` is a valid tenant id.
const NONE = { prMode: false, pendingPRs: [], prByTenant: Object.create(null) };

function usePendingPRs() {
  const [prs, setPrs] = useState(NONE);

  useEffect(() => {
    const controller = new AbortController();
    let interval = null;
    const stop = () => {
      controller.abort();
      if (interval) clearInterval(interval);
    };
    const poll = async () => {
      if (controller.signal.aborted || document.hidden) return;
      let r;
      try {
        r = await apiRequest('/api/v1/prs', { signal: controller.signal });
      } catch (_e) {
        stop(); // a refused path: polling it again would only repeat that
        return;
      }
      if (r.status === 404) {
        stop();
        return;
      }
      if (!r.ok || !r.data) return;
      const pendingPRs = Array.isArray(r.data.pending_prs) ? r.data.pending_prs : [];
      const prByTenant = Object.create(null);
      for (const pr of pendingPRs) {
        for (const id of pr.tenant_id ? [pr.tenant_id] : pr.tenants || []) {
          if (!prByTenant[id] || pr.number > prByTenant[id].number) prByTenant[id] = pr;
        }
      }
      setPrs({ prMode: true, pendingPRs, prByTenant });
    };
    const onVisibility = () => { if (!document.hidden) poll(); };
    poll();
    interval = setInterval(poll, PR_POLL_MS);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  return prs;
}

export { usePendingPRs };
