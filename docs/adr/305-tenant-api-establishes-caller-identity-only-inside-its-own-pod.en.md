---
title: "ADR-305: tenant-api establishes caller identity only inside its own pod; human identity is never relayed over the network"
tags: [adr, security, tenant-api, identity, rbac, GHSA-3g2h-rf85-5rrv]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-305: tenant-api establishes caller identity only inside its own pod; human identity is never relayed over the network

> **Language / 語言：** [中文](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) | **English (Current)**

## Status

**Accepted** (2026-11-13)

## Decision in brief

**Caller identity is established only inside tenant-api's own pod.** Its only source is the headers that the oauth2-proxy in the same pod sends after login, over a pod-internal Unix domain socket (UDS: a socket between processes on the same host that never touches the network). tenant-api's TCP port carries no identity and serves only probes and metrics; no component relays human identity over the network.

## Background

tenant-api's RBAC, `/me`, federation token issuance and the author of git writes all depend on the caller's identity, which comes from `X-Forwarded-Email` / `X-Forwarded-Groups` and claim headers. These headers are unsigned and tenant-api cannot verify them itself; the only premise that makes them trustworthy is that whoever sends them is the oauth2-proxy that performed the login.

If identity can come in from the network, that premise does not hold: reading identity headers on a TCP port, tenant-api cannot tell the same pod's oauth2-proxy from callers on the network; when a component such as da-portal relays them, whoever can reach that component can supply someone else's headers. So anyone who can reach these ports can assert any identity, including platform admin; the only defense is NetworkPolicy, and on a CNI that does not enforce it there is none. This is the root cause of [GHSA-3g2h-rf85-5rrv](https://github.com/vencil/Dynamic-Alerting-Integrations/security/advisories/GHSA-3g2h-rf85-5rrv).

Giving each relaying component a token can only prove that the relaying component is genuine, not that the user it relays is. So this ADR does not harden relaying; it removes it.

## Decision

Caller identity is established only inside tenant-api's own pod. §1–§7 spell this decision out, §8 is the defense in depth that remains, §9 ties each clause to a test or lint, and §10 is oauth2-proxy's routing configuration.

### Example: the listener a request arrives on decides the result

The local trial environment's oauth2-proxy configuration file (tenant-api mounts the same file) declares which header carries the email and the groups, and routes `/api/` to tenant-api's socket:

```yaml {.quote src="try-local/oauth2-proxy/oauth2-proxy.yaml"}
injectRequestHeaders:
- name: X-Forwarded-Email
  values:
  - claimSource:
      claim: email
- name: X-Forwarded-Groups
  values:
  - claimSource:
      claim: groups
# ...
upstreamConfig:
  upstreams:
  - id: api
    path: /api/
    uri: unix:///run/ta-human/human.sock
```

The same request gets a different result through oauth2-proxy onto the UDS than straight at tenant-api's TCP port:

| Request | Listener | Result |
|---|---|---|
| `GET /api/v1/me`, through oauth2-proxy | UDS | identity taken from the `X-Forwarded-Email` / `X-Forwarded-Groups` oauth2-proxy injected, authorized per `_rbac.yaml` |
| `GET /api/v1/me` | TCP | 404: there is no API on TCP |
| `GET /health` with `X-Forwarded-Email: someone@example.com` | TCP | 400: an identity header on TCP is always refused, whatever the path |
| `GET /health` | TCP | 200 |

The three TCP rows are asserted in `components/tenant-api/cmd/server/tcp_router_test.go`. The first row is the behavior of a chart deployment; in the local trial environment nothing requires login and oauth2-proxy injects no identity, so the demo identity comes from the auth bypass (§3).

### 1. Identity is established only inside tenant-api's pod

A component outside the pod, whether or not it is also behind oauth2-proxy, cannot assert identity on a user's behalf. There is currently no machine identity (§4).

**Trade-off**: oauth2-proxy becomes the sole verifier of human identity, so compromising it compromises identity; in exchange, whether identity can be trusted no longer depends on the cluster's network configuration.

### 2. The listener decides the identity source

- The UDS listener builds identity from headers; the TCP listener has no identity and only serves the endpoints in §3. Which listener a connection came from is stamped by the server when it accepts the connection; a request cannot rewrite it.
- A TCP request carrying any identity header (`X-Forwarded-Email`, `X-Forwarded-Groups`, the headers injected in oauth2-proxy's configuration file) gets 400 whatever its path, so an old configuration still relaying identity fails immediately instead of being silently ignored.
- Everything that needs the caller's identity (including rate limiting and the request log) reads the identity object, never the headers directly; the development-mode auth bypass likewise injects only the identity object.
- The UDS is not optional: without a socket path or an oauth2-proxy configuration file, tenant-api does not start. Within the pod only the tenant-api and oauth2-proxy containers mount the socket.
- Which headers are trusted is decided by the configuration file oauth2-proxy actually runs with, not by a separate list: the same file is mounted into both containers, and tenant-api reads its `injectRequestHeaders` at startup. For every header it injects, oauth2-proxy by default first strips any value of that name sent by the client.
- The configuration file's meaning must be unambiguous, or tenant-api refuses to start:
  - Each identity header comes from exactly one session claim, and both email and groups must be present; no prefix, no conversion to basic auth, no fixed value, no keeping of the client's value, and header-name normalization left on.
  - oauth2-proxy expands environment-variable references and matches field names case-insensitively. To keep both readings the same, a file is refused when it contains `$`, spells a field name differently from oauth2-proxy, uses a YAML alias or merge key, or holds several documents.
- Login-skipping routes must not cover `/api/`: for a request that qualifies to skip login (`--skip-auth-route`, `--trusted-ip`, preflight pass-through), if it carries a valid session oauth2-proxy still injects the identity headers, and skips the email-domain and group restrictions. These flags are not in the configuration file; the chart's render test guards them (§9 item 3).

**Trade-off**: one more mandatory socket, and tenant-api must parse a small part of the configuration file; in exchange, "what the proxy injects" and "what tenant-api trusts" are always the same file.

### 3. The TCP plane

- TCP registers only root-level `/health`, `/ready` and `/metrics`, matched exactly (a trailing `/`, or a same-named path under the API, does not count); every other path is 404. The API is not on TCP.
- The auth bypass is held by the five layers of [ADR-303](./303-dev-auth-bypass.en.md) and is mounted only on the UDS plane.
- The local trial environment and the contract tests use the same topology: oauth2-proxy in front, reaching tenant-api over a shared socket. The only difference is that oauth2-proxy exempts every request from login and injects no identity header; identity is injected by the auth bypass on the UDS plane.

### 4. Machine callers: none today

- threshold-govern only produces a read-only report; it does not call tenant-api and opens no PR. It has no write path, because that would need a machine identity.
- **Trigger**: the first machine caller that needs to call tenant-api appears, and its image actually contains the command it is to run.
- **Approach at that point** (chosen, not implemented before the trigger): add API routes on TCP that accept only ServiceAccount tokens with audience tenant-api, verified with the existing TokenReview authenticator (which asks the Kubernetes API to verify the token) from `k8s.io/apiserver`; take only the username and discard the groups TokenReview attaches; write permissions in a machine-subject field of `_rbac.yaml`, matched exactly on the full username, with human groups forbidden from starting with `system:`. Any Pod can request such a token for itself, so safety comes from whether the subject is authorized, not from holding a token.
- Nothing is built before the trigger, because it would add permissions, a cache, schema and checks that have no consumer.
- **Federation tokens**: issuing, listing and revoking them are human operations by tenant admins, done in the portal's Tenant Manager (§5). A deployment that needs periodic automatic reissuance is a machine caller and falls under the trigger above; until then the project ships no non-browser tool to issue them.

### 5. Human identity is not relayed over the network

The whole deployment has a single oauth2-proxy, in tenant-api's pod, routing by path (§10):

- The `/api/` prefix → tenant-api's UDS. Every backend call the portal makes is under this prefix.
- Everything else → the portal static-file container in the same pod. It listens only on the pod's loopback, does not read identity headers and does not forward requests anywhere.
- Unauthenticated or session-expired requests under `/api/` get 401 (oauth2-proxy's `--api-route`) instead of a redirect to the IdP; on 401 the portal sends the browser to sign in instead of showing offline or demo data.
- This deployment offers no simulate preview: tenant-api answers that path 501, with the same `code` and `error` text as the nginx of the static da-portal, so the portal need not tell which one answered.

The deployment shape that follows:

- The **da-portal** chart has only the static, no-login deployment (Tier-1), with no oauth2-proxy, Ingress or reverse proxy.
- **recipe-preview** is a container in tenant-api's pod (it can be turned off) that provides pure computation only over a pod-internal UDS, with no network port, like the generator in [ADR-203](./203-conf-d-is-parsed-once.en.md). The browser calls tenant-api's `POST /api/v1/tenants/{id}/recipe-preview`; tenant-api asks recipe-preview only after confirming that the caller may read that tenant; recipe-preview neither receives nor relays any identity.
- There is no "relayer" identity class or list, and there are no login settings to keep in sync across the two charts.

**Trade-off**: tenant-api's pod gains two containers that share its resources, and the portal image version is pinned in the tenant-api chart; in exchange, user identity only ever crosses the single oauth2-proxy → UDS hop, and "who may log in" has one point of decision.

### 6. One-shot cutover, no soak

- The changes that reject old configuration (no API on TCP, no relaying, enforced scope axes) take effect together in a single breaking release, with all affected components upgraded together and no audit phase before enforcement.
- There is no switch for auditing, relaying, "whether the UDS is enabled", "whether oauth2-proxy is enabled", scope-axis shadow mode or open mode. Values that still set these chart keys fail the render; with the corresponding environment variables still set, the "unknown `TA_*` variable" check makes tenant-api refuse to start.
- Rationale: very few adopters; audit and shadow phases can show neither the absence of forgery nor that nobody is affected.

### 7. Authorization scope model

Roles come from IdP groups; scope (which tenants, environments, domains, organisations) comes from verified identity attributes.

- **Which attributes may be used for authorization**: only claims that oauth2-proxy extracted from a signed token and that the user cannot change. An `_rbac.yaml` naming a claim that oauth2-proxy's configuration file does not inject fails to load (§2; tenant-api has no separate claim-header setting). In oauth2-proxy only OIDC-type providers (including GitLab) extract additional claims; the GitHub provider does not, so a GitHub deployment can scope access by group only.
- **A claim's name is its source**: tenant-api cannot tell apart values two sources write under the same claim name, so a deployment must not map different sources onto one claim name.
- **Scope-determining data is platform-controlled**:
  - The organisation-to-tenant mapping lives in `_tenant_orgs.yaml` in conf.d; it has no write API and is changed through git.
  - Environment and domain tags live in `_metadata`, and only a platform admin restricted on no scope axis may change them through the API: a rule granting admin on `tenants: ["*"]` with no organisation, environment or domain scope. A write by anyone else that adds, changes or removes a tag gets 403.
  - Rationale: a tag decides which rules cover the tenant, so retagging amounts to editing `_rbac.yaml`, which the API offers no way to do. An admin restricted to some environments could otherwise move a tenant between the environments it administers and so hand it to every rule scoped to the destination; the scope checks before and after the write do not stop that, since both states are inside its scope.
  - The check compares the tags before and after the write. It applies to whole-file writes (PUT) and to a batch that changes `_profile` (choosing a profile that carries other tags also counts as changing them). Other partial writes keep `_metadata` as it is and are not restricted.
  - When a tenant file's `_metadata` does not decode, no whole-file write can be shown to keep its tags, so only the admin above is let through, or the file is repaired through git. When the file is not valid YAML, or its top level or `tenants` has the wrong shape, nobody, the admin included, can overwrite it through the API: it answers 409 `TENANT_GIT_MANAGED`, and only git repairs it. A file that parses but does not declare the tenant, or a symlink that points to no file, counts as no file yet.
  - **Every plane decides which file to read the tags from by the same order** (the tenant list, the state derived from configuration, the write scope, the offline check):
    1. The root platform files cannot be read: every tenant's tags count as unreadable; the tenant's own `_metadata` is not read alone.
    2. The root file named for the tenant declares it: that file.
    3. There is no such file, or it parses but does not declare the tenant: the tenant's own block in the file the exporter finds declaring it, the same as `/metrics`.
    4. The file named for the tenant cannot be read or does not parse: the tags count as unreadable, and **no** other file is read instead. The exporter skips such a file; reading another file that also declares the id would let that file's author decide the scope of a tenant they do not own.
  - A tenant whose tags cannot be read is not listed under rules restricted on environment or domain, and the write scope counts it as untagged.
  - For PUT and batch, the write scope and the tags are judged once more under the writer lock, on the tree the write actually lands on (the serving configuration tree in direct-write mode, the latest base in PR mode): a write queued ahead may already have changed the tenant file, so the check outside the lock can only reject early. A custom-alert write cannot change the tags, so only its write scope is judged again.
- **Always enforced**, with no shadow or "record but don't block" option:
  - The environment and domain axes bind the tenant list (including search) and writes: an untagged tenant is not listed and not writable under rules restricting that axis.
  - The organisation axis additionally binds reading a single tenant by id, and the group-member and PR lists: a tenant mapped to no organisation is invisible and unwritable under rules with an organisation scope.
  - ⚠️ Reading by id is **not** bound by the environment and domain axes: when a rule's `tenants` covers a tenant, the caller can read it directly even if the list does not show it. To restrict reads, use `tenants` or the organisation scope.
- **An offline check lists affected tenants before upgrading**: `tenant-api config check --kind scope` uses the functions the server reads and judges with to list, for each scope axis, "scope-restricted rules × the tenants they therefore do not grant": an untagged tenant needs its tag added, one whose tags cannot be read needs its file fixed. Any finding makes it exit non-zero. It reads only configuration, so its result does not depend on traffic.
- **No open mode**: when `_rbac.yaml` is not configured, or contains no rules, all access is denied; `/api/v1/me` still answers a signed-in caller, but only to say that they hold no grant.
- **Reverse query**: given a tenant, list the rules that can touch it and under which conditions, for audit; it takes no part in authorization decisions.

Groups are matched as the IdP sends them (for GitLab, the full path, e.g. `org/subteam`), without a provider prefix.

### 8. Defense in depth that remains

- NetworkPolicy stays, and the chart does not allow turning it off; but the safety of this ADR does not depend on whether the CNI (the cluster's network plugin) enforces it.
- oauth2-proxy fetches groups at login and keeps them in the session; after a user is removed from a group, permissions update only when the session is refreshed or expires (providers differ on whether a refresh re-fetches groups). The chart's `oauth2Proxy.cookieExpire` / `oauth2Proxy.cookieRefresh` can shorten that window.

### 9. Decisions expressed as tests and lints

The checks below are the single source of truth for these decisions. Each clause has a fixed id; the test or CI step that implements it carries the marker `adr-check: ADR-305/9.3b` on the line above, and §Implementation is generated from these markers.

1. TCP plane (§2, §3):
   - **1a** TCP registers only the paths enumerated in §3 (exact match).
   - **1b** Every other path returns 404.
   - **1c** A TCP request carrying any identity header gets 400.
2. Identity is built only on the UDS plane, expressed as architecture tests (§2):
   - **2a** Building identity from headers happens only on the UDS listener's path.
   - **2b** Rate limiting, the request log and the auth bypass never read identity headers.
3. Chart render (§2, §5):
   - **3a** The deployment has exactly one oauth2-proxy.
   - **3b** Unauthenticated `/api/` requests get 401.
   - **3c** Only tenant-api and oauth2-proxy mount the human socket.
   - **3d** The UDS always exists.
   - **3e** oauth2-proxy and tenant-api mount the same configuration file.
   - **3f** oauth2-proxy in a production deployment has no login-skipping condition that covers `/api/` (the development topology of §3 is contained per ADR-303 and is exempt).
   - **3g** The nginx configuration the portal container actually loads (whether from the chart or the image) contains no forwarding.
4. Portal (§5):
   - **4a** Every backend path called from the portal source is under the `/api/` prefix.
   - **4b** The simulate path returns 501 with the same `code` and `error` text da-portal's nginx returns.
5. No identity relay, and the removed settings are gone (§4, §5, §6):
   - **5a** A scan of helm, k8s manifests and rule packs: no configuration relays identity headers over the network to any component.
   - **5b** The chart keys of the switches listed in §6 do not exist, and setting one fails the render.
   - **5c** There is no threshold-govern CronJob, NetworkPolicy allowance or alert.
   - **5d** The environment variables of the switches listed in §6 are not in tenant-api's known list.
6. Authorization scope (§7):
   - **6a** tenant-api refuses to start when oauth2-proxy's configuration file does not have the shape in §2.
   - **6b** Parsing refuses the wrong shapes, with fixtures covering at least: keeping the client's value, a fixed value, a prefix, the wrong claim, missing email or groups, environment-variable references, and non-canonical field-name spellings.
   - **6c** An `_rbac.yaml` with no rules denies all access.
   - **6d** No switch exists that restores open mode.
   - **6e** A write by a non-platform-admin that changes a tenant's environment or domain tags, or overwrites a tenant file whose tags cannot be read, is rejected.
   - **6f** The 6e check and the write scope are made under the writer lock, on the tree the write lands on.
7. Offline check (§7):
   - **7a** `tenant-api config check` lists untagged tenants and tenants whose tags cannot be read per scope axis and exits non-zero, tested against a fixed fixture.
   - **7b** It agrees with the server's tenant-list decision, rule by rule.
   - **7c** CI runs it against the sample configuration in the repo.
8. Reference check (this ADR and [#1667](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1667)):
   - **8a** Every reference written as `ADR-NNN §section` in the repo (including the link form, one broken across lines, and sections chained on the same line) resolves to an existing section of that ADR; a quoted name or an item number right after it must be inside that section too.
   - **8b** An `ADR-NNN` that names no ADR always fails (released sections of `CHANGELOG.md` excepted).
9. oauth2-proxy configuration check (§10):
   - **9a** CI runs oauth2-proxy's configuration check (`--config-test`) with the image pinned by the chart (the same digest) against the configuration file the chart generates.
   - **9b** CI uses the same version of the oauth2-proxy library to assert that routing matches the example in §10.

### 10. oauth2-proxy routing configuration

oauth2-proxy runs with its structured configuration file (`--alpha-config`), in which each upstream's path and destination are set separately. The configuration file the chart generates has exactly these two upstreams (plus header injection, the provider and the listener address); the tests of §9 item 9 read this block and the table below straight out of the Chinese version of this ADR and check them with the same oauth2-proxy library version the chart pins:

```yaml
upstreamConfig:
  upstreams:
  - id: api
    path: /api/
    uri: unix:///run/ta-human/human.sock
  - id: portal
    path: /
    uri: http://127.0.0.1:8081
```

Routing result:

| Request path | Goes to |
|---|---|
| `/api/v1/me?x=1` | UDS, path and query unchanged |
| `/api/` | UDS |
| `/api`, `/apix` | portal |
| `/`, `/index.html` | portal |

- **Command-line flags cannot do it**: the route path of `--upstream=unix://…` is fixed at `/`, which collides with the portal's `/`, and configuration validation fails (`multiple upstreams found with path "/"`).
- With the structured configuration file, the provider, header injection and listener address live in the file, and the corresponding flags can no longer be used alongside it; other flags such as session, cookie and `--api-route` stay as they are.
- oauth2-proxy marks the structure of this file as subject to change between minor versions. It parses the file strictly and refuses to start on a field it does not recognize, so a structural change fails immediately; §9 item 9 makes it fail in CI.

## Consequences and known limitations

- **Breaking for existing deployments**; the affected components must be upgraded together (§6):
  - Requests that relay identity through da-portal or recipe-preview, or call the API over TCP, are rejected; the login-protected portal is served by the tenant-api deployment instead.
  - An `_rbac.yaml` with no rules does not allow reads, and the scope axes are always enforced (§7); list and tag the affected tenants with the offline check before upgrading.
  - In a deployment whose admins are all restricted on environment or domain, tags and tenant files whose tags cannot be read can be changed only through git.
- oauth2-proxy is the sole verifier of human identity, and its image is pinned by digest; upgrading it may require updating the configuration file the chart generates and the part tenant-api parses (§10).
- Limits of the scope model (§7): a GitHub deployment can scope access by group only; two sources writing under the same claim name cannot be told apart; the environment and domain axes do not bind reading by id.
- A user removed from a group keeps permissions until the session updates (§8).
- tenant-api's pod carries the API, the portal and recipe-preview, which scale together.

## Alternatives considered

- **Authenticating every hop** (each relaying component attaches its own workload token, audited first and then enforced), or continuing to trust what da-portal and recipe-preview relay: a token proves only the component, not the user it relays; the problem shrinks to "Pods that can reach the relaying component" without going away; and an audit phase cannot show that nobody forges.
- **Two oauth2-proxies sharing a session cookie**: still relays a human credential over the network, and "who may log in" has two points of decision.
- **Relaying a user token (RFC 8693 token exchange)**: GitHub and GitLab CE access tokens are opaque, so there is no verifiable token to relay.
- **HMAC-signed headers**: distributing and rotating the keys is on us, which amounts to building a weaker ServiceAccount token.
- **Trusting a loopback source IP**: other containers in the same pod are loopback too.
- **The Ingress routing by path, with the portal served without login**: an Ingress cannot point at a Service in another namespace, so the host, redirect URL and TLS of two Ingresses must be paired by hand across charts.
- **The portal's nginx passing `/api/` to oauth2-proxy, or tenant-api serving the static files**: the former brings forwarding back into the portal container; the latter means rebuilding CSP, caching and SPA fallback in Go.
- **Keeping recipe-preview outside the pod and having it verify tenant-api via TokenReview**: one more network port and set of verification settings.
- **A separate tenant-api setting for claim headers**: one more setting to keep in sync, and tenant-api cannot detect when it is wrong.
- **Building machine identity now**: it has no consumer (§4). Even then, not oauth2-proxy's `--extra-jwt-issuers` (local signature verification has no revocation), nor kube-rbac-proxy or SubjectAccessReview (permissions would live in Kubernetes RBAC, where the reverse query cannot see them).
- **Rolling the scope axes out in shadow mode first**: "would deny" counts only move with traffic; tenants can be enumerated, so an offline check is more reliable.
- **Using the OIDC ID token as an API credential**: an ID token's audience is the OAuth client, not the API, and it can be replayed across services ([oauth.net](https://oauth.net/id-tokens-vs-access-tokens/)).

Deferred, each with a trigger:

- **Verifying the user's JWT access token**: when a customer's IdP issues JWT access tokens with audience tenant-api and groups included ([RFC 9068](https://datatracker.ietf.org/doc/html/rfc9068)), added as a new identity source on the UDS plane, without changing §1–§5; only then do claims get a true issuer namespace.
- **SPIFFE/SPIRE, service mesh**: when there are cross-cluster or non-Kubernetes machine callers.
- **An identity broker (Dex, Keycloak), and provider prefixes on groups**: when one deployment needs a second login source; with a single provider there are no collisions.

## Implementation

Generated by `scripts/tools/dx/gen_adr_checks.py --write` from the `adr-check:` markers in the code; do not edit by hand. The parentheses name the test or CI step under each marker.

<!-- BEGIN GENERATED: adr-checks section=9 -->
- **1a**: `components/tenant-api/cmd/server/tcp_router_test.go` (`TestTCPRouter_RegistersOnlyTheProbeRoutes`)
- **1b**: `components/tenant-api/cmd/server/tcp_router_test.go` (`TestTCPRouter_EverythingElseIs404`)
- **1c**: `components/tenant-api/cmd/server/tcp_router_test.go` (`TestTCPRouter_IdentityHeaderIs400`)
- **2a**: `components/tenant-api/internal/rbac/devbypass_test.go` (`TestResolveIdentity_IgnoresHeadersOnTCP`); `components/tenant-api/internal/rbac/identity_arch_test.go` (`TestHeaderResolutionOnlyInResolveIdentity`, `TestIdentityHeaderNamesOnlyInTheirOwners`)
- **2b**: `components/tenant-api/internal/rbac/identity_arch_test.go` (`TestRateLimitLogAndBypassReadNoRequestHeader`)
- **3a**: `tests/helm/test_identity_single_hop.py` (`test_no_raw_manifest_runs_an_oauth2_proxy`, `test_the_only_oauth2_proxy_is_in_the_tenant_api_pod`)
- **3b**: `tests/oauth2-proxy/chart_test.go` (`TestChartAPIRouteIsTheSameInEveryVariant`); `tests/oauth2-proxy/image_config_test.sh`
- **3c**: `tests/helm/test_human_socket_guard.py` (`test_render_default_points_upstream_at_socket`); `tests/helm/test_tenant_api_portal_container.py` (`test_portal_container_mounts_no_identity_or_secret`)
- **3d**: `components/tenant-api/cmd/server/tcp_router_test.go` (`TestCheckIdentityPlaneFlags`); `tests/helm/test_human_socket_guard.py` (`test_deployment_wires_the_socket`, `test_render_default_points_upstream_at_socket`, `test_render_without_proxy_fails`, `test_socket_path_is_a_chart_constant`)
- **3e**: `tests/helm/test_oauth2_proxy_alpha_config.py` (`test_both_containers_read_the_same_file`)
- **3f**: `tests/oauth2-proxy/chart_test.go` (`TestChartConfig`, `TestChartOAuth2ProxyEnvIsAllowlisted`)
- **3g**: `tests/helm/test_tenant_api_portal_container.py` (`test_portal_runs_the_charts_config_and_it_forwards_nothing`)
- **4a**: `tools/portal/tests/api-fetch.test.ts` (`apiFetch: the path`); `tools/portal/tests/network-calls-only-in-api-fetch.test.ts` (`network calls only in apiFetch`)
- **4b**: `components/tenant-api/cmd/server/simulate_route_test.go` (`TestSimulateNotProvided`); `tests/shared/test_portal_simulate_not_provided.py` (`test_tenant_api_answers_the_same_body`, `test_tenant_api_answers_the_same_code`)
- **5a**: `tests/helm/test_identity_single_hop.py` (`test_no_raw_manifest_or_rule_pack_names_an_identity_header`, `test_no_rendered_object_but_the_oauth2_proxy_config_names_an_identity_header`)
- **5b**: `tests/helm/test_tenant_api_machine_identity_removed.py` (`test_a_removed_key_fails_the_render`, `test_values_yaml_carries_no_removed_key`); `tests/helm/test_tenant_api_scope_switches_removed.py` (`test_a_removed_key_fails_the_render`, `test_values_yaml_carries_no_removed_key`)
- **5c**: `tests/shared/test_threshold_govern_write_path_removed.py` (`test_no_chart_mentions_threshold_govern`, `test_no_network_policy_admits_the_threshold_govern_pod`, `test_no_threshold_govern_cronjob`, `test_no_threshold_governance_stale_alert`, `test_tenant_api_chart_has_no_threshold_govern_allowance`)
- **5d**: `components/tenant-api/cmd/server/env_check_test.go` (`TestCheckTAEnv_RefusesSettingsADR305Removed`)
- **6a**: `components/tenant-api/cmd/server/identity_config_startup_test.go` (`TestMainRefusesAnAmbiguousOAuth2ProxyConfig`)
- **6b**: `components/tenant-api/internal/proxyconfig/proxyconfig_test.go` (`TestLoad_RefusesAmbiguousShapes`, `TestParse_Refusals`)
- **6c**: `components/tenant-api/internal/rbac/empty_config_mode_test.go` (`TestEmptyRuleSet_EveryEntryPointDenies`, `TestEmptyRuleSet_LegacyShimsDeny`)
- **6d**: `components/tenant-api/cmd/server/env_check_test.go` (`TestCheckTAEnv_RefusesSettingsADR305Removed`); `tests/helm/test_tenant_api_scope_switches_removed.py` (`test_a_removed_key_fails_the_render`, `test_the_default_render_sets_no_removed_variable`, `test_values_yaml_carries_no_removed_key`)
- **6e**: `components/tenant-api/internal/handler/label_guard_test.go` (`TestLabelGuardBatchDirect`, `TestLabelGuardPutDirect`, `TestLabelGuardPutNewTenant`, `TestLabelGuardPutPRModeUnreadableBase`, `TestLabelGuardUnreadableLabelsBefore`)
- **6f**: `components/tenant-api/internal/handler/fresh_base_scope_test.go` (`TestPRModeOrgScopeJudgedOnFreshBase`, `TestPRModeScopeAuthoritativeOnFreshBase`, `TestPRModeScopeJudgedEvenWhenTheTreeMovedMidRequest`); `components/tenant-api/internal/handler/label_guard_test.go` (`TestLabelGuardBatchDirectRelabelLandsFirst`, `TestLabelGuardBatchPRModeBaseDrift`, `TestLabelGuardPutDirectRelabelLandsFirst`, `TestLabelGuardPutPRModeBaseDrift`, `TestLabelGuardPutPRModeUnreadableBase`, `TestScopeGateDirectNoopFirstOpStillJudged`, `TestScopeGateDirectRelabelLandsFirst`)
- **7a**: `components/tenant-api/cmd/server/scope_check_test.go` (`TestConfigCheckScope_Fixture`)
- **7b**: `components/tenant-api/internal/handler/scope_gap_planes_test.go` (`TestScopeGapsMatchEveryPlane`)
- **7c**: `.github/workflows/ci.yml` (`Scope check on the try-local sample config (ADR-305 §7)`)
- **8a**: `tests/lint/test_check_adr_section_refs.py` (`test_a_broken_reference_is_reported_on_the_line_with_the_adr`, `test_a_quote_wrapped_onto_the_next_line_is_one_quote`, `test_a_section_named_in_one_language_holds_the_other_files_text`, `test_a_section_not_continuing_the_reference_is_not_its_section`, `test_existing_sections_pass`, `test_link_and_line_break_references_are_checked`, `test_missing_sections_fail`, `test_names_inside_the_section_pass`, `test_names_not_inside_the_section_fail`, `test_the_repository_is_clean`)
- **8b**: `tests/lint/test_check_adr_section_refs.py` (`test_a_number_with_no_adr_fails`)
- **9a**: `.github/workflows/ci.yml` (`Run --config-test in the chart's oauth2-proxy image (by digest)`); `tests/oauth2-proxy/image_config_test.sh`
- **9b**: `tests/oauth2-proxy/chart_test.go` (`TestChartConfig`); `tests/oauth2-proxy/routing_test.go` (`TestADRSection10Routing`); `tests/oauth2-proxy/version_test.go` (`TestLibraryVersionIsTheChartImage`)
<!-- END GENERATED: adr-checks -->

## Related

- [GHSA-3g2h-rf85-5rrv](https://github.com/vencil/Dynamic-Alerting-Integrations/security/advisories/GHSA-3g2h-rf85-5rrv)
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): tenant-api writes the configuration back to git; this ADR decides the identity
- [ADR-303](./303-dev-auth-bypass.en.md): containment of the development-mode auth bypass
- [ADR-203](./203-conf-d-is-parsed-once.en.md): precedent for providing computation over a pod-internal UDS
- [`governance-security.md`](../governance-security.en.md): NetworkPolicy and port 8080 today
