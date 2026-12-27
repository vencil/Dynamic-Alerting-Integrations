---
title: "Notification Routing and Receivers"
tags: [integration, alertmanager, routing]
audience: [platform-engineer, sre, tenant]
version: v2.9.0
lang: en
---
# Notification Routing and Receivers

> **Language / 語言：** [中文](./notification-routing.md) | **English (Current)**

Who gets an alert, and how often, is set by `_routing` in `conf.d/`. This page covers how to write it; for deploying it to Alertmanager, see [Connect your own Alertmanager](byo-alertmanager-integration.en.md).

| I want to | Section |
|---|---|
| Get one tenant notified | [Smallest example](#smallest-example) |
| Choose a receiver type, store credentials | [Receivers](#receivers), [Credentials](#keep-credentials-in-a-secret) |
| Send some alerts elsewhere | [Splitting](#send-specific-alerts-elsewhere) |
| Change the message | [Message templates](#message-templates) |
| Send tenants' alerts to the NOC too | [Enforced notifications](#platform-enforced-notifications) |
| Show the NOC and the tenant different wording | [Different wording for the NOC](#different-wording-for-the-noc) |
| Run a tenant in several clusters | [Several clusters](#a-tenant-in-several-clusters) |

## Smallest example

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    _routing:
      receiver:
        type: webhook
        url: https://webhook.example.com/alerts
```

Check before submitting:

```bash
da-tools generate-routes --config-dir conf.d --validate --strict
```

If you use shared Secrets, or credentials for `http_config` or SMTP, add `--policy <policy file>` both when checking and when generating. Without it those receivers count as errors and are skipped.

Timing and grouping you can adjust. Values for all tenants go in `_routing_defaults` in `_defaults.yaml`; what a tenant writes wins. ⚠️ When neither is written, the values come from the top-level `route` of your Alertmanager config, so it is best to spell them out in `_routing_defaults`:

| Field | Meaning | Suggested | Allowed |
|---|---|---|---|
| `group_by` | Alerts sharing these labels go into one notification | `[alertname, tenant]` | — |
| `group_wait` | Wait before the first notification | 30s | 5s–5m |
| `group_interval` | Wait before notifying about new alerts in the group | 5m | 5s–5m |
| `repeat_interval` | Wait before reminding when nothing recovered | 4h | 1m–72h |

Values outside the range are moved to the nearest limit with a warning. Write durations like `30s`, `1h30m` or `1d`, without decimals.

## Receivers

| `type` | Required | Sends recovery notices when `send_resolved` is not written |
|---|---|---|
| `webhook` | `url` | Yes |
| `slack` | `api_url` (usually `channel` too) | No |
| `email` | `to`, `smarthost`, `from` | No |
| `teams` | `webhook_url` | Yes |
| `rocketchat` | `url` | Yes |
| `pagerduty` | exactly one of `routing_key`, `service_key` | Yes |

- The recovery default differs by type, so write `send_resolved: true` or `false` if you care. Do not leave the value empty: empty means `false`.
- Booleans must be `true` or `false`, unquoted; `yes` and `no` are not accepted.
- Optional fields and formats are defined in [`tenant-config.schema.json`](../schemas/tenant-config.schema.json).

⚠️ When a receiver is wrong, the generator usually skips that tenant's notifications, still produces everyone else's, and only prints a warning. A few errors, such as a boolean written as a string, stop the output for all tenants. So CI must run `--validate`, which exits non-zero in both cases.

## Keep credentials in a Secret

Credentials such as a Slack URL, PagerDuty key or SMTP password cannot be written in `conf.d/`. Point to a Kubernetes Secret:

```yaml
_routing:
  receiver:
    type: slack
    api_url: {secret: {key: slack-url}}
    channel: "#db-alerts"
```

This reads `slack-url` from the Secret `da-<tenant>`. The Secret name always comes from the tenant id, so a tenant cannot refer to another tenant's Secret.

### Setup

1. Create the Secret in Alertmanager's namespace, for example:

   ```bash
   kubectl create secret generic da-db-a -n monitoring \
     --from-literal=slack-url="$SLACK_WEBHOOK_URL"
   ```

2. Add `--secret-mounts-out secret-mounts.json` when generating; it lists the Secrets and keys to mount.
3. Mount each listed Secret at `/etc/alertmanager/secrets/<secret name>/`:

   ```yaml
   # spec of the Alertmanager Pod
   containers:
     - name: alertmanager
       volumeMounts:
         - name: da-db-a
           mountPath: /etc/alertmanager/secrets/da-db-a
           readOnly: true
   volumes:
     - name: da-db-a
       secret:
         secretName: da-db-a
         optional: true      # without this, Alertmanager cannot start when the Secret is missing
   ```

   To use another location, pass `--secret-mount-root`, and also change any path fixed in your own config, such as the heartbeat's `url_file`.

⚠️ The generator cannot see whether a Secret exists. If one is not mounted, the config loads normally and only fails when a notification is sent. The TLS `tls_config.key` is the exception: not mounting it makes the whole reload fail.

### Which fields need a Secret

| Type | Fields |
|---|---|
| Slack, Teams, Rocket.Chat | `api_url`, `webhook_url`, `url` |
| PagerDuty | `routing_key`, `service_key` |
| Email | `auth_password` |
| Webhook `http_config` | `basic_auth.password`, `authorization.credentials`, `bearer_token`, `tls_config.key`, each entry of `http_headers.<name>.secrets`, and `client_secret` / `client_certificate_key` / `tls_config.key` under `oauth2` |

- A webhook `url` may be written directly or come from a Secret. Written directly, it must not contain a user name or password (`user:pass@`).
- Fields ending in `_file` are refused, because they would let a tenant read files inside the Alertmanager container.
- If the proxy needs authentication, the platform sets `HTTPS_PROXY` on the Alertmanager Pod and the receiver writes `http_config.proxy_from_environment: true`.

### When the credential goes to an address the receiver chose

`auth_password` and the credentials in `http_config` are sent to an address chosen by whoever wrote the setting. To keep them from leaking, all of these must hold:

- The deployment policy file sets `allowed_domains`, and the destination is in it. Write the destination directly; it cannot come from a Secret too.
- Credentials in `http_config` (except `tls_config.key`) need `follow_redirects: false`.
- `proxy_url` is not set.
- A tenant's receiver uses only its own Secret, not a shared one.

⛔ With `oauth2`, Alertmanager follows redirects when it fetches the token, and this cannot be turned off. Point `token_url` only at a service you trust, and list its exact host name in `allowed_domains`, without a wildcard.

### Share one Secret between tenants

In the deployment policy file (the one `generate-routes --policy` reads), list an alias, the real Secret name, and the fields it may be used in:

```yaml
allowed_domains: ["*.example.com"]
shared_secrets:
  corp-alerting: {secret: corp-alerting, fields: [api_url, webhook_url]}
  corp-smtp: {secret: corp-smtp, fields: [auth_password]}
```

A receiver refers to it like this:

```yaml
api_url: {secret: {shared: corp-alerting, key: url}}
```

- `fields` takes full paths, such as `http_config.basic_auth.password`; for custom headers write `http_config.http_headers.*.secrets[]`.
- The Secret name must not start with `da-`.
- [Enforced notifications](#platform-enforced-notifications) belong to no tenant, so they can only use shared Secrets (except when the receiver contains `{{tenant}}`).

### Replace credentials already written in plain text

```bash
# See what would change
da-tools migrate-credentials --config-dir conf.d

# Rewrite, and produce the Secret files
da-tools migrate-credentials --config-dir conf.d --manifests-out ../da-secrets --write
```

`--manifests-out` must point outside the repo: the files hold the real credentials. If you use a policy file, add `--policy` to both commands.

- The exit code is **still 1** after a successful rewrite, because there are credentials left for you to replace. Only `--write wrote nothing` means that nothing was written.
- **Before** deploying the new config, apply the Secrets to the cluster and mount them as in [Setup](#setup), or notifications cannot be sent:

  ```bash
  kubectl apply -n monitoring -f ../da-secrets/
  ```

- Plain text in platform files has to be changed to a shared Secret by hand.

⛔ Every credential that was ever in Git must be replaced with a new one. Deleting it from the file is not enough.

⚠️ The v2.9.0 image has no `migrate-credentials`; use a newer image.<!-- image-caveat: v2.9.0 -->

## Send specific alerts elsewhere

Use `overrides` to send one alert, or one kind of metric, somewhere else; use `routes` to split by other labels:

```yaml
_routing:
  receiver: {type: slack, api_url: {secret: {key: slack-url}}, channel: "#db-alerts"}
  overrides:
    - alertname: MariaDBHighConnections
      receiver: {type: pagerduty, routing_key: {secret: {key: pagerduty}}}
    - metric_group: mysql_replication_lag
      receiver: {type: email, to: ["dba@example.com"], smarthost: "smtp.example.com:587", from: "alert@example.com"}
  routes:
    - match: {severity: critical}
      receiver: {type: webhook, url: https://oncall.example.com/alerts}
```

- Each `overrides` entry takes either `alertname` or `metric_group`, not both.
- `overrides` are checked before `routes`, each from top to bottom. **The first match wins**, and the alert does not also go to the default receiver. Put the more specific ones first.
- Timing and grouping not written here come from the tenant's `_routing`.

## Message templates

`title` and `text` for Slack and Teams, and `text` and `html` for Email, accept [Alertmanager's template syntax](https://prometheus.io/docs/alerting/latest/notifications/):

```yaml
title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }} ({{ .CommonLabels.tenant }})'
text: |-
  {{ range .Alerts -}}
  {{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }} {{ .Labels.severity }}: {{ .Annotations.summary }}
  {{ .Annotations.description }}
  {{ end }}
```

When two clusters fire at once, it sends:

```text
FIRING: MariaDBHighConnections (t1)
[east] FIRING warning: MariaDB high connections on t1
91% of max_connections
[west] FIRING warning: MariaDB high connections on t1
82% of max_connections
```

- One notification can hold several alerts, so list them with `{{ range .Alerts }}`. `.CommonAnnotations` only has values identical across all of them, and prints blank when they differ.
- Slack without `text` shows only a title, so always write one.
- Email with only `text` still carries the built-in HTML version, which is what most mail clients show. Write `html` for full control.

## Platform enforced notifications

The platform team can require that some alerts always go to a given place as well. Tenants cannot turn this off, and their own notifications are not affected.

⛔ Tenants' custom alerts (`_custom_alerts`) do **not** reach the enforced notification; they go only to the tenant. If the tenant has no `_routing`, nobody receives them.

Write it in `_defaults.yaml` at the root of `conf.d/`:

```yaml
_routing_enforced:
  enabled: true
  receiver:
    type: webhook
    url: https://noc.example.com/alerts
  match:
    - 'severity="critical"'
    - 'alert_source="tenant"'
```

- `match` must be a list of strings, and an alert must satisfy all of them. In any other form the notification **is not created** and only a warning is printed. Leaving `match` out receives tenant and platform alerts (but not custom alerts).
- There can be only one enforced notification. If you need a second, write it in your own Alertmanager config with `continue: true`.
- For the platform's own alerts, see [The platform's own alerts](alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts).

To give each tenant a dedicated channel, put `{{tenant}}` in the receiver:

```yaml
  receiver:
    type: slack
    api_url: {secret: {shared: noc-slack, key: url}}   # list noc-slack under shared_secrets in the policy
    channel: "#alerts-{{tenant}}"
```

This creates a route for **every** tenant, including those without `_routing`. Also write `match: ['alert_source="tenant"']`, or a few platform alerts will land in tenant channels.

### Different wording for the NOC

Most rule pack alerts carry two summaries: `summary` is written for the tenant, `platform_summary` for the platform on-call, usually with the tenant's tier (`tier` in `_metadata`). Have the enforced receiver read the latter; the tenant side needs no change:

```yaml
  receiver:
    type: slack
    api_url: {secret: {shared: noc-slack, key: url}}
    channel: "#noc-alerts"
    title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }}'
    text: |-
      {{ range .Alerts -}}
      {{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }} {{ .Labels.severity }}: {{ or .Annotations.platform_summary .Annotations.summary }}
      {{ end }}
```

- Some alerts have no `platform_summary` (`MariaDBDown`, for example), so `or` takes the first one that has a value.
- A webhook receiver needs no setup here: both summaries are in the JSON. Have the receiving side read `platform_summary`, and `summary` only when it is missing.
- The wording lives in the rule packs. To change it, use your own rules; see [custom rule governance](../custom-rule-governance.en.md).

## A tenant in several clusters

By default, the same alert firing in two clusters is **one** notification holding two alerts, each with its `da_cluster`. To see which cluster is which, use the [template above](#message-templates).

To get one notification per cluster, add `da_cluster` to the grouping:

```yaml
_routing_defaults:
  group_by: ["alertname", "tenant", "da_cluster"]
```

Two things to know first:

1. Alerts about a whole tenant, such as "no threshold set", then arrive once per Prometheus.
2. Changing `group_by` resends every alert firing at that moment. PagerDuty opens new incidents, and the old ones must be closed by hand.

A tenant's custom alerts (`_custom_alerts`) are always grouped by tenant and alert name; this setting does not affect them.

## Related

- [All generate-routes options and error messages](../cli-reference.en.md#generate-routes)
- [How routing settings merge, and routing profiles](../adr/104-cross-domain-routing-profiles-and-domain-policies.en.md)
- [Alerting design fundamentals](../alerting-design-fundamentals.en.md)
