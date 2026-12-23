---
title: "Flat → conf.d/ Cutover Decision Guide"
date: 2026-04-28
audience: platform-ops, sre
verified-at-version: v2.8.0
---

# Migrating from flat `tenants/` to hierarchical `conf.d/` — Decision Guide

> **Language / 語言：** **English (Current)** | [中文](./flat-to-conf-d-cutover-decision.md)

> Companion docs:
> - **Step-by-step migration** → [`incremental-migration-playbook.en.md`](incremental-migration-playbook.en.md)
> - **Rollback procedures** → [`incremental-migration-playbook.en.md` §Emergency Rollback Procedures](incremental-migration-playbook.en.md#emergency-rollback-procedures)
> - **Migration tool** → `scripts/tools/dx/migrate_conf_d.py` (`--dry-run` / `--apply`)
> - **Architecture rationale** → [`docs/adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md`](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)

---

## 1. The decision you need to make

**Should you migrate from flat `tenants/` layout to hierarchical `conf.d/<domain>/<region>/<env>/` layout? When?**

The platform **supports both layouts coexisting** (mixed mode), but this is intended as a **transient state during migration**, not a long-term steady state. This document helps you answer:

1. Should I migrate **now**? (Decision matrix, §2)
2. What **gotchas** are there during the intermediate state? (Known gaps, §3)
3. How much **slower** is mixed mode? (§4 quantitative data)
4. What's the **support contract** during cutover? (§5)

---

## 2. Decision matrix: migrate or not?

> ⚠️ **Deploying a hierarchical tree relies on the exporter decoding it**: `make configmap-assemble` and `da-tools init --deploy kustomize` put a file in a subdirectory into the ConfigMap under a path-encoded key (`/` written `..`), beside the marker key `.da-confd-encoding`; the exporter decodes it back into the tree under the chart value `thresholdConfig.pathEncoded` (on by default). If you turned the value off, turn it back on before a "Migrate" below (it changes nothing for a ConfigMap without the marker), then ship the hierarchical tree; otherwise the exporter refuses it by name and stays on its previous config ([GitOps deployment §3](../integration/gitops-deployment.en.md#3-configmap-assembly), [#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)).

| Your situation | Recommendation | Rationale |
|---|---|---|
| **< 50 tenants, no organizational segmentation needs** | ⏸️ **Don't migrate** | Cascading defaults / blast-radius scope benefits < cognitive cost of maintaining two layouts |
| **50-200 tenants, single BU/team management** | 🟡 **Either way** | Tipping point — depends whether you anticipate cross-region growth next quarter. If yes, migrate now |
| **200+ tenants, multi-BU/region/env segmentation** | 🟢 **Migrate** | YAML line savings via cascading defaults + blast-radius scope signal are hard wins |
| **GitOps PR flow on customer side** (opening PRs in batches) | 🟢 **Migrate** | Splitting PRs per domain (first directory level) keeps each PR to one directory's `_defaults.yaml` and the tenants under it, so the review scope is clear; in a flat layout every tenant sits at one level and can only be cut by tenant count |
| **Anticipating cross-region/env defaults next quarter** (region-specific thresholds) | 🟢 **Migrate** | Flat has no place for region-level `_defaults.yaml`; migration cost only grows over time |
| **Customer's `_defaults.yaml` rarely changes** (pure flat with hardcoded thresholds) | ⏸️ **Don't migrate** | Hierarchical's core benefit is cascading mutations — without them, only the maintenance cost remains |

### 2.1 Cost of staying flat

The platform **fully supports** flat layout (since v2.7.0; no EOL planned), but you'll miss out on:

- **Cascading defaults**: change a threshold once → all dependent tenants in that region/env update automatically; flat requires per-tenant edits
- **Blast-radius scope signal**: in flat mode the `scope` of `da_config_blast_radius_tenants_affected` is only ever `tenant` (a tenant file changed) or `global` (the root `_defaults.yaml` changed), never `domain` / `region` — you cannot see which layer a change landed in
- **Per-domain GitOps PR chunking**: in a flat layout every tenant sits in the root directory and lands in one bucket, so large changes can only be cut by tenant count, never into one PR per domain
- **Hierarchy-aware rollback during migration**: the incremental migration playbook's reverse-order rollback assumes hierarchy; flat can only revert PR-by-PR

### 2.2 Cost of migrating

| One-time cost | Ongoing cost |
|---|---|
| Cutover-period mixed-mode scan slowdown (§4 quantitative) | `_metadata.{domain,region,environment}` must be maintained per tenant YAML |
| Multi-person collaboration conflict surface grows (more `_defaults.yaml` files across dirs) | GitOps merge conflicts may span multiple dirs; batched PRs have to be split per directory and merged in order |
| One-time staging rehearsal (v2.8.0 staging rehearsal hard gate) | Operators must understand `defaultsPathLevel` to predict affected-tenant counts |

---

## 3. Mixed-mode known behavior + gaps

### 3.1 Supported behavior (locked by tests in `config_mixed_mode_test.go`)

✅ **Root `_defaults.yaml` applies to both**: flat AND nested tenants inherit the root defaults block

✅ **Mid-level defaults scope is correct**: a change in `<root>/finance/_defaults.yaml` only affects nested tenants under `finance/`; flat tenants do NOT show up in `blast_radius{scope=domain}` counts

✅ **Hot migration is safe**: `os.Rename` of a flat tenant to a nested location + introducing a mid-level `_defaults.yaml` works; the next `diffAndReload` updates the tenant's defaults chain without a duplicate error

✅ **Sticky `hierarchicalMode`**: once any `_defaults.yaml` is detected, the mode does not revert to flat scanning — guards against the "sloppy `git rm` mid-level defaults silently drops nested tenants" footgun

### 3.2 Behaviors to watch

⚠️ **A cross-mode duplicate tenant ID fails the load**

If the same tenant ID appears in both `<root>/<id>.yaml` (flat) and `<root>/<dir>/<id>.yaml` (nested), the scan returns `duplicate tenant ID "<id>": defined in both <path A> and <path B>` and nothing from that load is committed ([issue #127](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/127)):

- At startup, `Load()` returns that error; it does not log a WARN and continue
- On a hot reload, that reload fails and logs `ERROR: … reload failed: … duplicate tenant ID …`; the exporter keeps serving the last committed config, with no half-merged state

Both are locked by `TestMixedMode_DuplicateAcrossModes_RejectedAtLoad` and `TestMixedMode_DuplicateAcrossModes_RejectedAtFullDirLoad` in `config_mixed_mode_test.go`.

**What to do**:

- During cutover, watch the exporter log for ERROR lines containing `duplicate tenant ID`; they name both file paths, so delete one of the two files
- `migrate_conf_d.py --dry-run` detects this at planning time

❌ **`_metadata.{domain,region,environment}` is NOT inferred from the path**

`_metadata` is the one source of these values ([ADR-200](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)); flat and hierarchical tenants alike fill them in by hand, and the directory path supplies no defaults. `migrate_conf_d.py` goes the other way: it plans target directories from the `_metadata` already written. Once hierarchical, `check_path_metadata_consistency.py --ci` refuses a directory path that contradicts `_metadata`.

**What to do**: during cutover, keep every tenant's `_metadata` explicit.

---

## 4. Mixed-mode performance characterization

### 4.1 Expected degradation — measurement pending

Performance gate: "mixed mode vs same total-tenant-count pure hierarchical, **≥ 10% degradation** triggers a follow-up improvement PR".

**Current dev-container measurement is inconclusive** — `n=3` single-shot data was overly contaminated by fixture-create cost (`once.Do` writing 1000 yaml files), and the mixed fixture's cascading defaults count (9 `_defaults.yaml` = 1 root + 8 L1) is far fewer than the pure-hier 1000T's 201 (L0+L1+L2+L3 fully cascaded). Post-warmup comparison sometimes shows mixed mode being *faster* on some ops.

**Authoritative numbers gated on nightly bench-record** — [issue #128](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/128) tracks adding the 4 mixed-mode benchmarks to the nightly workflow. After 28+ data points accumulate, `analyze_bench_history.py` can deliver authoritative numbers. Until then, **this section deliberately publishes no concrete numbers** — avoiding single-shot artifacts being quoted as "fact" by customers.

### 4.2 Hypotheses to verify when measurement lands

To validate / refute once §4.1 nightly data arrives:

1. **Hypothesis A: mixed mode's ScanDir is slower** — `scanDirHierarchical` walking a root that mixes file entries with subdirectory entries needs more branching than a pure nested layout; the per-op cost increase is small (sub-ms), but every reload tick incurs it
2. **Hypothesis B: mixed mode's FullDirLoad / DiffAndReload may actually be faster** — typical mid-migration mixed fixtures have under-saturated cascading defaults (L0+L1, missing L2/L3), so the overall parse cost is lower than a fully-cascaded pure-hier 1000T. In other words, "**mixed-mode performance characteristics depend heavily on cascading defaults density, not on layout itself**"
3. **Hypothesis C: relative ratio depends on fixture shape** — if a customer's cutover *also* introduces more cascading defaults levels mid-migration, degradation may emerge; if cutover keeps minimal defaults while reorganizing tree, the result may even improve

Actual outcome — see [issue #128](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/128) acceptance criteria; this section will be updated post-data.

### 4.3 Performance monitoring during cutover

```bash
# Watch reload duration p99 — if mixed-mode reload spikes > 1s for 5+ min,
# the mixed-mode degradation is materializing in production
sum(rate(da_config_reload_duration_seconds_sum[5m])) /
  sum(rate(da_config_reload_duration_seconds_count[5m])) > 1

# Watch reload trigger rate — git-sync cadence shifts will jitter this
sum(rate(da_config_reload_trigger_total[5m])) by (reason)
```

---

## 5. Cutover support contract

### 5.1 What customers can expect

| Phase | Platform guarantee | Customer responsibility |
|---|---|---|
| Pre-flight | `migrate_conf_d.py --dry-run` lists **all** files to move + warns on missing `_metadata` | Run dry-run + complete metadata |
| Mixed-mode transient | Both layouts coexist OK; root defaults cascade, blast-radius scope correct | Monitor §4.3 PromQL; `duplicate tenant ID` ERROR in the log |
| Cutover complete (pure hierarchical) | Performance returns to baseline, all cascading + blast-radius features available | Run staging rehearsal rollback test (v2.8.0 hard gate) |

### 5.2 Upgrade / rollback safety

- **Upgrade**: `migrate_conf_d.py --apply` hands the whole batch of moves to `da-guard write` (moved only when every move passes), then updates the git index as `git mv` does, so each move is staged as a rename (it does not commit for you); commit in batches, and pause at any time via `git revert` of partial commits
- **Full rollback**: [`incremental-migration-playbook.en.md` §Emergency Rollback Procedures](incremental-migration-playbook.en.md#emergency-rollback-procedures) "rollback order" table + `da-tools tenant-verify --all --json > pre-base.json` to snapshot + reverse-order revert + verification checklist

### 5.3 Customer escalation triggers

Any of the following warrants paging vencil on-call:

1. A reload ERROR containing `duplicate tenant ID` persists > 1 hour (duplicate not cleaned up, so no new config is taking effect)
2. `da_config_reload_duration_seconds` p99 sustained > 5s (significantly exceeds expected mixed-mode degradation)
3. `da_config_parse_failure_total` increments for any `_*` prefix file_basename (`_defaults.yaml` parse failure silently drops the entire block — cycle-6 RCA was codified as ERROR-level + metric; customers may not have set up an alert)
4. Alert firing behavior change during cutover (e.g. previously-firing alert suddenly silent) — first check whether tenant files moved into subdirectories while the exporter's decoding is turned off: a hierarchical tree assembles to a ConfigMap carrying the marker, and an exporter with `thresholdConfig.pathEncoded=false` refuses it and stays on its previous config (the log names `.da-confd-encoding`, `da_config_scan_failures_total{reason="encoded_mount"}` rises). A ConfigMap built before #4266 and already applied lacks the subdirectory tenants altogether (see [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md) §Decision item 9)

---

## 6. Related docs

- ADR-200: [`conf.d/` directory hierarchy + mixed mode decision](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)
- ADR-201: [Defaults YAML inheritance + dual-hash hot-reload](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md)
- Migration tool: `scripts/tools/dx/migrate_conf_d.py`
- Migration playbook: [`incremental-migration-playbook.en.md`](incremental-migration-playbook.en.md)
- 1000-tenant hierarchical baseline measurement: [`benchmark-playbook.md` §v2.8.0 1000-Tenant Hierarchical Baseline](../internal/benchmark-playbook.md) (internal)
