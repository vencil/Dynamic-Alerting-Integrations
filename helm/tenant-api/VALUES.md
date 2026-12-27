# tenant-api chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/tenant-api/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`replicaCount`](values.yaml#L14) | `1` | ⛔ PR/MR write-back modes (--write-mode pr-github / pr-gitlab, ADR-301) require replicaCount=1. |
| [`image.repository`](values.yaml#L17) | `ghcr.io/vencil/tenant-api` |  |
| [`image.tag`](values.yaml#L19) | `""` | Empty = v\<Chart.appVersion>, the image published with this chart. |
| [`image.pullPolicy`](values.yaml#L20) | `IfNotPresent` |  |
| [`oauth2Proxy`](values.yaml#L25) |  | oauth2-proxy sidecar configuration. |
| [`oauth2Proxy.image.repository`](values.yaml#L28) | `quay.io/oauth2-proxy/oauth2-proxy` |  |
| [`oauth2Proxy.image.tag`](values.yaml#L29) | `v7.15.6` |  |
| [`oauth2Proxy.image.digest`](values.yaml#L36) | `sha256:c3415e8660af553f5e18f5d90db050614c02493c0…` | Pinned by digest; the nightly scan matrix must carry the same ref. |
| [`oauth2Proxy.image.pullPolicy`](values.yaml#L37) | `IfNotPresent` |  |
| [`oauth2Proxy.provider`](values.yaml#L48) | `github` | Identity provider: github, gitlab, oidc or another oauth2-proxy provider (ADR-305 §2, §10). |
| [`oauth2Proxy.clientID`](values.yaml#L56) | `REPLACE_WITH_CLIENT_ID` | ⛔ Replace before deploying: the OAuth client ID, like the placeholder Secret's values (createSecret below). |
| [`oauth2Proxy.claimHeaders`](values.yaml#L65) | `{}` | Extra identity claims: claim name → the header oauth2-proxy injects it in, e.g. {org: X-Auth-Request-Org}. |
| [`oauth2Proxy.oidcIssuerUrl`](values.yaml#L69) | `""` | OIDC issuer URL — REQUIRED for `provider: oidc` and `provider: gitlab` (self-hosted GitLab CE: the bare instance URL, e.g. https://gitlab.acme.internal). |
| [`oauth2Proxy.scope`](values.yaml#L73) | `""` | OAuth scope. |
| [`oauth2Proxy.gitlabGroups`](values.yaml#L77) | `[]` | Optional GitLab group restriction (--gitlab-group, repeatable). |
| [`oauth2Proxy.cookieExpire`](values.yaml#L81) | `""` | Session lifetime / refresh — revocation-lag guard: groups are resolved at login and cached in the session cookie, so a user removed from a group keeps access until the cookie expires. |
| [`oauth2Proxy.cookieRefresh`](values.yaml#L82) | `""` | e.g. "1h" (must be \< cookieExpire) |
| [`oauth2Proxy.redirectUrl`](values.yaml#L85) | `http://tenant-api.example.com/oauth2/callback` | Redirect URL must match the registered OAuth2 app callback URL. |
| [`oauth2Proxy.emailDomain`](values.yaml#L87) | `*` | Accept all email domains — restrict further via rbac.\_rbacYaml groups. |
| [`oauth2Proxy.cookieSecure`](values.yaml#L89) | `true` | Cookie settings |
| [`oauth2Proxy.cookieHttpOnly`](values.yaml#L90) | `true` |  |
| [`oauth2Proxy.cookieSameSite`](values.yaml#L93) | `lax` | One of "", lax, strict, none — lower case: oauth2-proxy v7.15.5 refuses any other spelling at start (the earlier default "Lax" did). |
| [`oauth2Proxy.cookieName`](values.yaml#L94) | `_tenant_api_session` |  |
| [`oauth2Proxy.createSecret`](values.yaml#L97) | `true` | Set to false to skip creating the placeholder Secret (use this in production with externally managed secrets) |
| [`oauth2Proxy.secretName`](values.yaml#L100) | `oauth2-proxy-secrets` | Secret name (must be pre-created; see secret-oauth2proxy.yaml template). |
| [`portal`](values.yaml#L107) |  | The portal's static files (ADR-305 §5), served from a container in this pod behind oauth2-proxy's "/" upstream (the API is /api/ → tenant-api's Unix socket). |
| [`portal.image.repository`](values.yaml#L112) | `ghcr.io/vencil/da-portal` | The portal release line (portal/v\*): `bump_docs.py --portal` rewrites this tag at release time (two-line repository/tag pin), as `--tools` does generator.image. |
| [`portal.image.tag`](values.yaml#L113) | `v2.9.0` |  |
| [`portal.image.digest`](values.yaml#L116) | `""` | Optional digest pin. |
| [`portal.image.pullPolicy`](values.yaml#L117) | `IfNotPresent` |  |
| [`portal.resources`](values.yaml#L118) | （見 values.yaml） |  |
| [`tenantApi.listenAddr`](values.yaml#L127) | `:8080` |  |
| [`tenantApi.reloadInterval`](values.yaml#L135) | `30s` | How often tenant-api re-reads its config files and state and, in the PR modes, asks the remote for its base branch (--reload-interval, a positive Go duration; keep it under the 20 minutes after which TenantApiBaseSyncStale fires). |
| [`tenantApi.gitCommitterName`](values.yaml#L138) | `da-portal` | Git committer identity for commit-on-write audit trail. |
| [`tenantApi.gitCommitterEmail`](values.yaml#L139) | `da-portal@dynamic-alerting.local` |  |
| [`tenantApi.gitTimeout`](values.yaml#L147) | `""` | git CLI per-command timeout. |
| [`tenantApi.gitFetchTimeout`](values.yaml#L157) | `""` | In-lock base fetch timeout (ADR-304 §寫入前抓最新). |
| [`tenantApi.writeQueueDepth`](values.yaml#L168) | `""` | Write-plane load-shedding queue depth (ADR-304 §過載卸載). |
| [`tenantApi.prometheusUrl`](values.yaml#L186) | `""` | Base URL of the Prometheus (or VictoriaMetrics) tenant-api asks, e.g. "http://prometheus.monitoring.svc.cluster.local:9090". |
| [`tenantApi.server`](values.yaml#L194) |  | HTTP server tuning. |
| [`tenantApi.server.timeouts.read`](values.yaml#L200) | `""` | Go durations (TA\_READ\_TIMEOUT / TA\_WRITE\_TIMEOUT / TA\_IDLE\_TIMEOUT). |
| [`tenantApi.server.timeouts.write`](values.yaml#L201) | `""` |  |
| [`tenantApi.server.timeouts.idle`](values.yaml#L202) | `""` |  |
| [`tenantApi.server.maxBodyBytes`](values.yaml#L207) | `""` | Request body size cap. |
| [`tenantApi.server.maxBatchBodyBytes`](values.yaml#L216) | `""` | The BATCH endpoints get a tighter, SEPARATE body budget. |
| [`tenantApi.server.maxTenantDocBytes`](values.yaml#L226) | `""` | Pre-parse size ceiling on ONE tenant document. |
| [`confDir`](values.yaml#L235) |  | conf.d volume: holds tenant YAML files and the git repository. |
| [`confDir.type`](values.yaml#L238) | `emptyDir` | type: emptyDir \| pvc   (hostPath was removed in: the render fails with these migration steps if it is still set) |
| [`confDir.hostPath`](values.yaml#L239) | `""` | removed; must stay empty |
| [`confDir.pvc.storageClass`](values.yaml#L241) | `""` |  |
| [`confDir.pvc.size`](values.yaml#L242) | `1Gi` |  |
| [`confDir.pvc.accessMode`](values.yaml#L243) | `ReadWriteOnce` |  |
| [`confDir.pvc.existingClaim`](values.yaml#L250) | `""` | Use this PVC instead of creating \<name>-conf (the chart then creates none). |
| [`confDir.configSubdir`](values.yaml#L259) | `""` | conf.d's path inside the repository this volume holds. |
| [`gitRepoUrl`](values.yaml#L271) | `""` | Git repository to clone on startup (optional for `direct`; required for the PR modes, and then it must be an https:// URL). |
| [`gitInit`](values.yaml#L278) |  | The git init containers: `git-clone` (when gitRepoUrl is set) and `git-gc-off` (when it is not) both run this image. |
| [`gitInit.image.repository`](values.yaml#L281) | `alpine/git` |  |
| [`gitInit.image.tag`](values.yaml#L282) | `v2.56.1` |  |
| [`gitInit.image.digest`](values.yaml#L288) | `sha256:9715cfe170c5ace9f686bf65e325bca30296b8ad7…` | Pinned by digest; the nightly scan matrix must carry the same ref. |
| [`gitInit.image.pullPolicy`](values.yaml#L289) | `IfNotPresent` |  |
| [`writeBack`](values.yaml#L304) |  | Where writes go. |
| [`writeBack.mode`](values.yaml#L305) | `""` |  |
| [`writeBack.directAcknowledgeNotDelivered`](values.yaml#L306) | `false` |  |
| [`writeBack.baseBranch`](values.yaml#L310) | `main` | The config repo's base branch in the PR modes (TA\_GIT\_BASE\_BRANCH): reads follow it, changes are cut from it and the PRs/MRs target it. |
| [`writeBack.github.repo`](values.yaml#L312) | `""` | owner/repo (TA\_GITHUB\_REPO) — required for pr-github |
| [`writeBack.github.apiUrl`](values.yaml#L313) | `""` | GitHub Enterprise API URL (TA\_GITHUB\_API\_URL); empty = github.com |
| [`writeBack.gitlab.project`](values.yaml#L315) | `""` | group/project or numeric id (TA\_GITLAB\_PROJECT) — required for pr-gitlab |
| [`writeBack.gitlab.apiUrl`](values.yaml#L316) | `""` | self-hosted GitLab URL (TA\_GITLAB\_API\_URL); empty = gitlab.com |
| [`writeBack.token`](values.yaml#L322) | （見 values.yaml） | Existing Secret holding the forge token — required for the PR modes. |
| [`rbac`](values.yaml#L327) | （見 values.yaml） | RBAC configuration (\_rbac.yaml content) |
| [`state`](values.yaml#L347) |  | tenant-api's own records — groups, saved views, the federation whitelist and subsets, the AccountID registry — live in this ConfigMap, not in conf.d (ADR-300). |
| [`state.configMapName`](values.yaml#L348) | `tenant-api-state` |  |
| [`state.sentinelKey`](values.yaml#L350) | `.chart-managed` | The one key this chart templates into it (see configmap-state.yaml). |
| [`federation`](values.yaml#L369) |  | Tenant federation (ADR-404 §Token) |
| [`federation.enabled`](values.yaml#L370) | `false` |  |
| [`federation.signingKey`](values.yaml#L375) | （見 values.yaml） | RS256 signing key. |
| [`federation.store`](values.yaml#L382) |  | Token record store. |
| [`federation.store.configMapName`](values.yaml#L383) | `tenant-federation-store` |  |
| [`federation.store.sentinelKey`](values.yaml#L406) | `.chart-managed` | Mount sentinel key. |
| [`federation.store.namespace`](values.yaml#L474) | `""` | Namespace the store ConfigMap is created in. |
| [`federation.store.acknowledgeDataMove`](values.yaml#L486) | `false` | Escape hatch for the data-move guard above. |
| [`federation.history`](values.yaml#L507) |  | Best-effort history of ENDED tokens — revoked or expired — shown in the portal's federation dialog and served by GET /api/v1/federation/tokens/history. |
| [`federation.history.configMapName`](values.yaml#L508) | `tenant-federation-history` |  |
| [`federation.history.retention`](values.yaml#L510) | `168h` | How long an ended token stays listed (Go duration). |
| [`federation.history.maxRevoked`](values.yaml#L515) | `500` | The most entries of each kind kept across all tenants, newest first. |
| [`federation.history.maxExpired`](values.yaml#L516) | `500` |  |
| [`federation.tokenTTL`](values.yaml#L521) | `4h` | Federation token lifetime, passed as --federation-token-ttl (Go duration). |
| [`generator`](values.yaml#L570) |  | Generator container (ADR-203 §3–§5): a da-tools sidecar running `da-tools generator-service`. |
| [`generator.image`](values.yaml#L576) |  | Same da-tools release line and tag as helm/federation-reconciler. |
| [`generator.image.repository`](values.yaml#L577) | `ghcr.io/vencil/da-tools` |  |
| [`generator.image.tag`](values.yaml#L578) | `v2.9.0` |  |
| [`generator.image.digest`](values.yaml#L581) | `""` | Optional digest pin. |
| [`generator.image.pullPolicy`](values.yaml#L582) | `IfNotPresent` |  |
| [`generator.resources`](values.yaml#L588) | （見 values.yaml） | ADR-203 §3: request = limit (512Mi, 1 CPU). |
| [`generator.workDir`](values.yaml#L600) | （見 values.yaml） | --work-dir: a disk-backed emptyDir (also the container's /tmp) holding the tree of the one judgement in flight and what the generator writes for it. |
| [`generator.policy`](values.yaml#L617) | （見 values.yaml） | Deployment-side policy file (ADR-203 §5): `allowed_domains` (and optionally `min_generator_version`, and `shared_secrets` — the shared Secrets a receiver's secretRef may name; each entry's `fields` lists full field paths such as `api_url` or `http_config.basic_auth.password`, a bare `http_config` makes the policy unusable since ⑤-b, see the BYO integration guide §5) kept OUTSIDE the tenant repository, so a user who can write to the repository cannot loosen it. |
| [`recipePreview`](values.yaml#L639) |  | recipe-preview container (ADR-305 §5) |
| [`recipePreview.enabled`](values.yaml#L640) | `true` |  |
| [`recipePreview.image.repository`](values.yaml#L642) | `ghcr.io/vencil/recipe-preview` |  |
| [`recipePreview.image.tag`](values.yaml#L644) | `""` | Empty = generator.image.tag (see above). |
| [`recipePreview.image.digest`](values.yaml#L647) | `""` | Optional digest pin. |
| [`recipePreview.image.pullPolicy`](values.yaml#L648) | `IfNotPresent` |  |
| [`recipePreview.maxConcurrency`](values.yaml#L652) | `4` | The service's own limits. |
| [`recipePreview.queueTimeout`](values.yaml#L653) | `10` | seconds a request waits for a slot |
| [`recipePreview.rateLimitPerMin`](values.yaml#L654) | `30` | per tenant |
| [`recipePreview.resources`](values.yaml#L657) | （見 values.yaml） | Previews are rare and short (the compiler plus one promtool process); the numbers the standalone recipe-preview chart shipped with. |
| [`service.type`](values.yaml#L666) | `ClusterIP` |  |
| [`service.port`](values.yaml#L668) | `80` | Port 80 → oauth2-proxy (4180) — external traffic |
| [`service.internalPort`](values.yaml#L670) | `8080` | Port 8080 → tenant-api directly — cluster-internal (Prometheus scrape) |
| [`serviceMonitor`](values.yaml#L677) |  | ServiceMonitor for a Prometheus Operator install (kube-prometheus-stack). |
| [`serviceMonitor.enabled`](values.yaml#L678) | `false` |  |
| [`serviceMonitor.interval`](values.yaml#L679) | `15s` |  |
| [`serviceMonitor.labels`](values.yaml#L684) | （見 values.yaml） | Labels Prometheus's serviceMonitorSelector matches. |
| [`ingress`](values.yaml#L688) | （見 values.yaml） | Ingress (disabled by default — configure per-environment) |
| [`resources`](values.yaml#L700) | （見 values.yaml） | Resource requests and limits |
| [`podSecurityContext`](values.yaml#L724) |  | Pod security context (non-root) |
| [`podSecurityContext.runAsNonRoot`](values.yaml#L725) | `true` |  |
| [`podSecurityContext.runAsUser`](values.yaml#L726) | `65534` |  |
| [`podSecurityContext.runAsGroup`](values.yaml#L727) | `65534` |  |
| [`podSecurityContext.fsGroup`](values.yaml#L731) | `65534` | ⛔ Keep fsGroup: the oauth2-proxy client-secret file is mounted 0440 and oauth2-proxy (pod-level uid/gid) reads it through this group; without it oauth2-proxy cannot read clientSecretFile and exits. |
| [`podSecurityContext.seccompProfile`](values.yaml#L732) | （見 values.yaml） |  |
| [`networkPolicy`](values.yaml#L740) |  | NetworkPolicy ⛔ enabled: false is FORBIDDEN and will fail `helm template`/`install` (GHSA-3g2h-rf85-5rrv). |
| [`networkPolicy.enabled`](values.yaml#L741) | `true` |  |
| [`networkPolicy.prometheusNamespace`](values.yaml#L743) | `monitoring` | Namespace that Prometheus is in (allowed to scrape internal port) |
| [`networkPolicy.internalPortAllow`](values.yaml#L749) |  | Pod-level allow-list for the internal port (8080), which serves only /health, /ready and /metrics (ADR-305 §3): the Prometheus scrapers. |
| [`networkPolicy.internalPortAllow.prometheus`](values.yaml#L751) | （見 values.yaml） | This repo's raw Prometheus (k8s/03-monitoring/deployment-prometheus.yaml). |
| [`networkPolicy.internalPortAllow.prometheusOperator`](values.yaml#L758) | （見 values.yaml） | A Prometheus Operator / kube-prometheus-stack Prometheus: its pods carry app.kubernetes.io/name=prometheus, not app=prometheus, so with only the entry above a ServiceMonitor scrape of 8080 was refused wherever the policy is enforced and every tenant-api platform alert went blind. |
| [`networkPolicy.egress`](values.yaml#L772) |  | Egress restriction (ADR-105 §3). |
| [`networkPolicy.egress.enabled`](values.yaml#L773) | `false` |  |
| [`networkPolicy.egress.prometheusPort`](values.yaml#L775) | `9090` | Port tenant-api uses to query Prometheus for metric discovery. |
| [`networkPolicy.egress.extraEgress`](values.yaml#L778) | `[]` | Extra egress rules merged verbatim (K8s API 443, git forge, etc.). |
| [`podAnnotations`](values.yaml#L782) | （見 values.yaml） | Prometheus scrape annotations. |
