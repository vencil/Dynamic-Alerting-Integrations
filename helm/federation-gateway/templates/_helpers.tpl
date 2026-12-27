{{/*
Expand the name of the chart.
*/}}
{{- define "federation-gateway.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Name of every object this release creates (#5276). fullnameOverride lets a
second release live in the same namespace; only object names follow it.
app.kubernetes.io/name stays the chart name, because helm/federation-proxy,
helm/victorialogs and helm/vector find the gateway by that label.

The prefix is required: helm/vector (audit.gatewayPodOwnerPrefix) takes audit
rows only from a workload named `federation-gateway-…` and files the rest as
suspicious_audit. The length keeps the pod name `<name>-<hash>-<id>` whole
(Kubernetes cuts the generated prefix at 58 characters), which
FederationAuditPipelineSilent reads the gateway's name back from.
*/}}
{{- define "federation-gateway.fullname" -}}
{{- $n := .Values.fullnameOverride | default "" }}
{{- if $n }}
{{- if not (regexMatch "^federation-gateway(-[a-z0-9]+)+$" (toString $n)) }}
{{- fail (printf "federation-gateway: fullnameOverride must be \"federation-gateway-\" followed by lowercase letters, digits and single dashes (for example federation-gateway-logs), got %q — helm/vector drops the audit rows of a gateway named otherwise from the tenant's log copy" (toString $n)) }}
{{- end }}
{{- if gt (len (toString $n)) 46 }}
{{- fail (printf "federation-gateway: fullnameOverride must be at most 46 characters, got %d (%q) — a longer Deployment name is cut in its pods' names" (len (toString $n)) (toString $n)) }}
{{- end }}
{{- $n }}
{{- else }}
{{- include "federation-gateway.name" . }}
{{- end }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "federation-gateway.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
app.kubernetes.io/name: {{ include "federation-gateway.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- /* The Envoy version, from the one place it is pinned (values `image.tag`); the
       chart carries no appVersion (#1243), so .Chart.AppVersion would render "". */}}
app.kubernetes.io/version: {{ .Values.image.tag | trimPrefix "distroless-" | trunc 63 | trimAll "-_." | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: dynamic-alerting
{{- end }}

{{/*
Selector labels
*/}}
{{- define "federation-gateway.selectorLabels" -}}
app.kubernetes.io/name: {{ include "federation-gateway.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Fail-loud guard for the proxy mode.

victorialogs mode (ADR-405): the gateway is the authorization plane for
tenant log queries. The cross-tenant isolation boundary is the
`tenant-federation-logs` audience — a metrics-pull token (aud
`tenant-federation`) MUST NOT be accepted here, or capability model B
collapses (one capability leak becomes two). jwt_authn enforces the
audience natively (a wrong-aud token 401s before the Lua even runs), so
this guard's job is to make a MIS-CONFIGURED deploy fail at template time
rather than silently accept metrics tokens against the log store: in
victorialogs mode, jwt.audience MUST be `tenant-federation-logs`.
*/}}
{{- define "federation-gateway.validateMode" -}}
{{- if not (has .Values.mode (list "prom-label-proxy" "vm-cluster" "victorialogs")) }}
{{- fail (printf "federation-gateway: mode must be \"prom-label-proxy\", \"vm-cluster\" or \"victorialogs\", got %q" .Values.mode) }}
{{- end }}
{{- if eq .Values.mode "victorialogs" }}
{{- if ne .Values.jwt.audience "tenant-federation-logs" }}
{{- fail (printf "federation-gateway: victorialogs mode requires jwt.audience=\"tenant-federation-logs\" (a metrics-pull token must not query the log store), got %q" .Values.jwt.audience) }}
{{- end }}
{{- /* Templated into query_limit.lua as a number literal. */}}
{{- $m := .Values.victorialogs.maxQueryLimit }}
{{- if not (or (kindIs "float64" $m) (kindIs "int64" $m) (kindIs "int" $m)) }}
{{- fail (printf "federation-gateway: victorialogs.maxQueryLimit must be a whole number between 1 and 1000000000, got %v (%s)" $m (kindOf $m)) }}
{{- else if or (ne (float64 (int64 $m)) (float64 $m)) (lt (int64 $m) 1) (gt (int64 $m) 1000000000) }}
{{- fail (printf "federation-gateway: victorialogs.maxQueryLimit must be a whole number between 1 and 1000000000, got %v" $m) }}
{{- end }}
{{- end }}
{{- with include "federation-gateway.vlAuthSecret" . }}
{{- if ne $.Values.mode "victorialogs" }}
{{- fail (printf "federation-gateway: victorialogs.auth.existingSecret is only used in mode=victorialogs (got mode %q); unset it" $.Values.mode) }}
{{- end }}
{{- /* The username is templated into revoked_check.lua as a string literal. */}}
{{- if not (regexMatch "^[a-z0-9]([a-z0-9-]*[a-z0-9])?$" (include "federation-gateway.vlAuthUser" $)) }}
{{- fail (printf "federation-gateway: victorialogs.auth.username %q must be lowercase letters, digits and dashes (the helm/victorialogs auth.consumers name)" (include "federation-gateway.vlAuthUser" $)) }}
{{- end }}
{{- end }}
{{- include "federation-gateway.validateRevokedSet" . }}
{{- include "federation-gateway.validatePreflight" . }}
{{- include "federation-gateway.validateInflightLimit" . }}
{{- include "federation-gateway.validateRateLimit" . }}
{{- end }}

{{/*
#4593: rateLimit.perTenant.maxDynamicDescriptors is gone. The per-tenant table
is sized to never evict (files/envoy.yaml), so the key has nothing left to
set. A value still present — e.g. carried by `helm upgrade --reuse-values`
from an older release, where it was 1024 — fails the render instead of being
silently ignored.
*/}}
{{- define "federation-gateway.validateRateLimit" -}}
{{- if hasKey (.Values.rateLimit.perTenant | default dict) "maxDynamicDescriptors" }}
{{- fail "federation-gateway: rateLimit.perTenant.maxDynamicDescriptors was removed (#4593): the per-tenant table now never evicts, because its keys are the verified tenant ids of tenants that exist. Delete it from your values. If an earlier release set it, upgrade with --reset-values and pass your other overrides again (--reuse-values and --reset-then-reuse-values both keep it); if it only came from the old chart's default via --reuse-values, --reset-then-reuse-values is enough." }}
{{- end }}
{{- end }}

{{/*
Whether the gateway authenticates to the log store (#1295): victorialogs mode
with a Secret named. One definition for the Lua, the volume and the mount.
*/}}
{{- define "federation-gateway.victorialogsAuth" -}}
{{- if and (eq .Values.mode "victorialogs") (include "federation-gateway.vlAuthSecret" .) }}true{{- end }}
{{- end }}

{{/*
Fail-loud guard for the store-mount preflight (#1316).

Both ways of disarming it silently are closed here, and both were REPRODUCED
before this guard existed rather than assumed:

  * empty sentinelKey — the check is `[ -e "$STORE_DIR/$SENTINEL_KEY" ]`, and
    with an empty key that tests the mount DIRECTORY, which always exists. The
    preflight would then exit 0 on every pod, in every mode, including on a
    completely unresolved mount. Nothing anywhere would say the check had
    stopped working.
  * a mode outside the enum — the script treats "not enforce" as warn, so a
    typo like `enforced` renders happily, reports success, and silently
    downgrades an operator who asked to fail closed into failing OPEN. That is
    the one direction this feature must never fail in by accident.
*/}}
{{- define "federation-gateway.validatePreflight" -}}
{{- if not (.Values.revokedSet.sentinelKey | default "") }}
{{- fail "federation-gateway: revokedSet.sentinelKey must not be empty — the preflight would test the mount directory itself, which always exists, so it would pass on every pod including a completely unresolved mount (#1316)" }}
{{- end }}
{{- if kindIs "bool" .Values.preflight.mode }}
{{- fail "federation-gateway: preflight.mode arrived as a BOOLEAN. YAML 1.1 — which Helm parses values files with — reads an unquoted `off` (and `on`/`yes`/`no`) as a boolean, so `mode: off` in a values FILE is not the string \"off\". Quote it: `mode: \"off\"`. (`--set preflight.mode=off` on the command line is unaffected.)" }}
{{- end }}
{{- if not (has .Values.preflight.mode (list "off" "warn" "enforce")) }}
{{- fail (printf "federation-gateway: preflight.mode must be \"off\", \"warn\" or \"enforce\", got %q — anything else is treated as warn, silently downgrading a fail-closed intent into fail-open (#1316)" .Values.preflight.mode) }}
{{- end }}
{{- end }}

{{/*
Fail-loud guard for the revoked-set line contract (#1235 / TRK-349).

revokedSet.tokenIdPattern is templated into revoked_check.lua and decides
which revoked.txt lines the ENFORCEMENT plane accepts. Two ways to make it
useless silently, both closed here:

  * empty — Lua's string.match against "" succeeds for every input, so an
    empty value would accept any line at all while still looking configured.
  * unanchored — a pattern without ^...$ matches a SUBSTRING, so a line
    could carry arbitrary bytes around a valid-looking id. Unambiguous whole
    lines are the entire point: the detection plane (the ADR-406 reconciler)
    reads the same file with its own parser, and the two ends can only agree
    if each line means exactly one thing.

A deploy that gets this wrong must fail at template time, not degrade into
a gateway that accepts a revoked set the reconciler reads differently.
*/}}
{{- define "federation-gateway.validateRevokedSet" -}}
{{- $_ := include "federation-gateway.revokedOnMissing" . }}
{{- $p := .Values.revokedSet.tokenIdPattern | default "" }}
{{- if not $p }}
{{- fail "federation-gateway: revokedSet.tokenIdPattern must not be empty — an empty Lua pattern accepts every revoked.txt line (#1235)" }}
{{- end }}
{{- if not (and (hasPrefix "^" $p) (hasSuffix "$" $p)) }}
{{- fail (printf "federation-gateway: revokedSet.tokenIdPattern must be anchored with ^...$ so a line matches as a whole, got %q (#1235)" $p) }}
{{- end }}
{{- /* The value has to mean the SAME THING in three dialects — this Lua
       pattern, tenant-api's Go regexp, and the reconciler's Python re. The
       characters below are meaningful in some of them and literal in the
       others, so a value carrying one can never be equivalent across all
       three, however identical the three copies look. Both directions are
       rejected, because both have a natural-looking trap:
         {  }  \  |   regex-only. Pinning the id length with braces is the
                      obvious "tightening"; Lua reads it literally, matches
                      NOTHING, and the gateway then refuses every reload —
                      staying on the set it already had, with a freshly
                      started worker enforcing none at all.
         %            Lua-only (its escape character). `%x` is the natural
                      Lua-native tightening; it works perfectly in the
                      gateway while Go and Python read it literally and
                      reject every real id — the revoke path then errors
                      and the reconciler suspects everything. Loud rather
                      than silent, but still a contract that cannot hold.
       The literal-equality test in tests/ops/test_revoked_set_contract.py
       cannot catch either: it compares the three copies to each other, and
       they ARE equal — they just do not mean the same thing. That is the
       whole of #1235, one level up. */}}
{{- range $bad := list "{" "}" "\\" "|" "%" }}
{{- if contains $bad $p }}
{{- fail (printf "federation-gateway: revokedSet.tokenIdPattern contains %q, which does not mean the same thing in all three dialects the contract has to hold in (this Lua pattern, tenant-api's Go regexp, the reconciler's Python re). Braces/backslash/alternation are regex-only and Lua takes them literally; %% is Lua-only and Go and Python take it literally. Either way the three sides stop agreeing while their literals still look identical, which is exactly the drift #1235 exists to close. If the contract genuinely needs to change it must change on all three sides together and stay expressible in all three. Got %q" $bad $p) }}
{{- end }}
{{- end }}
{{- end }}

{{/*
revokedSet.onMissing (#996): what revoked_check.lua does when the revoked file
is absent. Rendered into the filter as a string literal, so it is validated
here: a typo must fail the render, never reach a Lua branch that reads
"anything else" as one of the three. Read null-safe — a release upgraded with
--reuse-values from a chart without the key gets the default `keep` instead of
a missing-key error (Helm deep-merges the revokedSet map, but only for keys
the old values carried).
*/}}
{{- define "federation-gateway.revokedOnMissing" -}}
{{- $rs := .Values.revokedSet | default dict -}}
{{- $m := "keep" -}}
{{- if hasKey $rs "onMissing" -}}{{- $m = index $rs "onMissing" -}}{{- end -}}
{{- if not (and (kindIs "string" $m) (has $m (list "keep" "deny" "allow"))) -}}
{{- fail (printf "federation-gateway: revokedSet.onMissing must be \"keep\", \"deny\" or \"allow\", got %v (%s) (#996)" $m (kindOf $m)) -}}
{{- end -}}
{{- $m -}}
{{- end }}

{{/*
Store credentials (#1295), read null-safe. A release upgraded with
--reuse-values from a chart older than this one carries no
victorialogs.auth at all (Helm then does not merge the new defaults in),
and an operator following the README may set only existingSecret. So: a
missing `auth` is an empty map, and a missing username is the chart name —
which is this consumer's name in helm/victorialogs auth.consumers
(tests/shared/test_victorialogs_consumers.py renders both ways).
*/}}
{{- define "federation-gateway.vlAuthSecret" -}}
{{- $auth := .Values.victorialogs.auth | default dict -}}
{{- $auth.existingSecret | default "" -}}
{{- end }}
{{- define "federation-gateway.vlAuthUser" -}}
{{- $auth := .Values.victorialogs.auth | default dict -}}
{{- $auth.username | default .Chart.Name -}}
{{- end }}

{{/*
federation-gateway (#1295 PR2). The namespace the upstream runs in, for the
egress rule: `networkPolicy.upstreamNamespace` when set, else read from
`upstream.host` — `name` is this release's namespace, `name.ns.svc` or
`name.ns.svc.cluster.local` is `ns`, lower-cased. Anything else (an external
FQDN, an IP, a custom cluster domain, a bare `name.ns`, which could
just as well be a domain) fails: the egress rule must not be a guess.
*/}}
{{- define "federation-gateway.upstreamNamespace" -}}
{{- $np := .Values.networkPolicy | default dict -}}
{{- /* DNS is case-insensitive, namespace names are not: lower-case first. */ -}}
{{- $host := lower (toString .Values.upstream.host) -}}
{{- $ns := "" -}}
{{- $parts := splitList "." $host -}}
{{- if $np.upstreamNamespace -}}
{{- $ns = toString $np.upstreamNamespace -}}
{{- else if contains ":" $host -}}
{{- fail (printf "federation-gateway: upstream.host %q is an IP address; set networkPolicy.upstreamNamespace, or networkPolicy.restrictEgress=false and allow that egress yourself (#1295)" (toString .Values.upstream.host)) -}}
{{- else if eq (len $parts) 1 -}}
{{- $ns = .Release.Namespace -}}
{{- else if and (ge (len $parts) 3) (eq (index $parts 2) "svc") (or (eq (len $parts) 3) (eq (join "." (slice $parts 3)) "cluster.local")) -}}
{{- $ns = index $parts 1 -}}
{{- else -}}
{{- fail (printf "federation-gateway: cannot tell which namespace upstream.host %q is in, and the NetworkPolicy allows egress only to it. Use the Service form `<svc>.<namespace>.svc` (or `.svc.cluster.local`), or set networkPolicy.upstreamNamespace (a custom cluster domain needs it too); for an upstream outside the cluster set networkPolicy.restrictEgress=false and allow that egress yourself (#1295)" (toString .Values.upstream.host)) -}}
{{- end -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $ns) -}}
{{- fail (printf "federation-gateway: %q is not a namespace name (lower-case DNS label); a rule for it would select nothing and drop the upstream traffic silently (#1295)" $ns) -}}
{{- end -}}
{{- $ns -}}
{{- end }}

{{/*
federation-gateway (#1295). The upstream POD port the egress rule allows:
networkPolicy.upstreamPort when set, else upstream.port (a Service port —
NetworkPolicy matches the pod port, so set the override when they differ).
*/}}
{{- define "federation-gateway.upstreamPort" -}}
{{- $np := .Values.networkPolicy | default dict -}}
{{- $port := atoi (toString .Values.upstream.port) -}}
{{- if and (hasKey $np "upstreamPort") (ne (toString $np.upstreamPort) "") (ne (toString $np.upstreamPort) "<nil>") -}}
{{- $port = atoi (toString $np.upstreamPort) -}}
{{- end -}}
{{- if or (lt $port 1) (gt $port 65535) -}}
{{- fail (printf "federation-gateway: upstream port %d (upstream.port or networkPolicy.upstreamPort) is not 1-65535 (#1295)" $port) -}}
{{- end -}}
{{- $port -}}
{{- end }}

{{/*
Upstream route timeout, in seconds — ONE definition for every forwarding route
in files/envoy.yaml and for the in-flight lease TTL in files/inflight_limit.lua.
The lease TTL is only a sound bound if it is longer than the longest request a
route can carry, so the two must not be able to drift apart.
*/}}
{{- define "federation-gateway.routeTimeoutSeconds" -}}30{{- end }}

{{/*
In-flight lease TTL, in seconds: the route timeout plus a 5s margin. Envoy's
Lua filter gets no callback when the CLIENT resets a stream (no
envoy_on_response, no destroy hook), so a slot taken by a request whose client
disconnected is reclaimed when its lease expires. The route timeout bounds how
long a legitimate request can hold the slot (it covers the complete upstream
response, body included), so a lease older than this is never a live query.
*/}}
{{- define "federation-gateway.inflightLeaseSeconds" -}}
{{- add (atoi (include "federation-gateway.routeTimeoutSeconds" .)) 5 -}}
{{- end }}

{{/*
Per-token in-flight limit (ADR-404 §Gateway 驗章、撤銷與限流), read null-safe:
a release upgraded with --reuse-values from a chart without `inflightLimit`
gets the ADR default (on, 4), not a missing-key render error.
`inflightEnabled` renders "true" or "".
*/}}
{{- define "federation-gateway.inflightEnabled" -}}
{{- $il := .Values.inflightLimit | default dict -}}
{{- $on := true -}}
{{- if hasKey $il "enabled" -}}{{- $on = $il.enabled -}}{{- end -}}
{{- if not (kindIs "bool" $on) -}}
{{- fail (printf "federation-gateway: inflightLimit.enabled must be a boolean, got %v (%s)" $on (kindOf $on)) -}}
{{- end -}}
{{- if $on -}}true{{- end -}}
{{- end }}

{{/*
The per-WORKER slot count templated into inflight_limit.lua.

The Lua counter lives in each Envoy worker thread's own Lua state (there is no
memory shared between workers), and the kernel spreads a token's connections
over the workers. So `inflightLimit.maxPerToken`, a per-INSTANCE target, is
divided over `.Values.concurrency` workers: perWorker =
max(1, floor(maxPerToken / concurrency)).

What that bounds, exactly: a token can have at most concurrency x perWorker
queries in flight on one instance, and is always admitted while it has fewer
than perWorker on the worker its connection landed on.
  * concurrency divides maxPerToken (4/2, 4/1): the instance bound IS
    maxPerToken; one connection alone gets maxPerToken / concurrency.
  * otherwise the instance bound is below maxPerToken (4/3 -> 3x1 = 3) or,
    once concurrency > maxPerToken, above it (4/8 -> 8x1 = 8): no worker can
    get less than one slot without refusing every query.
No render failure for the second case on purpose: earlier values advice was
to align `concurrency` with the CPU limit, and an upgrade must not break for
an operator who did. Only invalid input (non-integer, < 1) fails the render.
*/}}
{{- define "federation-gateway.inflightPerWorker" -}}
{{- $il := .Values.inflightLimit | default dict -}}
{{- $max := 4 -}}
{{- if hasKey $il "maxPerToken" -}}{{- $max = $il.maxPerToken -}}{{- end -}}
{{- if not (or (kindIs "float64" $max) (kindIs "int64" $max) (kindIs "int" $max)) -}}
{{- fail (printf "federation-gateway: inflightLimit.maxPerToken must be a whole number, got %v (%s)" $max (kindOf $max)) -}}
{{- end -}}
{{- $maxI := int $max -}}
{{- if or (ne (float64 $maxI) (float64 $max)) (lt $maxI 1) -}}
{{- fail (printf "federation-gateway: inflightLimit.maxPerToken must be a whole number >= 1, got %v" $max) -}}
{{- end -}}
{{- $w := int .Values.concurrency -}}
{{- if lt $w 1 -}}
{{- fail (printf "federation-gateway: concurrency must be >= 1, got %v" .Values.concurrency) -}}
{{- end -}}
{{- max 1 (div $maxI $w) -}}
{{- end }}

{{/*
Render-time check for the in-flight limit; a no-op when it is disabled.
*/}}
{{- define "federation-gateway.validateInflightLimit" -}}
{{- if include "federation-gateway.inflightEnabled" . -}}
{{- $_ := include "federation-gateway.inflightPerWorker" . -}}
{{- end -}}
{{- end }}
