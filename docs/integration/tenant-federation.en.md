---
title: "Tenants: Read Back Your Own Metrics and Logs"
tags: [integration, federation, multi-tenant, logs, tenant-api]
audience: [tenant, sre]
version: v2.9.0
lang: en
---

# Tenants: Read Back Your Own Metrics and Logs

> **Language / 語言：** [中文](./tenant-federation.md) | **English (Current)**

For the people who operate a tenant: use a token to read **your own tenant's** data from the platform. Other tenants' data cannot be read.

| What you want | Token type | Section |
|---|---|---|
| Pull metrics from the platform into your own Prometheus or Grafana | `metrics` | [Pull metrics](#pull-metrics) |
| Query the access records the platform keeps about you | `logs` | [Query logs](#query-logs) |

This feature is not generally available yet, and a platform can currently offer only one of the two, metrics or logs. Ask the platform team first:

- Which one is on.
- The address to use, written `$FED_GW` below.
- Whether the limits were changed. The numbers below are the defaults.

> Platform teams setting this up: see the [federation-gateway chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.en.md).

## Get a token

You need the **admin** permission on the tenant. Tokens are issued in the portal only; issuing one from a script is not supported. The v2.9.0 portal image does not have this screen yet. <!-- image-caveat: v2.9.0 -->

1. Sign in to the portal, open **Tenant Manager** and select only your tenant.
2. Click **Federation tokens**, choose the type `metrics` or `logs`, describe its use (for example `grafana-prod`), and click **Issue**.
3. Copy the token, keep it, then click **I have saved it**. ⛔ **The token is shown only this once.**

If there is no **Federation tokens** button, check that you are signed in and that exactly one tenant is selected. If the window says federation tokens are not enabled, ask the platform team to turn them on.

Save the token to a file owned by the account that runs Prometheus, so nobody else can read it. This assumes the account is `prometheus`:

```sh
umask 077
printf '%s' '<token>' > /etc/prometheus/federation-token
chown prometheus /etc/prometheus/federation-token
```

The `curl` examples below read this file too; run them as an account that can.

The token always goes in the `Authorization: Bearer` header. A token in the URL is not read.

### Replace it every 4 hours

A token expires after 4 hours by default and is never extended. Before it expires, click **Rotate** in the same window to issue a new token of the same type; after **I have saved it**, choose when to revoke the old one. An expired token cannot be rotated: issue a new one. Write the new token to the same file; Prometheus needs no reload.

To pull data unattended for longer, ask the platform team to raise the lifetime.

### Revoke

Click **Revoke** when a token leaked or is no longer used. It takes effect in about 1 to 2 minutes; until then the old token still works.

## Pull metrics

First check that you can read. Every row should carry your own `tenant`:

```sh
curl -sG "$FED_GW/api/v1/query" \
  -H "Authorization: Bearer $(cat /etc/prometheus/federation-token)" \
  --data-urlencode 'query=count by (tenant) ({__name__=~"mysql_.*"})'
```

Replace `mysql_` with the prefix of your database's metrics.

**Only metrics with a `tenant` label can be read**: those of the database exporters, the `tenant:…` metrics the platform computes, and your own thresholds (`user_threshold`). Raw container metrics (`container_*`, `kube_*`) do not have the label, so they cannot be read.

### Into your own Prometheus

```yaml
scrape_configs:
  - job_name: platform-federation
    scheme: https
    metrics_path: /federate
    honor_labels: true        # keep the original job and instance; without it they become exported_*
    scrape_interval: 60s
    scrape_timeout: 30s
    sample_limit: 100000      # above this the whole scrape fails, so one scrape cannot pull in too much
    params:
      'match[]':
        - '{__name__=~"mysql_.*|tenant:.*"}'
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/federation-token
    static_configs:
      - targets: ['<federation-gateway-host>:443']
```

`/federate` returns only the current values. Data missed during an interruption is not filled in; query it with `/api/v1/query_range`, in pieces.

The scrape fails once the token expires, so set an alert on `up{job="platform-federation"} == 0`.

### Into Grafana

Add a Prometheus data source:

- **URL**: `$FED_GW`
- **HTTP headers** (Custom HTTP Headers in older versions): add `Authorization` with the value `Bearer <token>`

A new token has to be entered here by hand. If **Save & test** shows an error, run a query in Explore first: Grafana may have probed an endpoint that is not open, and if the query returns data all is well.

### Available APIs

`/api/v1/query`, `/api/v1/query_range`, `/api/v1/series`, `/api/v1/labels`, `/api/v1/label/<name>/values`, `/federate`.

`remote_read` is not supported. When the platform runs the cluster version of VictoriaMetrics, `/federate` is not available either; you can only query.

## Query logs

What you can query is **the access records the platform keeps for your tenant**: which token was used, what was queried and how it ended. Your own applications' logs are not included.

First ask the platform team to turn this on for your tenant (`_log_projection: enable`). Records start at that moment and earlier ones are not added, so an empty result right afterwards is normal.

```sh
curl -s "$FED_GW/select/logsql/query" \
  -H "Authorization: Bearer $(cat /etc/prometheus/federation-token)" \
  --data-urlencode 'query=_time:1h log_type:federation_audit' \
  --data-urlencode 'limit=100'
```

The query language is [LogsQL](https://docs.victoriametrics.com/victorialogs/logsql/), not PromQL. Two rules apply to every query:

- **Give a time range** (`_time:1h`). A query with no range, or one over 7 days, is refused.
- **`/select/logsql/query` needs a `limit`**, 1 to 1000. When that is not enough, narrow the time range and query in batches.

### Available endpoints

| Available | Under `/select/logsql/`: `query`, `hits`, `facets`, `stats_query`, `stats_query_range`, `streams`, `stream_ids`, `stream_field_names`, `stream_field_values`, `field_names`, `field_values` |
|---|---|
| **Not supported** | `/select/logsql/tail` (live streaming), every write endpoint, any path not listed |

Without a `limit`, `field_values` and `stream_field_values` get the maximum, so they list at most 1000 values.

In Grafana's VictoriaLogs data source, neither a template variable's limit nor the **Query Builder** limit on field values may exceed 1000, or the request gets a `400`.

### The fields of a record

| Field | Content |
|---|---|
| `_time` | Time |
| `_msg` | The same record as text |
| `tenant_id`, `log_type` | Tenant, record type |
| `log_event_id` | The number of this record. **Include it when you report a problem**: the platform team can find the full record with it |
| `status`, `response_flags`, `duration_ms` | Response code, the gateway's response flags, how long it took |
| `method`, `path`, `query` | The request |
| `token_id` | Which token was used |

Internal details of the platform (backend IPs, node and Pod names) do not appear here.

To stop keeping a field such as `query`, tenant-api has [an API](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md#put-apiv1tenantsidfederationlog-visibility), but the portal has no screen for it yet. Tell the platform team if you need this.

## Limits

The platform may have changed these. Each gateway instance counts the first two on its own.

| Item | Default |
|---|---|
| Queries | 15 a minute for each token, with bursts of up to 10; 60 a minute for the whole tenant, with bursts of up to 20 |
| Queries at the same time | 4 for each token; only 2 when they all share one connection |
| Valid tokens | 16 for each tenant |
| Issuing tokens | 5 a minute for each tenant |

A Grafana dashboard with many panels hits the limits most easily. Give Grafana, alert evaluation and scripts a token each.

## When you get an error

| Response | Meaning | What to do |
|---|---|---|
| `401` | The token expired, is incomplete, or was not issued by this platform | Issue a new one |
| `403` with `Audiences in Jwt are not allowed` | Wrong token type: a `metrics` token used for logs, or the reverse | Issue a token of the right type |
| `403`, otherwise | The token was revoked, or the path is not open | Issue a new one, or use the APIs listed above |
| `404` | The metrics path is not open | Use the APIs listed above |
| `429` with `too many concurrent queries for this token` | Too many queries at the same time | Wait for the running ones to finish |
| `429`, otherwise | Too many queries | Wait a minute, or scrape less often |
| `422` | The metric query failed to run, most often because it read too much data | Read the body; if it is too much data, shorten the time range and query in pieces |
| `400` starting with `federation gateway:` | The `limit` of a log query is missing, repeated or too large | Give one valid `limit` |
| `400` with `parse error` or `cannot parse` | The query syntax is wrong | Correct the query |
| `too big time range` in the body | The log query has no time range, or one over 7 days | Narrow it with `_time:` |
| `413` | The request body is over 1 MiB | Split the query |
| `415` | The POST of a log query is not a form | Use `application/x-www-form-urlencoded`, or put the parameters in the URL |
| `503`, `504` | The platform is busy, the query ran too long, or access is closed for now | Narrow the query and try again; if it persists, contact the platform team |

Do not retry a `422` or `429` at once; it only keeps failing.

**A `200` with no data**:

- Metrics: the metric may have no `tenant` label, or no data in that period. Use the `count by (tenant)` query above to see what is there.
- Logs: widen the time range first. If it is still empty, ask the platform team whether log queries are on for this tenant.

## Related

- [Tenant metrics federation specification](../design/tenant-metrics-federation.en.md) and [tenant log isolation and projection specification](../design/tenant-log-isolation.en.md): how the isolation works and where each number comes from
- [ADR-404](../adr/404-tenants-pull-their-own-metrics-back.en.md) and [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.en.md): why it is designed this way
