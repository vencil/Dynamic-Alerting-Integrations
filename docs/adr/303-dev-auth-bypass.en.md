---
title: "ADR-303: Dev Auth Bypass: Five-Layer Containment"
tags: [adr, tenant-api, security, developer-experience, try-local]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---
# ADR-303: Dev Auth Bypass: Five-Layer Containment

> **Language / 語言：** **English (Current)** | [中文](./303-dev-auth-bypass.md)

## Status

**Accepted** (2026-05-25)

## Decision in brief

tenant-api carries a development bypass, `--dev-bypass-auth`, that is off by default. When it is on, a local request without an identity is given a development identity, so the local trial environment (`try-local/`) can use Tenant Manager without a login. It supplies identity only; authorization still applies. The flag is also in the released binary, so five layers contain it: off by default, visible while on, refuses to start inside Kubernetes, blocked when it appears in a deployment manifest, and serves only requests whose `Host` is the local machine.

## Background

tenant-api does no login of its own. In a production deployment, the oauth2-proxy in the same pod (a reverse proxy that handles login) requires a login first, then passes the user's email and groups to tenant-api over a Unix socket; a request without an identity gets `401`. Who may supply identity, and why it is accepted only from the socket, is covered in [ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md).

The local trial environment and the contract tests (`tests/contract/`) use the same topology but have no identity provider to log in to: oauth2-proxy exempts every request from login and so injects no identity. Without a substitute, every API request is a `401` and Tenant Manager cannot open.

So a local stand-in for identity is needed, and it carries two risks:

- **Being turned on in production.** The released image and a local build are the same program; no build condition removes the bypass.
- **Being used by another website on a developer's machine.** The bypass needs no cookie. An ordinary cross-site page cannot read the local API's responses, and tenant-api answers its cross-site writes with `403`; but DNS rebinding gets around both. The attacker's domain first resolves to the attacker's server, which serves a page, and is then changed to resolve to `127.0.0.1`. To the browser, the page and the local API are now the same origin, so reads and writes both work. The only thing still pointing at the attacker is the request's `Host`: the browser fills it in from the URL, and the page cannot change it.

## Decision

With `--dev-bypass-auth` on (environment variable `TA_DEV_BYPASS_AUTH`), when a request arrives on the Unix socket without an identity and its `Host` is the local machine, tenant-api gives it a development identity. The default is email `dev@local` and group `demo-admins`; `--dev-bypass-email` and `--dev-bypass-groups` change them.

### How a request flows

```mermaid
flowchart TD
    R(["Request without an identity enters the Unix socket"]) --> F{"Bypass on?"}
    F -->|"no (default)"| E401["401"]
    F -->|yes| H{"Host is the local machine?"}
    H -->|no| E401
    H -->|yes| INJ["Add the development identity"]
    INJ --> OK["Authorize per _rbac.yaml"]
```

A request that already carries an identity skips these checks: the bypass neither overrides it nor looks at its `Host`.

The local trial environment turns the bypass on like this:

```yaml {.quote src="try-local/docker-compose.yaml"}
      TA_DEV_BYPASS_AUTH: "true"
      TA_DEV_BYPASS_EMAIL: dev@local
      TA_DEV_BYPASS_GROUPS: demo-admins
```

Its `_rbac.yaml` (the file of rules from group to permissions) makes that group a platform admin:

```yaml {.quote src="try-local/seed/conf.d/_rbac.yaml"}
groups:
  - name: demo-admins
    tenants: ["*"]
    permissions: [read, write, admin]
```

With these two files, send two requests without an identity straight to tenant-api's socket (in the local trial environment this is the hop oauth2-proxy forwards into; curl takes `Host` from the URL):

```console
$ curl -si --unix-socket "$SOCK" http://localhost/api/v1/me
HTTP/1.1 200 OK
X-Dev-Auth-Bypass: active
...
{"email":"dev@local","user":"dev","groups":["demo-admins"],"accessible_tenants":["*"],"accessible_environments":["*"],"accessible_domains":["*"],"permissions":{"demo-admins":["admin","read","write"]}}

$ curl -si --unix-socket "$SOCK" http://rebind.attacker.example/api/v1/me
HTTP/1.1 401 Unauthorized
X-Dev-Auth-Bypass: active
...
{"error":"missing identity: the request carries no authenticated caller (oauth2-proxy injected no email header)","code":"UNAUTHORIZED","request_id":"..."}
```

The second request is what a page sends after DNS rebinding.

### The five layers

| Layer | How | What it stops |
|---|---|---|
| Layer 1: off by default | Unless it is explicitly turned on, the bypass is not mounted on the router. When the value of `TA_DEV_BYPASS_AUTH` is not a valid boolean (such as `yes`), tenant-api refuses to start instead of silently treating it as off ([development rules §14](../internal/dev-rules.md), in Chinese) | Turning it on by accident |
| Layer 2: visible while on | Every response on the socket carries `X-Dev-Auth-Bypass: active`; `tenant_api_dev_auth_bypass_active` in `/metrics` is `1`; startup logs a WARN line; the tenant access report marks the bypass as on | Stops no request; lets people notice in any environment that the bypass is on, including environments layer 3 does not recognize |
| Layer 3: refuses to start inside Kubernetes | If the bypass is on and the environment variable `KUBERNETES_SERVICE_HOST` is non-empty or `/var/run/secrets/kubernetes.io` exists, the process aborts | Running the bypass in a Kubernetes cluster, including manual settings that never pass through this repo's manifests |
| Layer 4: static check before deployment | Scans every file except `README.md` under this repo's `helm/` and `k8s/` and fails if the bypass flag or environment variable appears, with no exemption marker; runs in pre-commit and in CI on every PR | A PR that writes the bypass into this repo's manifests |
| Layer 5: serves only a local `Host` | Adds the identity only when `Host` is `localhost`, a name under `localhost` (such as `app.localhost`) or a loopback address (`127.0.0.0/8`, `::1`). It ignores `X-Forwarded-Host` and `Forwarded`, which the caller can fill in. Any other `Host` gets `401`, and the log records that `Host` | Another website driving the bypass through DNS rebinding while it is legitimately on |

The first four layers deal with "the bypass is on where it should not be"; layer 5 deals with "the bypass should be on, but the request did not come from the user". `Layer 1`–`Layer 5` (or `L4`) in code comments, hook names and lint messages are these layers.

### Supplies identity, does not bypass authorization

- **The added identity is still governed by `_rbac.yaml`.** If the development identity's group has no rule in `_rbac.yaml`, or the file has no rules at all, it sees no tenant. The flag bypasses login, not authorization.
- **A real identity is never overridden.** When oauth2-proxy has injected an identity, that identity is used.
- **It acts only on the Unix socket.** The TCP port serves no API and carries no identity, and the bypass is not mounted there ([ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) §3).
- **There is always an email.** With the bypass on and an empty email, tenant-api refuses to start; otherwise request logs and commits would hold a caller nobody can identify.

## Consequences and known limitations

- **The released binary carries this flag.** Five layers contain it, but it remains attack surface that needs continued review.
- **Layer 3 recognizes only two signals.** A production environment on VMs or bare metal does not trigger it; neither does a pod in Kubernetes that deliberately sets `KUBERNETES_SERVICE_HOST` to an empty string and mounts no service account token. In those cases only layer 2 can reveal the bypass.
- **Layer 4 looks only at this repo's `helm/` and `k8s/`.** A deployer's own manifests do not pass through it; `try-local/` is deliberately not scanned, because that is where the bypass is turned on.
- **Layer 2 helps only if someone is watching.** The platform ships no alert rule for it. To be notified when the bypass is on, deployers must set their own alert on `tenant_api_dev_auth_bypass_active` equal to `1`.
- **Layer 5 defends only against browsers.** Any other program can fill in `Host` itself, for example `curl -H 'Host: localhost'`. That is why the local trial environment publishes its ports only on `127.0.0.1`. ⚠️ Do not open them up: `demo-admins` is a platform admin, so doing so hands read and write access to anyone on the same network.
- **Layer 5 assumes no other service forwards a `Host` of the page's choosing.** A Grafana admin, for example, can create a data source with a custom `Host` header and have Grafana send requests on their behalf. The local trial environment therefore does three things; before adding a service that forwards requests, confirm that it keeps the same conditions:
  - Grafana's anonymous user has only the Viewer role and cannot create data sources; a request whose `Host` is not `localhost` is redirected to `localhost`. Do not rely on network isolation alone and drop this one: whether a container can reach a port bound to the host's `127.0.0.1` depends on the Docker environment.
  - Only the portal shares a Docker network with oauth2-proxy.
  - Only tenant-api and oauth2-proxy mount the API's socket.
- **The local trial environment opens only under a local name.** Opening the portal by LAN IP, a custom hosts name or `0.0.0.0` makes the API answer `401`. Use `localhost`, `127.0.0.1` or a name under `localhost`.

## Alternatives considered

- **Have the portal's nginx inject the identity.** This needs an extra configuration file mounted into the portal container, and single-file mounts are error-prone on WSL2; the local trial environment's API port does not pass through nginx either. For that second reason, layer 5 cannot live in nginx.
- **Use a real login in the local trial environment (such as running dex).** This would remove the bypass altogether, but it means running another identity service and losing the no-login trial.
- **Have the bypass grant every permission.** This saves configuring `_rbac.yaml`, but a bypass turned on by mistake would then have full power; supplying identity only limits the impact to that group's permissions.
- **Make layer 2 "bind to loopback only".** The API is on a Unix socket and the TCP port has only health checks and metrics, so no choice of bind address contains the bypass.
- **Make layer 5 a `Host` allowlist every deployment must set.** Production relies on oauth2-proxy's session cookie; after rebinding, the page is on the attacker's domain and the browser does not send that cookie for it. Giving every deployment one more setting to get right, for the sake of a development bypass, is not worth it.
- **Make layer 5 rely on the browser asking the user before a page connects to the local machine.** Protection would then depend on which browser the user has and what they click at that moment.

## Implementation and the tests that hold it

Go paths are relative to `components/tenant-api/`.

| Part | Location | Tests |
|---|---|---|
| Adds the identity, never overrides a real one | `internal/rbac/devbypass.go` | `internal/rbac/devbypass_test.go` |
| Layer 1 | `cmd/server/routes.go`, `cmd/server/settings.go` | `cmd/server/me_authn_test.go` (with the bypass off, no identity means `401`), `cmd/server/envbool_test.go` (refuses to start on an invalid value) |
| Layer 2 | `internal/rbac/devbypass.go` (header), `internal/handler/metrics.go`, `cmd/server/main.go` (WARN), `internal/rbac/reverse.go` (access report) | `internal/rbac/devbypass_test.go`, `cmd/server/dev_bypass_startup_test.go` (WARN), `internal/handler/audit_reverse_test.go` |
| Layer 3 | `internal/rbac/devbypass.go`, called by `cmd/server/main.go` at startup | `internal/rbac/devbypass_test.go`, `cmd/server/dev_bypass_startup_test.go` (runs `main` and confirms it aborts) |
| Layer 4 | `scripts/tools/lint/check_dev_bypass_manifest.py` | `tests/lint/test_check_dev_bypass_manifest.py` |
| Layer 5 | `internal/rbac/devbypass.go` | `internal/rbac/devbypass_test.go`, `cmd/server/dev_bypass_host_test.go` (walks every API route) |
| The local trial environment's settings | `try-local/docker-compose.yaml` | `tests/ops/test_trylocal_rebinding.py`, `tests/ops/test_trylocal_rbac_bypass_groups.py`, `try-local/smoke.sh` (checks the running services) |

## Related

- [ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md): where the caller's identity comes from
- [Development rules §14](../internal/dev-rules.md) (in Chinese): refuse to start on an invalid switch value
- [Local trial guide](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)
