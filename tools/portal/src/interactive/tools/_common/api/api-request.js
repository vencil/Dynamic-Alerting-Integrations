/**
 * One way to ask tenant-api and read its answer: apiRequest (a promise) and
 * useApiMutation (a hook around it for writes a page starts).
 *
 * apiFetch (./api-fetch.js) sends the request; this module turns whatever
 * comes back into one of these, and never throws for a failed request:
 *
 *   { ok: true,  status, data, committed: false }
 *   { ok: true,  status, data, committed: true, warning }
 *        STATE_RELOAD_FAILED with `committed: true`: the write WAS saved and
 *        reads show it once this server reloads; `warning` is the server's
 *        text. A caller treats it as done, with that warning.
 *   { ok: false, reason: 'http', status, data, code, remedy, retryAfterS,
 *     message, unauthorized, leftForSignIn }
 *        tenant-api (or a proxy) answered with an error. `message` is the
 *        remedy's text from the error contract (classify-error.js), plus the
 *        server's own. On a 401 apiFetch has already sent the browser to sign
 *        in; leftForSignIn says whether the page is leaving.
 *   { ok: false, reason: 'network', message }
 *        no answer: nothing reached tenant-api, so nothing was written.
 *   { ok: false, reason: 'aborted' }
 *        the caller's signal ended it; drop the answer.
 *
 * There is no "local-only" success: a request that did not get a 2xx (or a
 * committed STATE_RELOAD_FAILED) is never reported as done.
 *
 * A path apiFetch refuses (ApiPathError) is a programming error, not a failed
 * request: it is thrown, never folded into `network`.
 *
 * `rateLimit: { maxWaitS, onWait }` retries a 429 once after the server's
 * Retry-After (header, else body.retry_after_s), capped at maxWaitS seconds.
 * onWait(seconds) is called before the wait and onWait(null) however it ends
 * (retried, aborted), so a "retrying…" notice never outlives it. Without a
 * usable Retry-After the 429 is returned as is.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch, ApiPathError, leftForSignIn } from './api-fetch.js';
import { classifyApiError, apiErrorMessage, parseRetryAfter, ERROR_CODES } from './classify-error.js';

const DEFAULT_MAX_WAIT_S = 30;

function tr(zh, en) {
  const t = (typeof window !== 'undefined' && window.__t) || ((_zh, e) => e);
  return t(zh, en);
}

function isAbort(e, signal) {
  return (signal && signal.aborted) || (e && e.name === 'AbortError');
}

async function readJSON(resp) {
  if (!resp || typeof resp.json !== 'function') return null;
  try {
    return await resp.json();
  } catch (_e) {
    return null; // an empty or non-JSON body
  }
}

function header(resp, name) {
  return resp && resp.headers && typeof resp.headers.get === 'function' ? resp.headers.get(name) : null;
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(done, ms);
    function done() {
      if (signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }
    function onAbort() {
      clearTimeout(timer);
      reject(new DOMException('aborted', 'AbortError'));
    }
    if (signal) {
      if (signal.aborted) { onAbort(); return; }
      signal.addEventListener('abort', onAbort, { once: true });
    }
  });
}

function buildInit({ method, body, headers, signal }) {
  const init = {};
  if (method) init.method = method;
  const h = { ...(headers || {}) };
  if (body !== undefined) {
    init.body = typeof body === 'string' ? body : JSON.stringify(body);
    if (!Object.keys(h).some((k) => k.toLowerCase() === 'content-type')) h['Content-Type'] = 'application/json';
  }
  if (Object.keys(h).length) init.headers = h;
  if (signal) init.signal = signal;
  return init;
}

async function send(path, init) {
  return Object.keys(init).length ? apiFetch(path, init) : apiFetch(path);
}

function answerOf(resp, data) {
  if (resp.ok) return { ok: true, status: resp.status, data, committed: false };
  if (data && data.code === ERROR_CODES.STATE_RELOAD_FAILED && data.committed === true) {
    return { ok: true, status: resp.status, data, committed: true, warning: typeof data.error === 'string' ? data.error : '' };
  }
  const classified = classifyApiError(resp.status, data, { retryAfter: header(resp, 'Retry-After') });
  const serverText = data && typeof data.error === 'string' ? data.error : '';
  return {
    ok: false,
    reason: 'http',
    status: resp.status,
    data,
    code: classified.code,
    remedy: classified.remedy,
    retryAfterS: classified.retryAfterS,
    message: apiErrorMessage(classified, serverText),
    unauthorized: resp.status === 401,
    leftForSignIn: resp.status === 401 ? leftForSignIn(resp) : false,
  };
}

/**
 * Ask tenant-api. `path` is apiFetch's (under /api/). Options: method, body
 * (an object is sent as JSON), headers, signal, rateLimit (module comment).
 * Resolves to the union in the module comment.
 */
async function apiRequest(path, opts = {}) {
  const { signal, rateLimit } = opts;
  const init = buildInit(opts);
  try {
    let resp = await send(path, init);
    let data = await readJSON(resp);
    if (resp.status === 429 && rateLimit) {
      const fromHeader = parseRetryAfter(header(resp, 'Retry-After'));
      const fromBody = data && typeof data.retry_after_s === 'number' && data.retry_after_s >= 0 ? data.retry_after_s : null;
      const waitS = fromHeader !== null ? fromHeader : fromBody;
      if (waitS !== null) {
        const capped = Math.min(waitS, rateLimit.maxWaitS ?? DEFAULT_MAX_WAIT_S);
        const onWait = typeof rateLimit.onWait === 'function' ? rateLimit.onWait : () => {};
        onWait(capped);
        try {
          await sleep(capped * 1000, signal);
          resp = await send(path, init);
          data = await readJSON(resp);
        } finally {
          onWait(null);
        }
      }
    }
    if (signal && signal.aborted) return { ok: false, reason: 'aborted' };
    return answerOf(resp, data);
  } catch (e) {
    if (e instanceof ApiPathError) throw e;
    if (isAbort(e, signal)) return { ok: false, reason: 'aborted' };
    return {
      ok: false,
      reason: 'network',
      message: tr('無法連線到 tenant-api。', 'Could not reach tenant-api.'),
    };
  }
}

/**
 * A write the page starts (create a group, delete it, …). `run(path, opts)`
 * is apiRequest with the page's reporting attached:
 *   - onError(message, result) for every failure but `aborted`. A network
 *     failure says the change was not sent; a refused path (a bug) is
 *     reported with its own text instead of being thrown into the click
 *     handler.
 *   - onWarning(message, result) for a committed STATE_RELOAD_FAILED.
 * Requests still in flight are aborted when the component unmounts.
 * `pending` counts writes in flight.
 */
function useApiMutation({ onError, onWarning } = {}) {
  const handlers = useRef({ onError, onWarning });
  handlers.current = { onError, onWarning };
  const controllers = useRef(new Set());
  const [pending, setPending] = useState(0);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    const live = controllers.current;
    return () => {
      mounted.current = false;
      for (const c of live) c.abort();
      live.clear();
    };
  }, []);

  const run = useCallback(async (path, opts = {}) => {
    const controller = new AbortController();
    controllers.current.add(controller);
    setPending((n) => n + 1);
    let result;
    try {
      result = await apiRequest(path, { ...opts, signal: controller.signal });
    } catch (e) {
      if (!(e instanceof ApiPathError)) throw e;
      result = { ok: false, reason: 'refused', message: e.message };
    } finally {
      controllers.current.delete(controller);
      if (mounted.current) setPending((n) => n - 1);
    }
    const { onError: err, onWarning: warn } = handlers.current;
    if (result.ok && result.committed) {
      if (warn) warn(result.warning, result);
    } else if (!result.ok && result.reason !== 'aborted' && err) {
      const message = result.reason === 'network'
        ? tr('無法連線到 tenant-api，變更沒有送出。', 'Could not reach tenant-api; the change was not sent.')
        : result.message;
      err(message, result);
    }
    return result;
  }, []);

  return { run, pending };
}

export { apiRequest, useApiMutation };
