"""Federation E2E scenarios — ADR-404 (#516).

Each test walks a real request through the gateway -> proxy -> storage
chain. See README for the design and the fidelity boundary.

Tenant assignment is deliberate: the data scenarios (S1/S2/S7/S8/S9)
share the `db-a` bucket and stay far under the rendered 30/min
per-tenant rate limit; the rate-limit / payload / revocation scenarios
use their own throwaway tenants so they cannot deplete each other's
bucket.
"""
import http.client
import json
import re
import subprocess
import time

import pytest

from helpers import (GATEWAY_WITHDRAWN_PHRASE, RENDERED, REVOKED_FILE, assert_eventually, expect_positive,
                     expect_status, fresh_rsa_pem, gateway_request,
                     audit_counter, query, raw_get, reconciler_read,
                     result_series, sign_token, tenants_in, write_revoked)


def _reload_interval():
    """The reload gate the harness actually rendered into the filter.

    Derived, never hard-coded. S10 has to outwait a reload to mean anything,
    and if the runner's `--set revokedSet.reloadIntervalSeconds` ever moves
    past a hard-coded sleep the scenario stops observing a reload at all —
    and passes, because "still 403" is also what the un-reloaded previous
    set looks like. A vacuous green is the one failure mode this scenario
    cannot afford.
    """
    lua = (RENDERED / "revoked_check.lua").read_text(encoding="utf-8")
    m = re.search(r"^local RELOAD_INTERVAL = (\d+)", lua, re.M)
    assert m, "could not read RELOAD_INTERVAL out of the rendered filter"
    return int(m.group(1))


def test_s1_happy_path(gateway_url, signer):
    """S1 — a signed token walks the full chain: gateway verifies the
    RS256 JWT, proxy injects {tenant="db-a"}, storage answers."""
    _, token = signer("db-a")
    resp = query(gateway_url, token, "process_open_fds")
    assert resp.status_code == 200, resp.text
    assert result_series(resp), "expected db-a series in the result"
    assert tenants_in(resp) == {"db-a"}


def test_s2_cross_tenant_isolation(gateway_url, signer):
    """S2 — a db-a token cannot reach db-b data on the query path: an
    explicit {tenant="db-b"} selector is rewritten back to db-a, and a
    bare selector returns only db-a series. Metadata-API isolation and
    the full HTTP-API surface audit are S9."""
    _, token = signer("db-a")

    # An explicit cross-tenant selector is forced back to db-a by the
    # proxy's label injection — zero db-b leak.
    resp = query(gateway_url, token, 'process_open_fds{tenant="db-b"}')
    assert resp.status_code == 200, resp.text
    assert "db-b" not in tenants_in(resp)

    # A bare selector returns ONLY db-a series.
    resp2 = query(gateway_url, token, "http_requests_total")
    assert resp2.status_code == 200, resp2.text
    assert tenants_in(resp2) == {"db-a"}


def test_s3_jwt_enforcement(gateway_url, signer):
    """S3 — the gateway rejects a missing token, a forged signature, a
    wrong issuer, and an expired token, all with 401 (before any tenant
    wiring)."""
    params = {"query": "process_open_fds"}

    # No Authorization header.
    no_token = gateway_request(gateway_url, "/api/v1/query", params=params)
    assert no_token.status_code == 401, no_token.status_code

    # Forged signature — signed with a fresh key NOT in the gateway JWKS,
    # but carrying the real kid so jwt_authn selects the right key and
    # the signature check is what fails.
    _, forged = sign_token("db-a", private_key_pem=fresh_rsa_pem(),
                           kid=signer.kid)
    bad_sig = gateway_request(gateway_url, "/api/v1/query", token=forged,
                              params=params)
    assert bad_sig.status_code == 401, bad_sig.status_code

    # Wrong issuer — correctly signed, but iss != tenant-api.
    _, wrong_iss = signer("db-a", iss="evil-issuer")
    bad_iss = gateway_request(gateway_url, "/api/v1/query", token=wrong_iss,
                              params=params)
    assert bad_iss.status_code == 401, bad_iss.status_code

    # Expired token — exp is an hour in the past, far beyond the 60s
    # jwt_authn clock-skew leeway (jwt.clockSkewSeconds), so the verdict
    # is unambiguous. The short token TTL is the security backstop —
    # there is no server-side allowlist — so exp enforcement is asserted
    # explicitly; an over-wide clock skew would also surface here.
    _, expired = signer("db-a", ttl_seconds=-3600)
    expired_resp = gateway_request(gateway_url, "/api/v1/query",
                                   token=expired, params=params)
    assert expired_resp.status_code == 401, expired_resp.status_code


def test_s4_revocation_propagation(gateway_url, signer):
    """S4 — revoking a token (writing its id to the revoked set) makes
    the gateway reject it after the Lua's reload interval. Tests the
    gateway revocation LOGIC; the kubelet projected-volume swap is out of
    scope (README §fidelity boundary)."""
    token_id, token = signer("s4-revoke")
    revoked_file = REVOKED_FILE

    # The token works before revocation.
    expect_status(query(gateway_url, token, "process_open_fds"), 200)

    try:
        # Revoke: rewrite the bind-mounted revoked.txt in place (same
        # inode, so the gateway container sees it). The Lua re-reads on
        # its reload gate (rendered to 2s for the E2E). newline="\n" is
        # pinned so a Windows-host driver writes a Unix revoked set (no
        # CR), matching what tenant-api writes in production.
        revoked_file.write_text(token_id + "\n", newline="\n")

        # After the reload interval the gateway rejects it. Poll slowly
        # (1s) so this probe does not itself deplete the rate limiter.
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, token, "process_open_fds"), 403),
            timeout=12.0, interval=1.0,
            desc="revoked token rejected with 403")
    finally:
        # Reset so a stale id cannot affect a re-run.
        revoked_file.write_text("")


def test_s5_sybil_rate_limit(gateway_url, audit_metrics_url, signer):
    """S5 — Sybil: one tenant round-robins multiple tokens to try to
    multiply its quota. The per-token limiter is generous; the per-tenant
    limiter (rendered 30/min) is the ceiling, so 40 requests yield 429s.
    The audit metric records them as `rate_limited`."""
    tokens = [signer("s5-sybil")[1] for _ in range(3)]
    statuses = [
        query(gateway_url, tokens[i % len(tokens)],
              "process_open_fds").status_code
        for i in range(40)
    ]
    assert 429 in statuses, f"per-tenant limiter never tripped: {statuses}"
    assert 200 in statuses, f"no request got through: {statuses}"

    # The audit pipeline records the throttled requests (the audit-metrics
    # sidecar buckets HTTP 429 -> rate_limited). Async — allow the pipeline lag.
    assert_eventually(
        lambda: expect_positive(
            audit_counter(audit_metrics_url, "tenant_federation_requests_total",
                          tenant="s5-sybil", status="rate_limited"),
            "rate_limited count"),
        timeout=20.0, desc="audit metric records rate_limited")

    # Each audit row says whether the request got past the per-tenant limiter
    # (`admitted`), which Vector's tenant projection keys its per-tenant budget
    # on: every 200 carries the mark, no limiter 429 does (#4592). S5 sends
    # sequentially, so every 429 here is the limiter's (the in-flight cap's
    # 429 comes after the mark and would carry it).
    def marked():
        rows = _audit_rows("s5-sybil")
        ok = [r.get("admitted") for r in rows if str(r.get("status")) == "200"]
        refused = [r.get("admitted") for r in rows if str(r.get("status")) == "429"]
        assert ok and refused, f"no 200 or no 429 row for s5-sybil yet: {len(ok)}, {len(refused)}"
        assert set(ok) == {"true"}, f"a 200 row without the admitted mark: {sorted(map(str, set(ok)))}"
        assert "true" not in refused, "a 429 row carries the admitted mark"
    assert_eventually(marked, timeout=15.0, desc="audit rows carry the admitted mark")


def _audit_rows(tenant):
    """The gateway's file audit log (auditLog.path, mounted at
    rendered/audit-log), one dict per JSON line, for one tenant."""
    path = RENDERED / "audit-log" / "audit.log"
    rows = []
    for raw in (path.read_text(encoding="utf-8", errors="replace").splitlines()
                if path.exists() else []):
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if row.get("tenant_id") == tenant:
            rows.append(row)
    return rows


def test_s6_oversized_payload(gateway_url, signer):
    """S6 — a 1.5 MiB request body exceeds the Envoy buffer filter's
    1 MiB cap and is rejected with 413 (a single request, so it is never
    rate-limited — the buffer filter sits after the rate limiters)."""
    _, token = signer("s6-payload")
    oversized = "x" * (1_500_000)  # 1.5 MiB, over the 1 MiB buffer cap
    resp = gateway_request(
        gateway_url, "/api/v1/query", token=token, method="POST",
        data="query=" + oversized,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert resp.status_code == 413, (resp.status_code, resp.text[:200])


def test_s7_storage_cap(gateway_url, audit_metrics_url, signer):
    """S7 — a query touching every series (16 for db-a) exceeds the
    deliberately-low --query.max-samples (12) and the storage backend
    rejects it with 422; the audit metric records it as `bad_request`."""
    _, token = signer("db-a")
    resp = query(gateway_url, token, '{__name__=~".+"}')
    assert resp.status_code == 422, (resp.status_code, resp.text[:200])

    # The audit-metrics sidecar buckets HTTP 422 -> bad_request. Async — allow the pipeline lag.
    assert_eventually(
        lambda: expect_positive(
            audit_counter(audit_metrics_url, "tenant_federation_requests_total",
                          tenant="db-a", status="bad_request"),
            "bad_request count"),
        timeout=20.0, desc="audit metric records bad_request")


def test_s8_remote_read_blocked(gateway_url, signer):
    """S8 — Prometheus remote_read cannot be tenant-scoped by the Layer 3
    proxy, so the gateway 403s /api/v1/read and every path variant
    (a trailing slash must not slip past the guard)."""
    _, token = signer("db-a")
    for path in ("/api/v1/read", "/api/v1/read/", "/api/v1//read"):
        resp = gateway_request(gateway_url, path, token=token,
                               method="POST", data=b"")
        assert resp.status_code == 403, (path, resp.status_code)


def test_s9_metadata_api_surface(gateway_url, signer):
    """S9 — full Prom HTTP API surface audit (IV-2g, #512). Two
    guarantees: (a) every endpoint prom-label-proxy serves — query,
    metadata, rules/alerts — is tenant-scoped, so a db-a token sees
    zero db-b topology; (b) every
    endpoint it does NOT scope (platform internals, admin, scrape
    topology, the remote_write ingest path) is unreachable — never a
    200 — so nothing leaks, and nothing can be written, by passthrough.
    See README §Metadata API surface audit for the table."""
    _, token = signer("db-a")

    # (a) Metadata endpoints are tenant-scoped.
    # /series over EVERY series — each row carries only the db-a tenant.
    series = gateway_request(gateway_url, "/api/v1/series", token=token,
                             params={"match[]": '{__name__=~".+"}'})
    assert series.status_code == 200, series.text
    rows = series.json()["data"]
    assert rows, "expected db-a series"
    leaked = [s for s in rows if s.get("tenant") != "db-a"]
    assert not leaked, f"cross-tenant series leaked via /series: {leaked}"

    # A multi-valued match[] is a union of selectors — prom-label-proxy
    # must rewrite EVERY element, not just the first. A second matcher
    # that explicitly asks for {tenant="db-b"} must still come back
    # scoped to db-a (the proxy overrides the tenant matcher).
    multi = gateway_request(
        gateway_url, "/api/v1/series", token=token,
        params=[("match[]", "process_open_fds"),
                ("match[]", '{tenant="db-b"}')])
    assert multi.status_code == 200, multi.text
    multi_leak = [s for s in multi.json()["data"]
                  if s.get("tenant") != "db-a"]
    assert not multi_leak, f"multi match[] bypass leaked db-b: {multi_leak}"

    # /label/tenant/values is the definitive cross-tenant signal — the
    # db-a token must see its own tenant value and no other.
    values = gateway_request(gateway_url, "/api/v1/label/tenant/values",
                             token=token)
    assert values.status_code == 200, values.text
    assert values.json()["data"] == ["db-a"], values.json()

    # /labels is served and scoped (label *names* are tenant-agnostic;
    # the leak surface is label values, asserted above).
    labels = gateway_request(gateway_url, "/api/v1/labels", token=token)
    assert labels.status_code == 200, labels.text

    # /rules and /alerts are served and tenant-filtered by the proxy —
    # they must stay served (200), not regress to a 404 or, worse, a
    # passthrough that would expose the platform's own rule PromQL.
    # (The E2E loads no rule files, so this asserts the proxy keeps
    # them on its allowlist; the filtering depth is the proxy's own
    # documented behaviour.)
    for path in ("/api/v1/rules", "/api/v1/alerts"):
        resp = gateway_request(gateway_url, path, token=token)
        assert resp.status_code == 200, (path, resp.status_code, resp.text)

    # (b) Un-scopable endpoints are unreachable. prom-label-proxy
    # registers handlers only for the APIs it can tenant-scope and 404s
    # everything else — it never passes an unknown path through. This
    # asserts that allowlist holds, so a future passthrough handler
    # (a platform-topology or admin leak) is caught as a regression.
    for path, method in (
        ("/api/v1/targets", "GET"),                    # scrape topology
        ("/api/v1/metadata", "GET"),                   # metric-name catalogue
        ("/api/v1/status/config", "GET"),              # platform prometheus.yml
        ("/api/v1/status/tsdb", "GET"),                # TSDB cardinality stats
        ("/api/v1/admin/tsdb/delete_series", "POST"),  # destructive admin
        ("/api/v1/write", "POST"),                     # remote_write ingest
    ):
        resp = gateway_request(gateway_url, path, token=token, method=method,
                               data=b"" if method == "POST" else None)
        assert resp.status_code != 200, \
            f"{path} reachable (HTTP {resp.status_code}) — topology/admin leak"
        assert resp.status_code in (403, 404), (path, resp.status_code)


def test_s10_contract_violating_revoked_set_is_refused(gateway_url, signer):
    """S10 — revoked.txt line contract, negative half (#1235 / TRK-349).

    revoked.txt has two independently-implemented readers: the gateway Lua
    filter (enforcement) and the ADR-406 reconciler (detection). They must
    accept exactly the same lines as token ids, or the same file can mean
    different things to each end and ADR-406's detection argument collapses.
    This scenario feeds the SAME bytes to both — the real LuaJIT filter
    running in Envoy, and the real reconciler parser.

    ⛔ Their DISPOSITIONS differ on purpose, and that is asserted here too:
      * the gateway refuses the whole file and keeps the set it had already
        loaded, so a token revoked before the swap stays rejected — that is
        what makes the attempt ineffective;
      * the reconciler leaves that id ABSENT from the live set, because the
        absence is what raises TamperSuspected.
    Making the two behave alike would delete the detection silently.
    """
    kept_id, kept_tok = signer("s10-contract")     # revoked BEFORE the tamper
    ghost_id, ghost_tok = signer("s10-contract")   # only ever in a bad line
    revoked_file = REVOKED_FILE
    interval = _reload_interval()
    settle = interval * 2 + 1.5

    # A contract-violating line, with the violating byte in each position it
    # can occupy relative to an id. The POSITION is the variable that matters
    # and it is enumerated rather than sampled: a reader that ends a line
    # early, one that starts it late, and one that runs two lines together
    # fail differently, and only the position separates them. Each case is
    # built so that a reader which salvaged anything — by truncating, by
    # skipping the byte, or by merging the two lines — would resolve
    # `ghost_id`. Nothing may.
    def _cases(b):
        return [
            ("leading", b + ghost_id + "\n"),
            ("trailing", ghost_id + b + "\n"),
            ("interior", ghost_id[:6] + b + ghost_id[6:] + "\n"),
            ("split", ghost_id[:6] + b + "\n" + ghost_id[6:] + "\n"),
        ]

    # Sampled from the low range by a fixed stride, NOT hand-picked. Every
    # value below the id charset violates the contract, so which ones get
    # exercised is arbitrary — and choosing them arbitrarily is the point:
    # a hand-picked byte would be a statement about which one matters, and
    # the whole lesson of #1235 is that the defect is a class, not a value.
    # Breadth over the byte space lives in tests/ops/test_revoked_set_contract.py,
    # which enumerates all of it against the detection end; what only this
    # scenario can show is the ENFORCEMENT end's behaviour, in the real
    # filter, inside real Envoy.
    violating = {f"0x{b:02x}": chr(b) for b in range(0, 0x21, 0x10)}

    expect_status(query(gateway_url, kept_tok, "process_open_fds"), 200)
    try:
        # Phase 1 — a clean set that revokes kept_id and nothing else.
        write_revoked(revoked_file, kept_id + "\n")
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, kept_tok, "process_open_fds"), 403),
            timeout=8.0, interval=1.0, desc="clean revoked set takes effect")

        for kind, b in violating.items():
            for position, content in _cases(b):
                where = f"{kind} / {position}"
                write_revoked(revoked_file, content)
                time.sleep(settle)

                # Enforcement half. The file is refused wholesale, so the set
                # loaded before the tamper is still in force …
                assert query(gateway_url, kept_tok, "process_open_fds"
                             ).status_code == 403, f"{where}: previously revoked token was released"
                # … and nothing was salvaged out of the bad line, so a token
                # that exists only inside it never becomes enforced.
                assert query(gateway_url, ghost_tok, "process_open_fds"
                             ).status_code == 200, f"{where}: an id was reconstructed out of a refused line"

                # Detection half, on the same bytes, through the reconciler's
                # own production entry point.
                tokens, rejected = reconciler_read(revoked_file)
                assert rejected >= 1, (where, rejected)
                assert ghost_id not in tokens, (where, tokens)
                assert kept_id not in tokens, (where, tokens)

        # Control — the 403s above are the KEPT set, not a wedged reload loop:
        # a later clean file naming ghost_id takes effect. (kept_id is no
        # longer usable as the control: an id that leaves the file while its
        # token is valid stays refused, S14.)
        write_revoked(revoked_file, ghost_id + "\n")
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, ghost_tok, "process_open_fds"), 403),
            timeout=8.0, interval=1.0,
            desc="a later clean reload still applies")
    finally:
        write_revoked(revoked_file, "")


def test_s11_legal_revoked_set_parses_identically_on_both_ends(gateway_url,
                                                               signer):
    """S11 — revoked.txt line contract, positive half (#1235 / TRK-349).

    For a file that SATISFIES the contract, the enforcement end and the
    detection end must agree exactly on which tokens are revoked — including
    across the one deviation the contract tolerates, a CRLF-written line. This
    is the equivalence case the literal three-way pattern check in
    tests/ops/test_revoked_set_contract.py cannot give: it runs both real
    readers, in their own languages, over one file.
    """
    id_x, tok_x = signer("s11-equiv")
    id_y, tok_y = signer("s11-equiv")
    id_z, tok_z = signer("s11-equiv")   # never revoked — the negative control
    revoked_file = REVOKED_FILE

    # One entry LF-terminated, one CRLF-terminated: one file, both endings.
    legal = id_x + "\n" + id_y + "\r\n"
    try:
        write_revoked(revoked_file, legal)
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, tok_x, "process_open_fds"), 403),
            timeout=8.0, interval=1.0, desc="LF entry revoked at the gateway")
        expect_status(query(gateway_url, tok_y, "process_open_fds"), 403)
        expect_status(query(gateway_url, tok_z, "process_open_fds"), 200)

        # Same file, detection end — the identical set, no rejections.
        tokens, rejected = reconciler_read(revoked_file)
        assert rejected == 0, rejected
        assert tokens == {id_x, id_y}, tokens
        assert id_z not in tokens
    finally:
        write_revoked(revoked_file, "")


def test_s12_missing_revoked_file_keeps_the_last_loaded_set(gateway_url,
                                                            signer):
    """S12 — the revoked file disappears (#996, ADR-406 §相鄰破口).

    Deleting or unmounting the projected key is the documented way to
    un-revoke tokens. Under the chart default `revokedSet.onMissing: keep` the
    gateway keeps the set it last loaded, so a token revoked before the file
    vanished stays 403 — the same disposition S10 asserts for a refused file.
    Before #996 this branch cleared the set and the token went back to 200.

    The harness renders the chart default, so only `keep` is observable here;
    `deny` and `allow` differ from it only on a worker that never loaded a set
    (cold start) or by clearing, and are not exercised against real Envoy.

    Non-vacuity: the 403 during the missing phase is held across two reload
    intervals, and the control at the end (a file put back, naming the other
    token, takes effect) shows reloads were happening throughout — so "still 403" is the
    KEPT set, not a reload that never ran.
    """
    kept_id, kept_tok = signer("s12-missing")
    free_id, free_tok = signer("s12-missing")   # not revoked until the control
    away = REVOKED_FILE.with_name("revoked.txt.away")
    interval = _reload_interval()
    settle = interval * 2 + 1.5

    lua = (RENDERED / "revoked_check.lua").read_text(encoding="utf-8")
    assert 'local ON_MISSING = "keep"' in lua, \
        "S12 asserts the keep posture; the harness no longer renders it"

    expect_status(query(gateway_url, kept_tok, "process_open_fds"), 200)
    try:
        write_revoked(REVOKED_FILE, kept_id + "\n")
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, kept_tok, "process_open_fds"), 403),
            timeout=8.0, interval=1.0, desc="revoked set takes effect")

        # The file vanishes from the mounted directory.
        REVOKED_FILE.rename(away)
        time.sleep(settle)
        assert query(gateway_url, kept_tok, "process_open_fds"
                     ).status_code == 403, \
            "file gone: the previously revoked token was released (set cleared)"
        assert query(gateway_url, free_tok, "process_open_fds"
                     ).status_code == 200, \
            "file gone: a token that was never revoked is refused"

        # Control — a file put back is loaded: reloads were running.
        away.unlink()
        write_revoked(REVOKED_FILE, free_id + "\n")
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, free_tok, "process_open_fds"), 403),
            timeout=8.0, interval=1.0,
            desc="the restored file is loaded again")
    finally:
        if away.exists():
            away.unlink()
        write_revoked(REVOKED_FILE, "")


def _gateway_log():
    """What the metrics gateway wrote to stdout/stderr, where Vector picks up
    its Lua warnings. By project name only, so no compose file is needed."""
    return subprocess.run(
        ["docker", "compose", "-p", "federation-e2e", "logs", "--no-color",
         "--no-log-prefix", "federation-gateway"],
        check=True, capture_output=True, encoding="utf-8", timeout=30).stdout


def test_s14_an_undone_revocation_stays_refused_and_is_reported(gateway_url,
                                                               signer):
    """S14 — a revocation is undone while its token is still valid (#1322).

    Removing the id from revoked.txt used to hand the token back for the rest
    of its TTL, and the reconciler only saw it if the id was still missing at
    one of its 300s passes. The gateway remembers which ids left the file:
    the token stays 403 and the worker logs the line the reconciler counts for
    FederationGatewayRevocationWithdrawn.

    Non-vacuity: ``other`` is revoked by the SAME write that undoes ``victim``,
    so its 403 shows the file without ``victim`` really was loaded; and the
    never-revoked token stays 200, so the gateway is not refusing everyone.
    """
    victim_id, victim_tok = signer("s14-undone")
    other_id, other_tok = signer("s14-undone")
    # Inside the margin: tenant-api may drop this id by its own clock just
    # before `exp`, so the gateway refuses it but must not call it tampering.
    short_id, short_tok = signer("s14-undone", ttl_seconds=100)
    _, free_tok = signer("s14-undone")

    def logged(token_id):
        return f"{GATEWAY_WITHDRAWN_PHRASE}: {token_id} " in _gateway_log()

    try:
        write_revoked(REVOKED_FILE, victim_id + "\n" + short_id + "\n")
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, victim_tok, "process_open_fds"), 403),
            timeout=8.0, interval=1.0, desc="revoked set takes effect")
        assert not logged(victim_id), "reported while the revocation stood"

        write_revoked(REVOKED_FILE, other_id + "\n")
        assert_eventually(
            lambda: expect_status(
                query(gateway_url, other_tok, "process_open_fds"), 403),
            timeout=8.0, interval=1.0, desc="the file without the victim is loaded")

        # short first: the warning is rate-limited per worker, so asking in
        # the other order could hide a wrong report behind the limit.
        expect_status(query(gateway_url, short_tok, "process_open_fds"), 403)
        expect_status(query(gateway_url, victim_tok, "process_open_fds"), 403)
        expect_status(query(gateway_url, free_tok, "process_open_fds"), 200)
        assert_eventually(
            lambda: expect_positive(int(logged(victim_id)), "withdrawn warning"),
            timeout=8.0, interval=1.0, desc="the un-revoke is reported")
        assert not logged(short_id), "a token about to expire was reported as un-revoked"
    finally:
        write_revoked(REVOKED_FILE, "")


# ── S13 — vm-cluster mode (#5092) ────────────────────────────────────────────
# The upstream echoes the path it received, which in this mode is the whole
# isolation: vmselect scopes a request by the account in that path.
@pytest.fixture(scope="module")
def vm_ready(vm_gateway_url, signer):
    def _probe():
        try:
            status, body = raw_get(vm_gateway_url, "/api/v1/query?query=up", signer("1000")[1])
        except (OSError, http.client.HTTPException) as exc:
            raise AssertionError(repr(exc)) from exc
        assert status == 200, f"{status} {body[:200]}"
    assert_eventually(_probe, timeout=60.0, interval=1.0, desc="vm-cluster gateway serves")
    return vm_gateway_url


@pytest.mark.parametrize("target, received", [
    ("/api/v1/query?query=up", "/select/1000/prometheus/api/v1/query?query=up"),
    ("/api/v1/read", "/select/1000/prometheus/api/v1/read"),
    ("/api/v1//query?query=up", "/select/1000/prometheus/api/v1/query?query=up"),
    ("/api/v1%2Fquery?query=up", "/select/1000/prometheus/api/v1/query?query=up"),
])
def test_s13_vm_cluster_api_paths_carry_the_verified_account(vm_ready, signer, target, received):
    status, body = raw_get(vm_ready, target, signer("1000")[1])
    assert status == 200, body
    assert json.loads(body)["received_path"] == received


@pytest.mark.parametrize("target", [
    "/select/1001/prometheus/api/v1/query?query=up",
    "/select/1000/prometheus/api/v1/query?query=up",
    "/select/multitenant/prometheus/api/v1/query?query=up",
    "//select/1001/prometheus/api/v1/query?query=up",
    "/api/v1/../../select/1001/prometheus/api/v1/query?query=up",
    "/api/v1/..%2F..%2Fselect/1001/prometheus/api/v1/query?query=up",
    "/api/v1/%2e%2e/%2e%2e/select/1001/prometheus/api/v1/query?query=up",
    # vmselect proxies these to vmalert without the account.
    "/api/v1/rules",
    "/api/v1/rules?type=alert",
    "/api/v1/%72ules",
    "/api/v1/alerts",
    "/api/v1/notifiers",
    "/api/v1",
    "/api/v10/query?query=up",
    "/admin/tenants",
    "/federate",
    "/metrics",
    "/",
])
def test_s13_vm_cluster_refuses_every_other_path(vm_ready, signer, target):
    """A forwarded path would come back 200 from the echo server; the 403 has
    to be the gateway's own."""
    status, body = raw_get(vm_ready, target, signer("1000")[1])
    assert status == 403, f"{target} was not refused: {status} {body[:200]}"
    assert "endpoint not permitted for tenant metrics query" in body


@pytest.mark.parametrize("tenant", [
    "multitenant", "0", "01001", "db-a", "1001:1", "1001/../1002", "4294967296"])
def test_s13_vm_cluster_refuses_a_tenant_id_that_is_not_an_account(vm_ready, signer, tenant):
    """`multitenant` reads every account on vmselect, `0` the default one, and
    `01001` is read as 1001."""
    status, body = raw_get(vm_ready, "/api/v1/query?query=up", signer(tenant)[1])
    assert status == 403, f"{tenant!r} was not refused: {status} {body[:200]}"
    assert "not a VictoriaMetrics accountID" in body
