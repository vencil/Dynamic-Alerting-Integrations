---
title: "Tenant Manager — usePendingPRs"
purpose: |
  Open write-back PRs/MRs (ADR-011), polled from GET /api/v1/prs.
  /prs exists only when tenant-api runs PR-based write-back: a 404 means
  direct-write mode, and polling stops. A hidden tab skips its polls and
  catches up when it is shown again; a failed poll tries again next tick.
---

import { useEffect, useState } from 'react';
import { apiRequest } from '../../_common/api/api-request.js';

const PR_POLL_MS = 30000;
const NONE = { pendingPRs: [], prByTenant: {} };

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
      const prByTenant = {};
      for (const pr of pendingPRs) {
        if (pr.tenant_id) prByTenant[pr.tenant_id] = pr;
      }
      setPrs({ pendingPRs, prByTenant });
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
