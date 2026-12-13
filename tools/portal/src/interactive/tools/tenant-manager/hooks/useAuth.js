---
title: "Tenant Manager — useAuth"
purpose: |
  Who the caller is, from GET /api/v1/me, and whether they may write.
  authState is 'unknown' until /me answers, then:
    'ok'              200 with an identity (authUser set). A caller no rule
                      matches also gets 200, with empty permissions
                      (#2520): canWrite stays false and IdentityStrip says
                      so.
    'forbidden'       403: a proxy in front refused the signed-in caller
                      (tenant-api itself answers /me with 200 or 401).
    'unauthenticated' 401: apiFetch has sent the browser to sign in, or
                      the page stays because it just came back from it.
    'unavailable'     any other status (authStatus holds it): read-only.
    'demo'            no answer at all (offline / try-local): read-only.
---

import { useEffect, useState } from 'react';
import { apiRequest } from '../../_common/api/api-request.js';

function writesIn(permissions) {
  return Object.values(permissions || {}).some(
    (perms) => Array.isArray(perms) && (perms.includes('write') || perms.includes('admin')),
  );
}

function useAuth() {
  const [auth, setAuth] = useState({ authUser: null, canWrite: false, authState: 'unknown', authStatus: null });

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      let r;
      try {
        r = await apiRequest('/api/v1/me', { signal: controller.signal });
      } catch (_e) {
        r = { ok: false, reason: 'network' }; // a refused path: no identity
      }
      if (r.reason === 'aborted') return;
      if (r.ok) {
        const data = r.data || {};
        setAuth({ authUser: data, canWrite: writesIn(data.permissions), authState: 'ok', authStatus: r.status });
      } else if (r.reason === 'network') {
        setAuth({ authUser: null, canWrite: false, authState: 'demo', authStatus: null });
      } else {
        const authState = r.status === 403 ? 'forbidden' : r.status === 401 ? 'unauthenticated' : 'unavailable';
        setAuth({ authUser: null, canWrite: false, authState, authStatus: r.status });
      }
    })();
    return () => controller.abort();
  }, []);

  return auth;
}

export { useAuth };
