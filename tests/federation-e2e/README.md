# Federation E2E harness (ADR-404)

> Mints a federation JWT and walks it through the real request path — gateway, proxy, storage — then runs adversarial scenarios against the isolation and limit controls.

## Run

```sh
make federation-e2e
```

Needs docker and helm. The runner renders the real chart configs with `helm template`, generates a throwaway keypair, brings each stack up, runs pytest, and tears down. It is its own CI job, not part of `make test`.

Exit codes of the runner, `scripts/ops/federation_e2e_run.sh` (`make` turns every failure into 2, so read the code it prints as `Error N`): `0` every scenario passed; `2` a stack's images could not be pulled after three attempts, so none of its scenarios ran — re-run it; anything else is pytest's exit code.

## The two stacks

```
fixture-exporter ─scrape─> prometheus <─upstream─ federation-proxy <─ federation-gateway
                                                                          │ audit log
                                                                          ▼
                                                            audit-metrics (Vector)
```

The metrics stack also runs a second gateway, rendered with `mode=vm-cluster`, in front of an echo server; only S13 uses it.

```
mock-logstore <── federation-gateway (mode=victorialogs) <── pytest driver (host)
```

The log-query stack (`victorialogs-compose.yml`) comes up after the metrics stack passes. The pytest driver runs on the host and talks to the gateways' published ports.

| File | Role |
|---|---|
| `test_federation_e2e.py` | metrics scenarios (S1–S14) |
| `test_victorialogs_e2e.py` | log scenarios (VL1–VL15), with their own fixtures |
| `mock_logstore.py` | echoes the tenant headers the gateway injected, and serves rows for that tenant |
| `helpers.py` | signs tokens with tenant-api's claim shape |

## Metrics scenarios

| # | Scenario | Asserts |
|---|----------|---------|
| S1 | Happy path | signed token → gateway verify → proxy injects `{tenant="db-a"}` → 200, only db-a series |
| S2 | Cross-tenant isolation | db-a token + an explicit `{tenant="db-b"}` selector / bare selector → query path returns only db-a series |
| S3 | JWT enforcement | missing / forged-signature / wrong-`iss` / expired token → 401 |
| S4 | Revocation propagation | revoke a token → after the Lua reload interval → 403 |
| S5 | Sybil / rate limit | N tokens hammering the per-tenant limiter → 429 |
| S6 | Oversized payload | a 1.5 MiB request body → Envoy buffer filter → 413 |
| S7 | Storage cap | a deliberately heavy query trips `--query.max-samples` → 422, audit log records it |
| S8 | remote_read blocked | `/api/v1/read` and a trailing-slash variant → 403 |
| S9 | Metadata API surface audit | every metadata endpoint tenant-scoped (db-a token, zero db-b topology); un-scopable endpoints (`/targets`, `/status/*`, `/admin/*`, `/metadata`) unreachable — never 200 (IV-2g #512) |
| S10 | Revoked-set line contract, negative | a structural matrix (byte classes × the positions a byte can occupy relative to an id, including the two-line form) → for every cell the gateway refuses the WHOLE file and keeps its previously loaded set (a token revoked before the swap stays 403) **and** no id is reconstructed out of the refused line (a token that exists only inside it stays 200), while the reconciler's parser leaves that id absent from the live set — the deliberate enforcement/detection asymmetry (#1235). Ends with a control: a later clean file naming another token still applies, so the 403s were the KEPT set and not a wedged reload loop |
| S11 | Revoked-set line contract, positive | a conforming `revoked.txt` (LF and CRLF entries in one file) → the gateway and the reconciler resolve exactly the same token set; a third, never-revoked token stays 200 |
| S12 | Revoked file disappears | revoke a token, then rename `revoked.txt` away inside the mounted directory → after two reload intervals the token is still 403 (the chart default `revokedSet.onMissing: keep` holds the last loaded set) and a never-revoked token is still 200; control: a file put back, naming the other token, is loaded again. Only `keep` is rendered here — `deny` / `allow` are not exercised against real Envoy (#996) |
| S13 | vm-cluster path scoping (#5092) | `/api/v1/…` (also `//`, `%2F`) reaches the upstream as `/select/<verified id>/prometheus/api/v1/…`; every other path, including `/select/<other>/…`, `/select/multitenant/…` and `..` / `%2F` walk-outs, and `/api/v1/rules`, `/alerts`, `/notifiers` (vmselect proxies those to vmalert unscoped) → the gateway's own 403; a tenant id that is not a canonical accountID (`multitenant`, `0`, `01001`, `db-a`, …) → 403. The upstream is an echo server: that vmselect scopes by this path is VictoriaMetrics' own guarantee, not covered here |
| S14 | An undone revocation (#1322) | revoke a token, then take its id out of `revoked.txt` while it is still valid → it stays 403 and the gateway logs `revoked-set withdrawn`, the line `FederationGatewayRevocationWithdrawn` is fed from; a token 100 s from expiry is refused without the warning; a token revoked by the same write proves the new file was loaded. One worker only: a worker that never loaded the id forwards the token |

### Cross-language revoked-set contract (S10 / S11, #1235)

`revoked.txt` has two independent readers: the gateway's Lua filter (enforcement) and the reconciler (detection). They must accept exactly the same lines as token ids. Four guards cover different ways they can drift; none replaces another:

| Guard | Drift class it catches |
|---|---|
| `tests/ops/test_revoked_set_contract.py` three-literal equality | a hand-copied pattern drifting between tenant-api, the chart value and the reconciler. Nothing else — literal equality is **not** semantic equality |
| **S11** (positive equivalence) | **pattern-dialect** drift: one literal meaning different things to the three engines. ⚠️ It has **NO** resistance to reader-semantics drift — both the old and the current reader pass S11 |
| **S10** (negative) | **reader-semantics** drift: the two readers disagreeing about what a line IS, one layer below the pattern check. This is the scenario that covers the class #1235 actually was |
| the conformance matrix in `tests/ops/test_revoked_set_contract.py` | the **byte space**, mechanically enumerated through the production entry point against an independent oracle written over bytes |

⛔ The two ends treat a rejected file **differently on purpose**: the gateway keeps its previous set, the reconciler lets the id be absent, and that absence is the detection signal. S10 asserts both halves; do not make them consistent.

### Metadata API surface audit

S9 checks that no Prometheus HTTP endpoint leaks another tenant's data or the platform's topology. prom-label-proxy answers 404 for the paths it cannot scope, except `/api/v1/read`: only the gateway blocks that one.

| Endpoints | Result |
|---|---|
| `/api/v1/query`, `query_range`, `query_exemplars`, `series`, `labels`, `label/<name>/values`, `rules`, `alerts`; `/federate` | scoped to the token's tenant |
| `/api/v1/read` | 403 from the gateway; its body cannot be label-scoped (S8) |
| `/api/v1/write`, `/api/v1/otlp/v1/metrics` | 404; tenants have no write path |
| `/api/v1/metadata`, `targets`, `status/*`, `admin/*`, `alertmanagers`, `format_query`, `notifications`; `/metrics`, `/-/healthy` | 404 |

S9 asserts a representative slice of the 404 rows, and that every element of a `match[]` array is rewritten.

## Log scenarios (ADR-405)

| # | Scenario | Asserts |
|---|----------|---------|
| VL1 | Happy path | logs token (`aud=tenant-federation-logs` + `account_id=1000`) → gateway injects the verified AccountID → store echoes 1000, serves its rows |
| VL2 | **Cross-tenant isolation** | tenant A reaches the store as 1000 and sees ONLY 1000's rows; tenant B as 1001, ONLY 1001's — the AccountID the store receives is always the verified one (gateway half of the isolation joint property) |
| VL3 | **Header-spoofing / case-variant** | client sends `AccountID`/`accountid`/`ACCOUNTID`/mixed-case = another tenant's id (+ a forged `ProjectID`) → the Lua `replace()` overwrites it, store always receives the verified value, never the spoof (Gemini fold-in regression guard) |
| VL3b | Platform-partition spoof | client sends `AccountID: 0` to reach the platform `0:0` partition → verified value still wins, never 0 |
| VL4 | Audience enforcement | a metrics token (`aud=tenant-federation`) → jwt_authn 403 "Audiences in Jwt are not allowed" before the Lua (capability model B) |
| VL5 | **Fail-closed claim** | a logs-audience token with a missing / empty / `<1000` / `0` / non-integer / non-numeric / overflow `account_id` claim → 403 before injection (never reaches the store → never lands in partition 0) |
| VL5b | Valid-floor control | `account_id=1000` (the reserved floor) is accepted — so VL5's 403s are malformed-claim rejection, not a blanket deny |
| VL6 | Endpoint default-deny | `/tail`, `/insert/*`, a cross-tenant enumeration, an unknown path, and a sub-path of an allowed endpoint → 403; an allowlisted metadata endpoint → 200 |
| VL11 | Per-token in-flight limit (ADR-404) | `cap` slow queries in flight on one token (`query=e2e-hold:<s>` makes the mock store sit on them) → the next query on that token is 429, a forbidden path (`/select/logsql/tail`) on that token is still its own 403, another token of the same tenant is 200, the 429 is in the gateway's stdout audit log with the token id, and after the slow queries complete the token is 200 again |
| VL12 | In-flight slot after a client reset | `cap` slow queries whose client closes the connection mid-query → still 429 right after (Envoy's Lua filter gets no callback for a client reset), then 200 again only once the lease TTL has passed — never before it, never not at all |
| VL13 | `/select/logsql/query` limit (ADR-405) | missing / empty / `0` / negative / signed / non-numeric / over-max / duplicate (incl. a percent-encoded key) `limit` → the gateway's own 400 (never reaches the store); trailing-slash path checked too; `1`, the max and a zero-padded value forwarded unchanged; a POST form-body limit is counted with the URL (URL + body = 400); multipart / text body or a `Content-Encoding` → 415; a `\| limit` pipe is forwarded; `hits` is not gated |
| VL14 | `field_values` / `stream_field_values` limit (ADR-405) | missing / `0` / encoded-key zero → the store receives exactly one `limit=<max>` with the other params intact; a valid limit forwarded; over-max / duplicate / empty / negative / non-numeric → 400; POST: body limit honoured, body without one gets the URL injection, body `limit=0` → 400, multipart → 415; the Grafana data source's shape (POST, params in the URL, no body) gets the injection |
| VL15 | A metrics and a logs gateway side by side (#5276) | both read one `revoked.txt`: each token is 200 at its own gateway and 403 at the other (audience); writing both ids to the shared file turns both into 403 while the same tenant's later tokens stay 200; both stay 403 after their ids leave the file (#1322) |

The in-flight limit is the same code in every mode. It is tested here because only this stack can make the upstream slow on demand.

## Fidelity boundary

What is real: the gateway and proxy images, and their configs rendered from the charts. What is not covered:

- **Kubernetes itself**: Deployments, ConfigMap projection, sidecars, NetworkPolicy, eviction. S4 and S12 change `revoked.txt` in a bind-mounted directory instead. That is why this harness uses docker compose, like `tests/e2e-bench/`, and not kind.
- **Several gateway workers**: both gateways run with one worker, because the revoked-set cache and the in-flight count are per worker and would make the results racy.
- **tenant-api**: its token store needs Kubernetes. The driver signs tokens with the same claims, which the gateway cannot tell apart; issuance is covered by `internal/handler/federation_test.go`.

### Victorialogs fidelity boundary

The log store is a mock. Partitioning by `(AccountID, ProjectID)` is VictoriaLogs' own guarantee; these scenarios cover the gateway's half: which tenant id reaches the store.
