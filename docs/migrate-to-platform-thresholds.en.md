---
title: "Switch to platform thresholds: the steps"
tags: [migration, thresholds, rule-packs]
audience: [platform-engineer, sre]
version: v2.9.0
lang: en
---

# Switch to platform thresholds: the steps

> **Language / 語言：** [中文](./migrate-to-platform-thresholds.md) | **English (Current)**

For platform engineers who chose "Switch to platform thresholds" in the [migration guide](migration-guide.en.md). Move one service at a time: connect the platform's rules, run old and new side by side, switch once confirmed, then take the next one. Every step can be undone, and services you have not moved are unaffected.

The example tenant is `shop-cache`, which uses Redis.

## Who gets notified at each stage

| Stage | Old channel | The tenant's new channel |
|---|---|---|
| 1. Connected to the platform | Old alerts, **plus the new ones** | Not there yet |
| 2. Side by side | Both old and new alerts | Both old and new alerts |
| 3. After the switch | Nothing for this tenant | Only the new alerts |

⚠️ While both run, the same problem notifies twice. If your alerts trigger automated actions, deal with that first; see [Connecting alerts to automated actions](alerting-best-practices.en.md).

## 1. Connect to the platform

For the first service, pick one that a [rule pack](rule-packs/README.md) already covers, whose team is willing, and where a mistake costs little.

1. Deploy threshold-exporter as in [GitOps deployment](integration/gitops-deployment.en.md). Load the rule pack as in [connect your own Prometheus](integration/byo-prometheus-integration.en.md), and have this service's metrics carry the `tenant` label. Without that label, the platform's alerts never fire.
2. Write the numbers from the old rules as the tenant's thresholds. Units may differ, so check the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md) first:

    ```yaml
    # conf.d/shop-cache.yaml
    tenants:
      shop-cache:
        redis_memory_used_bytes: "8589934592"
        redis_connected_clients: "200"
    ```

3. Once deployed, confirm in Prometheus that both the metric and the threshold exist. Each query must return a result with `tenant="shop-cache"`:

    ```promql
    tenant:redis_memory_used_bytes:max
    tenant:alert_threshold:redis_memory_used_bytes
    ```

⚠️ **From now on the platform's alerts can fire.** The tenant has no route of its own yet, so they go to the first matching route in your old config, usually the default receiver.

## 2. Run side by side

**Set up the tenant's new channel.** For other receiver types, see [notification routing](integration/notification-routing.en.md#receivers):

```yaml
# conf.d/shop-cache.yaml
tenants:
  shop-cache:
    redis_memory_used_bytes: "8589934592"
    redis_connected_clients: "200"
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
        channel: "#shop-cache-alerts"
```

**Change the old Alertmanager config so both sides receive alerts.** Generated tenant routes come after your existing ones, so without this change an alert stops at the old route that takes it. Wrap your existing child routes in one route with `continue: true`:

```yaml
# alertmanager.yaml
route:
  receiver: legacy-default
  routes:
  - receiver: legacy-default             # new: same as the top-level receiver
    continue: true                       # new: keep matching further down afterwards
    routes:
    - matchers: ['severity="critical"']  # your existing child routes, unchanged
      receiver: legacy-pager
```

**Merge and check**:

```bash
da-tools generate-routes --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yaml -o alertmanager.merged.yaml
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=RedisHighMemory tenant=shop-cache severity=warning
```

The second command must print `legacy-default,tenant-shop-cache`. If it does, deploy `alertmanager.merged.yaml` as in [connect your own Alertmanager](integration/byo-alertmanager-integration.en.md); with Prometheus Operator, see [set up the alert routes](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes).

- For later routing changes, edit `alertmanager.yaml` and generate again. `alertmanager.merged.yaml` is output: do not edit it by hand, and it cannot be used as `--base-config`.
- ⚠️ The v2.9.0 image has no `--output-alertmanager`, and its merge drops your existing child routes, so it cannot be used for this step. <!-- image-caveat: v2.9.0 -->

**Run both for one to two weeks**, covering peak hours, a weekend and backup windows. Meanwhile, check the quality of the platform's alerts:

```bash
da-tools alert-quality --prometheus http://localhost:9090 --tenant shop-cache --period 7d
```

Switch only when all three hold:

- Every alert in the old channel that really needed action has a matching **platform alert** in the new one. The new channel receives the old alerts too, and those do not count; the platform alert names are in the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md). No tool compares them for you; go through them one by one.
- `alert-quality` shows no `bad`, or you found the cause of each `bad` and adjusted the threshold.
- The people on call confirm they can act on the new alerts alone.

## 3. Switch

The order matters: change the route first, then delete the old rules, and there is no gap without notifications.

1. In `alertmanager.yaml`, add one line to the wrapping route so this tenant no longer enters the old routes:

    ```yaml
      - receiver: legacy-default
        matchers: ['tenant!="shop-cache"']   # new
        continue: true
    ```

2. Merge and check again with the commands above. This time only `tenant-shop-cache` must be printed. Then deploy.
3. Delete this service's old rules from wherever you keep them. Remove whole rules, then run `promtool check rules`. Keep a copy in Git; you need it to go back.
4. Confirm that only the platform's alerts remain for this tenant, and that they go only to the new channel:

    ```bash
    curl -sG http://localhost:9093/api/v2/alerts --data-urlencode 'filter=tenant="shop-cache"' \
      | jq -r '.[] | "\(.labels.alertname) → \([.receivers[].name] | join(","))"'
    ```

You do not need `da-tools cutover`; it only switches rules that were moved as they are.

## Go back

Reverse the order: add the old rules back and confirm they are loaded, then let the tenant back into the old route, merge again and deploy. That puts you back to running side by side:

- The line excludes only this tenant (`tenant!="shop-cache"`): delete the whole line.
- The line excludes others too (`tenant!~"shop-cache|shop-mysql"`): delete only the name that goes back and keep the rest.

To leave entirely, follow [tenant removal](integration/tenant-lifecycle.en.md#removal), but keep the exporter that the old rules still need. All tenants share the rule packs, so remove one only when no other tenant uses it.

## 4. Move the next service

Repeat 1 to 3. When you switch, add the new tenant to the same line, for example `tenant!~"shop-cache|shop-mysql"`.

Conditions no rule pack covers do not have to move:

- Keep them in your old rules. Both can coexist for good.
- Have the platform team [add them to a rule pack](getting-started/for-domain-experts.en.md), or have the tenant write them as [custom alerts](getting-started/for-tenants.en.md).

When everything has moved, check the whole config with `da-tools validate-config --config-dir conf.d/`, and confirm the old rule files hold only what you chose to keep.
