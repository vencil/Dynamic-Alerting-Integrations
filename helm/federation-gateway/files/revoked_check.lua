-- federation-gateway Lua filter (ADR-404 §Gateway).
-- Rendered from the Helm chart (helm/federation-gateway). Runs AFTER
-- envoy.filters.http.jwt_authn, so by the time envoy_on_request fires the
-- JWT signature / exp / aud / iss are already cryptographically verified.
--
-- Per request it: (1) pulls the verified tenant_id / token_id claims,
-- (2) checks token_id against the revoked set, (3) wires the verified
-- tenant identity downstream, (4) exposes the rate-limit keys as headers
-- for the local_rate_limit filters that follow.
--
-- This filter runs BEFORE the rate limiters (it writes the keys they
-- need) and therefore before the buffer filter — it must not read the
-- request body. The IV-2f audit-query extraction (which needs the
-- buffered body) is a separate Lua filter, audit_extract.lua, placed
-- after the buffer so a rejected request is never buffered.

local MODE = "{{ .Values.mode }}"
local REVOKED_FILE = "/etc/revoked/{{ .Values.revokedSet.key }}"
local RELOAD_INTERVAL = {{ .Values.revokedSet.reloadIntervalSeconds }}
-- What to do when the revoked file is ABSENT (#996): "keep" | "deny" | "allow".
-- Validated at render time (federation-gateway.revokedOnMissing), so no other
-- value can reach this filter. See the missing branch in reload_revoked.
local ON_MISSING = "{{ include "federation-gateway.revokedOnMissing" . }}"
-- The revoked.txt line contract, templated from the chart
-- (`revokedSet.tokenIdPattern`) — deliberately NOT hard-coded here.
-- revoked.txt has two independently-implemented readers, this filter and
-- the ADR-406 reconciler; a copy of the contract living in each script is
-- exactly the drift #1235 is about, so the chart owns the value and the
-- scripts consume it. See values.yaml for the cross-language agreement
-- check and its limits.
local TOKEN_ID_PATTERN = {{ .Values.revokedSet.tokenIdPattern | quote }}
local JWT_NS = "envoy.filters.http.jwt_authn"
local PAYLOAD_KEY = "fed_payload"
-- Log-store credential (#1295): victorialogs mode with
-- victorialogs.auth.existingSecret set. nil = send none.
{{- if include "federation-gateway.victorialogsAuth" . }}
local VL_AUTH_USER = {{ include "federation-gateway.vlAuthUser" . | quote }}
local VL_AUTH_FILE = "/etc/victorialogs-auth/password"
{{- else }}
local VL_AUTH_USER = nil
local VL_AUTH_FILE = nil
{{- end }}

-- Per-worker revoked-set cache. Declared at module scope, so it persists
-- for the life of this worker thread. Envoy's Lua filter has no
-- cross-worker shared dictionary and no timer API, so each worker keeps
-- its own copy and reloads it on a time gate (see envoy_on_request).
local revoked = {}
local revoked_loaded_at = 0
-- true once THIS worker has assigned `revoked` from a file that parsed
-- cleanly. Per worker and per process, like the cache itself: a restart or a
-- new pod starts at false. It decides what "keep" can keep (nothing, before
-- the first good load) and when "deny" refuses requests.
local revoked_ever_loaded = false

-- ── Ids this worker saw in the file and then saw LEAVE it (#1322) ────────
-- Two things take an id out of revoked.txt: tenant-api dropping it once its
-- token has expired, and someone undoing the revocation. The second is the
-- ADR-406 attack, and it can be over before the reconciler's next 300s pass.
-- So an id that left stays refused here. An expired token never reaches this
-- filter (jwt_authn rejected it), so keeping its id costs memory only; a
-- token that is still valid and whose id left the file was un-revoked.
--   withdrawn[id]        → its position in the queue below
--   withdrawn_queue[pos] → {id, when it left}, oldest at withdrawn_head
-- An id that returns to the file stays listed here: `revoked` is asked first.
--
-- Bounded, because whoever can rewrite the file can also churn it: beyond
-- WITHDRAWN_MAX the oldest entry is forgotten, and forgetting one that left
-- less than WITHDRAWN_QUIET_AGE ago is reported like a use of it. Ids longer
-- than WITHDRAWN_ID_MAX are not remembered: tenant-api issues 36 characters,
-- and the line contract sets no length, so they could only be there to fill
-- this worker's memory. WITHDRAWN_QUIET_AGE assumes a token lives at most 24h,
-- as the reconciler's look-back does (ADR-406).
--
-- ⛔ WHAT THIS DOES NOT COVER: the memory is per worker and per process. A
-- worker that never loaded the id (idle while it was in the file, or started
-- after it left) has nothing to compare against and forwards the token.
local WITHDRAWN_MAX = 20000
local WITHDRAWN_ID_MAX = 128
local WITHDRAWN_QUIET_AGE = 86400
-- Seconds of validity a token must have left before its missing id counts as
-- an un-revoke: tenant-api drops the id at `exp` by ITS clock. Same margin as
-- the reconciler's --skew-margin default.
local WITHDRAWN_EXP_MARGIN = 120
local withdrawn = {}
local withdrawn_queue = {}
local withdrawn_head, withdrawn_tail = 1, 0
local withdrawn_warned_at = 0

-- remember_withdrawn records every id of `revoked` that `set`, the file as
-- just read, no longer has. Returns how many recently withdrawn ids it had to
-- forget to stay under WITHDRAWN_MAX.
local function remember_withdrawn(set, now)
  for id in pairs(revoked) do
    if not set[id] and #id <= WITHDRAWN_ID_MAX then
      withdrawn_tail = withdrawn_tail + 1
      withdrawn_queue[withdrawn_tail] = {id, now}
      withdrawn[id] = withdrawn_tail
    end
  end
  local forgotten = 0
  while withdrawn_tail - withdrawn_head + 1 > WITHDRAWN_MAX do
    local entry = withdrawn_queue[withdrawn_head]
    withdrawn_queue[withdrawn_head] = nil
    -- A later position means the id returned and left again; that entry holds it.
    if withdrawn[entry[1]] == withdrawn_head then
      withdrawn[entry[1]] = nil
      if not set[entry[1]] and now - entry[2] < WITHDRAWN_QUIET_AGE then
        forgotten = forgotten + 1
      end
    end
    withdrawn_head = withdrawn_head + 1
  end
  return forgotten
end

-- reload_revoked re-reads the revoked-token file into `revoked`.
-- The file is a key of the tenant-federation-store ConfigMap, mounted as
-- a projected volume — projected volumes are tmpfs (memory) backed, so
-- this read is a microsecond memory copy, not a disk seek. It is gated to
-- once per RELOAD_INTERVAL per worker, so it never stalls the hot path.
--
-- The whole read is wrapped in pcall: io.open returns nil on failure (a
-- missing file is handled), but file:lines() can RAISE on a mid-read error
-- (a projected-volume swap, an odd inode/permission state). An uncaught
-- Lua error would make Envoy 500 the request — pcall keeps it fail-open.
--
-- ── Line contract (#1235 / TRK-349) ─────────────────────────────────
-- Every non-empty line must match TOKEN_ID_PATTERN VERBATIM. There is no
-- normalisation step any more: the previous version rewrote each line
-- before comparing it, and that rewriting is what let this reader and the
-- ADR-406 reconciler derive DIFFERENT token sets from the SAME file (the
-- two readers disagreed on where a line ends and on what counts as
-- whitespace). The only tolerated deviation is a single trailing CR, so a
-- CRLF-written file is still read identically by both — every other byte
-- is compared as-is.
--
-- "Verbatim" is a claim about BYTES, so how the file is read matters as
-- much as what the pattern says — see the read loop below. THIS reader's
-- behaviour is only observable in federation-e2e S10, the NEGATIVE
-- scenario, which runs the real filter inside real Envoy; S11 (the
-- positive equivalence case) does not distinguish the previous reader
-- from this one and is therefore no guard against the drift class this
-- comment is about. Breadth over the byte space lives in the conformance
-- matrix in tests/ops/test_revoked_set_contract.py, which exercises the
-- reconciler's reader.
--
-- A line that violates the contract DISCARDS THE WHOLE RELOAD: `revoked`
-- is left untouched, so the set loaded before the file changed stays in
-- force and a token revoked in that earlier set keeps being rejected.
-- This is not a new failure mode — it is the same disposition the
-- mid-read pcall path has always had (the assignment simply never
-- happens) — applied to a newly-detected class of bad input.
--
-- ⛔ ASYMMETRY WITH THE RECONCILER — INTENTIONAL, DO NOT "UNIFY".
-- This end keeps its previous set because it is the ENFORCEMENT plane:
-- holding the older, pre-tamper set is what makes the attack ineffective.
-- The detection end (scripts/tools/ops/_federation_revocation_reconciler.py
-- `parse_revoked_file`) must NOT do this — it has to let the rejected id be
-- ABSENT from the live set it reports, because that absence is what raises
-- TamperSuspected. Harmonising the two ends would silently delete the
-- detection while every test still passed.
--
-- COLD START: if the very FIRST load hits a contract violation there is no
-- previous set to keep, so `revoked` stays at its initial empty value —
-- the same posture as a missing file on a worker that never loaded one
-- (fail OPEN, ADR-406 §相鄰破口), unless ON_MISSING is "deny", which refuses
-- requests until this worker has loaded a set (see envoy_on_request).
local function reload_revoked(handle, now)
  local rejected = false
  local missing = false
  local forgotten = 0
  local ok, err = pcall(function()
    local f = io.open(REVOKED_FILE, "rb")
    if not f then
      -- The file is gone (or cannot be opened). ADR-406 §相鄰破口 names
      -- "delete/unmount the projected key" as the attack, so by default this
      -- branch does what the two error paths below do: it KEEPS the last set
      -- this worker loaded (last-known-good, #996) and revoked tokens stay
      -- rejected. Only ON_MISSING = "allow" — the pre-#996 behaviour, kept
      -- for compatibility — clears the set, after which every revoked token
      -- is honoured until its TTL. A worker that never loaded a set has
      -- nothing to keep: it enforces the initial empty set ("keep") or
      -- refuses requests ("deny", in envoy_on_request).
      -- The signal is flagged here and emitted outside the pcall, because a
      -- `return` inside pcall is a SUCCESS: `ok` stays true and neither other
      -- warning fires. That is exactly how this path stayed silent (#1236 /
      -- TRK-350). Keeping the set does not make the warning optional: the
      -- file being gone is still the attack shape, and revocations made after
      -- the last load are not in force.
      if ON_MISSING == "allow" then
        revoked = {}
        withdrawn, withdrawn_queue = {}, {}
        withdrawn_head, withdrawn_tail = 1, 0
      end
      missing = true
      return
    end
    -- ⛔ READ THE WHOLE FILE AND SPLIT IT HERE. Do NOT go back to the
    -- line iterator: its readline is C-STRING based, so the "line" it
    -- hands back is not always the bytes that are on disk. Measured
    -- against the real filter running in Envoy, one byte class produced
    -- THREE different outcomes depending on where in the line it sat —
    -- including two where the reload SUCCEEDED while silently resolving a
    -- different token set than the detection plane resolved from the same
    -- file. That is the #1235 divergence itself, one layer below the
    -- pattern check. read("*a"), string.find(..., plain) and string.sub
    -- are all LENGTH-based, so this loop sees the file verbatim.
    local data = f:read("*a")
    f:close()
    local set = {}
    local pos, size = 1, #data
    while pos <= size do
      local nl = string.find(data, "\n", pos, true)
      local line = string.sub(data, pos, (nl or (size + 1)) - 1)
      -- The one tolerated deviation: a single trailing CR, so a
      -- CRLF-written file yields the same ids on both ends.
      if string.sub(line, -1) == "\r" then
        line = string.sub(line, 1, -2)
      end
      if line ~= "" then
        if not string.match(line, TOKEN_ID_PATTERN) then
          rejected = true
          break
        end
        set[line] = true
      end
      if not nl then break end
      pos = nl + 1
    end
    if rejected then
      -- Deliberately do NOT assign `revoked`: keep the previous set.
      return
    end
    forgotten = remember_withdrawn(set, now)
    revoked = set
    revoked_ever_loaded = true
  end)
  -- Advance the gate even on failure so a broken read does not re-attempt
  -- on every request. On a hard IO error the previous revoked set is kept
  -- and the gateway keeps serving — fail OPEN, never 500. The 4h token TTL
  -- still bounds exposure.
  revoked_loaded_at = now
  if not ok then
    handle:logWarn("federation: revoked-set reload failed: " .. tostring(err))
  elseif rejected then
    -- ⛔ MUST stay textually distinct from the OTHER THREE warnings here. Each
    -- feeds its own gauge and its own alert, because the four mean different
    -- things about what is being let through right now:
    --   reload failed  → could not read it; PREVIOUS set still enforced
    --   rejected (this) → read it and refused it; PREVIOUS set still enforced
    --   missing        → file is gone; posture per ON_MISSING (the suffix
    --                    says which): last set kept, EMPTY set, or refusing
    --   withdrawn      → the file is fine; an id LEFT it while its token was
    --                    still valid, and is refused from memory (#1322)
    -- An IR that reads any two of them as the same signal draws the opposite
    -- conclusion about the current posture. The reconciler asserts all four
    -- literals are pairwise non-substrings, in both directions.
    -- The offending line is NOT logged (ADR-406 §事件不帶租戶識別碼 + the private advisory).
    handle:logWarn(
      "federation: revoked-set rejected: line does not match the token-id contract; " ..
      "keeping the previously loaded set")
  elseif missing then
    -- The file is gone (#1236 / TRK-350, #996). Emitted unconditionally, in
    -- EVERY mode — including "keep" with a set still in force. ⛔ Do not gate
    -- it on "have we ever loaded it before" or on the mode: such a gate would
    -- be silent in precisely the case that matters most (a worker that comes
    -- up into a missing file has no previous set and enforces nothing), and
    -- any gate keyed on per-worker memory also resets on every rollout,
    -- letting a firing alert resolve itself while the condition persists.
    -- The prefix is the one phrase FederationGatewayRevokedSetMissing counts;
    -- only the suffix varies, and it states the posture actually in force.
    -- The path is already rate-limited to once per RELOAD_INTERVAL per worker
    -- by the time gate above, so it cannot flood.
    local posture
    if ON_MISSING == "allow" then
      posture = "; enforcing an EMPTY set (onMissing=allow) — every revoked token is honoured until its TTL"
    elseif revoked_ever_loaded then
      posture = "; keeping the last loaded set (onMissing=" .. ON_MISSING ..
        ") — revocations made after that load are NOT in force"
    elseif ON_MISSING == "deny" then
      posture = "; no set was ever loaded, so every request is refused with 503 (onMissing=deny)"
    else
      posture = "; no set was ever loaded, so enforcing an EMPTY set (onMissing=keep) — " ..
        "every revoked token is honoured until its TTL"
    end
    handle:logWarn(
      "federation: revoked-set missing: " .. REVOKED_FILE .. " is absent" .. posture)
  elseif forgotten > 0 then
    -- Counted with the un-revokes: from here on this worker would forward
    -- those ids, and an ordinary release of tokens does not churn
    -- WITHDRAWN_MAX ids within WITHDRAWN_QUIET_AGE.
    handle:logWarn(
      "federation: revoked-set withdrawn: " .. forgotten .. " recently withdrawn id(s) forgotten, " ..
      "more than " .. WITHDRAWN_MAX .. " ids left the file; they are no longer refused here")
  end
end

-- Per-worker cache of the Authorization value toward the log store (#1295).
local vl_auth_header = nil
local vl_auth_loaded_at = 0

-- reload_vl_auth re-reads the mounted password on the revoked-set cadence, so
-- a rotated Secret reaches every worker without a restart. The password is
-- used byte-for-byte (vmauth compares it as-is). A failed read KEEPS the
-- previous value: a rotation mid-swap must not cut the store off.
local function reload_vl_auth(handle, now)
  vl_auth_loaded_at = now
  local ok, value = pcall(function()
    local f = io.open(VL_AUTH_FILE, "rb")
    if not f then
      return nil
    end
    local data = f:read("*a")
    f:close()
    return data
  end)
  if ok and value and value ~= "" then
    vl_auth_header = "Basic " .. handle:base64Escape(VL_AUTH_USER .. ":" .. value)
  else
    handle:logWarn("federation: log-store credential unreadable: " .. VL_AUTH_FILE ..
      (vl_auth_header and "; keeping the previous one" or "; refusing log queries"))
  end
end

function envoy_on_request(handle)
  local meta = handle:streamInfo():dynamicMetadata():get(JWT_NS)
  local payload = meta and meta[PAYLOAD_KEY]
  if not payload or not payload.tenant_id or not payload.token_id then
    -- jwt_authn verified the signature but the federation claims are
    -- absent — not a token this gateway should forward.
    handle:respond({[":status"] = "401"}, "federation: missing tenant/token claim")
    return
  end
  local tenant_id = tostring(payload.tenant_id)
  local token_id = tostring(payload.token_id)

  local now = os.time()
  if now - revoked_loaded_at >= RELOAD_INTERVAL then
    reload_revoked(handle, now)
  end
  -- onMissing=deny (#996): until this worker has loaded a set at least once,
  -- it cannot tell a revoked token from a live one, so it refuses rather than
  -- forwards. Covers every way the first load can fail (file absent,
  -- unreadable, or refused by the line contract), not just "absent": a
  -- fail-closed opt-in that one of those three still opened would be a hole.
  -- 503, not 403: the token was not judged and may well be valid — the
  -- gateway is missing the data it needs to judge it, which is a temporary
  -- condition on this side (same reasoning as the log-store credential 503
  -- below). The next reload attempt is RELOAD_INTERVAL away at most.
  if ON_MISSING == "deny" and not revoked_ever_loaded then
    handle:respond({[":status"] = "503"}, "federation: revocation list unavailable")
    return
  end
  if revoked[token_id] then
    handle:respond({[":status"] = "403"}, "federation: token revoked")
    return
  end
  if withdrawn[token_id] then
    -- Refused whatever `exp` says; only the warning needs the margin. Gated
    -- like the reload, since a caller can repeat this request at will. The id
    -- is opaque (ADR-406 §事件不帶租戶識別碼) and is what the responder needs.
    local exp = tonumber(payload.exp)
    if (exp == nil or exp - now > WITHDRAWN_EXP_MARGIN)
        and now - withdrawn_warned_at >= RELOAD_INTERVAL then
      withdrawn_warned_at = now
      handle:logWarn(
        "federation: revoked-set withdrawn: " .. token_id .. " left the revoked set " ..
        "before its token expired; still refused by this worker")
    end
    handle:respond({[":status"] = "403"}, "federation: token revoked")
    return
  end

  -- Wire the verified identity downstream. replace() OVERWRITES any
  -- client-supplied copy of these headers, so header spoofing
  -- (a tenant sending its own x-tenant-id) is structurally impossible.
  --   x-fed-token-id — internal; the per-token rate-limit key. Stripped
  --                    before the upstream by request_headers_to_remove.
  --   x-tenant-id    — the per-tenant rate-limit key, and the trusted
  --                    header the Layer 3 prom-label-proxy injects from.
  handle:headers():replace("x-fed-token-id", token_id)
  handle:headers():replace("x-tenant-id", tenant_id)

  if MODE == "vm-cluster" then
    -- VictoriaMetrics cluster isolation is accountID-path routing, not
    -- label injection: the ONLY thing that scopes a request is the account
    -- in the path vmselect receives. So this branch forwards a path it wrote
    -- itself or nothing: a client path outside /api/v1/ (for example
    -- /select/<another account>/prometheus/…) used to go upstream verbatim.
    --
    -- Here and not as an envoy.yaml route: rewriting :path clears the route
    -- cache, so the routes match the REWRITTEN path and would have to allow
    -- /select/…, which is exactly what a client must not send. envoy.yaml has
    -- already canonicalised the path (`..`, `//`, %2F), so the prefix cannot
    -- be walked out of again behind this check.
    local path = handle:headers():get(":path")
    if not path or path:sub(1, 8) ~= "/api/v1/" then
      handle:respond(
        {[":status"] = "403"},
        "federation gateway: endpoint not permitted for tenant metrics query; only /api/v1/ is allowed")
      return
    end
    -- With -vmalert.proxyURL set, vmselect hands these three to vmalert and
    -- drops the account from the path, so the rewrite does not scope them.
    -- The gateway cannot see that flag; without it they are empty stubs.
    local endpoint = path:match("^/api/v1/([^/?]*)")
    if endpoint == "rules" or endpoint == "alerts" or endpoint == "notifiers" then
      handle:respond(
        {[":status"] = "403"},
        "federation gateway: endpoint not permitted for tenant metrics query; vmselect does not scope it to an account")
      return
    end
    -- The account segment is a uint32 to vmselect, with one exception: the
    -- word `multitenant` reads EVERY account. Accept only a canonical number
    -- (no 0, VictoriaMetrics' default account; no leading zero, which would
    -- alias another account), so no tenant id can mean anything else there.
    if not tenant_id:match("^[1-9]%d*$") or tonumber(tenant_id) > 4294967295 then
      handle:respond(
        {[":status"] = "403"},
        "federation gateway: tenant id is not a VictoriaMetrics accountID")
      return
    end
    handle:headers():replace(
      ":path", "/select/" .. tenant_id .. "/prometheus" .. path)
  end

  if MODE == "victorialogs" then
    -- ADR-405 tenant log query: VictoriaLogs isolates by the native
    -- (AccountID, ProjectID) header pair. This Lua is the PRIMARY
    -- fail-closed defence for the Null-Claim Trap.
    --
    -- Why fail-closed HERE and not at the route layer: VictoriaLogs
    -- defaults a request with NO AccountID header to AccountID 0 — the
    -- PLATFORM partition. So a token missing a valid account_id claim must
    -- NEVER reach the upstream, or the tenant reads platform-operational
    -- logs = cross-tenant breach. The Lua holds the already-verified claim
    -- and can reject deterministically, with no dependence on route-cache
    -- timing. jwt_authn has already enforced the `tenant-federation-logs`
    -- audience (a metrics token 401s before this runs); this is the
    -- in-depth check that the federation-logs claim is actually well-formed.
    local account_id = payload.account_id
    -- Fail-closed validation. Accept ONLY a whole number in the valid
    -- VictoriaLogs AccountID range [1000, 2^32-1]:
    --   * nil / empty / non-numeric          -> tonumber returns nil -> reject
    --   * < 1000  (the 0–999 reserved band;     0 = platform partition) -> reject
    --   * non-integer ("12.5")                -> floor mismatch         -> reject
    --   * > 2^32-1 (AccountID is uint32; e.g. "9e9" parses but overflows) -> reject
    -- tonumber tolerates a string OR a numeric JSON claim (jwt_authn may
    -- surface either) and trims surrounding whitespace.
    local n = account_id ~= nil and tonumber(account_id) or nil
    if n == nil or n < 1000 or n > 4294967295 or n ~= math.floor(n) then
      handle:respond(
        {[":status"] = "403"},
        "federation: missing or invalid account_id claim for log query")
      return
    end
    -- Inject the verified tenant headers. replace() OVERWRITES any
    -- client-supplied AccountID/ProjectID — the verified value always wins,
    -- so spoofing is closed at injection (NO route/vhost
    -- request_headers_to_remove for these two: that removal runs in the
    -- router AFTER this Lua and would delete the value we just set).
    --   AccountID — the verified numeric tenant partition (stringified).
    --   ProjectID — pinned 0: ADR-405 §租戶分區隔離, the platform's
    --               operational log about this tenant. Phase 2 capability
    --               (a) (the tenant's own application logs) will use 1;
    --               this PR is (b)-only and hard-codes 0 by design.
    handle:headers():replace("AccountID", string.format("%d", n))
    handle:headers():replace("ProjectID", "0")

    -- Authenticate to the store's vmauth as this gateway (#1295). replace()
    -- overwrites whatever a client sent; jwt_authn has already removed the
    -- bearer token it verified. With a credential configured but never
    -- loaded, refuse rather than forward without one: under auth.mode
    -- enforce that would 401 every tenant with a message about a header
    -- they did not send.
    if VL_AUTH_FILE then
      -- Same time gate as the revoked set, including after a failed read:
      -- retrying per request would put a file open and a warning on the
      -- hot path of every refused query.
      if now - vl_auth_loaded_at >= RELOAD_INTERVAL then
        reload_vl_auth(handle, now)
      end
      if vl_auth_header == nil then
        handle:respond({[":status"] = "503"}, "federation: log store credential unavailable")
        return
      end
      handle:headers():replace("authorization", vl_auth_header)
    end
  end
end
