---
title: "Hands-on Lab: From Zero to Production Alerting"
tags: [scenario, hands-on, lab, adoption, tutorial]
audience: [platform-engineer, tenant]
version: v2.9.0
lang: en
---

# Hands-on Lab: From Zero to Production Alerting

> **Language / 語言：** **English (Current)** | [中文](./hands-on-lab.md)

Take an alerting configuration from scaffold to validation to an Alertmanager config on the command line, and see who a change affects. About 30 minutes; Docker only, no Kubernetes.

- To see the product running first, take [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md): the UI and a real alert in your browser.
- Already know the commands? Every step runs on its own; jump to any command from [Step 3](#step-3-validate-the-configuration) on.

> ⚠️ The output on this page comes from the latest source. The current `:latest` image is v2.9.0, which is older: Step 1 does not write `da-render.yaml`, `environments/` or `kustomize/base/rendered/`; Step 3 lists fewer checks and reports a few threshold keys as unknown; Step 5 orders the fields differently and Step 6 formats the report differently; `--output-alertmanager` (Step 4) and `--strict` (Step 8) arrive with the next release. <!-- image-caveat: v2.9.0 -->

## Set up

Create a working directory and define a `da-tools` function; every command below uses it. The function lives in this terminal only, so stay in `~/da-lab`.

```bash
mkdir -p ~/da-lab && cd ~/da-lab

da-tools() {
  docker run --rm --user "$(id -u):$(id -g)" -v "$(pwd):/workspace" -w /workspace \
    ghcr.io/vencil/da-tools:latest "$@"
}
```

## Step 1: Scaffold the project

```bash
da-tools init --ci github --deploy kustomize \
  --tenants prod-mariadb,prod-redis,prod-kafka,staging-pg,prod-oracle \
  --rule-packs mariadb,redis,kafka,jvm,postgresql,oracle,db2,kubernetes \
  --non-interactive
```

See what it created:

```bash
find . -type f | sort
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/init-files.txt"}
./.da-init.yaml
./.github/workflows/dynamic-alerting.yaml
./.pre-commit-config.da.yaml
./conf.d/_defaults.yaml
./conf.d/prod-kafka.yaml
./conf.d/prod-mariadb.yaml
./conf.d/prod-oracle.yaml
./conf.d/prod-redis.yaml
./conf.d/staging-pg.yaml
./da-render.yaml
./environments/prod/values.yaml
./kustomize/base/README.md
./kustomize/base/kustomization.yaml
./kustomize/base/rendered/configmaps.yaml
./kustomize/base/rendered/custom-alert-rules.yaml
./kustomize/base/rendered/values.yaml
./kustomize/overlays/dev/kustomization.yaml
./kustomize/overlays/prod/kustomization.yaml
```

From here on you only edit `conf.d/`: one file per tenant, with platform defaults in `_defaults.yaml`. The rest is CI and deployment.

## Step 2: Add the example configuration

Download the five example tenants over the `conf.d/` you just generated:

```bash
curl -sL https://github.com/vencil/Dynamic-Alerting-Integrations/archive/refs/heads/main.tar.gz \
  | tar xz --strip-components=4 Dynamic-Alerting-Integrations-main/tests/fixtures/hands-on-lab/conf.d
```

| File | What it shows |
|---|---|
| `prod-mariadb.yaml` | Its own thresholds and notification settings |
| `prod-redis.yaml` | Notifications taken from a platform routing profile |
| `prod-kafka.yaml` | One tenant using two Rule Packs |
| `staging-pg.yaml` | Maintenance mode and silent mode |
| `prod-oracle.yaml` | A tenant under a business domain's compliance rules |
| `_routing_profiles.yaml` | Platform: notification settings tenants can refer to |
| `_domain_policy.yaml` | Platform: which tenants may not use which channels |

Open `prod-mariadb.yaml`. A threshold is `key: "value"`; the same key with `_critical` is the second line. Names starting with an underscore are control settings:

```yaml {.quote src="tests/fixtures/hands-on-lab/conf.d/prod-mariadb.yaml"}
tenants:
  prod-mariadb:
    mysql_connection_usage_percent: "85"
    mysql_connection_usage_percent_critical: "95"
    mysql_threads_running: "40"
    container_cpu: "75"
    container_memory: "80"

    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
      group_by: [alertname, severity]
      group_wait: "30s"
      repeat_interval: "4h"

    _metadata:
      owner: ecommerce-team
      tier: production
```

Everything sits under `tenants:` and then the tenant's name. Without those two levels, Step 3 is a FAIL.

## Step 3: Validate the configuration

```bash
da-tools validate-config --config-dir conf.d | grep -E '^\[|Total|Result'
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/validate-config.txt"}
[PASS] yaml_syntax
[PASS] yaml_quoting
[PASS] json_schema
[PASS] routes
[PASS] profiles
[PASS] policy_dsl
[PASS] tenant_uniqueness
[PASS] tenant_file_name
[PASS] root_defaults
[PASS] guard_errors
[PASS] no_alert
[PASS] platform_defaults
[PASS] tier_inversion
  Total: 13 checks | 13 pass | 0 warn | 0 fail
  Result: PASS
```

Drop the `| grep …` to see the details of each check. Only a FAIL makes the exit code non-zero, so CI can run this command as a gate as it is.

**Try it**: change a `group_wait` to `"2s"` and validate again. What happens? (`routes` turns into a WARN and 5s is used: the allowed range is 5s to 5m, and a value outside it is pulled back in.)

## Step 4: Generate the Alertmanager config

```bash
da-tools generate-routes --config-dir conf.d --output-alertmanager -o alertmanager.yml
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/generate-routes.txt"}
Found 5 tenant(s) with routing config: prod-kafka, prod-mariadb, prod-oracle, prod-redis, staging-pg
# ...
Written to alertmanager.yml (5 routes, 5 receivers, 2 inhibit rules)
```

The two WARN lines are expected here: without an Alertmanager config of your own, the built-in base is used, and its default receivers are not connected to anything. For real use add `--base-config`; see [Bring your own Alertmanager](../integration/byo-alertmanager-integration.en.md#2-generate-the-merged-config).

Open `alertmanager.yml`; each tenant has one route:

| Tenant | Channel | group_wait | repeat_interval | From |
|---|---|---|---|---|
| prod-kafka | pagerduty | 1m | 12h | The tenant's own `_routing` |
| prod-mariadb | slack | 30s | 4h | The tenant's own `_routing` |
| prod-oracle | pagerduty | 30s | 1h | Profile `domain-finance-tier1` |
| prod-redis | slack | 30s | 4h | Profile `team-sre-apac` |
| staging-pg | email | 5m | 24h | The tenant's own `_routing` |

**Try it**: find `inhibit_rules`. Once a critical alert is firing, they keep the warning for the same problem from being sent as well.

## Step 5: See where a tenant's notification settings come from

```bash
da-tools explain-route --config-dir conf.d --tenant prod-redis
```

The output lists four layers in order, each overriding the ones before it, and then the merged result (excerpt):

```text {.quote src="tests/fixtures/hands-on-lab/expected/explain-route.txt"}
── Layer 1: _routing_defaults ──
   Source: _defaults.yaml / _routing_defaults key
# ...
   receiver:
     type: webhook
# ...
── Layer 2: routing_profiles ──
   Source: _routing_profiles.yaml → team-sre-apac
# ...
     type: slack
   repeat_interval: 4h

── Layer 3: tenant _routing ──
   Source: prod-redis.yaml → _routing
   (empty)

── Layer 4: _routing_enforced ──
   Source: _defaults.yaml → _routing_enforced
   (empty)

── Final merged result: ──
# ...
     type: slack
   repeat_interval: 4h
```

prod-redis has no `_routing` of its own, so slack comes from the profile in layer 2. Layer 4 is a notification the platform always adds, such as a copy to the NOC; none is set here.

## Step 6: See who a change affects before you make it

Lower the MariaDB connection threshold from 85 to 75 and compare:

```bash
cp -r conf.d conf.d.new
sed 's/usage_percent: "85"/usage_percent: "75"/' conf.d/prod-mariadb.yaml > conf.d.new/prod-mariadb.yaml
da-tools config-diff --old-dir conf.d --new-dir conf.d.new
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/config-diff.txt"}
## Threshold Changes

| Metric | Before | After | Change | Affected Alerts | Tenants |
|--------|--------|-------|--------|-----------------|---------|
| mysql_connection_usage_percent | 85 | 75 | tighter | MariaDBHighConnections, MariaDBSystemBottleneck | tenant `prod-mariadb` |

---
Summary: 1 tenant(s) changed, 1 metric change(s)
```

The exit code is 1 when there is a difference. CI posts this report on the pull request, so a reviewer sees which tenant and which alerts are affected.

## Step 7: Maintenance mode and silent mode

`staging-pg` has both set. Each ends by itself when it expires:

| Setting | Does the alert fire? | Is a notification sent? | Good for |
|---|---|---|---|
| `_state_maintenance` | Mostly no, a few still do | Only for those that still fire | Planned maintenance |
| `_silent_mode` | Yes, and it stays on record | No (here for warnings only) | Keeping the record without the noise |

They take effect at run time. Start threshold-exporter on this configuration and look at the state it exports:

```bash
docker run --rm -d --name da-lab-exporter --user "$(id -u):$(id -g)" \
  -p 8080:8080 -v "$(pwd)/conf.d:/data/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:latest --config-dir /data/conf.d
sleep 3

curl -s localhost:8080/metrics | grep -E '^user_(state_filter\{filter="maintenance"|silent_mode)'
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/metrics.txt"}
user_silent_mode{target_severity="warning",tenant="staging-pg"} 1
user_state_filter{filter="maintenance",severity="info",tenant="staging-pg"} 1
```

Delete the two `_state_maintenance` lines from `conf.d/staging-pg.yaml`, wait a minute and run the `curl` again: the maintenance line is gone, with no restart (the exporter checks the configuration every 30 seconds). Then stop it:

```bash
docker stop da-lab-exporter
```

The full comparison is in [silence or maintenance](../design/tenant-reserved-keys.en.md#silence-or-maintenance).

## Step 8: Block a channel the policy forbids

`_domain_policy.yaml` says tenants in the finance domain may not use Slack. Break the rule on purpose:

```bash
cat >> conf.d/prod-oracle.yaml <<'EOF'

    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
EOF
da-tools generate-routes --config-dir conf.d --validate --strict; echo "exit $?"
```

The output has this ERROR line, and ends with the exit code:

```text {.quote src="tests/fixtures/hands-on-lab/expected/strict.txt"}
  ERROR: domain_policy 'finance', tenant 'prod-oracle': receiver type 'slack' is forbidden — fix: domain forbids ['slack', 'webhook']; switch the tenant's receiver.type to a compliant type or amend the domain policy
# ...
exit 1
```

Without `--strict` this is only a WARN. CI runs `--validate --strict`, so a change like this cannot be merged.

## Clean up

```bash
cd ~ && rm -rf ~/da-lab
```

## Next steps

- Deploy to a cluster: [GitOps deployment](../integration/gitops-deployment.en.md)
- A tenant from joining to leaving: [Tenant lifecycle](../integration/tenant-lifecycle.en.md)
- Every command in full: [CLI reference](../cli-reference.en.md)
- How a threshold becomes a notification: [The journey of one threshold](../adr/threshold-journey.en.md)
