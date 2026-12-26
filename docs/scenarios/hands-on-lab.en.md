---
title: "Hands-on Lab: From Zero to Production Alerting"
tags: [scenario, hands-on, lab, adoption, tutorial]
audience: [platform-engineer, tenant]
version: v2.9.0
lang: en
---

# Hands-on Lab: From Zero to Production Alerting

> **Language / 語言：** **English (Current)** | [中文](./hands-on-lab.md)

> **v2.9.0** | Estimated time: 30–45 minutes | Prerequisites: Docker installed
>
> Related: [GitOps deployment](../integration/gitops-deployment.en.md) · [Tenant Lifecycle](tenant-lifecycle.en.md) · [CLI Reference](../cli-reference.md)

> ⚠️ **Version**: the expected outputs on this page were measured with da-tools from main, which is newer than the current `ghcr.io/vencil/da-tools:latest` (v2.9.0). Until the next release, following along with `:latest` shows five differences: Exercise 3 has only 5 checks (no `tenant_uniqueness`); `schema` shows 7 extra `unknown key … not in defaults` lines (`jvm_memory`, `kafka_broker_count`, `mysql_threads_running`, `oracle_sessions_active`, `oracle_sessions_active_critical`, `redis_memory_used_bytes`, `redis_memory_used_bytes_critical`); `mysql_connection_usage_percent` on this page does not exist yet in v2.9.0 (that release has the absolute-count `mysql_connections`, #3778), so it and its `_critical` are listed as unknown keys too; `--strict` in Exercise 8 does not exist in v2.9.0, so adding it fails with exit code 2 (without it, the domain policy WARN still appears); and v2.9.0 has no `--output-alertmanager`, so the Exercise 4 command fails there. <!-- image-caveat: v2.9.0 --> <!-- retired-key-mention: mysql_connections -->

> 💡 **Want to see the product running in ~1 minute instead of typing CLI commands?** → [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) (recommended first stop: da-portal UI in the browser + a real firing alert, no K8s; `⏱️ <1 min · 🟢 Docker only`). **This lab** focuses on the hands-on **da-tools CLI workflow** (config / routing / blast radius; `⏱️ 30–45 min · 🟡 Medium (CLI)`) — complementary, different depth, not either/or.

## Lab Overview

This lab walks you through the complete Dynamic Alerting journey using 5 realistic tenants. By the end, you will have:

- Bootstrapped a complete monitoring config directory with `da-tools init`
- Configured thresholds for MariaDB, Redis, Kafka, JVM, PostgreSQL, Oracle, DB2, and Kubernetes rule packs
- Understood four-layer routing merge (ADR-104)
- Tested three-state operations (Normal / Silent / Maintenance)
- Generated Alertmanager routes with validation
- Analyzed blast radius of a config change

## Lab Environment

All exercises use `da-tools` via Docker — no Kubernetes cluster required for the config validation and route generation steps.

```bash
# Pull the da-tools image (one-time)
docker pull ghcr.io/vencil/da-tools:latest

# Create a working directory
mkdir -p ~/da-lab && cd ~/da-lab
```

## Exercise 1: Bootstrap with da-tools init

Use the CI/CD Setup Wizard or run `da-tools init` directly.

```bash
docker run --rm -it \
  --user $(id -u):$(id -g) \
  -v $(pwd):/workspace -w /workspace \
  ghcr.io/vencil/da-tools:latest \
  init \
  --ci github \
  --deploy kustomize \
  --tenants prod-mariadb,prod-redis,prod-kafka,staging-pg,prod-oracle \
  --rule-packs mariadb,redis,kafka,jvm,postgresql,oracle,db2,kubernetes \
  --non-interactive
```

Verify the generated structure:

```bash
find . -type f | sort
```

Expected output:

```
./.da-init.yaml
./.github/workflows/dynamic-alerting.yaml
./.pre-commit-config.da.yaml
./conf.d/_defaults.yaml
./conf.d/prod-kafka.yaml
./conf.d/prod-mariadb.yaml
./conf.d/prod-oracle.yaml
./conf.d/prod-redis.yaml
./conf.d/staging-pg.yaml
./kustomize/base/README.md
./kustomize/base/kustomization.yaml
./kustomize/overlays/dev/kustomization.yaml
./kustomize/overlays/prod/kustomization.yaml
```

Open any `conf.d/<tenant name>.yaml`: apart from the header comments, it is `tenants:` with one `<tenant name>:` level under it, and thresholds and `_routing` go under that second level. Exercise 2 keeps this frame.

## Exercise 2: Configure Tenant Thresholds

Replace the content of each tenant file with the following (keep or drop the header comments). Every snippet keeps the two outer levels init generated, `tenants:` → `<tenant name>:`. Without them validation finds no tenants and the report is FAIL (see the note in Exercise 3).

**conf.d/prod-mariadb.yaml** — E-Commerce database:

```yaml
# E-Commerce MariaDB — tighter connection threshold for high-traffic
tenants:
  prod-mariadb:
    mysql_connection_usage_percent: "85"           # connection usage (% of max_connections)
    mysql_connection_usage_percent_critical: "95"
    mysql_threads_running: "40"    # threads_running saturation (concurrent threads, NOT host CPU%); no platform default, set it per host (#3778)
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
      runbook_url: https://runbooks.example.com/ecommerce-mariadb
```

**conf.d/prod-redis.yaml** — Session cache using a routing profile:

```yaml
# Session Cache — Redis with shared routing profile
tenants:
  prod-redis:
    redis_memory_used_bytes: "3221225472"
    redis_memory_used_bytes_critical: "4294967296"
    redis_connected_clients: "3000"
    container_cpu: "70"
    container_memory: "80"

    _routing_profile: team-sre-apac

    _metadata:
      owner: sre-apac
      tier: production
```

**conf.d/prod-kafka.yaml** — Event pipeline with PagerDuty:

```yaml
tenants:
  prod-kafka:
    kafka_consumer_lag: "50000"
    kafka_consumer_lag_critical: "200000"
    kafka_broker_count: "3"
    jvm_gc_time_percent: "10"
    jvm_memory: "85"

    _routing:
      receiver:
        type: pagerduty
        service_key: {secret: {key: pagerduty-service-key}}
      group_by: [alertname, topic]
      group_wait: "1m"
      repeat_interval: "12h"
```

**conf.d/staging-pg.yaml** — Staging with maintenance window:

```yaml
tenants:
  staging-pg:
    pg_connections: "100"
    pg_replication_lag: "60"
    container_cpu: "90"
    container_memory: "95"

    _state_maintenance:
      expires: "2099-03-20T06:00:00Z"

    _silent_mode:
      target: warning        # required — which severities to silence (warning | critical | all | disable)
      expires: "2099-03-18T12:00:00Z"

    _routing:
      receiver:
        type: email
        to: ["dba-oncall@example.com"]
        smarthost: "smtp.example.com:587"
        from: "alerting@example.com"
      group_wait: "5m"
      repeat_interval: "24h"
```

**conf.d/prod-oracle.yaml** — Finance DB (routing profile, constrained by the finance domain policy):

```yaml
tenants:
  prod-oracle:
    oracle_sessions_active: "100"
    oracle_sessions_active_critical: "150"
    oracle_tablespace_used_percent: "75"
    oracle_tablespace_used_percent_critical: "85"

    _routing_profile: domain-finance-tier1

    _metadata:
      owner: finance-dba-team
      domain: finance
      tags: [sox-compliant]
```

The two routing profiles that prod-redis and prod-oracle reference, and the domain policy that constrains prod-oracle, are platform-level settings with their own file names — they do not go in tenant files. Add these two files to `conf.d/`:

**conf.d/_routing_profiles.yaml** — named routing settings any tenant can reference:

```yaml
routing_profiles:
  team-sre-apac:
    receiver:
      type: slack
      api_url: {secret: {key: slack-api-url}}
    group_by: [tenant, alertname, severity]
    group_wait: "30s"
    repeat_interval: "4h"

  domain-finance-tier1:
    receiver:
      type: pagerduty
      service_key: {secret: {key: pagerduty-service-key}}
    group_by: [tenant, alertname, severity]
    group_wait: "30s"
    repeat_interval: "1h"
```

**conf.d/_domain_policy.yaml** — compliance constraints for a business domain (used in Exercise 8):

```yaml
domain_policies:
  finance:
    description: "Notification compliance for the finance databases"
    tenants: [prod-oracle]
    constraints:
      forbidden_receiver_types: [slack, webhook]
      max_repeat_interval: 1h
```

A domain policy names the tenants it constrains in its `tenants:` list. The block is only read from a file named `_domain_policy.yaml`; writing `_domain_policy: finance` in a tenant file applies no policy, and validation reports `unread … (unregistered)` naming `_domain_policy` on the `routes` row (⚠️ the v2.9.0 image has no shared key verdict, so `:latest` does not print this line <!-- image-caveat: v2.9.0 -->); the `json_schema` row also FAILs, since the schema closes the `_` namespace (⚠️ the v2.9.0 image has no such row <!-- image-caveat: v2.9.0 -->).

## Exercise 3: Validate All Configs

Every `docker run` from here on passes `--user $(id -u):$(id -g)`: the container runs as you, so what it writes into your directory (such as `.output/`) is yours. The conf.d files `init` wrote are mode `0644` and its directories `0755`, readable by any user.

```bash
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/da-tools:latest \
  validate-config --config-dir /data/conf.d
```

Expected output (an abridged illustration; the real report has more check rows):

```
============================================================
  validate-config — Unified Validation Report
============================================================

[PASS] yaml_syntax
       8 files parsed successfully

[PASS] routes
       ...
       Validation: 5 route(s), 5 receiver(s), 2 inhibit rule(s)
       ...
       OK: all configs valid

[PASS] profiles
       5 tenants scanned, 0 profile refs, 0 profiles defined in _profiles.yaml

[PASS] policy_dsl
       No _policies defined — skipped

[PASS] tenant_uniqueness
       5 tenant(s), each declared in exactly one file

------------------------------------------------------------
  Total: 5 checks | 5 pass | 0 warn | 0 fail
------------------------------------------------------------
  Result: PASS
```

The exit code is `0`: it is non-zero only when a check is `fail` (`1`; `2` for a caller error or a tree whose shape the routing plane cannot use as input), and a WARN does not fail the run — so CI can call it as-is, no extra flag needed.

- The `routes` row is `generate-routes --validate`, so it also checks `_routing_profile` references and domain policies: without `_routing_profiles.yaml` the row is a FAIL that prints `_routing_profile references unknown profile`; without `_domain_policy.yaml` the finance constraints simply do not exist, and nothing says so.
- The `profiles` row is about threshold profiles (`_profiles.yaml` and a tenant's `_profile`), not routing profiles, so it still reads `0 profiles defined in _profiles.yaml` after Exercise 2.

⚠️ If `tenant_uniqueness` says `0 tenant(s)`, you dropped the two outer levels (`tenants:` and `<tenant name>:`) when pasting the Exercise 2 snippets. The report is then FAIL: the `routes` row names those keys as `unread … (tenant_file_top_level)`.

**Checkpoint**: Can you explain why `group_wait: "2s"` produces a WARN under `routes`, and why the value that takes effect is 5s? (Hint: the guardrail range is 5s–5m; a value below the floor is clamped to 5s — a warning, not a failure)

## Exercise 4: Generate Alertmanager Routes

> ⚠️ The command below needs a da-tools build with `--output-alertmanager`; the `:latest` image (v2.9.0) does not have it — see the version note at the top of this page. <!-- image-caveat: v2.9.0 -->

```bash
mkdir -p .output

# Write the merged alertmanager.yml: a mode flag is required (-o alone is exit 2);
# do NOT add --validate here — it returns before -o is used, and the tool refuses the pair (exit 2)
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  -v $(pwd)/.output:/data/output \
  ghcr.io/vencil/da-tools:latest \
  generate-routes --config-dir /data/conf.d --output-alertmanager \
  -o /data/output/alertmanager.yml

# Validate in a separate run (read-only, writes nothing)
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/da-tools:latest \
  generate-routes --config-dir /data/conf.d --validate
```

Expected output (first run):

```
Config files: 8 read, 0 skipped
Found 5 tenant(s) with routing config: prod-kafka, prod-mariadb, prod-oracle, prod-redis, staging-pg
Found 5 tenant(s) for severity dedup: prod-kafka, prod-mariadb, prod-oracle, prod-redis, staging-pg
Written to /data/output/alertmanager.yml (5 routes, 5 receivers, 2 inhibit rules)
```

stderr also carries two WARN lines, expected in this exercise: no `--base-config` is given, so the config is merged into the built-in placeholder base, whose root receiver `default` and `watchdog-heartbeat` are wired to nothing. For your own Alertmanager pass `--base-config <your own Alertmanager config>` — the source, not the `alertmanager.yml` this tool writes (an output passed as the base is refused, exit 1); see [BYO Alertmanager Integration Guide Step 5](../integration/byo-alertmanager-integration.en.md#step-5-merge-into-alertmanager-configmap). ⚠️ The v2.9.0 image has no `--output-alertmanager` (and `:latest` is that image until the next release); with it, drop `--output-alertmanager` and you get a fragment holding only the tenant routing <!-- image-caveat: v2.9.0 -->

Second run (`--validate`):

```
Config files: 8 read, 0 skipped
Found 5 tenant(s) with routing config: prod-kafka, prod-mariadb, prod-oracle, prod-redis, staging-pg
Found 5 tenant(s) for severity dedup: prod-kafka, prod-mariadb, prod-oracle, prod-redis, staging-pg
Validation: 5 route(s), 5 receiver(s), 2 inhibit rule(s)
OK: all configs valid
```

`.output/alertmanager.yml` is a complete Alertmanager config. `route.routes` starts with the platform's four routes (Watchdog, `component="custom"`, synthetic probe, sentinel), then each tenant gets its own block (`matchers: tenant="…"`); `receivers` holds the base's `default` and the four platform receivers besides the five `tenant-…` ones, and `inhibit_rules` two severity dedup rules (one for alerts carrying `da_cluster`, one for alerts without it) covering all five tenants (none sets `_severity_dedup: disable`, so they have no `tenant!~` exclusion list). Against the Exercise 2 settings:

| Tenant | receiver | group_wait | repeat_interval | From |
|---|---|---|---|---|
| prod-kafka | pagerduty | 1m | 12h | tenant `_routing` |
| prod-mariadb | slack | 30s | 4h | tenant `_routing` |
| prod-oracle | pagerduty | 30s | 1h | profile `domain-finance-tier1` |
| prod-redis | slack | 30s | 4h | profile `team-sre-apac` |
| staging-pg | email | 5m | 24h | tenant `_routing` |

**Checkpoint**: Find the `inhibit_rules` section. How does it prevent duplicate warnings when a critical alert fires?

## Exercise 5: Trace a Routing Decision

```bash
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/da-tools:latest \
  explain-route --tenant prod-redis --config-dir /data/conf.d
```

This shows the four-layer merge for prod-redis:
1. **Platform defaults** → webhook, 30s group_wait
2. **Routing profile** `team-sre-apac` → overrides to slack, 30s wait, 4h repeat
3. **Tenant _routing** → (none, uses profile)
4. **Platform enforced** (`_routing_enforced` in `_defaults.yaml`) → (not set: the `_defaults.yaml` init generates has no such layer, so the output shows `(empty)`. When the platform team sets it, it inserts a `continue: true` platform route ahead of every tenant route — for example so the NOC always gets a copy)

**Checkpoint**: What receiver_type does prod-redis resolve to? Which layer set it?

## Exercise 6: Blast Radius Analysis

Simulate lowering the ecommerce MySQL threshold:

```bash
# Create a modified copy
cp -r conf.d conf.d.new
# In conf.d.new/prod-mariadb.yaml, change mysql_connection_usage_percent: "85" to "75"
sed -i 's/mysql_connection_usage_percent: "85"/mysql_connection_usage_percent: "75"/' conf.d.new/prod-mariadb.yaml

docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  -v $(pwd)/conf.d.new:/data/conf.d.new:ro \
  ghcr.io/vencil/da-tools:latest \
  config-diff --old-dir /data/conf.d --new-dir /data/conf.d.new
```

The diff shows exactly which tenant and metrics are affected — this is what gets posted as a PR comment in CI.

## Exercise 7: Three-State Operations

`staging-pg.yaml` sets two operational states at once, and they do different things:

| State | Alert fires | Recorded in TSDB | Notification sent | Blocked by |
|---|---|---|---|---|
| `_silent_mode` (here `target: warning`) | ✅ | ✅ | ❌ (warning only) | Alertmanager inhibit |
| `_state_maintenance` | ❌ | ❌ | ❌ | Prometheus (the rule packs' `unless`) |

Both carry `expires` and revert to normal on their own when it passes. The full behavior matrix is in [Config-Driven Design §2.7](../design/config-driven.en.md).

Both states take effect only while alerts are being evaluated: they change nothing in the output of `validate-config`, `explain-route` or `generate-routes`. To see them, point threshold-exporter at this `conf.d/` and look at the flag metrics it exposes:

```bash
docker run --rm -d --name da-lab-exporter \
  --user $(id -u):$(id -g) \
  -p 8080:8080 \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/threshold-exporter:latest \
  --config-dir /data/conf.d

curl -s localhost:8080/metrics | grep -E '^user_(state_filter\{filter="maintenance"|silent_mode)'
```

Expected output:

```
user_silent_mode{target_severity="warning",tenant="staging-pg"} 1
user_state_filter{filter="maintenance",severity="info",tenant="staging-pg"} 1
```

Now delete the whole `_state_maintenance` block (two lines) from `staging-pg.yaml`, wait about 30 seconds (the exporter reloads every 30 seconds by default), and run the same `curl` again: the `maintenance` line is gone and the silent-mode line stays. The rule packs read this metric through `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`, so staging-pg's alerts fire again; warning notifications are still held back by silent mode, while critical ones go out.

When you are done, stop the exporter: `docker stop da-lab-exporter` (`--rm` removes the container too).

## Exercise 8: Domain Policy Test

Try changing prod-oracle's routing to use Slack: in `conf.d/prod-oracle.yaml`, add this under `prod-oracle:` (at the same level as `_metadata`):

```yaml
_routing:
  receiver:
    type: slack
    api_url: {secret: {key: slack-api-url}}
```

Run validation again — you should see a domain policy warning: `finance` domain forbids `slack`. Add `--strict` and the warning escalates to an ERROR with a non-zero exit code (CI runs `--validate --strict`, blocking such violations before merge).

This is the Policy-as-Code enforcement at work.

## Cleanup

```bash
cd ~ && rm -rf ~/da-lab
```

## What's Next?

- **Deploy to a real cluster**: Follow the [GitOps deployment guide](../integration/gitops-deployment.en.md) to set up the full pipeline
- **Explore interactive tools**: Open the [Self-Service Portal](../assets/jsx-loader.html?component=self-service-portal) in your browser for visual validation
- **Run the showcase**: `make demo-showcase` runs all these exercises as an automated script
- **Deep dive**: Read the [Architecture & Design](../architecture-and-design.md) doc for full platform concepts

---

**Document version:** v2.9.0
**Maintainer:** Platform Engineering Team
