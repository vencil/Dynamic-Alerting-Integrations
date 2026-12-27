---
title: "Shadow Comparison and Cutover"
tags: [migration, shadow-monitoring, sop]
audience: [sre, platform-engineer]
version: v2.9.0
lang: en
---

# Shadow Comparison and Cutover

> **Language / 語言：** [中文](./shadow-monitoring-sop.md) | **English (Current)**

For anyone who has brought old rules over as they are with `da-tools migrate`: confirm that both sides raise the same alerts, then switch the notifications to the new side. If you have not decided whether to migrate, start with the [migration guide](migration-guide.en.md); to use platform thresholds instead of bringing rules over, see [the steps for platform thresholds](migrate-to-platform-thresholds.en.md).

⚠️ The v2.9.0 image does not have this flow yet, so the `da-tools` commands on this page do not apply to it. Until the next image is published, run the scripts with the same function in `scripts/tools/ops/` from the repo, with the same arguments: `migrate_rule.py`, `generate_alertmanager_routes.py`, `validate_migration.py`, `shadow_verify.py`, `cutover_tenant.py`. Build the binaries they need first, as in the [migration guide](migration-guide.en.md#bring-rules-over-as-they-are). <!-- image-caveat: v2.9.0 -->

## Who is notified at each stage

The rules brought over are called migrated rules. All their alerts carry `da_migrated: "true"`.

| Stage | Old rules | Migrated rules |
|---|---|---|
| During the comparison | Notify as usual | Fire, but go to `migrated-alerts-shadow`, which notifies nobody |
| After `cutover`, before the routes are regenerated | Notify as usual | Still notify nobody |
| After the routes are applied, before the old rules are removed | Notify as usual | Start to notify: **you hear about the same thing twice** |
| After the old rules are removed | Gone | Notify as usual |

Keep this order. If you remove the old rules before switching the routes, nobody is notified in between.

## 1. Load the migrated rules

`migrate` writes its results to `migration_output/.migration/`:

- `migrated/<tenant>/rules.yml`: the rule file. **Put it in git**; after the cutover it is the source of your live rules.
- `mapping/<tenant>.yaml`: which old rule matches which new one. The comparison needs it.

Load `rules.yml` into **the Prometheus that scrapes the raw metrics** (in a federation, the edge). With the Prometheus Operator, wrap its content in a `PrometheusRule`.

**Keep a copy of the old rule files in git too**: you need them to roll back, and later to extend the expiry.

Then regenerate the routes once, so that migrated alerts go to the shadow receiver:

```bash
da-tools generate-routes --config-dir conf.d --apply --namespace monitoring
```

With GitOps or the Prometheus Operator, leave out `--apply`; see the [GitOps deployment guide](integration/gitops-deployment.en.md) and [Prometheus Operator integration](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes). The tool generates the shadow route; do not write it by hand.

Confirm that both took effect:

```bash
da-tools shadow-verify preflight \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --alertmanager http://localhost:9093
```

`alertmanager_shadow_route` must pass. When it shows a skip or a warning the overall result is still PASS, but the shadow route is not in effect and you will be notified twice during the comparison.

**In a federation**: point `--prometheus` at the edge for `preflight` and `validate`, and at the central Prometheus for `runtime`, `convergence`, `cutover` and `diagnose`, because tenant thresholds and maintenance state exist only there.

## 2. Start the comparison

Run one per tenant and leave it running. Before you compare again, delete `validation_output/<tenant>/` from the previous run; `cutover` does not check whether the result in it is old.

```bash
mkdir -p validation_output/db-a
da-tools validate \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --watch --interval 300 --rounds 8064 \
  --auto-detect-convergence --stability-window 2017 \
  -o validation_output/db-a 2>&1 | tee -a validation_output/db-a/validate.log
```

It compares every 5 minutes. After 7 days in a row without a difference it writes `cutover-readiness.json` and stops; it runs for 28 days at most. One round with a difference or a failed query starts the 7 days again.

- Do not leave out `--auto-detect-convergence`. Without it `cutover-readiness.json` is never written, and you cannot cut over at the end.
- `--interval` must not be smaller than the rules' evaluation interval.
- If the old rules live on another Prometheus, add `--legacy-prometheus <URL>`.
- In a container or a Kubernetes Job, point `-o` at a directory or PVC that survives. A report written inside the container or to an `emptyDir` is gone when it ends.
- When you compare several tenants with Kubernetes Jobs, put the tenant in the Job name (for example `shadow-monitor-db-a`) and delete it yourself after the cutover. `cutover` only knows the name `shadow-monitor`, whichever tenant it is for, so a shared name stops somebody else's comparison.

Look at it daily for the first three days, then every other day:

```bash
da-tools shadow-verify runtime \
  --report-csv validation_output/db-a/validation-report.csv \
  --prometheus http://localhost:9090
```

`validation-report.csv` holds **the latest round only**. For the progress (`Convergence: n/2017`) or an earlier round that differed, look at `validate.log`.

## 3. Understand a difference

Look at `Status` in `validation-report.csv`. `pin_selects_nothing`, `rule_not_loaded` and `window_too_short` stop `validate` at once; start it again after the fix.

| `Status` | Meaning | What to do |
|---|---|---|
| `mismatch` | Only one side fired | See below |
| `pin_selects_nothing` | The old rule finds data, but not once the tenant condition is added; this migrated rule can never fire | Usually the data does not carry the right `tenant` or `namespace`. Fix that and run `migrate` again |
| `rule_not_loaded` | The rule is not loaded on one side | `Migrated` is 1: go back to step 1. `Legacy` is 1: check the old rules and `--legacy-prometheus` |
| `window_too_short` | `--interval` is smaller than the rule's evaluation interval | Raise `--interval` |
| `unverifiable` | Neither side has data, the old alert does not show which tenant it belongs to, or a query or rule evaluation failed | `Labels` starts with 「查詢失敗」 (query failed) or 「評估錯誤」 (evaluation error): fix that first. Otherwise wait for data, or judge it yourself |
| `other_tenant` | The old rule fired for another tenant | Normal; nothing to do |

For a `mismatch` row, the `Legacy` and `Migrated` columns show which side fired:

- **Two rows for one alert in the same round, one per side**: the labels differ. Compare `Labels` in the two rows.
- **Only the old side fires, and only for part of the data**: open the mapping and check whether `pinned`, the selector with the tenant condition, is too narrow.
- **Only the old side, in every round**: there may be another old rule with the same name that was not brought over.

When the tool itself stops, exit code 2 names the setting that is wrong; see [validate](cli-reference.en.md#validate).

## 4. Cut over

**Check first** that the comparison covered peak hours, a weekend and the backup window, and that the tenant is not silenced or in maintenance.

```bash
da-tools shadow-verify convergence \
  --report-csv validation_output/db-a/validation-report.csv \
  --readiness-json validation_output/db-a/cutover-readiness.json \
  --prometheus http://localhost:9090
```

**Cut over.** Run it with `--dry-run` to see what it does, then without:

```bash
da-tools cutover --tenant db-a --config-dir conf.d \
  --readiness-json validation_output/db-a/cutover-readiness.json \
  --prometheus http://localhost:9090 --dry-run
```

It writes `_routing_migrated: active` into the tenant's file and stops the comparison Job named `shadow-monitor`, if there is one. **It does not apply the routes, and it does not remove the old rules.** You do that next, in this order:

1. Regenerate and apply the routes; `cutover` prints the command. With GitOps, commit first. ⚠️ With the Prometheus Operator, do not use the printed command; update the Secret as in [Prometheus Operator integration](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes).
2. Confirm that a migrated alert reaches the tenant's receiver.
3. Remove **this tenant's** old rules from wherever you keep them. If tenants not yet cut over share the same file, take out this tenant's part only. If one rule covers every tenant, exclude this one with `tenant!="db-a"` in its condition, and delete the rule when all tenants have been cut over.

If only the last step, `Verify tenant health`, fails, the setting has already been written. It means Prometheus has no thresholds for this tenant; find out why, then carry on with the three steps above. You do not need to roll back.

Then check:

```bash
da-tools diagnose db-a --config-dir conf.d/ --prometheus http://localhost:9090
```

**`--force`** skips the check that both sides agree. It suits a test environment, or `unverifiable` rows you have checked yourself. It still needs `--readiness-json`; if you do not have the file yet, run the command from step 2 once with `--rounds 1` to produce it.

Cut over one tenant at a time, each with its own `cutover-readiness.json`.

## 5. Roll back

The order is the reverse of the cutover. Bring the old rules back first:

1. Add the old rules again and confirm they are loaded.
2. Change `_routing_migrated: active` in the tenant's file to `shadow`, or delete the line.
3. Regenerate and apply the routes.

Then delete `validation_output/<tenant>/` and compare again from step 2.

## 6. After the cutover

**Decide what happens to the rules before they expire.** `migrate` requires an `--expiry` for every rule, and `MigratedRulesExpiring` fires from 14 days before it. A rule does not stop by itself when it expires; choose one:

| Choice | How |
|---|---|
| Use the platform's rules | Confirm that the platform alert's condition and threshold match your rule (the `migrate` report lists the platform alerts that read the same metric), set the threshold, then remove the migrated rule. While both exist, each one notifies |
| Keep them | Run `migrate` again on **the original old rule file** with a new `--expiry`. It rewrites the whole `rules.yml`, so rules you deleted by hand come back; check `git diff` before you apply it |
| Not needed any more | Remove them from `rules.yml` |

**Safe to delete**: `validation_output/`, and `migration_output/` except for the rule files you have put in git. ⚠️ Do not delete `migration_output/` before the rule files are in git; until then it is the only source of your live rules.

For how `migrate` rewrites rules, see the [migration engine](migration-engine.en.md).
