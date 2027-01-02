---
title: "da-tools CLI Reference"
tags: [cli, reference, da-tools, tools]
audience: [platform-engineer, sre, devops, tenant]
lang: en
---

# da-tools CLI Reference

> **Language / 語言：** **English (Current)** | [中文](./cli-reference.md)
>
> **Audience**: Platform Engineers, SREs, DevOps, Tenants
> **Container Image**: `ghcr.io/vencil/da-tools:v0.0.0-dev`

da-tools is the platform's command-line tool for checking, moving and operating configuration. It comes as a container image, so there is nothing to install.

- **First time**: see [How to run it](#how-to-run-it).
- **Looking for a command**: start with the role table below; the others are listed by stage in the [Command Reference](#command-reference).
- **Before putting it in CI**: see [Exit codes](#exit-codes).

## Common commands by role

<!-- DATOOLS_CORE_START -->
| Your role | Commands you use most |
|---|---|
| **Tenant** | [`validate-config`](#validate-config) · [`check-alert`](#check-alert) · [`explain-route`](#explain-route) · [`baseline`](#baseline) · [`backtest`](#backtest) · [`alert-quality`](#alert-quality) |
| **Platform** | [`init`](#init) · [`onboard`](#onboard) · [`scaffold`](#scaffold) · [`validate-config`](#validate-config) · [`guard`](#guard) · [`config-diff`](#config-diff) · [`generate-routes`](#generate-routes) · [`offboard`](#offboard) |
<!-- DATOOLS_CORE_END -->

---

## How to run it

--8<-- "docs/includes/docker-usage-pattern.en.md"

Confirm that it works, and read a command's help:

```bash
da-tools --version
da-tools <command> --help
```

---

## Rules Every Command Follows

### Writing options

- Every command supports `--help`. For the image version, use `da-tools --version`.
- Write option names in full; they cannot be shortened: `--red` is not `--redact`.
- Addresses must start with `http://` or `https://`. Without that, with a space in it, or with a port that is not a number, the command exits `2` and does nothing.
- A command that queries Prometheus uses the `PROMETHEUS_URL` environment variable when `--prometheus` is not given, and `http://localhost:9090` when that is not set either. `operator-check` and `runtime-audit` are the exceptions: without the option they do not query Prometheus.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Done, no problem found |
| `1` | Ran to the end and found a problem |
| `2` | No complete answer: bad arguments or input, a connection that failed, output that could not be written, or an error in the tool itself |

Each command's section says what its own `1` and `2` stand for; a few commands have other codes too.

- In CI, do not treat `1` and `2` as the same thing. `2` may be a mistyped command name or an image that is too old, with nothing checked at all.
- ⚠️ `2` does not mean nothing was done. A command that writes files or calls an API can fail partway; before you run it again, read stderr for what was already done.
- In a pipe (for example `| head`), a reader that closes early also gives `2`.

### JSON output

A command with `--json` writes its result to stdout and its messages to stderr. Look at the exit code before you read the JSON: when it is `2`, stdout is usually empty and the reason is on stderr, on the line that starts with `ERROR:`. A few commands still print the part they could answer at `2`, and mark what is missing.

### Output files

- For most options that write a file, `-` means stdout. Options that take a directory do not accept `-`.
- Most output files are readable only by you (mode `0600`), because they may hold credentials. Change the mode yourself when another user or a container has to read them.

### When conf.d has a file that cannot be read

A command that reads conf.d checks the whole directory first. If any file or directory cannot be read, it lists each one on stderr as `ERROR: <path>: <reason>`, exits `2`, and writes nothing. This keeps a missing file from looking as if all were well.

| Common cause | What to do |
|---|---|
| A YAML syntax error, or the same key written twice | Fix the file |
| Several documents in one file (separated by `---`) | Split it into several files |
| A broken symbolic link, or one that points to a directory | Delete it, or replace it with the real file |
| A directory named like a config file, such as `x.yaml/` | Rename it |
| No read permission | Fix the permission |

- Give `--config-dir` the root of conf.d. Given a subdirectory, only that subdirectory is checked.
- `scaffold`, `onboard` and `migrate` make the same check before writing into a directory that already exists.
- Commands that judge whether a configuration is right report it with their own exit code: `1` for `validate-config`, `3` or `4` for `guard`.

---

## Command Reference

### Discover — Survey the existing setup and scope the migration

#### blind-spot

Compares the exporters Prometheus is scraping with the tenant configuration and finds exporter kinds that run in the cluster but that no tenant declares. Run it regularly after a migration.

```bash
da-tools blind-spot --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--config-dir <DIR>` | The conf.d directory to check | required |
| `--json-output` | Print JSON | — |
| `--exclude-jobs <LIST>` | Job names to leave out, comma-separated | — |

<!-- DATOOLS_ARGS_END -->

A tenant declares its exporters with `_expected_exporters`; see [Declaring exporters](design/tenant-reserved-keys.en.md#declaring-exporters). Setting thresholds alone does not count as a declaration.

The result has four groups:

| Group | Meaning | What to do |
|---|---|---|
| Covered | At least one tenant declares this kind | |
| Blind Spots | Runs in the cluster, but no tenant declares it | Find out which tenant owns it and add the declaration |
| Unrecognized | The job name does not tell the kind | Check by hand; exclude jobs that need no monitoring with `--exclude-jobs` |
| Unknown Declarations | A tenant declares a kind the tool does not know | The tool and `da-guard` have different versions; use the same version |

⚠️ The kind is inferred from the job name, and only database kinds are known. Running `nginx` and `jvm` exporters are always listed as Unrecognized and never reported as blind spots.

```bash
da-tools blind-spot --prometheus http://prometheus:9090 --config-dir ./conf.d
da-tools blind-spot --config-dir ./conf.d --exclude-jobs node-exporter,kube-state-metrics
```

In `--json-output`, `kind` is the exporter kind and `status` is `covered`, `blind_spot`, `unknown_declaration` or `unrecognized`.

| Code | Description |
|---|---|
| `0` | Done, with or without blind spots |
| `2` | Bad parameter, Prometheus cannot be reached, or `--config-dir` has [a file or directory that cannot be read](#when-confd-has-a-file-that-cannot-be-read) |

A directory under `--config-dir` that cannot be listed (for example `lost+found`) also ends the run with `2`. Point `--config-dir` at a directory without it; directories starting with `.` do not matter.

---

#### onboard

Analyzes your existing Alertmanager config, alerting rules and scrape config, and writes suggested files for moving to this platform. The input files are never changed.

```bash
da-tools onboard [--alertmanager-config <FILE>] [--rule-files <PATH>...] [--scrape-config <FILE>] [options]
```

Give at least one of the three inputs:

| Input | What is analyzed |
|---|---|
| Alertmanager config | Each tenant's notification routes |
| Alerting rules | Which rules convert automatically, suggested default thresholds, how many different alerts the per-tenant copies are, whether they can be shared, and mistakes in the rules |
| Scrape config | Which jobs are not mapped to a tenant yet, and suggested `relabel_configs` |

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--alertmanager-config <FILE>` | The Alertmanager config, or a ConfigMap holding it | — |
| `--rule-files <PATH>...` | Rule files or directories; several values, repeatable | — |
| `--exclude <GLOB>` | Skip matching rule files; repeatable. A pattern without / matches the file name; one with / matches the path relative to the given directory, or the path as given for a file | — |
| `--scrape-config <FILE>` | The Prometheus config, or a ConfigMap holding it | — |
| `--da-crdecode-binary <PATH>` | The da-crdecode binary | `$DA_CRDECODE_BINARY`, else PATH |
| `--da-read-binary <PATH>` | The da-read binary | `$DA_READ_BINARY`, else PATH |
| `--tenant-label <NAME>` | The label your configs use to tell tenants apart | `tenant` |
| `--share-rules` | Turn the alert rules every tenant has a copy of into one shared set, with the thresholds in conf.d. Needs `--rule-files` and `--tenant-label` namespace | — |
| `--config-dir <DIR>` | The conf.d directory, where `--share-rules` looks up whose a namespace is; needed when its name is not the tenant ID | the same name |
| `--keep <FILE>` | The alerts that stay with the original rules (YAML): a list of namespace and alert, with severity if wanted; namespace \* is every one | — |
| `--drop <NAMESPACE[/ALERT]>` | End an alert that the shared rules in `-o` have and these rules do not; repeatable. NAMESPACE \* is every one | — |
| `-o, --output-dir <DIR>` | Output directory | `onboard_output` |
| `--dry-run` | Print the summary only, write no files | — |
| `--json` | Print the report as JSON on standard output; other files are still written, except `onboard-hints.json` | — |

<!-- DATOOLS_ARGS_END -->

**Input files**

- The Alertmanager and Prometheus configs may be the original file or a ConfigMap. In a ConfigMap the key must be `alertmanager.yml` and `prometheus.yml` respectively.
- Both are read with the original loaders. A config that Alertmanager or Prometheus rejects is rejected here too.
- For a directory, `--rule-files` looks for every `*.yaml` and `*.yml` below it, and each file must be a rule file or a Kubernetes resource. Leave out other files with `--exclude`.
- `--rule-files` does not expand wildcards; give a directory, or let the shell expand them.

**Output files**

All are under `--output-dir`, and only those for the inputs you gave are written:

| Path | Content |
|---|---|
| `phase1-routing/routing-summary.csv` | The receiver type and timing of each tenant route |
| `phase2-rules/migration-plan.csv` | Each rule's metric and threshold, and whether it converts automatically |
| `phase2-rules/rule-checkup.csv` | Whether each kind of alert can be shared, and the problems in the rules |
| `.onboard/conf.d/<tenant>.yaml` | Routing settings to merge into the tenant file |
| `.onboard/conf.d/_defaults.yaml` | Default thresholds derived from the rules |
| `.onboard/scrape-analysis.yaml` | Whether each job is mapped to a tenant, and whether a cluster name is set |
| `.onboard/<job>-relabel-suggestion.yaml` | Suggested `relabel_configs` |
| `onboard-hints.json` | The tenant list for [`scaffold --from-onboard`](#scaffold) |

`.onboard/conf.d/` is a draft the platform does not read. Check it before merging it into the real `conf.d/`:

```bash
da-tools validate-config --config-dir onboard_output/.onboard/conf.d
```

Before merging, check that:

- Thresholds of rules marked `complex` in `migration-plan.csv` are also written to `_defaults.yaml`; verify each one. Rules marked `unparseable` need manual work.
- The `platform_alerts` column lists alerts the platform already has for the same metric. See first whether one of them will do.
- `onboard-hints.json` attaches every database kind it found to every tenant; delete the ones a tenant does not use.

**How many alerts the per-tenant copies are**

When alert rules are analyzed, the summary has one more line:

```text
Per-tenant copies: 120 alert rule(s) name a tenant and follow 6 distinct pattern(s); 8 name no tenant; 3 could not be compared
```

It means that the 120 alerts that name a tenant are only 6 different ones. Each is a candidate for one shared rule, with every tenant setting only its own threshold; the next section says which ones can be. It does not mean the platform already has these 6.

- **The same pattern**: the expression, severity, `for` and `keep_firing_for` are identical and only the tenant and the threshold differ. The number after `==` or `!=` is not a threshold. Two such alerts for one tenant are two patterns.
- **Names no tenant**: the rule may be shared already, or tenants may be told apart by another label. In that case pass `--tenant-label`.
- **Could not be compared**: the rule mixes different tenants, or adds several tenants up.
- **The number of patterns can be too high**: rules that also differ in `instance`, `job` or another matcher are different patterns. So are rules with different thresholds that do not end in one comparison (`a > 1 or b > 2`, for example).

The second line says how many of the patterns read the same metric as a platform alert, and how many have an expression to check by hand. Other labels, such as `priority`, are listed when they differ inside a pattern. The `pattern` column of `migration-plan.csv` says which one each rule follows: `no-tenant` names no tenant, `not-compared` could not be compared. With `--json` the counts are in `phases.phase2.summary.alert_patterns`.

**Whether they can be shared, and what is wrong in them**

When one set of rules (one Helm chart, say) is installed for many tenants, the summary goes on with two sections. The input can be the output of `helm template`, or `PrometheusRule` objects exported from the cluster:

```bash
kubectl get prometheusrules,podmonitors,servicemonitors -A -o yaml > rules.yaml
da-tools onboard --rule-files rules.yaml --tenant-label namespace --dry-run
```

`Shared rules` says whether each kind of alert can become one shared rule:

| Result | Meaning |
|---|---|
| `yes` | It can, by grouping by tenant |
| `check` | It can, once one thing is checked, and it says which: whether a metric without a tenant condition really never belongs to a tenant (node information, for example), or whether an `on(...)` match can have duplicate data. In the second case one tenant with a duplicate stops the shared rule for every tenant |
| `by-hand` | Not directly; the reason is given, for example `absent()` cannot say whose data is missing, or a tenant has more than one install |
| `fix-first` | The tenant condition is missing, so the rule already alerts on every tenant's data. Fix it first |

`Problems in the rules` lists what is wrong in the rules themselves. Each problem is listed once, with the number of copies and the tenants:

| Problem | Meaning |
|---|---|
| `reads-every-tenant` | The expression is not limited to a tenant, so every copy alerts on other tenants' data |
| `metric-without-tenant` | In one rule, some metrics have a tenant condition and others do not |
| `regex-never-matches` | A regex has text after `$`, so it never matches |
| `duplicate-alert` | One tenant has two alerts with exactly the same condition |
| `several-installs` | A tenant has more than one install; a shared rule cannot tell which one it is about |
| `several-kinds` | Alerts of the same name differ between tenants; it says which condition differs. A common cause is the install's name in the `pod` condition |
| `honor-labels` | The scrape config keeps the labels the application sets, so the application can pose as another tenant |

Jobs with `honor_labels: true` in the scrape config (`--scrape-config`) are listed too. A rule Prometheus rejects is reported as an error with the reason, and the exit code is `2`; the other rules in the same object or rule file are not analyzed either.

These are notes and do not change the exit code. The full list is in `phase2-rules/rule-checkup.csv`, and under `phases.phase2.summary.checkup` with `--json`.

⚠️ This looks only at how the rules are written. It does not compare old and new alerts on data.

**Making one shared set**

After the checks, add `--share-rules` to turn the alert rules every tenant has a copy of into one set ([ADR-112](adr/112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.en.md)):

```bash
da-tools onboard --rule-files rules.yaml --tenant-label namespace --share-rules -o shared_output
```

| Path | Content |
|---|---|
| `phase2-rules/shared-rules.yaml` | The rule file all tenants share; Prometheus can load it as it is |
| `phase2-rules/shared-rules.csv` | Each shared rule's threshold key and default, and whether each original rule goes or stays |
| `.onboard/conf.d/_defaults.yaml` | The rules' own thresholds; the number most tenants use is the default |
| `.onboard/conf.d/<tenant>.yaml` | The overrides of a tenant whose number is not the default |

Alert names, `for` and the other labels stay the same, and every alert also carries `namespace`, `tenant` and `da_migrated`. A namespace name written into the text is replaced by the alert's own. When a rule ends in `>`, `>=`, `<` or `<=` and a number, its threshold comes from conf.d under a key made of `migrated_`, the severity and the alert name (`shared-rules.csv` has the actual keys); other rules are shared but cannot be tuned.

The `result` column of `shared-rules.csv` says what a row is. Every original rule has a row with its severity, tenant, namespace, source and expression, and its threshold key when it is replaced; one with an empty `tenant` belongs to no single tenant:

| `result` | Meaning |
|---|---|
| `shared` | A shared rule |
| `replaced` | An original rule that a shared one replaces. Delete it after its tenant is switched |
| `kept` | An original alert that has to stay; `detail` says why |
| `recording` | An original recording rule, which is never converted. `detail` lists which of the rules that stay read it; if none does, delete it only after checking that no dashboard or other file uses it |

- **Rules that cannot be converted stay where they are** and do not hold up the others. Examples are `absent()`, more than one install in a namespace, a rule that reads a recording rule of the same files or `ALERTS`, one where only some metrics have a tenant condition, and `or vector(0)` inside a subquery.
- **A missing tenant condition is added**, which changes behavior: each copy used to alert on every tenant's data, and now each tenant has its own. The `detail` column of `shared-rules.csv` marks these with `changed:`.
- **Several alerts can have the same name**, for example with an old and a new version of a chart, or when an install's name cannot be taken out. Each applies only to the namespaces it is for. `promtool check rules` warns about duplicate alerts; nothing needs doing.
- **Installs with different names still become one rule**, such as `pod=~"pg-[0-9]+"` and `pod=~"orders-[0-9]+"`. The name is learned from the rule object's name, the group's name or the rule's labels, and written into the tenant list in the rule file; where an alert's text or labels use the name, the alert also carries the label `migrated_install`. A condition that does not show where the name ends in the data (the name `pg-1` with `-[0-9]+.*`, say) is not converted, and that tenant keeps a rule of its own.
- **When the metrics have a `tenant` label of their own**, the alert's `tenant` is the tenant its namespace belongs to, and the metric's own value moves to `migrated_tenant`; the alert's text reads it there, and a rule whose text does not show whether it means this label is not converted. Routes and dashboards that use the metric's value need to read `migrated_tenant` instead.
- **A threshold written into the text does not follow**, such as "above 80%". Change such text before tuning the threshold.
- When namespaces are not named like the tenant IDs, give the live conf.d with `--config-dir`; `namespace_tenants` says whose they are. A namespace given to a tenant that does not exist is not converted.
- **Which tenant a namespace belongs to, and the install's name, are fixed in the rule file.** When you later give a namespace to another tenant, or install the chart again under another name, run this again; changing conf.d alone has no effect.
- **To keep a rule on its original**, for example one the comparison cannot prove, put it into the `--keep` file and run this again: that shared rule no longer covers the namespace. Keep the file under version control, and give the same one to every later run and to `verify-shared-rules`. An entry that matches no alert stops the run:

  ```yaml
  - {namespace: shop-003, alert: HighConnections}
  - {namespace: "*", alert: DiskFull, severity: warning}   # every namespace
  ```

- **To roll back one rule of one namespace**, load the old rule again and wait until it has run for the length of its own `for`; then add it to `--keep`, run this again and load the new shared rules. The rule you load again counts from zero, so replacing the shared one too early leaves a time in which neither fires. While you wait, both notify.
- **A namespace that joins a rule, or keeps its original, does not change how long the other tenants have run side by side.** The exception is when the rule is then written another way, and the time of that alert starts again: the first namespace with a different install name joins or leaves, or a tenant joins with a second alert of the same name and severity, which gives the threshold key a suffix.
- **Alerts with the same name and different severities** (one warning and one critical, say) change after the switch: the shared one no longer silences the other, because [`generate-routes`](#generate-routes) requires the source of every `inhibit_rules` entry to leave out `da_migrated`. An original that stays with `--keep` still can. `detail` names these alerts.
- It cannot be given with `--alertmanager-config`, because both write tenant files. Run them apart, each with its own output directory.
- **Give every original rule on a later run, also those of tenants already switched.** Keep the original rule files under version control and treat them as the source; do not export them from the cluster again, where the chart's rules are off after the switch. The tool compares with the `shared-rules.csv` of the last run in `-o`. When an alert that was shared there is missing from the input, or can no longer be shared (a second install in its namespace, say), it ends with `2` and writes nothing. For what is meant to end, give `--drop <namespace>` or `--drop <namespace>/<alert>`; what goes back to its original, put into `--keep`, and load the original first. With a new, empty `-o` there is nothing to compare with, so keep this directory too.
- **When a tenant has no threshold override any more**, a later run says that `.onboard/conf.d/` holds a file it does not write, and ends. That directory is only a draft: delete it and run again.
- **After every later run**, put the new `.onboard/conf.d/` and `shared-rules.yaml` live together, in the order below. For a threshold you have tuned, the live conf.d is right: do not let the draft overwrite it. When no rule could be shared this time, no new `shared-rules.yaml` is written and the old file stays, with a warning: delete it, unload the shared rules from Prometheus, and then load the original rules again.
- If a later run finds a second alert of the same name in a tenant, the threshold key gets a suffix, and a key that has one gets another when the first install with a different name joins; when the chart changes the severity of an alert, its key changes too. The tool warns which key became which. Numbers tenants set under the old key no longer apply: move them to the new key before you load the new rule file. Leaving a rule with `--keep` changes no one else's key.
- If any rule file cannot be read, nothing is written, because the missing tenants would have no alerts.

⚠️ The order for going live:

1. Merge `.onboard/conf.d/` into the live conf.d, run [`guard defaults-impact`](#guard), deploy it, and only then load `shared-rules.yaml`. The other way round, an alert without a threshold counts as disabled. The new defaults apply to every tenant; if `guard` reports `cardinality_exceeded`, raise `max_metrics_per_tenant` first, or even tenants that are not migrating can lose thresholds.
2. Before loading them, have Alertmanager send the shared rules' alerts to a receiver that notifies no one, or every event notifies twice. Every shared alert carries `da_migrated: "true"`, and the configuration [`generate-routes`](#generate-routes) writes has this route. If yours is not written by it, add this as the first of `routes`:

   ```yaml
   route:
     routes:
       - matchers: ['da_migrated="true"']
         receiver: migrated-alerts-shadow
   receivers:
     - name: migrated-alerts-shadow
   ```

3. Rules that stay where they are and read `ALERTS` see both the old and the new alerts while the two sets run side by side, so a `count()` counts twice. Before loading the shared rules, add `da_migrated=""` to their `ALERTS` selectors so that they read only the old ones. When you remove a tenant's old rules, take it out of the rules that read that tenant's alerts, or they no longer see the shared rules' alerts; a rule that reads several tenants loses it when the first of them is removed, and counts the others twice until theirs are. Run `onboard --share-rules` again after each change, or `verify-shared-rules` says that the report does not match the rule files. It does not check the rules that stay.
4. Have an alert for failed rule evaluations, such as the platform rule pack's `PrometheusRuleEvaluationFailing`. When a shared rule fails, no tenant gets that alert.

This command does not compare old and new alerts. Before loading the shared rules, compare them with [`verify-shared-rules`](#verify-shared-rules); after loading them, keep the old ones for a few days and compare once more with its `--running`.

**Cluster name**

With several clusters, every Prometheus must set `global.external_labels.da_cluster` (see [ADR-401](adr/401-multi-cluster-deployment.en.md)). The scrape analysis reports the state; it does not affect the exit code:

| `cluster_identity.status` | Meaning |
|---|---|
| `set` | Set |
| `missing` | The file has `global` but does not set it; add it |
| `unknown` | The file has no `global`, so there is no telling. Check the running Prometheus with [`byo-check`](#byo-check) |

**Examples**

```bash
# Analyze Alertmanager only
da-tools onboard --alertmanager-config ./alertmanager.yml -o onboard_output

# Add a whole directory of rule files, and look at the result without writing files
da-tools onboard --alertmanager-config ./alertmanager.yml --rule-files ./rules/ --dry-run
```

| Code | Description |
|---|---|
| `0` | At least one analysis produced a result |
| `1` | No result at all, for example the scrape config has no `scrape_configs` |
| `2` | No input or a bad parameter, an input file that cannot be read, an invalid tenant name, or an output directory that cannot be written |

If `.onboard/conf.d/` in the output directory still holds a tenant file this run did not find, the run also ends with `2`, so old and new do not mix. Use another output directory, or remove the old files first.

---

#### parser

Reads `PrometheusRule` YAML and tells whether each rule runs on plain Prometheus or uses functions only VictoriaMetrics has. The result is JSON.

```bash
da-tools parser <subcommand> [options]
```

| Subcommand | Purpose |
|---|---|
| `import` | Analyze a rule file |
| `allowlist` | List the functions only VictoriaMetrics has |

The command needs the `da-parser` binary. It looks at `--da-parser-binary <path>`, then the `$DA_PARSER_BINARY` environment variable, then `$PATH`. The da-tools image includes it.

**`import`**

| Parameter | Description | Default |
|---|---|---|
| `--input <path>` | The rule file; `-` means standard input | (required) |
| `--output <path>` | Where to write the result | `-` (standard output) |
| `--validate-strict-prom` | Check again with Prometheus' own parser | on |
| `--fail-on-non-portable` | Exit 1 when a rule cannot run on Prometheus | off |
| `--fail-on-ambiguous` | Exit 1 when a rule cannot be parsed | off |
| `--generated-by <text>` | The producer name written into the result, such as a CI job ID | `da-parser@<version>` |

**`allowlist`**

| Parameter | Description | Default |
|---|---|---|
| `--format text\|json` | Output format | `text` |

The most useful fields of each rule:

| Field | Content |
|---|---|
| `dialect` | `prom` (standard PromQL), `metricsql` (uses VictoriaMetrics-only syntax) or `ambiguous` (cannot be parsed) |
| `prom_compatible` | Whether Prometheus' parser accepts it |
| `vm_only_functions` | The VictoriaMetrics-only functions it uses |
| `analyze_error`, `strict_prom_error` | Why parsing failed |
| `source_rule_id` | Where the rule is in the source file |

```bash
# Require every rule to run on plain Prometheus
da-tools parser import --input prom-rules.yaml --fail-on-non-portable

# Check rules rendered by Helm
helm template <CHART> | da-tools parser import --input -
```

| Code | Description |
|---|---|
| `0` | Analysis done, no failure condition met |
| `1` | `--fail-on-non-portable` or `--fail-on-ambiguous` was met |
| `2` | Bad parameter, a file that cannot be read or is malformed, or `da-parser` not found |

---

### Onboard — Create tenants and bootstrap CI/CD

#### migrate

Brings one tenant's existing Prometheus rules into the platform. What each rule checks stays the same; it only gains a tenant condition, labels and an expiry date. The migrated alerts don't notify anyone until you have compared them and cut over.

```bash
da-tools migrate <input_file> --tenant <ID> --owner <OWNER> --expiry <YYYY-MM-DD> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<input_file>` | The tenant's existing Prometheus rule file |

**Options**

| Option | Description | Default |
|------|------|--------|
| `-o, --output-dir <DIR>` | Output directory | `migration_output` |
| `--tenant <ID>` | The tenant the rules belong to | required |
| `--config-dir <DIR>` | The conf.d directory, to look up the tenant's namespaces. Needed when its namespace is not named like its ID | the same name |
| `--owner <OWNER>` | Who is responsible, written into every alert. Must not contain {{ | required |
| `--expiry <YYYY-MM-DD>` | Expiry date, later than today. A reminder alert starts 14 days before it | required |
| `--dry-run` | Print the report only; write nothing | — |
| `--policy <FILE>` | Policy file the output is checked against | the built-in policy |

<!-- DATOOLS_ARGS_END -->

For what it changes, when it refuses and how to read the report, see [Migration engine](migration-engine.en.md); for the full procedure, see the [migration guide](migration-guide.en.md#bring-rules-over-as-they-are).

Everything is written under `-o`:

| File | Purpose |
|---|---|
| `.migration/migrated/<tenant>/rules.yml` | The rule file, loaded by the Prometheus that scrapes the original metrics |
| `.migration/mapping/<tenant>.yaml` | Old and new rules side by side, for [`validate`](#validate) to compare |
| `migration-report-<tenant>.txt` | The report |

- If any rule is refused, no file is written.
- If the input has no alerts, the report is printed, no file is written and the exit code is `0`.
- Pointing `-o` at a conf.d in use does not affect it: the platform does not read directories whose name starts with `.`.

```bash
da-tools migrate ./legacy-rules.yml --tenant shop --owner team-db --expiry 2027-03-31 --dry-run
da-tools migrate ./legacy-rules.yml --tenant shop --owner team-db --expiry 2027-03-31 -o migration_output/
```

| Code | Description |
|---|---|
| `0` | Done |
| `2` | A problem with the arguments or the input file, a refused rule, output that fails its own check, or an output directory that cannot be written |

---

#### scaffold

Generates a draft config file for a new tenant. Run without arguments, it asks step by step.

```bash
da-tools scaffold
da-tools scaffold --tenant <ID> --db <LIST> [options]
da-tools scaffold --from-onboard <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--tenant <ID>` | Tenant ID; asked for when omitted | — |
| `--db <LIST>` | What to monitor, comma-separated, e.g. mariadb,redis. Asked for when omitted | — |
| `-o, --output-dir <DIR>` | Output directory | `scaffold_output` |
| `--catalog` | List the supported exporters and exit | — |
| `--non-interactive` | Do not ask; exit when `--tenant` or `--db` is missing | — |
| `--namespaces <LIST>` | The namespaces this tenant uses, comma-separated, for the suggested scrape config | — |
| `--routing-profile <NAME>` | Reference this routing profile | — |
| `--topology {1:1\|N:1}` | One namespace per tenant (1:1) or several (N:1, with `--namespaces`) | `1:1` |
| `--silent-mode {warning\|critical\|all\|disable}` | Which severities are recorded but not notified; disable is the same as not setting it | — |
| `--severity-dedup {enable\|disable}` | Whether a firing critical suppresses the matching warning notification | `enable` |
| `--routing-receiver <ADDR>` | Where notifications go: a URL, or email addresses separated by commas | — |
| `--routing-receiver-type {webhook\|email\|slack\|teams\|rocketchat\|pagerduty}` | How to notify | `webhook` |
| `--routing-smarthost <HOST:PORT>` | SMTP server for email, e.g. smtp.example.com:587 | — |
| `--routing-group-by <LIST>` | Labels to group notifications by, comma-separated | — |
| `--routing-group-wait <DURATION>` | How long to wait before the first notification, 5s to 5m | — |
| `--routing-group-interval <DURATION>` | How long before notifying about new alerts in a group, 5s to 5m | — |
| `--routing-repeat-interval <DURATION>` | How often to repeat while an alert is still firing, 1m to 72h | — |
| `--profile <NAME>` | Reference this profile; options you also give override it | — |
| `--from-onboard <FILE>` | Read the `onboard-hints.json` that onboard writes and generate every tenant at once | — |

<!-- DATOOLS_ARGS_END -->

- `da-tools scaffold --catalog` lists the names `--db` accepts. `kubernetes` is added automatically; you don't need to write it.
- `--profile`, `--topology`, `--silent-mode`, `--severity-dedup` and `--routing-*` take effect only when both `--tenant` and `--db` are given.

Everything is written under `-o`:

| File | Purpose |
|---|---|
| `.scaffold/conf.d/<tenant>.yaml` | The tenant's config |
| `.scaffold/conf.d/_defaults.yaml` | A template for the root defaults |
| `relabel_configs-<tenant>.txt` | Suggested scrape config, only with `--namespaces` |
| `scaffold-report.txt` | A summary |

The draft sits in a directory whose name starts with `.`, which the platform does not read. To check and use it:

1. Run `da-tools validate-config --config-dir <output dir>/.scaffold/conf.d`.
2. Copy the tenant file into your own conf.d.
3. Merge the content of `_defaults.yaml` into your root `_defaults.yaml`.

With `--profile`, first copy the `_profiles.yaml` that defines the profile into `<output dir>/.scaffold/conf.d/`; otherwise the run is refused because the profile cannot be found.

The run is also refused when the draft directory still holds another tenant's file. Remove it, or use another `-o`.

```bash
da-tools scaffold --tenant shop --db mariadb,redis
da-tools scaffold --tenant shop --db redis --topology N:1 --namespaces shop-web,shop-api
```

| Code | Description |
|---|---|
| `0` | Done |
| `2` | A problem with the arguments, an unsupported `--db`, an invalid tenant ID, a generated config that fails its check, or an output directory that cannot be written. If a write fails partway, earlier files may already be there; see the file name in the message |

---

#### grafana-import

Puts Grafana dashboard JSON files into the cluster: it creates a ConfigMap and labels it `grafana_dashboard=1`, and Grafana's sidecar loads it. Needs `kubectl`.

```bash
da-tools grafana-import (--dashboard <FILE> | --dashboard-dir <DIR> | --verify) [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--dashboard <FILE>` | Import one dashboard JSON file | — |
| `--dashboard-dir <DIR>` | Import every .json file in this directory, not its subdirectories | — |
| `--name <NAME>` | ConfigMap name, for `--dashboard` only. Made from the file name when omitted | — |
| `--namespace <NS>` | The namespace Grafana runs in | `monitoring` |
| `--dry-run` | Print the kubectl commands without running them | — |
| `--verify` | Check the dashboards already in the cluster | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

- Every file is read first, and if one cannot be read, none is imported. A file whose content is not valid JSON is skipped, the others are still imported, and the exit code is 2.
- If `kubectl` stops responding part-way, the run stops; the report lists what was applied and what was not attempted.
- When the report says `its label is NOT confirmed`, the ConfigMap exists but may lack the label, and the sidecar will not load it. Run the command again.

```bash
da-tools grafana-import --dashboard overview.json --dry-run
da-tools grafana-import --dashboard-dir ./dashboards --namespace monitoring
da-tools grafana-import --verify --namespace monitoring
```

| Code | Description |
|---|---|
| `0` | Done |
| `1` | `--verify` found a dashboard whose content is not valid JSON |
| `2` | A problem with the arguments, a file that cannot be read or is not valid JSON, or a failed `kubectl` call |

---

#### init

Generates what your Git repo needs to work with the platform: conf.d, a CI pipeline, deployment config and pre-commit checks. Run without arguments, it asks step by step.

```bash
da-tools init [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--ci {github\|gitlab\|both}` | CI platform | `both` |
| `--tenants <LIST>` | Tenant IDs, comma-separated. When other options are given without it, a terminal is asked; otherwise the run fails | — |
| `--rule-packs <LIST>` | Rule packs to use, comma-separated | `mariadb,kubernetes` |
| `--deploy {kustomize\|helm}` | Deployment method | `kustomize` |
| `--custom-alert-rules {configmap\|none}` | Whether to generate the ConfigMap of custom alert rules. Choose none with the Prometheus Operator, or when the rules do not fit in one ConfigMap | `configmap` |
| `-o, --output-dir <DIR>` | Output directory | `.` |
| `--non-interactive` | Do not ask; exit when `--tenants` is missing | — |
| `--force` | Overwrite existing files, hand-edited tenant config included, with no backup | — |
| `--dry-run` | List the files that would be created, overwritten and removed; write nothing | — |
| `--namespace <NS>` | The namespace the monitoring components run in | `monitoring` |
| `--da-tools-image <IMAGE>` | The da-tools image the generated CI uses, the same release as the one running init | `ghcr.io/vencil/da-tools:v0.0.0-dev` |
| `--config-source {configmap\|git}` | Where config comes from; only configmap is supported for now | `configmap` |

<!-- DATOOLS_ARGS_END -->

For the files it generates, how to choose a deployment method and how to deploy, see [Manage configuration in Git and deploy it automatically](integration/gitops-deployment.en.md).

**When the directory already has files**

| Situation | Result |
|---|---|
| init has run here before (there is a `.da-init.yaml`) | Refused, unless you add `--force` |
| A file init did not write sits at a path it would write | Refused, unless you add `--force` |
| Another file in conf.d may already declare the tenant | That tenant's file is not generated and is listed; the rest goes ahead |
| The root defaults use another file name, such as `_defaults.yml` | `_defaults.yaml` is not generated and is listed; the rest goes ahead |
| A tenant would be declared twice, or root defaults exist under two names | Refused, even with `--force`. Merge them into one first |
| A tenant file to be rewritten also declares a tenant not in `--tenants` | Refused, even with `--force`. Move that tenant to its own file, or add it to `--tenants` |
| A path differs only in case, such as `Conf.D/` | Refused, even with `--force`. Rename it first |
| conf.d cannot be split into ConfigMaps (`--deploy kustomize` only) | Refused, with the reasons |

A refused run writes nothing.

⛔ `--force` overwrites every generated file, each tenant's config included, **with no backup**. Old files this run no longer generates are deleted if unchanged and kept if edited. Use `--dry-run` first to see which files are affected. The one file it never overwrites is the root `.gitlab-ci.yml`.

```bash
da-tools init --ci github --tenants shop,payments --rule-packs mariadb,redis,kubernetes --non-interactive
da-tools init --ci both --tenants shop --dry-run
```

| Code | Description |
|---|---|
| `0` | Done, including when some files were skipped |
| `1` | Refused per the table above; nothing was written |
| `2` | A problem with the arguments, options given without `--tenants`, or conf.d has [a file or directory that cannot be read](#when-confd-has-a-file-that-cannot-be-read) |

---

### Validate — Check schema, routing, cardinality and policy before a commit or PR

#### lint

Checks that tenants' own Prometheus rule files follow the platform policy. Run it in CI to stop non-compliant rules before they ship. For what the policy says and why, see [Custom Rule Governance](custom-rule-governance.en.md#the-policy-behind-the-check).

```bash
da-tools lint <path...> [options]
da-tools lint --rule-pack-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `[<PATH>...]` | Rule files or directories, one or more. In a directory, files go in &lt;directory&gt;/&lt;tenant&gt;/ |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-pack-dir <DIR>` | Check the Rule Packs in a rule-packs directory instead. Not with paths or `--exclude` | — |
| `--policy <FILE>` | Your own policy file; each key replaces the built-in one | the built-in policy |
| `--config-dir <DIR>` | The conf.d directory, to look up each tenant's namespaces. Needed when a tenant's namespace is not named like its ID. Not with `--rule-pack-dir` | the same name |
| `--ci` | Exit 1 on an ERROR and 2 when no file is selected. Without it both exit 0 | — |
| `--exclude <GLOB>` | Skip matching files; repeatable. Without a / it matches file names, with a / the path relative to the directory given | — |
| `--migrated` | The files are output of migrate, whose alerts may carry `da_migrated`. Not with `--rule-pack-dir` | — |

<!-- DATOOLS_ARGS_END -->

Rule files go in `<directory>/<tenant>/`; the directory name is the tenant that owns the rules. Three kinds of file are accepted: Prometheus rule files, ConfigMaps that hold rules, and PrometheusRules.

**What it checks**

| Item | Requirement |
|------|-------------|
| Tenant isolation | Every selector says `tenant="<tenant>"`. For a metric without a `tenant` label (kube-state-metrics, for example), write `namespace="<the tenant's namespace>", tenant=""`. When the namespace is not named like the tenant ID, give `--config-dir` |
| Keeping `tenant` | The alert's result still carries `tenant`; `sum()`, `without(tenant)` and the like must not drop it |
| Required fields | The labels the policy asks for, and the `owner` and `expiry` annotations. `expiry` is written `YYYY-MM-DD` |
| Query cost | No function the policy forbids; the time range of a query and the interval of a rule group stay under their limits |
| `da_migrated` | Do not write this label yourself. It is reserved for alerts produced by `migrate` |

`--rule-pack-dir` checks the platform's Rule Packs, which belong to no tenant, so tenant isolation, `owner` and `expiry` are not checked there.

**Which files are read**

- For a directory, every `*.yaml` and `*.yml` under it. Files and directories whose name starts with `.` are not read, and symlinks to directories are not followed.
- A YAML file in the directory that holds no rules (`Chart.yaml`, a Helm template) is an `ERROR`; leave it out with `--exclude`.
- Rules in a ConfigMap that are not even valid YAML (indented with tabs, for example) are taken for plain text and skipped without an error.

**Examples**

```bash
# In CI, always pass --ci
da-tools lint rule-packs/custom/ --ci

# The directory also holds Helm templates
da-tools lint my-rules/ --exclude 'templates/*' --ci
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No `ERROR`. ⚠️ Without `--ci`, also `0` when there are `ERROR`s |
| `1` | `--ci` was given and there is an `ERROR` |
| `2` | Nothing was checked: bad arguments, an unusable path or policy file, or `--ci` with no file selected |

---

#### analyze-gaps

Lists each `custom_` metric of the tenants and the platform alerts that read the same original metric. Use it to decide whether a custom threshold can move to a platform alert.

```bash
da-tools analyze-gaps (--config-dir <DIR> | --tenant-config <FILE>) [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root. Either this or `--tenant-config` | — |
| `--tenant-config <FILE>` | One tenant file. Reads only what the file says, without inheritance | — |
| `-o, --output <FILE>` | Also write the JSON report to this file | — |
| `--json` | Print only JSON on stdout | — |
| `--at <RFC3339>` | Judge whether an expires has passed at this time, RFC 3339. Only with `--config-dir` | `now` |

<!-- DATOOLS_ARGS_END -->

**Two ways to read**

| Parameter | Description |
|------|----------|
| `--config-dir` | The thresholds the exporter actually serves over a whole day, inherited ones included. Keys that are never served are not listed, such as one that is `disable` all day or one the platform does not declare |
| `--tenant-config` | What this one file says, without inheritance |

**Reading the result**

| `coverage` | Meaning | What to do next |
|------------|------|------------|
| `read` | Platform alerts read this metric; the report lists the alerts, the platform's keys, their units and defaults | Compare units and values, and move to the platform's key if it fits |
| `pack-only` | The name has a Rule Pack's prefix, but no platform alert reads it | Keep the custom rule |
| `none` | In no Rule Pack | Keep the custom rule |

⚠️ Check the unit before you copy a number: a custom value may be a count where the platform's key is a percentage.

**Examples**

```bash
da-tools analyze-gaps --config-dir conf.d/
da-tools analyze-gaps --tenant-config conf.d/db-a.yaml --json
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Listed, also when there is no `custom_` metric |
| `2` | No result: bad arguments, unusable input (for conf.d problems see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), a report that cannot be written, or unreadable platform Rule Packs |

---

#### validate-config

Checks a whole conf.d in one run: whether the files can be read, whether the fields follow the rules, whether the routing works, and whether each setting is read by a component. Suited to CI, to stop a faulty config before it is merged.

```bash
da-tools validate-config --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | conf.d root directory | required |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |
| `--lint-policy <FILE>` | Policy file for custom rules, used with `--rule-packs` | the built-in policy |
| `--rule-packs <DIR>` | Also check the Rule Packs in this directory | — |
| `--json` | Print JSON | — |
| `--policy-dsl <FILE>` | Also apply the rules of this file, written under a top-level policies | only `_policies` in `_defaults.yaml` |
| `--strict` | Check routing with `--strict`, where some warnings become failures; see generate-routes | — |

<!-- DATOOLS_ARGS_END -->

Point `--config-dir` at the root of conf.d. With only a subdirectory, tenants do not inherit the root defaults and the result is wrong.

It needs da-guard and da-read, both built into the da-tools image. When running from source, run `make da-guard-build da-read-build` first, then point `$DA_GUARD_BINARY` and `$DA_READ_BINARY` at the binaries under `.build/`.

**What it checks**

Each check in the report is `PASS`, `WARN` or `FAIL`. One that is not `PASS` comes with a suggested action.

| Check | What stops it from passing |
|------|------|
| `yaml_syntax` | A file is not valid YAML, is not UTF-8, or does not have `key: value` pairs at the top level |
| `yaml_quoting` | A value that should be a string has no quotes and is read as a number, boolean or date. Thresholds are strings too: write `"70"`. `yes` or `no` in a boolean field is a `WARN`; write `true` or `false` |
| `json_schema` | A field name, type or value does not match the [JSON Schema](schemas/README.md) |
| `routes` | `generate-routes --validate` does not pass, see [`generate-routes`](#generate-routes); or a setting has no effect, see "Settings that have no effect" below |
| `custom_rules` | A custom rule breaks the platform policy, see [`lint`](#lint). Checked only with `--rule-packs` |
| `profiles` | A profile holds routing settings. A `_profile` that names a missing profile, or one written in `_defaults.yaml`, is a `WARN` |
| `policy_dsl` | A rule in `_policies` or `--policy-dsl` is broken. For how to write rules, see [`evaluate-policy`](#evaluate-policy) |
| `tenant_uniqueness` | One tenant is written in two files. The exporter refuses to load the whole conf.d, and **every tenant** loses its alerts |
| `tenant_file_name` | A tenant file is not named `<tenant ID>.yaml`, or one file holds several tenants |
| `root_defaults` | `defaults:` in the root `_defaults.yaml` holds a nested value, an empty value or a routing setting. `defaults:` is for thresholds only; routing defaults go in `_routing_defaults:` |
| `guard_errors` | da-guard reports an `error`, for example a threshold the exporter cannot read. For what each one means, see [`guard`](#guard) |
| `no_alert` | A threshold is served but no platform alert uses it, usually a misspelt name. `WARN` at most; ignore it when only your own rules use the threshold |
| `platform_defaults` | Information only: how this conf.d treats each threshold the platform enables by default, see "Platform default thresholds" below |
| `tier_inversion` | The critical threshold a tenant actually gets is not stricter than its warning one, so the warning is always silenced |

- **The state after each `expires` is judged too**: `tier_inversion` and `policy_dsl` judge the present and what is left once each threshold's `expires` has passed (the nearest 100 instants; past those, the row says from when nothing was judged). A problem that appears only then says `after the expires: at … passes`.
- **Not checked is not the same as passed**: when `no_alert`, `platform_defaults` or `tier_inversion` cannot decide, it is a `WARN` that says `not checked`.
- When a file cannot be read, fix it first. The other checks do not cover it, and their results may change.

**Settings that have no effect**

In `routes`, each line that starts with `key verdict:` points at one key in one file. An `error` fails the check, a `warning` makes it `WARN`, and a `notice` is for information. To see who reads each key of a tenant, use [`explain-keys`](#explain-keys).

| Kind | Meaning | What to do |
|------|------|------|
| `unread` | No component reads this key | Fix the spelling. If the platform should provide the threshold, declare it at the root under `defaults:` or `optional_overrides:`. Delete it only if neither applies |
| `value_unread` | The key is read, but its value is not understood | Change the value, not the key |
| `schedule_unread` | This key cannot vary by time of day | Remove the time windows and the expiry |
| `dead_entry` | Part of a schedule never applies | Delete that part, or change the order |
| `series_collision` | Two keys of one tenant produce the same metric, which breaks `/metrics` for every tenant. Here it is reported by `guard_errors` instead, as `metrics_not_gatherable` | Keep only one |
| `disable_noop` | `disable` turned nothing off | The key is usually misspelt |
| `disable_cascade` | The main threshold of the group is already off, so this line has no effect | Delete the line, or turn the main threshold back on |
| `profile_not_judged` | No tenant uses this profile, so it cannot be judged | Nothing |

⚠️ When conf.d is spread over several repos, validate the assembled conf.d. One team's directory alone lacks the platform settings at the root, and its thresholds are reported as `unread`.

**Platform default thresholds**

`platform_defaults` lists each threshold the platform enables by default. The digest on the first line identifies the version of the defaults in this da-tools; the defaults are the same as the exporter's only when the digests match.

| State | Meaning |
|------|------|
| `builtin` | Not set at the root, so the platform's value is used. The count is the tenants that actually get it |
| `overridden` | The root sets its own number. When it equals the platform's value it is marked as a copy, which [`migrate-builtin-defaults`](#migrate-builtin-defaults) can delete |
| `opted_out` | The root says `disable`, so it is off by default for the whole platform |

Lines that start with `pack` list the thresholds the platform has no default for. `0/N` means no tenant sets it, and its alerts do not fire.

**Settings in subdirectories**

Every check reads subdirectories, with one exception: `_policies` is read only from the root `_defaults.yaml`. So when a subdirectory holds a `_defaults.yaml`, `policy_dsl` is a `WARN` that lists the files it did not read. This is expected.

**Examples**

```bash
da-tools validate-config --config-dir conf.d

# CI: check against the deployment policy too, and print JSON
da-tools validate-config --config-dir conf.d --policy policy.yaml --strict --json
```

**JSON output**

`--json` prints one array, with one element per check.

| Key | Type | Present | Meaning |
|----|------|------|------|
| `check` | string | Always | The check |
| `status` | string | Always | `pass`, `warn` or `fail` |
| `details` | string[] | Always | The details, possibly empty |
| `caller_error` | bool | Always | The problem is in the arguments, the environment or the directory layout, not in the settings |
| `unusable_files` | string[] | `yaml_syntax`, when files cannot be read | The files that cannot be read |
| `skipped_unusable_files` | string[] | Other checks, when files cannot be read | The files this check does not cover |
| `skipped_nested_files` | string[] | When files in subdirectories were not read | The files that were not read |
| `suggested_action` | string | When `status` is not `pass` | What to do next |
| `docs_link` | string | With `suggested_action` | URL of the page that explains it |

A key that is not always present is absent when its condition does not hold, so check that it exists before reading it.

**Exit codes**

| Code | Description |
|------|------|
| `0` | No `FAIL`. There may be a `WARN`; see the `Result:` line |
| `1` | A `FAIL`, or a file in conf.d that cannot be read |
| `2` | Not a problem in the settings: an argument, a path or a policy file cannot be used, conf.d holds no config file, da-guard or da-read is missing, or the route generator does not accept this directory layout |

When it cannot start at all (a path that does not exist, no da-guard), there is no report: `--json` leaves stdout empty and the reason is on stderr. Any other exit code `2` still prints the report, and the checks whose `caller_error` is `true` are the reason.

---

#### config-diff

Compares what two conf.d trees produce and lists the tenants each change reaches. Run it on pull requests so that reviewers see who a one-line change of a platform default affects.

```bash
da-tools config-diff --old-dir <DIR> --new-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--old-dir <DIR>` | The conf.d before the change. Missing or without config files: a first import | required |
| `--new-dir <DIR>` | The conf.d after the change | required |
| `--at <TIME>` | Read schedules, silences and maintenance windows at this time, RFC 3339, on both sides | `now` |
| `--json-output` | Print JSON | — |
| `--format {markdown\|json}` | Output format | `markdown` |

<!-- DATOOLS_ARGS_END -->

It compares results, not file text: the thresholds and settings the exporter would serve, and the whole Alertmanager configuration. A change in a platform file such as `_defaults.yaml` therefore lists the tenants it reaches, and a change in comments or layout is no change.

In CI, give `--at` the time of the base commit (`git show -s --format=%cI <base>`) so that a re-run gives the same result.

**Reading the threshold table**

| Category | Meaning | Effect |
|------|------|------|
| `tighter` | The threshold went down | Possibly more alerts |
| `looser` | The threshold went up | Possibly fewer alerts |
| `added` | The threshold starts being served | The alert starts working |
| `removed` | The threshold is no longer served | The alert stops working |
| `toggled` | Switched between enabled and `disable` | The alert is turned on or off |
| `modified` | Another change, such as a schedule | Review it yourself |

- `(not served)` after a value means the file says it but the exporter does not serve it.
- "`disable` With No Effect" lists each `disable` that turned nothing off, usually because the key is misspelled.
- In "Custom Alert Changes", **DISABLED (alert silenced)** marks a custom alert turned off by `disable`.
- For a receiver's credentials the report says only that they changed; the content is always masked. A rewritten copy (URL-encoded, for example) cannot be masked, so keep credentials out of other fields.

The top level of `--format json` has `schema` (currently `da-tools.config-diff/v1`), `exit_code` and a list for each kind of change. Every change carries the `tenants` it reaches.

**Example**

```bash
da-tools config-diff --old-dir base/conf.d --new-dir conf.d --at 2026-10-10T03:00:00Z
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No change |
| `1` | A change, a platform setting that needs a human look, or a broken base that cannot be compared |
| `2` | No result: the PR's conf.d is unusable, the tool itself failed, or bad arguments |

⚠️ `1` means "there is a change", not a failure. Wire the CI step like this, or every PR with a change fails:

```bash
rc=0
da-tools config-diff --old-dir base/conf.d --new-dir conf.d > report.md || rc=$?
[ "$rc" -le 1 ] || exit "$rc"
```

##### config-diff platform settings

Every top-level key that changed in a file whose name starts with `_` is listed under "Platform Settings", grouped by whether its effect can be seen:

| Group in the report | Meaning | Exit code |
|---|---|---|
| `Rendered` | It has an effect, shown elsewhere in the report | `1` |
| `Changed, no effect on the renders that read it` | Certainly no effect, for example a default that every tenant overrides | unaffected |
| `Changed, but the renders show no difference` | No effect visible; look at it yourself. Part of this key is outside the comparison | `1` |
| `Not read where it is written` | Written where no component reads it, for example `defaults` in `_platform.yaml` | `1` |
| `Not compared` | Outside the comparison; look at it yourself. For example `max_metrics_per_tenant`, or tenant-api's `groups` | `1` |
| `Checked by CI, not compared` | Another check covers it: `validate-config` for `_policies`, `generate-routes --validate --strict` for `domain_policies` | unaffected |

Keys only partly inside the comparison: `optional_overrides`, `dimensions`, `state_filters` (its `reasons`) and `_routing_defaults` (its `routes`). For the reasoning behind the groups, see [ADR-204](adr/204-config-diff-compares-rendered-output.en.md).

##### config-diff exit codes when rendering fails

| Situation | Exit code | Report |
|---|---|---|
| The PR's settings are broken | `2` | The broken part says "not computed"; the rest is compared as usual |
| The PR has no conf.d, or no config file in it | `2` | None |
| The base's settings are broken | `1` | That whole part says "not compared"; the PR that repairs it is not blocked |
| The base has no conf.d, or no config file in it | `1` | A first import: every tenant counts as added |
| A directory on either side exists but cannot be read | `2` | None |
| The tool failed, for example no da-guard | `2` | Says "not computed" |

---

#### drift-detect

Compares several conf.d directories and finds the files that differ. Use it to check that clusters or branches that should be the same still are. It can also compare one directory with the PrometheusRules in a cluster.

```bash
da-tools drift-detect --dirs <DIR1>,<DIR2>[,...] [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--dirs <LIST>` | Directories to compare, comma-separated. At least 2 in configmap mode, exactly 1 in operator mode | required |
| `--mode {configmap\|operator}` | configmap: compare directories; operator: compare one directory with the PrometheusRules in a cluster | `configmap` |
| `--labels <LIST>` | Name of each directory in the report, comma-separated, in the order and number of `--dirs` | dir-1,dir-2,… |
| `--ignore-prefix <LIST>` | Files whose name starts with one of these are expected to differ, comma-separated | `_cluster_,_local_` |
| `--kubeconfig <FILE>` | Path to the kubeconfig. Only in operator mode | — |
| `--context <NAME>` | Name of the Kubernetes context. Only in operator mode | — |
| `--namespace <NAME>` | Namespace of the PrometheusRules. Only in operator mode | `monitoring` |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | Exit 1 when files differ unexpectedly | — |

<!-- DATOOLS_ARGS_END -->

- File contents are compared, so even a different comment counts. For the effect on alerts, use [`config-diff`](#config-diff).
- Subdirectories are compared too, and files are matched by relative path. A file moved to another subdirectory is one removed and one added.
- Put settings that are meant to differ between clusters in files whose name starts with `_cluster_` or `_local_`; their differences count as expected.
- Separate the directories with commas only, no spaces.

**Examples**

```bash
# Compare two clusters in CI
da-tools drift-detect --dirs cluster-a/conf.d,cluster-b/conf.d --labels prod-a,prod-b --ci

# Compare a local directory with the PrometheusRules in a cluster
da-tools drift-detect --mode operator --dirs rules/ --namespace monitoring
```

Operator mode matches files to PrometheusRules by name: `foo.yaml` is the PrometheusRule named `foo`.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | The same, or only expected differences. ⚠️ Without `--ci`, also `0` on unexpected differences |
| `1` | `--ci` was given and there is an unexpected difference |
| `2` | Nothing was compared: bad arguments, an unusable directory (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), no da-guard, or a failing `kubectl` in operator mode |

---

#### evaluate-policy

Checks the tenants' settings against rules you write, such as "no connection threshold above 90" or "every tenant names an owner". Nothing else to install; if you already use OPA, see [`opa-evaluate`](#opa-evaluate).

```bash
da-tools evaluate-policy --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--policy <FILE>` | Also apply the rules of this file, written under a top-level policies | only `_policies` in `_defaults.yaml` |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 on an error-level violation | — |

<!-- DATOOLS_ARGS_END -->

**Writing rules**

Put them under `_policies` in the root `_defaults.yaml` of the conf.d, or under `policies` in a file of their own, given with `--policy`. With both, all of them are checked:

```yaml
policies:
  - name: connection-cap
    target: mysql_connection_usage_percent
    operator: lte
    value: 90
    severity: error
  - name: owner-required
    target: _metadata.owner
    operator: required
    severity: warning
```

| Field | Description |
|------|------|
| `target` | The key to check. Use `.` for nested fields, such as `_metadata.owner`; top-level keys may use `*`, such as `mysql_*` |
| `operator` | See the next table. `required` when left out |
| `value` | The value to compare with. Not allowed with `required` and `forbidden`, mandatory with all others |
| `severity` | `error` or `warning`. `error` when left out |
| `when` | Check only when this condition holds; it has its own `target`, `operator` and `value` |
| `exclude_tenants` | Tenants not to check, as a list |

| Operator | Requires |
|--------|------|
| `required`, `forbidden` | A value, no value |
| `equals`, `not_equals` | Equal, not equal |
| `gte`, `lte`, `gt`, `lt` | A comparison, of numbers or durations (`5m`) |
| `one_of` | One of the list |
| `matches` | Matches the regular expression |
| `contains` | Contains this text |

If any rule is written wrongly, none is evaluated, and each mistake is listed.

**Which value a rule reads**

- **Thresholds**: the numbers the exporter actually serves over a whole day, with inheritance and schedules. A violation at any time of day is a violation, so the result does not depend on when you run it. A key that is never served counts as absent.
- **`_routing`**: the result after the platform defaults and the routing profile are merged in.
- **Other keys starting with `_`**: what the tenant wrote, plus inheritance. Defaults that the exporter fills in do not count as written, and keys it does not know are not checked.

**When the value is a list** (`_metadata.tags`, `_expected_exporters`)

- The rule itself requires every element to comply. `one_of: [prod]` is violated by `[prod, other]`.
- `when` holds if any one element matches, except `not_equals`, which needs all of them to differ.
- To require "at least `prod` in the list", use both together:

```yaml
policies:
  - name: need-prod-tag
    target: _metadata.tags
    operator: equals
    value: prod
    when: {target: _metadata.tags, operator: not_equals, value: prod}
```

A tenant without `tags` is not checked by this rule; add a `required` rule to catch it too.

**Examples**

```bash
da-tools evaluate-policy --config-dir conf.d/ --ci
da-tools evaluate-policy --config-dir conf.d/ --policy policies/production.yaml --ci
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No `error`-level violation, or no rules at all. ⚠️ Without `--ci`, also `0` on violations |
| `1` | `--ci` was given and there is an `error`-level violation |
| `2` | Nothing was evaluated: bad arguments, a wrongly written rule, an unusable rule file or conf.d (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), or no da-guard |

---

#### opa-evaluate

Turns the tenants' settings into OPA input and has your OPA policy judge them. For teams that already manage policy with OPA; for simple rules, use [`evaluate-policy`](#evaluate-policy).

```bash
da-tools opa-evaluate --config-dir <conf.d> (--opa-url <URL> | --policy-path <FILE>) [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--opa-url <URL>` | URL of the OPA server, e.g. `http://localhost:8181.` When given, the local opa is not used | — |
| `--opa-binary <PATH>` | Path to the local opa binary | `opa` |
| `--policy-package <NAME>` | Package of the policy; its violations are read | `dynamic_alerting.policy` |
| `--policy-path <FILE>` | Path to the .rego file, for the local opa | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 on an error-level violation | — |
| `--dry-run` | Print the OPA input without calling OPA | — |
| `--at <RFC3339>` | Judge whether an expires has passed at this time, RFC 3339 | `now` |

<!-- DATOOLS_ARGS_END -->

The da-tools image has no `opa`; in a container, use `--opa-url`. The URL must point at OPA itself, as redirects are not followed.

**What the policy returns**

The tool reads `<package>.violations`. Each item is an object with `msg`, `severity`, `tenant` and `field`. A `severity` of `warning` is a warning; any other value, or none, is an `error`.

**The input OPA receives**

| Field | Contents | Use it to |
|------|------|------|
| `input.served` | The thresholds each tenant actually serves over a whole day; each key is a list of time segments: `{"from", "to", "value", "severity"}` | Judge threshold numbers |
| `input.unserved` | Thresholds that are configured but never served that day | Find settings without effect |
| `input.tenants` | What the tenant wrote, plus inheritance | Judge other settings such as `_metadata` |
| `input.defaults` | The contents of the root `_defaults.yaml`; its thresholds are in `input.defaults.defaults` | Judge the platform defaults |

- In a segment where nothing is served, `value` is `null`. Exclude it before you compare: Rego sorts `null` before every number.
- `_routing` in `input.tenants` does not have the platform defaults applied. To check the final routing, use `evaluate-policy`.
- To see the whole input, use `--dry-run`.

**Example policies**

A threshold above 90 at any time of day:

<!-- rego-example: served-over-threshold -->
```rego
package vibe.examples.served_over_threshold

import rego.v1

violations contains v if {
	some t, keys in input.served
	some seg in keys.mysql_connection_usage_percent
	seg.value != null
	seg.value > 90
	v := {
		"msg": sprintf("mysql_connection_usage_percent is over 90 in %s-%s UTC", [seg.from, seg.to]),
		"severity": "error",
		"tenant": t,
		"field": "mysql_connection_usage_percent",
	}
}
```

A threshold below 50 at any time of day:

<!-- rego-example: served-under-floor -->
```rego
package vibe.examples.served_under_floor

import rego.v1

violations contains v if {
	some t, keys in input.served
	some seg in keys.mysql_connection_usage_percent
	seg.value != null
	seg.value < 50
	v := {
		"msg": sprintf("mysql_connection_usage_percent is under 50 in %s-%s UTC", [seg.from, seg.to]),
		"severity": "error",
		"tenant": t,
		"field": "mysql_connection_usage_percent",
	}
}
```

Configured but never served:

<!-- rego-example: configured-never-served -->
```rego
package vibe.examples.configured_never_served

import rego.v1

violations contains v if {
	some t, keys in input.unserved
	some k, _ in keys
	v := {
		"msg": sprintf("%s is configured but never served", [k]),
		"severity": "warning",
		"tenant": t,
		"field": k,
	}
}
```

**Examples**

```bash
da-tools opa-evaluate --config-dir conf.d/ --opa-url http://localhost:8181 --ci

# See what OPA would receive first
da-tools opa-evaluate --config-dir conf.d/ --dry-run
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No `error`-level violation. ⚠️ Without `--ci`, also `0` on violations |
| `1` | `--ci` was given and there is an `error`-level violation |
| `2` | Nothing was evaluated: bad arguments, an unusable conf.d (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), OPA unreachable or failing, no `<package>.violations`, or a result in the wrong form |

---

#### guard

Checks whether the threshold settings of a whole `conf.d/` tree really take effect, and can list the values each tenant actually gets. Results come from the exporter's own loading code, so they match what runs in production.

It does not check routing or domain policy; [`generate-routes`](#generate-routes) does. Run both:

```bash
da-tools guard defaults-impact --config-dir conf.d/
da-tools generate-routes --config-dir conf.d/ --validate --strict
```

**Subcommands**

| Subcommand | Purpose |
|---|---|
| `defaults-impact` | Checks threshold settings and prints a Markdown or JSON report |
| `served-values` | Lists the values the exporter serves for each tenant on `/metrics` (JSON) |
| `effective` | Lists each tenant's merged settings and the file each value comes from (JSON) |
| `confd-split` | Splits `conf.d/` into immutable ConfigMaps; see [GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init) |

To find out whether one key has any effect, [`explain-keys`](#explain-keys) is quicker.

The command needs the `da-guard` binary. It looks at `--da-guard-binary <path>`, then the `$DA_GUARD_BINARY` environment variable, then `$PATH`. The da-tools image includes it.

**`defaults-impact`**

| Parameter | Description | Default |
|---|---|---|
| `--config-dir <path>` | Root of `conf.d/` | (required) |
| `--scope <path>` | Check only the tenants in this subdirectory. A relative path starts at `--config-dir`, not at the working directory | whole tree |
| `--required-fields <a,b,c>` | Fields every tenant must have a value for, comma-separated; use dots for nesting. Routing keys are not accepted | empty |
| `--cardinality-limit <n>` | How many threshold rows a tenant may produce; `0` means no check | `max_metrics_per_tenant` in the root `_defaults.yaml` (500 if not set) |
| `--cardinality-warn-ratio <r>` | The share of the limit at which to warn | 0.8 |
| `--baseline-config-dir <path>` | The same tree before the change. If `max_metrics_per_tenant` was raised or turned off, the report opens with a notice; the exit code is not affected | empty |
| `--format md\|json` | Report format | md |
| `--output <path>` | Write the report to a file; its parent directory must exist | stdout |
| `--warn-as-error` | Warnings also count as failures | off |

| Code | Description |
|---|---|
| 0 | No errors (there may be warnings) |
| 1 | Errors, or warnings with `--warn-as-error`. Fix what the report lists |
| 2 | Bad parameter or path, `da-guard` not found, one tenant declared in two files, or a file name that is not valid UTF-8. See stderr for the reason |
| 3 | The exporter cannot read some config files and skips them whole. Fix the files the report names and run again; the other results are incomplete |
| 4 | No threshold errors, but the tree has routing or domain policy, which this command does not judge. Check it with the `generate-routes` command above |

When several apply, the order is 3, 1, 4. Most trees have routing, so CI usually treats 4 as "now run `generate-routes`", not as a failure.

`undetermined` in the JSON report lists the files and keys behind exit code 4; `reason` is one of `routing_key`, `domain_policy`, `routing_profiles_file`, `unreadable_outside_run`, `invalid_tenant_id`, `duplicate_tenant`.

**Checks: tenant settings**

| Finding kind | Severity | Meaning and fix |
|---|---|---|
| `missing_required` | error | The tenant lacks a field `--required-fields` asks for, or its value is null |
| `redundant_override` | warn | The tenant's value equals the inherited one; it can be deleted |
| `cardinality_exceeded` | error | The tenant has more threshold rows than the limit. The exporter does not serve rows beyond `max_metrics_per_tenant` |
| `cardinality_warning` | warn | The number of threshold rows is close to the limit |
| `value_not_served` | error | The exporter does not serve the value as written. The message starts with a reason code (see the reason table under `effective`), for example the value is not a number, the severity suffix is not `warning`/`critical`, or a time window is malformed |
| `schedule_null_value` | error | A schedule with time windows contains a null |
| `custom_alert_duplicate_series` | error | Two `_custom_alerts` entries have the same shape and severity and conflict; delete one |
| `custom_alert_rejected` | error | A `_custom_alerts` entry has an invalid field; the alert never fires |
| `custom_alert_over_cap` | error | The tenant's own `_custom_alerts` exceed 20 rows per tenant |
| `metrics_not_gatherable` | error | Two keys produce the same metric, which makes `/metrics` return 500 for **every tenant** |

**Checks: `_defaults.yaml`**

| Finding kind | Severity | Meaning and fix |
|---|---|---|
| `root_defaults_unwrapped` | error | The root file has no `defaults:`, so thresholds at its top level have no effect. Move them under `defaults:` |
| `defaults_toplevel_ignored` | error | The file has `defaults:`, but thresholds or similar keys sit outside it and have no effect. Move thresholds under `defaults:`; for any other key, follow the fix in the message (keys that belong at the top level, such as `_routing_defaults` and `max_metrics_per_tenant`, are not affected) |
| `root_default_refused` | error | A value in the root `defaults:` is not a number, so the line counts as absent: a threshold with a built-in platform value uses that value, any other is not served |
| `root_defaults_reserved_key` | error | The root `defaults:` may only hold thresholds; keys starting with `_` have no effect there. Write them in the tenant's own file |
| `root_defaults_critical_key` | warn | The root sets `<key>_critical` but `<key>` has no value, so it is not served |
| `root_default_null_undeclared` | warn | The tenant sets a threshold that the root writes as null. Null means not declared, so it is not served |
| `root_optional_builtin` | error | Listing a platform default under `optional_overrides:` does not turn it off. To turn it off for every tenant, write `disable` under `defaults:` |
| `root_disable_family_value` | error | `<key>` is `disable`, yet `<key>_critical` or `<key>{…}` has a value; the two contradict each other |
| `root_dimensions_critical_base` | error | `dimensions:` may declare `<key>`, not `<key>_critical` |
| `namespace_tenants_unread` | error | The exporter does not read an entry of `namespace_tenants:`, so that namespace belongs to no tenant. The namespace name and the tenant id must be valid, and conf.d must declare the tenant |
| `namespace_tenants_displaced` | warn | The namespace named like one tenant went to another, and that tenant has no namespace of its own. Add an entry for it under `namespace_tenants:` |
| `clusters_unread` | error | The exporter does not read an entry of `clusters:`: it is not a valid cluster id, or it repeats an earlier one. Write that cluster's `da_cluster` |
| `expected_exporter_cluster_undeclared` | error | A `kind@cluster` entry of `_expected_exporters` names a cluster `clusters:` does not list. Correct the name, or ask the platform to add it to `clusters:`. Not checked when `clusters:` is not written |
| `subtree_default_undeliverable` | error | A subdirectory sets a threshold the root does not declare, so it is not served. Declare it in the root `defaults:` or `optional_overrides:`; `<key>_critical` needs `<key>` to have a value at the root |
| `subtree_default_reserved_key` | error | A subdirectory's `_defaults.yaml` has a key starting with `_`, which has no effect. Write it in the tenant's own file |

`unregistered_finding_kind` means `da-guard` itself has a bug; please report it.

**Routing checks (reported by `generate-routes`)**

`guard` does not report these; they are listed here so you can look up a name:

| Finding kind | Severity | Meaning and fix |
|---|---|---|
| `invalid_route_entry` | error | A `routes` entry is malformed; no route is produced for it |
| `routing_value_not_string` | error | YAML reads a matcher value as a number or boolean; quote it |
| `routing_group_by_invalid` | error | `group_by` has an empty string, a repeated label or a non-string, or mixes `...` with other labels |
| `domain_policy_violation` | error | A receiver breaks a domain policy |
| `critical_escalation_missing` | error | The domain policy requires critical alerts to escalate, but none reach an escalation receiver |
| `critical_escalation_leak` | warn | An escalation path exists, but another receiver takes some critical alerts first |
| `unknown_routing_profile` | error | `_routing_profile` names a profile that does not exist |
| `domain_policy_unusable` | error | The domain policy is malformed, or written in a file other than `_domain_policy.yaml` |
| `routing_profiles_unusable` | warn | `routing_profiles:` is malformed; none of its profiles are applied |
| `routing_defaults_routes_ignored` | error | `_routing_defaults` cannot hold `routes`; write them in a profile or the tenant file |
| `routing_key_ignored` | error | The routing config has an unknown key, usually a typo |
| `routing_not_mapping` | error | The tenant's `_routing` is malformed; the tenant gets no route |
| `severity_dedup_invalid` | error | `_severity_dedup` has an unreadable value, or is written as a schedule |
| `routing_profile_invalid` | error | `_routing_profile` must be one profile name |
| `invalid_tenant_id` | error | A tenant ID may only use lowercase letters, digits and `-`, 1–63 characters, starting and ending with a letter or digit |
| `routing_defaults_not_mapping` | error | `_routing_defaults` is malformed; this level is not applied |
| `routing_enforced_match_invalid` | error | `match` in `_routing_enforced` must be a list of strings; otherwise the route is not produced |
| `routing_enforced_match_migrated` | warn | `match` uses `da_migrated`, which only migrated alerts carry, so other alerts are missed |
| `routing_enforced_match_alert_source` | warn | `match` tells tenant alerts apart by an empty `alert_source`, but tenant alerts now carry `alert_source="tenant"` |
| `routing_in_unread_location` | error | A routing key is in a place nothing reads, such as `defaults:` or a threshold profile. Put shared settings in a profile in `_routing_profiles.yaml` and select it with the tenant's `_routing_profile`; write `_severity_dedup` in the tenant's own file |
| `routing_enforced_below_root` | error | `_routing_enforced` may only be written at the root |
| `routing_defaults_null_below_root` | error | A subdirectory's `_routing_defaults` cannot set `receiver` or `overrides` to null |
| `routing_profile_duplicate` | error | Two files define a routing profile with the same name |
| `domain_policy_out_of_scope` | error | A subdirectory's domain policy names a tenant outside that subdirectory; it is not applied |

**`served-values`**

| Parameter | Description | Default |
|---|---|---|
| `--config-dir <path>` | Root of `conf.d/` | (required) |
| `--at <RFC3339>` | The instant at which schedules, `expires` and silences are evaluated | now |
| `--tenant <id>` | List only this tenant; repeatable | all tenants |
| `--schedules` | Also list each threshold's value for every part of the day (UTC) | off |
| `--schedules-only` | List only the values by part of the day; not with `--schedules` or `--disable-effects` | off |
| `--disable-effects` | Also mark whether each `disable` really changes the result | off |
| `--config-facts` | List only settings that do not depend on time (custom alerts, `_metadata`, routing and so on); goes only with `--config-dir` and `--tenant` | off |

The most useful fields of each tenant:

| Field | Content |
|---|---|
| `values` | The thresholds served, and how settings starting with `_` are read |
| `severities` | The severity of each threshold |
| `series` | The name and labels of each threshold on `/metrics` |
| `unserved` | Keys that are written or inherited but not served |
| `dropped` | Keys dropped because of invalid labels, and why |
| `keys` | Whether the exporter reads each key, and why not |
| `schedules` | Values by part of the day (only with `--schedules`) |

**`effective`**

| Parameter | Description | Default |
|---|---|---|
| `--config-dir <path>` | Root of `conf.d/` | (required) |
| `--tenant <id>` | List only this tenant; repeatable | all tenants |
| `--overlay <rel-path>=<file>` | Pretend `<rel-path>` holds the content of `<file>`, to try a change before writing it. Nothing on disk changes; one per run. `config_hash` in the output is then `null` | none |

The most useful fields of each tenant:

| Field | Content |
|---|---|
| `effective_config` | The merged settings, values as written |
| `key_sources` | The layer (`builtin`, `defaults`, `platform`, `profile`, `tenant`) and file each key comes from |
| `profile` | The name of the profile applied |
| `defaults_chain` | The `_defaults.yaml` files applied, in order |
| `not_served` | Keys listed above that `/metrics` does not serve as written, with `reason` and file |
| `dead_entries` | Schedule entries fully covered by other windows, so never used |

⚠️ `not_served` does not include settings that have expired (`expires`). To see what is really served at a given moment, use `served-values`.

`reason` is a closed set:

| Reason | Meaning |
|---|---|
| `parse_failed` | The whole file cannot be read |
| `root_defaults_unwrapped` | The root `_defaults.yaml` has no `defaults:` |
| `root_default_refused` | The root default is not a number |
| `root_defaults_reserved` | A key starting with `_` is in the root `defaults:` |
| `root_null_undeclared` | The root writes this key as null |
| `undeliverable` | A subdirectory sets a key the root does not declare |
| `value_rejected` | A subdirectory's value is malformed, or its key starts with `_` |
| `value_unparsed` | The tenant's value cannot be read; the platform default is served instead |
| `value_unparsed_dropped` | The value cannot be read and there is no default, so nothing is served |
| `window_invalid` | A schedule's `window` is not a valid UTC `HH:MM-HH:MM`, so it never applies |
| `spelling_duplicate` | One layer writes the same threshold twice under two spellings |
| `unregistered` | An unknown key starting with `_` |
| `unconsumed` | Nothing reads this threshold; usually a typo, or the root does not declare it |
| `profile_not_filled` | A profile sets a key the root declares only in `optional_overrides:`; write it in the tenant's own file |
| `base_disabled` | `<key>` is disabled for part of the day, so `<key>_critical` or `<key>{…}` is not served then either |

`value_not_served` reports only five of them: `value_unparsed`, `value_unparsed_dropped`, `window_invalid`, `value_rejected`, `spelling_duplicate`.

**Exit codes of `served-values` and `effective`**

| Code | Description |
|---|---|
| 0 | Success |
| 2 | Bad parameter, or the tree cannot be loaded (for example one tenant declared in two files); for `served-values`, also when `/metrics` would return 500 |
| 3 | Some files cannot be read. The JSON is still printed, with the file names in `parse_failed` or `unreadable` |

**Confirming that the Pod has loaded this config**

The JSON report of `defaults-impact`, `served-values` and `effective` all carry `config_hash`, which stands for the whole tree just read. When it equals `config_hash` on the exporter metric `da_config_info`, the Pod has loaded exactly this config. Any difference in file name, location or content gives a different value. With `--overlay` it is `null` and cannot be compared.

If files in `conf.d/` use CRLF line endings, the value differs after deployment through `confd-split`, which converts them to LF.

**Examples**

```bash
# Every tenant must have mysql_connection_usage_percent
da-tools guard defaults-impact --config-dir conf.d/ --required-fields mysql_connection_usage_percent

# CI: check only the changed subdirectory, as JSON
da-tools guard defaults-impact --config-dir conf.d/ --scope db/ --format json --output guard-report.json

# What one tenant actually gets at a given moment
da-tools guard served-values --config-dir conf.d/ --tenant <TENANT> --at 2026-07-01T03:00:00Z

# Try a draft before writing it
da-tools guard effective --config-dir conf.d/ --tenant <TENANT> --overlay <TENANT>.yaml=draft.yaml
```

**Internal subcommands**

`da-guard` has more subcommands that only platform tools call. `da-tools guard` does not forward them, and their formats may change between versions:

| Subcommand | Used by |
|---|---|
| `write` | Every tool that changes `conf.d/`; it writes only when the whole batch passes its checks |
| `parse-tree` | Tools that read `conf.d/` |
| `key-verdict` | `explain-keys`, `validate-config`, `generate-routes` |
| `key-refs` | `deprecate` |
| `threshold-values` | Checks that compare thresholds |
| `compile-custom-alerts` | [`compile-custom-alerts`](#compile-custom-alerts) |

For usage run `da-guard <subcommand> -h`; the formats are defined in the source under [`cmd/da-guard`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/threshold-exporter/app/cmd/da-guard).

---

### Cutover — Shadow Monitoring, then the cutover

#### validate

Compares one tenant's alerts before and after the move: do the old rules and the ones [`migrate`](#migrate) wrote raise the same alerts in the same period? Use it to decide whether you can cut over.

```bash
da-tools validate --mapping <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--mapping <FILE>` | The mapping migrate wrote, .migration/mapping/&lt;tenant&gt;.yaml | required |
| `--prometheus <URL>` | The Prometheus that loads the new rules | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--legacy-prometheus <URL>` | The Prometheus that loads the old rules | the same as `--prometheus` |
| `-o, --output-dir <DIR>` | Output directory | `validation_output` |
| `--watch` | Keep comparing until `--rounds` is reached | — |
| `--interval <SEC>` | Seconds between rounds; not shorter than the rules' evaluation interval | `60` |
| `--rounds <N>` | How many rounds to compare at most | `10` |
| `--auto-detect-convergence` | Stop once enough rounds in a row agree, and write the result file cutover needs | — |
| `--stability-window <N>` | How many rounds in a row must agree | `5` |
| `--convergence-output <FILE>` | Path of that result file | `cutover-readiness.json` in the output directory |

<!-- DATOOLS_ARGS_END -->

For how to start a comparison and read mismatches, see [Shadow comparison and cutover](shadow-monitoring-sop.en.md).

- Without `--watch` it compares once.
- To get the `cutover-readiness.json` that `cutover` needs, give both `--watch` and `--auto-detect-convergence`.
- It compares the alerts that fired between rounds, not those firing at one moment, so `--interval` must not be shorter than the rules' evaluation interval.
- `validation-report.csv` keeps only the latest round.

```bash
da-tools validate --mapping migration_output/.migration/mapping/shop.yaml
da-tools validate --mapping migration_output/.migration/mapping/shop.yaml --watch --interval 60 --rounds 1440 --auto-detect-convergence
```

| Code | Description |
|---|---|
| `0` | This round agrees; with `--auto-detect-convergence`, enough rounds in a row agreed |
| `1` | Something disagrees or cannot be judged; with `--auto-detect-convergence`, the run ended without enough agreeing rounds in a row |
| `2` | A problem with the arguments or the mapping file, a failed Prometheus query, rules that are not loaded, or a tenant condition that selects no data. `--watch` stops at once for the last two; after a failed query it goes on, and the last round decides |

---

#### backtest

Estimates the effect of a threshold change from Prometheus history: over a past period, at how many points would the old and the new threshold be exceeded?

```bash
# Compare two conf.d directories
da-tools backtest --config-dir <NEW_DIR> --baseline <OLD_DIR> [options]

# Try a single value
da-tools backtest --tenant <ID> --metric <KEY> --old-value <V> --new-value <V> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | conf.d after the change; needs `--baseline` | — |
| `--tenant <ID>` | The tenant, to try a single value; needs `--metric` | — |
| `--baseline <DIR>` | conf.d before the change | — |
| `--metric <KEY>` | The threshold key, with `--tenant` | — |
| `--old-value <VALUE>` | The value before the change, with `--tenant` | — |
| `--new-value <VALUE>` | The value after the change, with `--tenant` | — |
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--lookback <DURATION>` | How far back to look, e.g. 7d, 24h or 30m | `7d` |
| `--skip-if-unavailable` | Exit 0 when Prometheus is unreachable | — |
| `-o, --output <FILE>` | Also write the JSON report to a file | — |
| `--json` | Print JSON only | — |
| `--markdown-output <FILE>` | Also write a Markdown report to a file, for a PR comment | — |

<!-- DATOOLS_ARGS_END -->

- Comparing two conf.d directories looks at the values each tenant actually gets, so changes to `_defaults.yaml` or a profile count too.
- Trying a single value does not read conf.d. Give at least one of `--old-value` and `--new-value`, written as in conf.d, for example `70` or `70:critical`.

To get conf.d as it was before a change, check out the previous commit into another directory:

```bash
mkdir base && git archive HEAD~1 conf.d | tar -x -C base
da-tools backtest --config-dir conf.d --baseline base/conf.d
```

**How risk is judged**

| Risk | When |
|---|---|
| `HIGH` | It was never exceeded and now would be; the count changes by more than 50%; a newly enabled threshold is exceeded more than 10% of the time; or the new value is written wrong, so the alert stops |
| `MEDIUM` | The count changes by more than 20%; a threshold is disabled; or a newly enabled threshold is exceeded, but no more than 10% of the time |
| `LOW` | Anything else, including neither threshold being exceeded |
| `UNKNOWN` | Not estimated; the report says why |

These are not estimated and don't affect the exit code:

- There is no data for the period.
- No platform alert uses the threshold.
- The threshold has a `{...}` condition, or the same alert also has thresholds with conditions.
- Custom alerts (`_custom_alerts`). Only the tenants whose custom alerts changed are listed.

**Reading the result**

- It counts points in time over the threshold, not alerts. The alert's `for`, maintenance windows and other conditions are not included.
- When Prometheus holds data for one tenant from several clusters, each cluster is estimated separately and the worst one counts.
- `series at the same time that differ only in` usually means the query reached an HA Prometheus pair without deduplication. Query an endpoint that deduplicates, such as Thanos Query.
- When the exit code is `2`, don't read the files from `-o` and `--markdown-output`; they may be left over from an earlier run.

| Code | Description |
|---|---|
| `0` | Done, nothing is `HIGH` |
| `1` | At least one change is `HIGH`; check it before merging |
| `2` | A problem with the arguments, [a conf.d that cannot be read](#when-confd-has-a-file-that-cannot-be-read), an output file that cannot be written, an unreachable Prometheus, or any failed query |

`--skip-if-unavailable` turns only "Prometheus is unreachable" into `0`; other errors stay the same.

---

#### cutover

Cuts one tenant over once the comparison agrees: it writes `_routing_migrated: active` into the tenant's config file, so that the migrated alerts start notifying.

```bash
da-tools cutover --readiness-json <FILE> --tenant <ID> --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--readiness-json <FILE>` | The `cutover-readiness.json` validate wrote | required |
| `--tenant <ID>` | The tenant to cut over | required |
| `--config-dir <DIR>` | The root of conf.d; the tenant's file is written | required |
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--namespace <NS>` | The namespace of the comparison Job and Alertmanager | `monitoring` |
| `--dry-run` | Print the commands and the file that would be written, and do nothing | — |
| `--force` | Cut over even if the comparison does not agree yet | — |
| `--json-output` | Also print a JSON report | — |

<!-- DATOOLS_ARGS_END -->

It does these things in order:

1. Checks that `--readiness-json` belongs to this tenant and says the rules agree.
2. Deletes the comparison Job named `shadow-monitor`, if there is one.
3. Writes `_routing_migrated: active` into the file that declares the tenant.
4. Prints what you have to do next, with the commands.
5. Checks that Prometheus has this tenant's thresholds.

⚠️ It does **not** apply the routes or remove the old rules. For the order and how to roll back, see [Shadow comparison and cutover](shadow-monitoring-sop.en.md#4-cut-over).

- `--config-dir` takes the root of conf.d, not a subdirectory.
- If the tenant's file cannot be found, two files declare the tenant, or the file cannot be changed, nothing is done.
- If a step fails part-way, the report lists the steps already done.

```bash
da-tools cutover --readiness-json cutover-readiness.json --tenant shop --config-dir conf.d --dry-run
da-tools cutover --readiness-json cutover-readiness.json --tenant shop --config-dir conf.d
```

| Code | Description |
|---|---|
| `0` | Done |
| `1` | Not in agreement yet, the cluster rejected a step, or the tenant's thresholds are not in Prometheus |
| `2` | A problem with the arguments or input file, a conf.d that [cannot be read](#when-confd-has-a-file-that-cannot-be-read) or written, or an unreachable cluster or Prometheus |

---

#### shadow-verify

Checks the three phases of a shadow comparison: before it starts, while it runs, and before the cutover.

```bash
da-tools shadow-verify <phase> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `{preflight\|runtime\|convergence\|all}` | The phase to check |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--mapping <FILE>` | The mapping migrate wrote, .migration/mapping/&lt;tenant&gt;.yaml | — |
| `--report-csv <FILE>` | The `validation-report.csv` validate wrote | — |
| `--readiness-json <FILE>` | The `cutover-readiness.json` validate wrote | — |
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager address | `http://localhost:9093` |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

| Phase | What it checks | Files it needs |
|---|---|---|
| `preflight` | The migrated rules are loaded and notify no one | `--mapping` |
| `runtime` | Whether any alert disagrees or cannot be judged, and whether every tenant is covered | `--report-csv` |
| `convergence` | Whether you can cut over, and whether the latest round disagreed | `--report-csv`, `--readiness-json` |
| `all` | All of the above | All of the above |

⚠️ An item whose file you did not give is **skipped**, and the overall result can still be PASS. Check that nothing was skipped.

```bash
da-tools shadow-verify preflight --mapping migration_output/.migration/mapping/shop.yaml
da-tools shadow-verify runtime --report-csv validation_output/validation-report.csv
da-tools shadow-verify convergence --report-csv validation_output/validation-report.csv --readiness-json validation_output/cutover-readiness.json
```

| Code | Description |
|---|---|
| `0` | Nothing failed |
| `1` | At least one check failed |
| `2` | A problem with the arguments or files, a failed Prometheus query, or an `--alertmanager` you gave that cannot be read |

---

#### verify-shared-rules

Compares the shared rules [`onboard --share-rules`](#onboard) wrote with the original per-tenant ones and checks that they raise the same alerts ([ADR-112](adr/112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.en.md)). It asks Prometheus only which series the tenants have now, compares locally with `promtool`, and changes no file. Once the shared rules are loaded, use `--running` to compare [what the two really do](#comparing-them-side-by-side).

```bash
da-tools verify-shared-rules --rule-files <PATH>... --onboard-dir <DIR> [--prometheus <URL> | --series <FILE>] [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-files <PATH>...` | The original rule files or directories, the ones onboard read; several values | required |
| `--exclude <GLOB>` | Skip matching rule files; repeatable, as in onboard | — |
| `--keep <FILE>` | The alerts that stay with the original rules (YAML): a list of namespace and alert, with severity if wanted; namespace \* is every one | — |
| `--onboard-dir <DIR>` | The directory onboard `--share-rules` wrote to (its `-o`) | required |
| `--series <FILE>` | Read the tenants' series from a file and ask no Prometheus: its answer to an instant query, or a JSON list of labels | — |
| `--prometheus <URL>` | The Prometheus to read the tenants' present series from | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--config-dir <DIR>` | The conf.d directory with the thresholds merged in; needed when a namespace is not named like its tenant | the draft onboard wrote |
| `--running <DURATION>` | Once the shared rules are loaded beside the originals: compare what the two did in Prometheus in the last DURATION instead, such as 7d | — |
| `--json` | Output as JSON (for CI integration) | — |

<!-- DATOOLS_ARGS_END -->

`promtool` must be on `PATH`; the da-tools image includes it.

Every original rule that a shared one replaces gets one result. The ones left as they are only count as `kept` and are not compared:

| Result | Meaning |
|---|---|
| `proved` | On the real labels in the list it was seen firing, and not firing with data there, and old and new agreed at every minute |
| `assumed` | The same, but some series are not in the list and were made up. Before you switch, run with `--json` and confirm each rule's `assumed_series`; the text output shows the labels' names, not their values |
| `unproved` | It could not be tested, with the reason. Keep the original rule with [`onboard --keep`](#onboard) |
| `different` | Old and new disagree. Fix it first |

Changes that are expected, and risks to know before switching, are listed separately.

- **Give the inputs onboard was given**: the tool writes the shared rules again from the original ones and the same `--keep` file, and any difference from `shared-rules.yaml` or `shared-rules.csv` is a mismatch. After a change to the original rules or an upgrade of da-tools, run `onboard --share-rules` again first.
- **When Prometheus cannot be reached, or asks for a login**: save its answer to an instant query and read that with `--series` (example below). Ask for every series of each tenant, not only those the rules read; only the others show that a shared rule reads too much. Do not use `/api/v1/series`: it also lists pods that are gone.
- **Run it at a normal time**: only the series there at that moment are read. What a stopped service lacks is made up: its rules may become `assumed` instead of `proved`, and a shared rule that reads too much may go unseen. The report names a namespace that has no series at all.
- **Ask the Prometheus that runs the rules**: a query layer over several copies, such as Thanos, must deduplicate. One pod listed twice can make a rule that counts pods `proved` when it is not. An answer that says it is incomplete is refused.
- **The list limits what can be tested**: with one series in every group, for example, `max` and `sum` give the same result and no data tells them apart. Of a condition that matches more than 40 series, 40 are used, and that is listed. A rule that looks back several days can be too large to run, and is `unproved`.
- **With many tenants**: the time grows roughly with the number of rules to compare; on a 4-core machine, 1,000 tenants with 18 rules each take about an hour and up to about 4 GB of memory. More cores make it faster and take more memory, since more `promtool` runs go at once. Progress is printed to stderr. For a quick check first, run `onboard --share-rules` on the rule files of a few tenants alone and compare those.
- **Alerts conf.d switches off**: with `--config-dir`, a rule whose threshold a tenant sets to `disable` is `unproved`, with that reason, and not a mismatch.

```bash
da-tools verify-shared-rules --rule-files rules.yaml --onboard-dir shared_output --prometheus http://prometheus:9090

# Save the series first, then compare
curl -sG http://prometheus:9090/api/v1/query --data-urlencode 'query={namespace=~"shop-.*"}' > series.json
da-tools verify-shared-rules --rule-files rules.yaml --onboard-dir shared_output --series series.json
```

##### Comparing them side by side

Once the shared and the original rules have run in the same Prometheus for a few days, run this once:

```bash
da-tools verify-shared-rules --rule-files rules.yaml --onboard-dir shared_output \
  --config-dir conf.d/ --prometheus http://prometheus:9090 --running 7d
```

It checks the deployment first: both sets are loaded, equal to their files and evaluate without errors, and every tenant's thresholds are there. Then that time: wherever alerts fired, both expressions are evaluated again at the same instants and compared per tenant, and where the shared rule's condition was met, its alert must be there as well.

| Result | Meaning |
|---|---|
| `same` | It fired in that time, the same on both sides |
| `quiet` | Neither side fired. The rule is loaded, evaluates and has the right threshold; whether it is equivalent rests on the offline comparison |
| `not_compared` | Not compared, with the reason: conf.d disables it, the tenant is already switched, the original rule itself fails, or the original alert does not say which namespace it is about and fired when the shared rule did for no tenant, for example |
| `different` | Not loaded, not evaluated now, without its threshold, or not the same on both sides. Fix it first |

- **Read `To know before switching`**: a shared rule that missed an alert once or twice, conditions that were met while neither rule alerted, and a time without the list of tenants are told of there. None of them is a failure; look at each before you switch.
- **Look at how long was compared**: only the time this version of the shared rules was really running counts. After a change to what a rule says, that rule starts again when the new file is loaded; a namespace that joins starts when it joined, and the other tenants go on; after a namespace moves to another tenant, when it moved; `Time compared` is that of the rule with the least. Too short a time is not a failure: whether to wait longer is up to you.
- **Give the live conf.d with `--config-dir`**: the thresholds in Prometheus are checked against it, and it shows which tenants have `_routing_migrated: active`. For those the originals need not be loaded, but the shared rules must be evaluated for them, or the result is `different`. So keep the original rule files while other tenants are still to be switched. Originals that are still loaded are compared all the same, and the report says that both notify.
- **Time with an adjusted threshold is not compared**: the original rule does not follow it.
- **After a fix, run it again with a shorter duration**: any evaluation that failed in the period, since this version of the shared rules started running, makes the exit code 1, even if it works again. Give the time since the fix, for example `--running 1h`. This relies on Prometheus scraping its own metrics; if it does not, past failures cannot be seen, which is listed under `To know before switching` and does not affect the exit code.
- **When the Prometheus Operator has `enforcedNamespaceLabel` set**: it limits every rule to the namespace of its `PrometheusRule`, which breaks the shared rules. List the object of the shared rules in `excludedFromEnforcement`, and give both `onboard` and `--rule-files` here the rule files Prometheus really loads (the ConfigMaps whose names end in `-rulefiles-` and a number), not the `PrometheusRule` objects.
- **When two Prometheus servers are redundant copies, run it once for each**: point `--prometheus` at each server, not at a query layer over both.
- **Keep data long enough**: when the duration is longer than what Prometheus retains, only the part with data is compared.
- **With many alerts**: the time grows with how long alerts fired and with the number of original rules. Each original rule is queried by itself, at most 8 at a time.

| Code | Description |
|---|---|
| `0` | Nothing disagrees. There can still be `assumed`, `unproved` or `not_compared` rules: read the result |
| `1` | Something disagrees, or a shared rule fails to evaluate |
| `2` | A problem with the arguments or files, or the rules cannot be compared, for example without `promtool` or when Prometheus does not answer |

---

### Operate — Day-2 health checks, alert noise, capacity forecasts

#### check-alert

Shows whether one alert is `firing`, `pending` or `inactive` for one tenant. Useful for confirming that an alert fires after connecting your own Prometheus.

```bash
da-tools check-alert <alert_name> <tenant> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<alert_name>` | Alert name, e.g. MariaDBHighConnections |
| `<tenant>` | Tenant ID |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--json` | Print JSON. The output is JSON either way; the flag is kept for compatibility | always on |

<!-- DATOOLS_ARGS_END -->

**Output**

```json
{
  "alert": "MariaDBHighConnections",
  "tenant": "db-a",
  "state": "firing",
  "details": [{"state": "firing", "activeAt": "2026-03-12T10:30:00Z"}]
}
```

**Example**

```bash
da-tools check-alert MariaDBHighConnections db-a
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The state was read, whichever it is |
| `2` | Bad argument, or Prometheus is unreachable or answered in an unexpected format; the reason is on stderr and stdout is empty |

---

#### diagnose

A quick check of one tenant: whether its MariaDB Pods are running, whether its exporter reports up, and whether it is in maintenance or silent mode. With `--config-dir` it also lists the profile the tenant is bound to and which layer each value comes from.

```bash
da-tools diagnose <tenant> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<tenant>` | Tenant ID |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--config-dir <PATH>` | Tenant config directory. Only with it does the output show the profile the tenant is bound to and where each value comes from | — |
| `--show-inheritance` | Print only where each value comes from, without the health check (requires `--config-dir`) | — |
| `--cluster <DA_CLUSTER>` | Which cluster the current kubectl context is (its `da_cluster` value). For a tenant in several clusters, Pods are checked only when it is given; the value must be a cluster the tenant uses | — |
| `--json` | Print JSON. The output is JSON either way; the flag is kept for compatibility | always on |

<!-- DATOOLS_ARGS_END -->

**Which tenants get the Pod and exporter checks**

Both checks are written for MariaDB and run only when the tenant's `_expected_exporters` declares `mariadb`. Any other tenant gets `status: unchecked`, with the skipped checks and the reason listed in `skipped`.

| Check | What it looks at | What it needs |
|-------|------------------|---------------|
| Pod | Whether every `app=mariadb` Pod is running in the namespaces the tenant's exporters are in | `kubectl` and cluster access; the da-tools image does not include `kubectl` |
| exporter | Whether `mysql_up` of the `tenant-exporters` job is 1, judged per cluster | Prometheus |

**A tenant in several clusters**

The Pod check only sees the cluster of the current kubectl context, so use `--cluster` to say which one that is. Without it the Pod check is skipped and `pod_check` says so. The exporter check is unaffected; each cluster's result is in `exporter_clusters`.

**Output**

With nothing wrong:

```json
{"status": "healthy", "tenant": "db-a"}
```

With a problem, `issues` lists the reasons and `recent_logs` holds recent error logs:

```json
{"status": "error", "tenant": "db-a", "issues": ["Exporter absent in edge-a"], "recent_logs": [], "exporter_clusters": [{"cluster": "edge-a", "declared": true, "state": "absent"}, {"cluster": "edge-b", "declared": true, "state": "up"}]}
```

Other fields appear only when they apply:

| Field | When it appears |
|-------|-----------------|
| `operational_mode` | The tenant is in maintenance or silent mode; `unknown` when that could not be read |
| `profile`, `inheritance_chain` | `--config-dir` was given; `profile` only when the tenant sets one |
| `skipped` | The Pod and exporter checks were skipped |
| `pod_namespaces` | Pods were not looked for only in the namespace named after the tenant |
| `recent_logs_error` | Reading the logs timed out |

**Where each value comes from**: in `inheritance_chain`, `resolved` is the value the exporter actually serves and `chain` is the layer each value is written in. When they differ, go by `resolved`.

**Examples**

```bash
# Health check, plus where the settings come from
da-tools diagnose db-a --config-dir ./conf.d

# Only where the settings come from
da-tools diagnose db-a --config-dir ./conf.d --show-inheritance

# A tenant in several clusters; the current kubectl context is edge-b
da-tools diagnose db-a --cluster edge-b
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | `status` is `healthy` or `unchecked` |
| `1` | `status` is `error`: a Pod is missing or not running, the exporter reports a problem, or a declared cluster has no exporter |
| `2` | The check could not be completed: bad argument, a failed Prometheus query, `kubectl` missing or not answering, a `--cluster` the tenant is not in, or a `--config-dir` that cannot be read or does not contain the tenant (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)) |

When a Prometheus query fails, stdout still holds a `status: error` JSON document. For every other exit code `2` stdout is empty and the reason is on stderr.

---

#### batch-diagnose

Runs [`diagnose`](#diagnose) for every tenant and produces one report. Useful as a regular health check after a migration.

```bash
da-tools batch-diagnose [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--tenants <LIST>` | Check only these tenants, comma-separated; each must be in the ConfigMap | every tenant |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--workers <N>` | How many tenants to check at once | `5` |
| `--timeout <SEC>` | Seconds allowed per tenant, fractions allowed; a tenant that runs out of time is reported as an error | `60` |
| `--namespace <NS>` | Namespace threshold-exporter runs in | `monitoring` |
| `--deployment <NAME>` | Name of threshold-exporter's Deployment; the ConfigMaps it mounts are what is read | `threshold-exporter` |
| `-o, --output <FILE>` | Also write the JSON report to this file; the report is still printed, and `-` is refused | — |
| `--dry-run` | List the tenants that would be checked, without checking them | — |
| `--json` | Print JSON only, no text report | — |

<!-- DATOOLS_ARGS_END -->

**Where the tenants come from**: the ConfigMaps that threshold-exporter's Deployment currently mounts, so the report reflects the cluster, not the files you have locally. You need permission to `get` that Deployment and the ConfigMaps it mounts. Right after a ConfigMap change, the exporter can take about a minute to load it.

**Output**: each tenant's result plus a summary. `unchecked` tenants are counted separately and do not affect `health_score`; when every tenant is `unchecked`, `health_score` is `null`.

**Examples**

```bash
# See which tenants would be checked
da-tools batch-diagnose --dry-run

# Check three tenants and save the JSON as well
da-tools batch-diagnose --tenants db-a,db-b,db-c --output report.json
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Every tenant is `healthy` or `unchecked`; also `--dry-run` |
| `1` | At least one tenant has a problem |
| `2` | The check could not be completed: bad argument, ConfigMaps that cannot be read or hold settings that cannot be loaded, a tenant in `--tenants` that does not exist, a failed Prometheus query, no `kubectl`, a tenant that timed out, or a report file that cannot be written. It takes precedence over `1` |

For a tenant in several clusters this command skips the Pod check; run `diagnose --cluster` for that tenant instead.

---

#### alert-quality

Finds poor-quality alerts in Prometheus's alert history: too noisy, silent for too long, or resolving almost at once. Each alert is graded GOOD, WARN or BAD, and the grades make up a score per tenant.

```bash
da-tools alert-quality [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--period <DURATION>` | How far back to read alert history | `30d` |
| `--tenant <TENANT>` | Only this tenant | — |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | CI mode: exit 1 on any BAD alert, or a score below `--min-score` | — |
| `--min-score <SCORE>` | Lowest score `--ci` accepts | `0` |

<!-- DATOOLS_ARGS_END -->

**How alerts are graded**

| Measure | WARN | BAD |
|---------|------|-----|
| Times fired (scaled to 30 days) | 10 or more | 20 or more |
| Time since it last fired | 14 days or more | — |
| Average time to resolve | More than 24 hours | Less than 5 minutes |

One BAD, or two or more WARN, makes the alert BAD. A tenant's score is the average over its alerts: GOOD is 100, WARN 50, BAD 0.

**Examples**

```bash
# One tenant, as Markdown
da-tools alert-quality --prometheus http://prometheus:9090 --tenant db-a --markdown

# CI: fail on any BAD alert or a score below 60
da-tools alert-quality --prometheus http://prometheus:9090 --ci --min-score 60
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The report was produced; with `--ci`, the bar was met |
| `1` | With `--ci`: there is a BAD alert, or the score is below `--min-score` |
| `2` | Bad argument or a failed Prometheus query; no report is printed and the reason is on stderr |

---

#### alert-correlate

Groups alerts that are close in time, scores how related they are, and suggests which one is the root cause. It can query live alerts or analyze a saved JSON file.

```bash
da-tools alert-correlate [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `-i, --input <FILE>` | Read alerts from a JSON file instead of querying: a list of alerts, or a saved Prometheus `/api/v1/alerts` response | — |
| `--window <DURATION>` | How close in time alerts must be to form one group, e.g. 5m; a unit is required | `5m` |
| `--lookback <DURATION>` | Only look at alerts that started within this period; not applied with `--input` | `24h` |
| `--alertmanager <URL>` | Alertmanager URL. Without it, port 9093 on the same host is tried when `--prometheus` uses port 9090; otherwise the alerts are read from Prometheus | — |
| `--min-score <SCORE>` | Alerts scoring below this are not listed as related | `0.3` |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | CI mode: exit 1 when a group contains a critical alert | — |

<!-- DATOOLS_ARGS_END -->

**How the score is made up**: overlap in time 40%, same namespace 30%, same alert name prefix 20%, same severity 10%.

**Examples**

```bash
# Analyze the current alerts
da-tools alert-correlate --prometheus http://prometheus:9090

# Analyze a saved file; alerts within 15 minutes form one group
da-tools alert-correlate --input alerts.json --window 15m
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The analysis finished; with `--ci`, no group contains a critical alert |
| `1` | With `--ci`: a group contains a critical alert. A group has at least two alerts, so a critical alert on its own does not count |
| `2` | Bad argument, Prometheus or the given `--alertmanager` cannot be read, or the `--input` file cannot be read |

---

#### cardinality-forecast

Uses past growth to predict when each tenant's number of time series will reach the limit.

```bash
da-tools cardinality-forecast [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--lookback <DURATION>` | How far back to read when estimating growth, e.g. 4h, 30d; a unit is required | `30d` |
| `--limit <N>` | Time series limit per tenant | `500` |
| `--warn-days <N>` | Predicted to reach the limit within this many days is critical | `7` |
| `--tenant <TENANT>` | Only this tenant | — |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | CI mode: exit 1 on any critical risk | — |

<!-- DATOOLS_ARGS_END -->

**Risk levels**

| Level | Condition |
|-------|-----------|
| `critical` | At the limit already, or predicted to reach it within `--warn-days` days |
| `warning` | Predicted to reach it within three times `--warn-days`, or already at 80% of the limit |
| `safe` | Anything else |

**Examples**

```bash
# Your own limit and warning period
da-tools cardinality-forecast --prometheus http://prometheus:9090 --limit 1000 --warn-days 14

# CI: fail on any critical risk
da-tools cardinality-forecast --prometheus http://prometheus:9090 --ci
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The report was produced; with `--ci`, there is no critical risk |
| `1` | With `--ci`: there is a critical risk |
| `2` | Bad argument, a failed Prometheus query, or no cardinality data at all; the reason is on stderr |

### Tune — Observe baselines, recommend thresholds, edit conf.d

#### baseline

Watches one tenant for a while, then prints statistics such as p50, p90, p95 and p99 and suggests thresholds. Useful when a MariaDB has just been connected and has no history yet; once there are a few days of data, use [`threshold-recommend`](#threshold-recommend).

```bash
da-tools baseline --tenant <name> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--tenant <NAME>` | Tenant ID | required |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--duration <SECONDS>` | How long to watch, in whole seconds; not below `--interval` | `600` |
| `--interval <SECONDS>` | Seconds between samples, a whole number | `15` |
| `--metrics <LIST>` | Watch only these metrics, comma-separated | `all` |
| `-o, --output-dir <DIR>` | Directory the CSV files go to, created if missing | `baseline_output` |
| `--dry-run` | Only list the metrics and their queries, without sampling | — |

<!-- DATOOLS_ARGS_END -->

**What it watches**

| Metric | Unit | How to use it |
|--------|------|---------------|
| `connections` | % of `max_connections`, the fullest instance | Compared with the platform default of `mysql_connection_usage_percent` |
| `cpu` | % of the limit, the highest container | Compared with the platform default of `container_cpu` |
| `memory` | % of the limit, the highest container | Compared with the platform default of `container_memory` |
| `slow_queries` | Per second, the highest cluster | Suggests a value for `mysql_slow_queries_rate` |
| `disk_io` | KiB/s | For reference only; no alert uses it |

- The first three never produce a new threshold; they only tell you whether the platform default fits. When p99 already reaches the default, raise the resource limit instead; the output says by what factor.
- `cpu`, `memory` and `disk_io` look at **the tenant's namespaces**. Before it starts, the tool asks Prometheus for the mapping threshold-exporter sends (`namespace_tenants:`). When it finds none, it assumes the namespace named like the tenant ID and says so; when that namespace is declared to be another tenant's, it does not observe these three.
- `cpu` and `memory` need kube-state-metrics; a container without a limit cannot be measured.

**Output**: the summary goes to stdout, and `--output-dir` gets two CSV files: `baseline-<tenant>-timeseries.csv` with every sample, and `baseline-<tenant>-summary.csv` with each metric's statistics and suggestion. Failed samples and values that are not numbers are noted in the `note` column.

**Example**

```bash
# Watch for 30 minutes, one sample every 30 seconds
da-tools baseline --tenant db-a --duration 1800 --interval 30 -o baseline_out
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Every sample was read |
| `2` | Bad argument, an output directory that cannot be written, or a sample query that failed. After a failed query the summary and CSV files are still produced, but incomplete |

---

#### patch-config

Changes one key of one tenant in a local conf.d, without editing YAML by hand. It does not connect to a cluster: review, commit and deploy the change as usual.

```bash
da-tools patch-config --config-dir <conf.d> <tenant> <metric_key> <value> [--diff] [--json]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<tenant>` | Tenant ID |
| `<metric_key>` | The key to change, e.g. `mysql_connection_usage_percent` |
| `<value>` | The new value; `default` removes the tenant's own value, `disable` turns the alert off |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root, subdirectories included | required |
| `--diff` | Only preview which file would change and what would be written | — |
| `--json` | Print one JSON document on stdout; everything else goes to stderr | — |

<!-- DATOOLS_ARGS_END -->

**Which file it changes**

- The file that declares the tenant, in a subdirectory too.
- When no file declares the tenant, it creates `<tenant>.yaml` in the root. With the value `default` it does nothing.
- Only the given value changes. Comments and other values stay as they are; indentation and blank lines may be reformatted.

**When it refuses**: two files declare the same tenant, a file cannot be read, `--config-dir` is empty, or the result could not be loaded. Nothing is written when it refuses.

**Output**: in `--json`, `changed` says whether anything would change, `written` whether a file was written, and `affected_alerts` lists the alerts that use the key. `--diff` does not show the value in effect now; use [`diagnose --config-dir`](#diagnose) for that.

**Examples**

```bash
# Preview first, then write
da-tools patch-config --config-dir conf.d --diff db-a mysql_connection_usage_percent 90
da-tools patch-config --config-dir conf.d db-a mysql_connection_usage_percent 90
git diff conf.d/
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Written, already at that value, or only a preview |
| `2` | Bad argument or a refusal; nothing was written. The exception is a message saying it stopped partway: check `git diff` first |

---

#### threshold-recommend

Suggests a value for each threshold a tenant sets itself, from Prometheus history. It changes no file; to see only the ones furthest off, use [`threshold-govern`](#threshold-govern).

```bash
da-tools threshold-recommend --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root. Needed except with `--generate-observed-map` | — |
| `--generate-observed-map` | For platform maintainers: after a rule pack change, regenerate the map from keys to observed metrics | — |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--tenant <NAME>` | Analyze only this tenant | `all` |
| `--lookback <DURATION>` | Lookback period. Use 14d for lower-bound keys (the alert compares with `<`) | `7d` |
| `--min-samples <N>` | Samples needed for MEDIUM or HIGH confidence, not below 100 | `100` |
| `--dry-run` | Only list the keys to analyze, without querying Prometheus; add `--json` to see the queries | — |
| `--json` | Print JSON | — |
| `--markdown` | Print a Markdown table | — |
| `--export-patch` | Print a YAML fragment to merge into the tenant's file, with only the keys worth changing | — |

<!-- DATOOLS_ARGS_END -->

**Which keys get a suggestion**

Only keys written in the tenant's own file are analyzed. An inherited value is listed with its current value and the file it comes from; change it in that file.

Some keys get no suggestion and are left for you to judge, with the reason in the output. Common cases:

- The current value is `0`, which alerts on anything above 0.
- The value is a schedule, or has an `expires:`.
- The period holds no usable number.

**How a suggestion is calculated**

| Alert condition | Method |
|-----------------|--------|
| Alerts above the threshold (`>`) | P95 decides whether to tighten or loosen. Tightening goes down to half at most in one round and never makes a period fire that did not fire before; loosening uses P99. A change under 5% counts as no change |
| Alerts below the threshold (`<`), such as a hit ratio | Calculated from each day's P5. It needs at least 5 full UTC days, so use `--lookback 14d`. Only tightening is suggested automatically; loosening is always your decision. The change is measured on the share that misses the target and shown as `% miss` |

When a `>` key needs a lot of tightening, do it in rounds and run the command again after each.

**Confidence**

| Level | Condition |
|-------|-----------|
| HIGH | At least 1000 samples, and no fewer than `--min-samples` |
| MEDIUM | No fewer than `--min-samples` |
| LOW | Fewer samples; or, for a `>` key, data in fewer than 24 distinct hours |

A LOW suggestion is for reference only and is never written as a value by `--export-patch`.

**A tenant in several clusters**

One threshold applies to all of a tenant's clusters, so the tool calculates each cluster separately and takes the most conservative value: the highest for `>`, the lowest for `<`. If that value would make another cluster start alerting, it is adjusted or withheld, and the cluster is named.

Clusters are told apart by the `da_cluster` label. When one cluster returns two sets of data for the same time (usually two Prometheus replicas that are not deduplicated), the key counts as not read; query a deduplicated endpoint instead.

**Applying a suggestion**

1. Use `--export-patch` to print a YAML fragment; each line notes the old value and its file.
2. Review it and merge the values you want into the tenant's file.
3. Before deploying, compare how often the old and new thresholds fire with [`backtest`](#backtest).

**Examples**

```bash
# Every tenant
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090

# One tenant over 14 days, as a fragment to merge into its file
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --tenant db-a --lookback 14d --export-patch
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The analysis finished, with or without suggestions |
| `2` | Bad argument, a problem in the conf.d (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), or a key that could not be read. When only some could not be read, the report is still printed and `status` in `--json` is `partial`; when none could, `--json` prints nothing |

---

#### threshold-govern

Lists thresholds that have drifted from the real load and are worth retuning: the tenant, the key, the current and suggested values, and the file to change. It takes the suggestions of [`threshold-recommend`](#threshold-recommend) and keeps those with a large enough change and enough confidence. It changes no file, so it suits a regular run.

```bash
da-tools threshold-govern --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--tenant <NAME>` | Analyze only this tenant | `all` |
| `--lookback <DURATION>` | Lookback period. Use 14d for lower-bound keys (the alert compares with `<`) | `7d` |
| `--min-samples <N>` | Samples needed for MEDIUM or HIGH confidence, not below 100 | `100` |
| `--min-delta-pct <PCT>` | List only changes of at least this many percent, not below 5 | `25.0` |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

**Sections of the report**

| Section | Content |
|---------|---------|
| A table per tenant | Keys whose change reaches `--min-delta-pct` with HIGH or MEDIUM confidence |
| Manual review | Keys the tool gives no suggestion for and leaves to you, with the reason |
| Held back by one cluster | Keys whose suggested value would make one of the clusters start alerting |
| Not measured | Keys whose query failed. The report is incomplete when this section is present |

Inherited keys are not in the tables; they are listed separately.

In `--json` the first section is `plans`, and `new_value` in each of its `changes` is the value to write in the tenant's file.

**`--min-delta-pct` means different things for the two kinds of key**: for a `>` alert it compares the threshold itself, for a `<` alert the share that misses the target. For a floor of 0.95, 25% moves the threshold by only about 1.3%.

**Example**

```bash
da-tools threshold-govern --config-dir conf.d/ --prometheus http://prometheus:9090 --lookback 14d
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The report is complete, whether or not it lists any threshold |
| `2` | Bad argument, a problem in the conf.d (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), or a key that could not be read |

---

#### explain-route

Shows where one tenant's notifications end up and which layer each setting comes from. Useful when a notification did not arrive where you expected.

```bash
da-tools explain-route --config-dir <conf.d> [--tenant <name>] [options]
da-tools explain-route --config-dir <conf.d> --tenant <name> --trace [--alertname <name>] [--severity <level>] [--label <key=value>]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--tenant <NAME>` | Only this tenant, repeatable | `all` |
| `--show-profile-expansion` | List each routing profile and the tenants that use it instead | — |
| `--trace` | Trace which receiver one alert reaches. Needs `--tenant`, and amtool on PATH | — |
| `--alertname <NAME>` | Name of the alert to trace (only with `--trace`) | `GenericAlert` |
| `--severity <LEVEL>` | Severity of the alert to trace (only with `--trace`) | `warning` |
| `--label <KEY=VALUE>` | Another label of the alert to trace, repeatable (only with `--trace`) | — |
| `--base-config <PATH>` | Trace on top of your own Alertmanager config, whose routes are kept (only with `--trace`) | a minimal built-in config |
| `--json` | Print JSON | — |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |

<!-- DATOOLS_ARGS_END -->

**Two views**

- **The merged result** (default): lists the platform defaults, the routing profile and the tenant's own `_routing` in order, then the merged result and the sub-routes actually generated. A sub-route that was not generated comes with the reason. The platform-enforced route (`_routing_enforced`) sends an extra copy and does not replace the tenant's receiver, so it is listed but not merged in.
- **Tracing one alert** (`--trace`): `amtool` decides which receiver the alert reaches.

**When tracing**

- If a sub-route matches a label other than `alertname`, `severity` or `tenant`, pass it with `--label`, for example `--label metric_group=...`; otherwise the trace does not reach that sub-route.
- The inhibit rules in effect are listed, but whether the alert would be inhibited is not decided, because that depends on which other alerts are firing at the time.
- If your deployment has a policy file, add `--policy`; otherwise a receiver it refuses still looks usable here.

**Examples**

```bash
# The merged result of one tenant
da-tools explain-route --config-dir conf.d/ --tenant db-a

# Which tenants use each routing profile
da-tools explain-route --config-dir conf.d/ --show-profile-expansion

# Trace one alert whose sub-route matches on metric_group
da-tools explain-route --config-dir conf.d/ --tenant db-a --trace --alertname HighConnectionCount --label metric_group=mysql_connection_usage_percent
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Listed or traced |
| `2` | Bad argument, a tenant that does not exist, a problem in the conf.d (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), a policy file that cannot be used, or no `amtool` with `--trace` |

---

#### explain-keys

Lists every key of a tenant: which file it comes from and whether any component uses it. Useful when you suspect a setting has no effect; the result can also be saved and compared in your own CI.

```bash
da-tools explain-keys --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--tenant <NAME>` | Only this tenant, repeatable | `all` |
| `--at <TIME>` | Judge whether an `expires:` has passed at this time, in RFC 3339 | `now` |
| `--assert <FILE>` | Compare with this expected result, in the `--json` format; exit 1 on a difference | — |
| `--json` | Print JSON | — |
| `--da-guard-binary <PATH>` | Path to the da-guard binary | `$DA_GUARD_BINARY`, then `$PATH` |
| `--timeout <SECONDS>` | Seconds each da-guard run may take | `600` |

<!-- DATOOLS_ARGS_END -->

**Output columns**

| Column | Description |
|--------|-------------|
| `key` | The setting's key |
| `source` | The file the value is written in; `—` means the built-in default |
| `read_by` | The components that use it |
| `verdict` | `read` means a component uses it, `unread` means none does, so the setting has no effect |
| `severity` | How serious the problem is |
| `disable` | When the value is `disable`, what it actually turns off |

`Findings` after the tables is the list of problems. The same problem from the same file is listed once, with the tenants it affects. `--json` has the same format as `da-guard key-verdict`; run `da-guard key-verdict -h` for every field.

The verdict covers a whole day: a key used at any time of day counts as used. For the values served at one moment, use [`da-guard served-values --at`](#guard).

**Comparing in CI**

1. Save an expected result with `--json`.
2. Remove the tenants and fields you do not want compared. Only the fields written in the file are compared for each key, but a tenant you keep must list all of its keys.
3. Run `--assert <file>` in CI. If the expected result holds a setting that expires, fix the time with `--at`.

**Examples**

```bash
da-tools explain-keys --config-dir conf.d/ --tenant db-a

# Save an expected result, then compare in CI
da-tools explain-keys --config-dir conf.d/ --tenant db-a --json > expected.json
da-tools explain-keys --config-dir conf.d/ --assert expected.json
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Listed; with `--assert`, the result matches |
| `1` | The result differs from the `--assert` file; the differences are on stderr |
| `2` | Bad argument, a tenant that does not exist, a problem in the conf.d (see the [shared refusal](#when-confd-has-a-file-that-cannot-be-read)), an expected file that cannot be used, or no da-guard |

---

### GitOps — Generate the merged Alertmanager config, snapshot and compare

#### generate-routes

Reads each tenant's notification settings in a conf.d, merges them with your own Alertmanager config, and produces a complete `alertmanager.yml`. For how tenants write their notifications, see [Notification routing and receivers](integration/notification-routing.en.md); for the whole process, see [Connect your own Alertmanager](integration/byo-alertmanager-integration.en.md).

```bash
da-tools generate-routes --config-dir <conf.d> --validate|--output-alertmanager|--output-configmap|--apply [options]
```

**Pick one mode first (exactly one)**

| What it does | Mode | Where your config comes from |
|--------------|------|------------------------------|
| Only checks the conf.d. Run it in CI, together with `--strict` | `--validate` | Your config is not read; a built-in template is used |
| Produces `alertmanager.yml` | `--output-alertmanager` | `--base-config` |
| Produces a Kubernetes ConfigMap, for deploying through Git | `--output-configmap` | `--base-config` |
| Changes the ConfigMap in the cluster and reloads Alertmanager | `--apply` | `alertmanager.base.yml` in the ConfigMap |

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `-o, --output <FILE>` | File to write, replaced whole. Only with `--output-alertmanager` and `--output-configmap` | `stdout` |
| `--dry-run` | Print the result without writing a file. Only with `--output-alertmanager` and `--output-configmap` | — |
| `--validate` | Mode: only check the conf.d, produce nothing | — |
| `--strict` | Also fail (exit 1) on warnings such as a domain policy violation or alerts that notify nobody. Always use it in CI; plain-text credentials are refused by `--validate` only | — |
| `--apply` | Mode: update the ConfigMap in the cluster and reload Alertmanager | — |
| `--output-configmap` | Mode: produce a Kubernetes ConfigMap | — |
| `--output-alertmanager` | Mode: produce an `alertmanager.yml` | — |
| `--base-config <FILE>` | Your own Alertmanager config, never an output of this tool. Only with `--output-alertmanager` and `--output-configmap` | a built-in template |
| `--namespace <NAME>` | Namespace of the ConfigMap. Only with `--output-configmap` and `--apply` | `monitoring` |
| `--configmap <NAME>` | Name of the ConfigMap. Only with `--output-configmap` and `--apply` | `alertmanager-config` |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |
| `--secret-mount-root <PATH>` | Directory where the Alertmanager container mounts Secrets; a receiver's secretRef becomes a file path under it | `/etc/alertmanager/secrets` |
| `--secret-mounts-out <PATH>` | Also list the Secrets the product reads, as JSON with names only. Only with `--output-alertmanager` and `--output-configmap` | not written |
| `--yes` | Skip the confirmation. Only with `--apply` | — |
| `--show-loader-reason` | When Alertmanager's loader refuses the config, print its reason. The reason can quote config values: only for debugging on your own machine, never where others see the output, such as CI | — |
| `--findings-json <PATH>` | Also write the problems printed as JSON | not written |

<!-- DATOOLS_ARGS_END -->

Options such as `-o`, `--dry-run`, `--base-config`, `--namespace` and `--yes` are read by some modes only. In another mode they end the run with `2`; they are never silently ignored.

**How the merge works**

- `--base-config` is the **source**, and you maintain it; the output is a **product**. To change something, change the source or the conf.d and run again. Do not edit the product or use it as a source (it is refused).
- The route order is: platform routes → your routes → tenant routes. If one of your routes catches a tenant alert without `continue: true`, the tenant does not get it.
- You may define platform receivers such as `watchdog-heartbeat` and `custom-alerts-firehose` in the source; your definition is used. Receiver names that start with `tenant-` or `platform-enforced` are reserved for the tool.
- The tool adds the inhibit rules for "when critical fires, do not send the warning of the same thing", and the three for tenant silent mode. Do not write your own copy. A general rule for your own alerts needs `alert_source=""` on its target; see [ADR-103](adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md#severity-dedup).
- When a receiver of the platform-enforced notifications (`_routing_enforced`) uses `{{tenant}}`, your routes and the tenant routes are nested one level deeper and the identity of alert groups changes. Alerts that are firing are notified once more on the first load.

**How `--apply` writes**

- It changes only the keys `alertmanager.yml` and `alertmanager.base.yml`; everything else stays.
- On the first run it takes the existing `alertmanager.yml` as the source. If that is already a product, it refuses: put your own config in `alertmanager.base.yml` first.
- It refuses when Argo CD, Flux, Helm or the like manage those two keys. Change the source they read instead.
- With no tenant in the conf.d it applies nothing, so a wrong `--config-dir` does not wipe your routes.
- When the reload fails it ends with `2`, but the ConfigMap **has already changed**.

**What gets refused**

| Problem | Which modes refuse |
|---------|--------------------|
| An unreadable file, an invalid or duplicate tenant ID, a field of the wrong type (such as `send_resolved: "yes"`), a `*_file` field in routing, a malformed domain policy | All. Nothing is produced |
| Alertmanager's own config loader refuses the result | All |
| A routing key the tool does not read or a misspelled one, a malformed duration, a wrong receiver, a credential in plain text | `--validate` only |
| A domain policy violation, a heartbeat receiver left unconnected in your config, a custom alert that should page but has no route, an inhibit rule of yours that takes any alert as its source without limiting its target | Only with `--strict` |

⛔ In the other modes the third row only prints `WARN` or `ERROR` and the output is usually still produced: a tenant with a wrong receiver is skipped, and a plain-text credential is copied into the product. Only when nothing is left after skipping does it exit `1`. Always run `--validate --strict` before you produce anything.

**Common `WARN` lines**

| Text | Meaning and fix |
|------|-----------------|
| `the root route's receiver … has no integration` | Alerts no route picks up notify nobody. Give the top-level receiver a way to notify |
| `'watchdog-heartbeat' receiver has no integration` | Nobody would know if monitoring itself went down, see [Set up the external heartbeat](integration/alerting-plane-self-liveness.en.md#1-set-up-the-external-heartbeat) |
| `page-mode custom alert(s) … get no delivery route` | The tenant has custom alerts but no `_routing`, so they are not delivered |
| `… is ignored`, `is not read …` | It has no effect; usually a wrong place or a misspelling |
| `its source takes any alert`, `its source names an alert` | Your inhibit rule may let a tenant's alert mute the notifications of the platform or of other tenants. Add the line the message names |
| a matcher on `alert_source` | Your config still has the old `alert_source=""`, which no longer matches tenant alerts. For the fix, see [Receive the platform's other alerts](integration/alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts) |

**Results for programs**: `--findings-json` writes the problems this run printed as JSON, however the run ends. Each has `kind` (a fixed code), `severity`, `blocks` (`always`, `strict`, `validate` or `never`: when it stops the run), `tenant`, `file`, `field` and `message`.

**Examples**

```bash
# CI: check the whole conf.d
da-tools generate-routes --config-dir conf.d --validate --strict

# Preview first, then produce
da-tools generate-routes --config-dir conf.d --output-alertmanager --base-config alertmanager.base.yml --dry-run
da-tools generate-routes --config-dir conf.d --output-alertmanager --base-config alertmanager.base.yml -o alertmanager.yml
```

Apply the ConfigMap with `kubectl apply --server-side`; with a large config, a plain `kubectl apply` goes over the size limit for annotations.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Success |
| `1` | The config has a problem, see the table above. Nothing was written or applied |
| `2` | It could not run: no mode given, an option in a mode that does not read it, an unusable `--policy` or `--base-config`, no da-guard or da-read, an output that cannot be written, or a failed cluster operation. Two config problems also give `2`: `_routing_enforced` in a subdirectory, and one routing profile name defined in two files |

---

#### config-history

Takes snapshots of a conf.d and shows what changed between two of them, without Git. Snapshots go in `.da-history/`, **next to** the conf.d.

```bash
da-tools config-history --config-dir <conf.d> snapshot|log|show|diff
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root; goes before the subcommand | required |

**Options: `snapshot`**

| Option | Description | Default |
|------|------|--------|
| `-m, --message <TEXT>` | A note for this snapshot | — |

**Options: `log`**

| Option | Description | Default |
|------|------|--------|
| `--limit <N>` | List only the last N | `all` |

**Arguments: `show`**

| Parameter | Description |
|------|------|
| `<id>` | Snapshot number, see log |

**Arguments: `diff`**

| Parameter | Description |
|------|------|
| `<id_a>` | The older snapshot number |
| `<id_b>` | The newer snapshot number |

<!-- DATOOLS_ARGS_END -->

**Behavior**

- A snapshot covers every config file in the conf.d, subdirectories included. If nothing changed, no snapshot is created.
- `log`, `show` and `diff` read only `.da-history/`, so the history outlives a deleted conf.d.
- The history belongs to the parent directory, whatever the conf.d is called. A mistyped `--config-dir` that names a missing sibling reads the same history, and stderr says so with `WARN:`.
- `.da-history/` holds full copies of your config files. Decide whether it belongs in `.gitignore`.

**Examples**

```bash
da-tools config-history --config-dir conf.d/ snapshot -m "Tune MariaDB thresholds"
da-tools config-history --config-dir conf.d/ log --limit 5
da-tools config-history --config-dir conf.d/ diff 1 2
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Done, including "no change, no snapshot" |
| `2` | Bad arguments, no such snapshot, an unusable directory, no da-guard, or a conf.d file that cannot be read ([each one named](#when-confd-has-a-file-that-cannot-be-read)). Nothing is written |

When the message says `.da-history/snap-<id>/` holds files `left by a snapshot that did not finish`, an earlier snapshot failed halfway: move that directory away and run again. Any other message that names this path (not a directory, cannot be listed) is a different problem; look at what is there first and do not simply delete it.

---

#### gitops-check

Checks that a local conf.d is usable: the root has a `_defaults.yaml` and every file can be read. It also counts the tenant files and thresholds. Read-only; it does not contact a cluster.

```bash
da-tools gitops-check local --dir <conf.d> [--json]
```

<!-- DATOOLS_ARGS_START -->

**Options: `local`**

| Option | Description | Default |
|------|------|--------|
| `--dir <DIR>` | The conf.d root | required |
| `--json` | Print the result as JSON | — |

<!-- DATOOLS_ARGS_END -->

It looks at structure only. For wrong values or misspelled keys, use [`validate-config`](#validate-config).

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Passed |
| `1` | The root has no `_defaults.yaml` |
| `2` | No verdict: bad arguments, an unusable directory, no da-guard, or a conf.d file that cannot be read ([each one named](#when-confd-has-a-file-that-cannot-be-read)). stdout is empty; the reason is on stderr |

---

#### state-reconcile

Tidies the `.da/` directory: checks the `schema_version` of `.da/state/*.json`, then rebuilds `.da/manifest.json` from those files.

```bash
da-tools state-reconcile [--dry-run [--ci]] [--json]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--state-dir <DIR>` | Directory of the state files, one per cluster | `.da/state` |
| `--manifest-path <FILE>` | The manifest file to rebuild | `.da/manifest.json` |
| `--dry-run` | List what would change, without writing | — |
| `--ci` | With `--dry-run`: exit 1 when a change is needed. On its own it still writes | — |
| `--json` | Print the result as JSON | — |

<!-- DATOOLS_ARGS_END -->

- Use `--ci` together with `--dry-run`. `--ci` on its own still writes.
- When `--state-dir` is not given and `.da/state` does not exist, it counts as having no state files: an empty manifest is written, with a warning.

**Examples**

```bash
# See what would change
da-tools state-reconcile --dry-run

# CI: fail when a change is needed
da-tools state-reconcile --dry-run --ci
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Already consistent, or updated |
| `1` | A state file is not valid JSON, lacks `schema_version` or has a version that cannot be upgraded; or `--dry-run --ci` found a change to make |
| `2` | Bad arguments, a directory or file that cannot be read, or an existing manifest that makes no sense. Nothing is written |

---

#### generator-service

The service that runs next to tenant-api. Before each conf.d write, tenant-api asks it: with this write applied, does the whole conf.d still produce valid alert routes? The tenant-api chart deploys it for you, so **you normally never run it yourself**. This section is for tuning its resources and reading its status and metrics.

```bash
da-tools generator-service --socket <path> --repo <git repo> --config-subdir conf.d --work-dir <dir> [--policy <FILE>]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--socket <FILE>` | Unix socket to listen on; an old socket there is replaced | required |
| `--repo <DIR>` | Root of the git repository; read-only is enough | required |
| `--config-subdir <PATH>` | Relative path of the conf.d in the repository; . is the root | required |
| `--work-dir <DIR>` | Scratch directory; must be private, created if missing | required |
| `--policy <FILE>` | Deployment policy file, read again for every judgement | — |
| `--git <PATH>` | The git executable | `git` |
| `--da-guard-binary <PATH>` | The da-guard executable | `$DA_GUARD_BINARY`, else da-guard on PATH |
| `--max-judgement-seconds <SECONDS>` | Time limit of one request, queue included | `20.0` |
| `--deadline-reserve-seconds <SECONDS>` | Time left to the caller out of its own deadline | `5.0` |
| `--memory-limit-bytes <BYTES>` | Memory limit of each judgement process | `201326592` |
| `--cache-max-bytes <BYTES>` | Parse cache kept for content outside the latest tree | `33554432` |
| `--max-queue <N>` | Requests that may queue; more are answered busy | `32` |
| `--max-body-bytes <BYTES>` | Largest request body; a larger one gets 413 | `4194304` |
| `--read-timeout-seconds <SECONDS>` | Time limit to receive the request header, and again for the body | `10.0` |
| `--max-result-bytes <BYTES>` | Largest result of one judgement, 1024 to 16777216 | `16777216` |
| `--max-cache-transfer-bytes <BYTES>` | Parse cache one judgement may add | `67108864` |
| `--max-connections <N>` | Connections served at once; more are answered busy | `40` |
| `--max-inflight-body-bytes <BYTES>` | Total body size being read or queued; not below `--max-body-bytes` | `4194304` |
| `--max-writes <N>` | Writes in one request; more get 400 | `10000` |
| `--warm-ref <REF>` | Commit read into the cache at start; an empty value skips it | `HEAD` |
| `--warm-seconds <SECONDS>` | Time limit of one read into the cache | `300.0` |
| `--self-check-seconds <SECONDS>` | Wait before the next try after a failed self-check | `30.0` |
| `--self-check-timeout-seconds <SECONDS>` | Time limit of each program in a self-check | `60.0` |

<!-- DATOOLS_ARGS_END -->

**How it works**

- It listens on a Unix socket only, with no network port. The connecting process must run as the same user (uid).
- Config files are read from git objects, not the working tree, so a read-only mount of `--repo` is enough.
- One write is judged at a time and the rest queue; time in the queue counts toward the deadline. Each judgement runs in its own process under a memory limit.
- Parsed files are cached, so unchanged files are not parsed again; each judgement still reads and writes out the whole tree, which takes longer the more tenants there are. At start it reads the tree of `--warm-ref` once.
- `--work-dir` must be private: only the running user has access, and it is not a symlink. Its `jobs/` is emptied at start.

For what an API user sees when a write is refused, see [Tenant API: when you get an error](api/tenant-api-hardening.en.md#when-you-get-an-error).

**Endpoints**

| Endpoint | Purpose |
|----------|---------|
| `POST /v1/validate` | tenant-api sends a write; the answer is `pass`, `findings` (the config has problems) or `rejected` (this write could not be judged; `reason` says why). 503 when the service itself cannot judge |
| `GET /v1/status` | Whether it is ready (`ready`), whether the policy file is usable, program versions, and the latest self-check |
| `GET /metrics` | Prometheus metrics |

**When it is not ready**

At start, and after a tool failure, the service runs a self-check: git must be able to read `--repo`, then da-guard, da-read and da-crdecode each run their built-in check. It is ready only once all of them pass; otherwise it tries again every `--self-check-seconds`.

In `self_check` of `/v1/status`, a `failures` entry's `reason` is `not_found`, `not_executable`, `exec_failed`, `timed_out`, `signalled`, `unexpected_exit`, `bad_output`, `failed`, `internal_error` or `repo_unreadable` (git cannot read `--repo`), and the stderr of the program or git goes only to the container log.

**Supported size**

The chart's default resources and deadline are supported for a conf.d of **2500 tenants**. For a larger tree, raise the chart's `generator.resources`. The chart works out a judgement's memory limit (`--memory-limit-bytes`) from the container memory, so it grows too: 128Mi goes to the resident process and the limit is half of the rest, e.g. 448Mi for 1Gi. Without the chart, raise both yourself.

| Alert | Meaning | What to do |
|-------|---------|------------|
| `GeneratorTreeNearSupportedSize` | The tenant count is over 80% of the supported size | Raise `generator.resources` as above before you pass it |
| `GeneratorJudgementNearDeadline` | The latest judgement used over half of its time | Give it more CPU; `da_generator_queue_depth` shows whether writes are queueing |
| `GeneratorJudgementMemoryNearLimit` | A judgement's memory is close to the limit | Raise the memory in `generator.resources` as above |

**Other useful metrics**

| Metric | Content |
|--------|---------|
| `da_generator_judgements_total`, `da_generator_rejections_total` | Counts per result and per reason for rejection |
| `da_generator_key_verdicts_total` | Whether the check of the keys was completed; when it was not, tenant-api refuses the write |
| `da_generator_self_checks_total` | Self-check rounds passed and failed |
| `da_generator_cache_base_coverage_ratio` | How much of the latest tree is already cached |

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Ended normally on SIGTERM or SIGINT |
| `2` | Could not start; the reason is on stderr. Common ones: `--repo` is not the root of a git repository, `--config-subdir` names a file, `--work-dir` is not private, `--socket` names an existing file of another kind, or limits that contradict each other |

---

#### compile-custom-alerts

Compiles the `_custom_alerts` that tenants write in a conf.d into one Prometheus rule pack. For how to write them, see [Custom alerts](design/custom-alerts.en.md).

⚠️ You do not need it when you deploy with ConfigMaps: `da-guard confd-split --custom-alert-rules configmap` produces the rules along with the config, see [GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init).

```bash
da-tools compile-custom-alerts --config-dir <conf.d> --out <FILE> [--check]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--check` | Write nothing; check that the rule pack at `--out` is up to date with the conf.d, exit 1 when it is not | — |
| `--config-dir <DIR>` | The conf.d to compile. Required when run from the image; in the repo it defaults to the conf.d shipped there | — |
| `--out <FILE>` | The rule pack file to write, or to compare with under `--check`. Required when run from the image; in the repo it defaults to the one shipped there | — |
| `--allow-empty` | Allow a pack without rules to replace one that has some; only for removing the last alert on purpose | — |

<!-- DATOOLS_ARGS_END -->

**How to use it**

1. Compile `rule-pack-custom-alerts.yaml`.
2. Give it to Prometheus like any other rule pack: put it in the directory `operator-generate --rule-packs-dir` reads, or in your rule pack ConfigMap.
3. Compile again after every change to `_custom_alerts`. Run `--check` in CI to catch a forgotten compile.

**Keep in mind**

- `--check` compares byte for byte. Keep yamlfmt, prettier and the like away from this file.
- An entry the exporter does not serve gets no rule; it is named on stderr and the exit code does not change. To make such an entry fail, use [`validate-config`](#validate-config).
- If writing would remove the existing rules of an entry this version does not understand, the tool refuses and lists them. The rule pack was most likely compiled by a newer da-tools; use that one.

**Examples**

```bash
# Write the rule pack
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

# CI: is the rule pack up to date with the conf.d?
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml --check
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Written; or `--check` found them in step |
| `1` | `--check` found a difference; or the write was refused because it would drop rules by mistake or empty the rule pack |
| `2` | Bad arguments, an unusable path, no da-guard, or a conf.d that cannot be read as a whole |

---

#### tenant-verify

Prints `merged_hash`, the hash of a tenant's effective config. Its main use is after you [roll back a batch of config changes](integration/upgrade-and-rollback.en.md#roll-back-a-batch-of-config-changes), to confirm that the tenant is really back to its earlier state.

```bash
da-tools tenant-verify <tenant-id>|--all --conf-d <conf.d> [--expect-merged-hash <H>] [--json]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `[<tenant_id>]` | Tenant ID. Required without `--all` |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--all` | List every tenant in the conf.d | — |
| `--conf-d <DIR>` | The conf.d root | `conf.d` |
| `--expect-merged-hash <HASH>` | The `merged_hash` to expect; exit 1 when it differs. Not with `--all` | — |
| `--json` | Print the result as JSON | — |

<!-- DATOOLS_ARGS_END -->

**Examples**

```bash
# Before the change: keep every tenant's hash
da-tools tenant-verify --all --conf-d conf.d/ --json > pre-base.json

# After rolling back: compare one tenant
da-tools tenant-verify db-a --conf-d conf.d/ --expect-merged-hash 0123456789abcdef
```

**Keep in mind**

- After a da-tools upgrade, the same config can have a different `merged_hash`. Compare before and after with the same version; after an upgrade, take a new snapshot before you change the config.
- No hash is computed for a tenant that is written in two files; the output lists the files. The exporter refuses the whole conf.d in that state, so the other tenants have no `merged_hash` either. Keep it in one file and run again.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | The tenant exists and, with `--expect-merged-hash`, matches |
| `1` | Verification failed: the hash differs, the tenant does not exist, or it is declared twice |
| `2` | **Nothing was verified**: bad arguments, an unusable directory, no da-guard, or a conf.d file that cannot be read ([each one named](#when-confd-has-a-file-that-cannot-be-read)). Fix it and run again; do not decide on a rollback from this |

---

### Migrate — ConfigMap to Operator CRDs, edge/central split

#### rule-pack-diff

Compares two versions of a rule pack and points out the changes that stop existing silences from working. Use it before upgrading a rule pack.

```bash
da-tools rule-pack-diff --from <OLD_FILE> --to <NEW_FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--from <FILE>` | The old rule pack | required |
| `--to <FILE>` | The new rule pack | required |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when a change breaks silences | — |

<!-- DATOOLS_ARGS_END -->

| Change | Does it break silences? |
|---|---|
| An alert removed or renamed | Yes |
| A label added or removed, or a label value changed (such as `severity: warning` to `critical`) | Yes |
| An alert turned into a recording rule, or the other way round | Yes |
| The expression, annotations, `for:` and other fields | No, listed for information only |

```bash
git show <OLD_TAG>:rule-packs/rule-pack-mariadb.yaml > old.yaml
da-tools rule-pack-diff --from old.yaml --to rule-packs/rule-pack-mariadb.yaml
```

| Code | Description |
|---|---|
| `0` | Compared; without `--ci`, also 0 when a change breaks silences |
| `1` | `--ci` was given and a change breaks silences |
| `2` | Wrong argument, or a file cannot be read or is not a valid rule file |

---

#### silencer-drift-check

After a rule pack upgrade, finds silences that no longer match any alert. Such a silence reports no error, but the alert it used to silence notifies again.

It does not connect to Alertmanager; export the silences to a file first.

```bash
da-tools silencer-drift-check --silences-file <FILE> --rule-pack-dir <DIR> [options]
da-tools silencer-drift-check --silences-file <FILE> --rule-source <PATH> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--silences-file <FILE>` | The silences amtool exported, as JSON | required |
| `--rule-source <PATH>` | Your own rule file, or a directory of them (with its subdirectories) | — |
| `--rule-pack-dir <DIR>` | The platform's rule pack directory | — |
| `--exclude <GLOB>` | With `--rule-source`, skip matching files; a pattern with / is matched against the relative path, otherwise the file name; repeatable | — |
| `--include-inactive` | Also check silences that have expired or not started | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when a silence matches nothing | — |

<!-- DATOOLS_ARGS_END -->

Give either `--rule-pack-dir` or `--rule-source`:

- For the platform's rule pack directory use `--rule-pack-dir`, which accepts `rule-pack-*.yaml` and `rule-pack-*.yml` only.
- For your own rule file or directory use `--rule-source`. It also reads rules held in a ConfigMap or a `PrometheusRule`. YAML that is not rules makes it exit `2`; leave such files out with `--exclude`.

```bash
amtool silence query -o json --alertmanager.url=http://localhost:9093 > silences.json
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/
```

The report also lists how many rules each silence matches, largest first. A number far larger than you expect usually means the matchers are too broad and other alerts are being silenced. It counts rules, not alerts firing now.

⛔ Do not use `--ci` in CI on silences exported from a live system. The `tenant` label in the rule packs is filled in only at query time, so a silence for one tenant (such as `tenant="shop"`) is wrongly reported as matching nothing.

| Code | Description |
|---|---|
| `0` | Checked; without `--ci`, also 0 when a silence matches nothing |
| `1` | `--ci` was given and a silence matches nothing or is malformed |
| `2` | Wrong argument, or the silences file or a rule file cannot be read |

---

#### operator-generate

Turns the rule packs into `PrometheusRule` and `ServiceMonitor` objects for Prometheus Operator. For the whole setup see [Prometheus Operator integration](integration/prometheus-operator-integration.en.md).

```bash
da-tools operator-generate [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule pack directory | `rule-packs` |
| `--output-dir <DIR>` | Write the result into this directory; without it, print to stdout | — |
| `--namespace <NS>` | Namespace written into the generated objects | `monitoring` |
| `--gitops` | Sort keys and leave out timestamps, so every run gives the same output | — |
| `--dry-run` | Print to stdout and write no file | — |
| `--json` | Print JSON | — |
| `--components {all\|rules\|servicemonitor}` | Which kind to generate; all is both | `all` |
| `--kustomize` | Also generate `kustomization.yaml` | — |
| `--selector-label <KEY=VALUE>` | Label added to the generated objects so that Prometheus selects them; repeatable | `release=kube-prometheus-stack` |

<!-- DATOOLS_ARGS_END -->

- The rule pack directory may hold only rule packs (`rule-pack-*.yaml` and `rule-pack-*.yml`) and their index files; any other YAML makes it exit `2`.
- Prometheus must be able to select the generated objects. If your Helm release is not called `kube-prometheus-stack`, add `--selector-label release=<name>`.
- Rules in the platform's self-monitoring pack that an Operator setup does not need are left out and listed on stderr.
- This command does not generate alert routing. Generate it with [`generate-routes`](#generate-routes), as described in [Set up the alert routes](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes).

```bash
# Write files
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir deploy/rules --gitops

# Apply directly
da-tools operator-generate --rule-packs-dir rule-packs/ | kubectl apply -f -
```

| Code | Description |
|---|---|
| `0` | Generated |
| `2` | Wrong argument, the rule pack directory cannot be used, or the output directory cannot be written |

---

#### operator-check

Checks whether the platform's rules, scrape configuration and Secret mounts are in place in a Prometheus Operator cluster.

```bash
da-tools operator-check [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--namespace <NS>` | Namespace to check | `monitoring` |
| `--rule-packs-dir <DIR>` | Rule pack directory, to compare the count; not compared when the default directory does not exist | `rule-packs` |
| `--prometheus <URL>` | Prometheus address; scrape targets are checked only when it is given | — |
| `--secret-mounts <FILE>` | The list generate-routes `--secret-mounts-out` wrote; Secret mounts are checked only when it is given | — |
| `--alertmanager <NAME>` | Check this Alertmanager only; needs `--secret-mounts` | all of them |
| `--kubeconfig <FILE>` | The kubeconfig file | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when something failed | — |

<!-- DATOOLS_ARGS_END -->

| Check | What a failure or warning means |
|---|---|
| Operator | Prometheus Operator is not installed in the cluster |
| `PrometheusRule` | The cluster holds fewer than there are rule packs, or none |
| `ServiceMonitor` | There is none |
| `AlertmanagerConfig` | Objects generated by an older version are still there and come before your routes; [remove them](integration/prometheus-operator-integration.en.md#remove-alertmanagerconfig-objects-left-by-an-older-version) |
| Secret mounts | Alertmanager does not mount a Secret a receiver uses, so those notifications cannot be sent. Checked only with `--secret-mounts` |
| Scrape targets | An exporter cannot be scraped. Checked only with `--prometheus` |

```bash
da-tools operator-check --namespace monitoring --prometheus http://localhost:9090
```

The identity it runs as must be able to read the CRD list and the objects above in `--namespace`. It does not read what is inside a Secret, so it cannot tell that a key is missing from one.

| Code | Description |
|---|---|
| `0` | Checked; without `--ci`, also 0 when something failed |
| `1` | `--ci` was given and something failed |
| `2` | Wrong argument, the cluster is unreachable or permission is missing, or the Prometheus targets cannot be read |

---

#### runtime-audit

Compares the rule packs with the rules Prometheus has actually loaded, and finds rules that are not loaded or fail to run. It only reads and changes nothing.

```bash
da-tools runtime-audit --prometheus <URL> [options]
da-tools runtime-audit --runtime-json <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule pack directory | `rule-packs` |
| `--prometheus <URL>` | Prometheus address | — |
| `--runtime-json <FILE>` | Read a saved `/api/v1/rules` response instead of connecting | — |
| `--strict-orphan` | Count ORPHAN as a difference too; needs `--ci` | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when there is a difference | — |

<!-- DATOOLS_ARGS_END -->

| Result | Meaning | Common cause |
|---|---|---|
| `MISSING` | In the rule packs, not loaded by Prometheus | A failed reload, or a ConfigMap not updated yet or deleted |
| `UNHEALTHY` | Loaded, but fails to run | See `lastError` in the message |
| `ORPHAN` | Still loaded by Prometheus, no longer in the rule packs | An old rule was not removed |

- `ORPHAN` looks only at groups that are in the rule packs, so your own other rules are not listed.
- If you deploy only some of the rule packs, the others are reported as `MISSING`. Point `--rule-packs-dir` at a directory holding only the ones you deploy.
- If you deploy with `operator-generate`, the platform rules it leaves out are also reported as `MISSING`. That is expected.

```bash
da-tools runtime-audit --prometheus http://localhost:9090
```

| Code | Description |
|---|---|
| `0` | No difference, or `--ci` was not given |
| `1` | `--ci` was given and there is a `MISSING` or `UNHEALTHY`; with `--strict-orphan`, an `ORPHAN` too |
| `2` | Wrong argument, a rule pack cannot be read, or the rules cannot be read from Prometheus |

---

#### migrate-to-operator

Turns rules held in ConfigMaps into `PrometheusRule` objects and adds a migration checklist. For the platform's own rule packs use [`operator-generate`](#operator-generate); this command is for rules you wrote yourself.

```bash
da-tools migrate-to-operator --source-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--source-dir <DIR>` | Directory holding the ConfigMaps or rule files | required |
| `--output-dir <DIR>` | Write the result and the checklist into this directory; without it, print to stdout | — |
| `--namespace <NS>` | Namespace written into the generated objects | `monitoring` |
| `--dry-run` | Print to stdout and write no file | — |
| `--checklist-only` | Print the checklist only and write no file | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

- It reads only the YAML files at the top level of `--source-dir`: ConfigMaps, the output of `kubectl get cm -o yaml`, or plain rule files.
- One ConfigMap gives one `PrometheusRule`, named `da-rule-pack-<source name>`.
- Objects that already are a `PrometheusRule` are not converted, only listed in the checklist.
- It does not generate alert routing. For all the steps, and for going back, see [Move over from ConfigMap mode](integration/prometheus-operator-integration.en.md#move-over-from-configmap-mode).

```bash
# Look at the result first
da-tools migrate-to-operator --source-dir configmaps/

# Write files
da-tools migrate-to-operator --source-dir configmaps/ --output-dir ./migration-output
```

| Code | Description |
|---|---|
| `0` | Converted |
| `2` | Something is wrong; the message says what. If a write fails partway, earlier files may already be there |

It exits `2` when:

- The source directory cannot be used, holds no YAML, or holds a file that is neither rules nor a Kubernetes object.
- Two sources would give objects of the same name, or a name breaks the Kubernetes rules.
- Two files in one ConfigMap have a group of the same name. Rename one of them first.
- The output directory holds a `da-rule-pack-*.yaml` left by an earlier run that this run would not write. Move it away first.

---

#### migrate-credentials

Finds notification credentials written out in conf.d, changes the tenants' ones into Secret references, and lists the credentials to replace. For the steps see [Replace credentials already written in plain text](integration/notification-routing.en.md#replace-credentials-already-written-in-plain-text); for which fields count, see [Which fields need a Secret](integration/notification-routing.en.md#which-fields-need-a-secret).

```bash
da-tools migrate-credentials --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The root of conf.d | required |
| `--write` | Rewrite conf.d and write the Secret files; needs `--manifests-out` | — |
| `--manifests-out <DIR>` | Directory for the Secret files, which must be outside any Git working tree; without `--write` only the path is checked | — |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

Without `--write` it only prints the plan. With `--write` it does two things, and neither of them if any place cannot be changed:

1. Writes one Secret file per tenant, `da-<tenant>.yaml`, into `--manifests-out`. It holds the credentials themselves, so the directory must be outside any Git working tree.
2. Replaces the credentials in conf.d with references to the Secret.

Credential values are written only to the Secret files, never to the screen or the JSON report. To see what changed, use `git diff`.

What the report holds:

| JSON field | Contents | What to do |
|---|---|---|
| `plan` | Places that will be rewritten | Check them, then add `--write` |
| `decisions` | Places the tool does not handle, with the reason, such as credentials in platform files or a URL with a user name and password | Change them yourself |
| `rotate` | Every plain-text credential found, with file, line and tenant | Replace every one |
| `blocked_after_rewrite` | Settings that would still be refused after the rewrite, usually because the policy does not allow the destination | Fix them, then run again |
| `unread`, `unjudged` | Files nothing reads, or receivers written so that they cannot be judged | Fix them, then run again |

⛔ The tool only guarantees that the fields it rewrote are no longer plain text. Comments, other files and the Git history may still hold the same value, so replace every credential listed under `rotate`.

| Code | Description |
|---|---|
| `0` | No plain-text credential was found and every file was read |
| `1` | Something needs your attention. Also 1 after a successful `--write`, because the credentials have not been replaced yet |
| `2` | Wrong argument, a file cannot be read, `--manifests-out` cannot be used, or a write failed. The message says which files were already written |

In a container, mount the `--manifests-out` directory separately. The container cannot see the host's Git, so make sure yourself that the directory is not in any Git working tree:

```bash
mkdir -m 700 -p "$HOME/da-secrets"
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace -v "$HOME/da-secrets:/secrets" \
  ghcr.io/vencil/da-tools:v0.0.0-dev migrate-credentials --config-dir conf.d \
  --manifests-out /secrets --write
```

---

#### rule-pack-split

Splits the rule packs in two: recording rules computed in each edge cluster, and thresholds and alerts judged in the central cluster. For when you need this and how to load the result, see [Multi-cluster integration](integration/federation-integration.en.md#step-4-split-the-kubernetes-pack-onto-the-edges).

```bash
da-tools rule-pack-split [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule pack directory | `rule-packs` |
| `--output-dir <DIR>` | Output directory | `split-output/` |
| `--operator` | Write PrometheusRule objects | — |
| `--namespace <NS>` | With `--operator`, the namespace written into the objects | `monitoring` |
| `--gitops` | Sort keys, so every run gives the same output | — |
| `--dry-run` | Show the result and write no file | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

```bash
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/
```

In the output directory, `edge-rules/` goes to the edge clusters and `central-rules/` to central. The platform's self-monitoring pack is not split; keep it on central as it is.

`NOTE: edge must federate from central` means the edge rules need data that only central has. Set it up as described in [Series the edges pull from central](integration/federation-integration.en.md#series-the-edges-pull-from-central), or those rules give no result.

| Code | Description |
|---|---|
| `0` | Split |
| `1` | Split, but the central rules use series the edge does not produce; they are listed |
| `2` | Wrong argument, the rule pack directory cannot be used, or the output directory cannot be written |

---

### Decommission — Offboard tenants, retire metrics

#### offboard

Remove a tenant: check whether anything else still refers to it, then delete its files from conf.d. For the whole procedure, see [Tenant Lifecycle](integration/tenant-lifecycle.en.md#removal).

```bash
da-tools offboard <tenant> --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<tenant>` | ID of the tenant to remove |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The root of conf.d; the default is this repo's sample, so give your own | `components/threshold-exporter/config/conf.d` |
| `--execute` | Delete for real; without it, only check | — |
| `--state <STATE>` | JSON file printed by `tenant-api state show`; `-` reads stdin | — |
| `--skip-state-check` | Delete even when references in tenant-api cannot be checked | — |

<!-- DATOOLS_ARGS_END -->

- Without `--execute` it only checks and deletes nothing.
- It deletes every file that declares the tenant, including those in subdirectories. Platform files, whose names start with `_`, are not deleted; references in them are only listed.
- There is no backup. Use Git to restore.
- Groups, views and federation settings live in tenant-api, not in conf.d. With `--state`, the report lists the ones that still refer to the tenant and how to remove them; the tool does not remove them for you.

```bash
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
da-tools offboard shop --config-dir conf.d --state state.json
da-tools offboard shop --config-dir conf.d --state state.json --execute
```

| Code | Meaning |
|---|---|
| `0` | The check passed, possibly with warnings; with `--execute`, the tenant is deleted |
| `1` | The check failed: the tenant was not found, or its file also holds other tenants (move those to another file first) |
| `2` | Bad argument, [a conf.d that cannot be read](#when-confd-has-a-file-that-cannot-be-read), an unusable `--state` file, or `--execute` with neither `--state` nor `--skip-state-check` |

---

#### deprecate

Retire a metric: remove its default and every tenant's setting from conf.d, including the `_critical`, `custom_` and labelled forms.

```bash
da-tools deprecate <metric>... --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<metrics>...` | Metrics to retire, one or more, for example `mysql_slave_lag` |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The root of conf.d; the default is this repo's sample, so give your own | `components/threshold-exporter/config/conf.d` |
| `--execute` | Remove for real; without it, only preview | — |
| `--subtree <DIR>` | Handle this subdirectory of `--config-dir` instead, as a relative path, for example team/db | — |

<!-- DATOOLS_ARGS_END -->

- Without `--execute` it only lists what would be removed.
- Rules in the rule packs are left alone. The end of the report lists the ones to remove yourself.
- Only files at the top level of `--config-dir` are handled. If a subdirectory still has the metric, the report prints the `--subtree` command to run next.
- Writing reformats the file: comments stay, but blank lines and indentation may change, and comments inside an `optional_overrides:` list are lost.

```bash
da-tools deprecate mysql_slave_lag --config-dir conf.d
da-tools deprecate mysql_slave_lag --config-dir conf.d --execute
```

| Code | Meaning |
|---|---|
| `0` | Done, or the preview found no problem |
| `1` | Not fully removed; the report lists what is left and why |
| `2` | Bad argument, [a conf.d that cannot be read](#when-confd-has-a-file-that-cannot-be-read), or a failed write. If writing fails partway, the files already changed are listed |

---

#### migrate-builtin-defaults

Remove numbers in conf.d that repeat the platform's built-in thresholds. Such a copy keeps you from receiving later changes to the platform's defaults.

```bash
da-tools migrate-builtin-defaults --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The root of conf.d | required |
| `--apply` | Write for real; without it, only preview | — |
| `--exporter-digest <DIGEST>` | Built-in table digest of an exporter that reads this conf.d, once per cluster; required to write | — |
| `--keep <KEY>` | Keep this metric's values; repeatable | — |

<!-- DATOOLS_ARGS_END -->

It also rewrites the old ways of switching a metric off (a `null` at the root, or a name listed in `optional_overrides:`) to `disable`, because the old ways cannot switch off a built-in threshold.

⛔ Add `--apply` only after every exporter that reads this conf.d has been upgraded. An exporter that has not been upgraded loses the threshold: its alerts stop firing, with no error. For the order and how to get `<DIGEST>`, see [Upgrade order for the built-in thresholds](integration/upgrade-and-rollback.en.md#upgrade-order-for-the-built-in-thresholds).

```bash
da-tools migrate-builtin-defaults --config-dir conf.d
da-tools migrate-builtin-defaults --config-dir conf.d --apply --exporter-digest <DIGEST>
```

A number that equals the built-in value but changes the result when removed (for example, it covers a value from a subdirectory) is listed and kept.

| Code | Meaning |
|---|---|
| `0` | The preview or the write is done |
| `1` | An exporter's digest differs from this version's; nothing was written |
| `2` | Bad argument, a conf.d that cannot be read, a refused write, or something to write without `--exporter-digest` |

---

### Bridge — Integrate an external Alertmanager, federation, notifications

#### test-notification

Send a test notification to the receivers set in conf.d, to confirm that their addresses can be reached.

```bash
da-tools test-notification --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The root of conf.d | required |
| `--tenant <TENANT>` | Test only this tenant; without it, test all | — |
| `--dry-run` | Send nothing; only check the receivers' settings | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when a receiver failed | — |
| `--timeout <SEC>` | Seconds to wait for each receiver; must be above 0 | `10` |
| `--rate-limit <SEC>` | Seconds to wait between tests | `0.5` |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |

<!-- DATOOLS_ARGS_END -->

⚠️ A receiver whose credential is in a Secret cannot be tested and shows as `SKIPPED`, because the tool cannot read the Secret. Slack, Teams, Rocket.Chat and PagerDuty credentials must all be in a Secret, and email is not tested either, so in practice only a webhook with its `url` written out is tested. For other receivers, send a test alert from Alertmanager:

```bash
amtool alert add NotificationTest tenant=shop severity=warning alert_source=tenant \
  --alertmanager.url=http://localhost:9093
```

`--dry-run` sends nothing and only checks that each receiver's settings are usable.

| Status | Meaning |
|---|---|
| `OK`, `DRY_RUN` | Passed |
| `SKIPPED` | Not tested; not counted as a failure |
| `TIMEOUT`, `CONNECTION_REFUSED`, `CONNECTION_ERROR`, `TLS_ERROR` | Could not connect. With a proxy set, it may be the proxy that cannot be reached |
| `AUTH_ERROR`, `HTTP_ERROR` | Connected, but the other side refused or answered with an error |
| `INVALID_URL`, `INVALID_CONFIG` | The receiver's settings are wrong |
| `POLICY_REFUSED` | The domain is not in `allowed_domains` of `--policy` |
| `NOT_RENDERED` | This entry does not appear in the Alertmanager configuration; the detail column gives the reason |

Receivers of platform-enforced notifications are not included.

| Code | Meaning |
|---|---|
| `0` | The test finished; without `--ci`, also when some receivers failed |
| `1` | `--ci` was given and a receiver failed |
| `2` | Bad argument, [a conf.d that cannot be read](#when-confd-has-a-file-that-cannot-be-read), or an unusable `--policy` file |

---

#### byo-check

Check that your own Prometheus and Alertmanager are connected to the platform correctly. For how to connect them, see [Connect Your Own Prometheus](integration/byo-prometheus-integration.en.md) and [Connect Your Own Alertmanager](integration/byo-alertmanager-integration.en.md).

```bash
da-tools byo-check prometheus|alertmanager|all [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `{prometheus\|alertmanager\|all}` | Which one to check; all is both |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager address | `http://localhost:9093` |
| `--json` | Output as JSON (for CI integration) | — |

<!-- DATOOLS_ARGS_END -->

⛔ `⚠` does not fail the overall result, but it can mean that some alerts will not fire. Read each one.

**Prometheus**

| Check | What it means when it does not pass |
|---|---|
| `cluster_identity` | `global.external_labels.da_cluster` is not set. Skipped when pointed at a query layer such as Thanos Querier: check each Prometheus instead |
| `external_labels_tenant` | `external_labels` must not have `tenant` |
| `reserved_series` | A job that scrapes tenant exporters does not block the series names reserved for the platform |
| `step1_tenant_label` | No tenant exporter is scraped, or a target has no `tenant` |
| `step2_threshold_exporter_scrape`, `step2_user_threshold_metrics` | threshold-exporter is not scraped, or there are no thresholds |
| `step3_rule_packs_loaded`, `step3_recording_rules_output` | The rule packs are not loaded, or the recording rules have no result |
| `step3c_mysql_max_connections` | `max_connections` is missing, so the MySQL connection usage alert will not fire |
| `e2e_vector_matching` | Values and thresholds do not pair up |
| `step4_disk_recipe_prereq`, `step5_disk_iops_recipe_prereq` | A tenant with disk alerts has no disk data from its namespaces |
| `step6_infra_tenant_label` | cAdvisor or kubelet metrics carry a `tenant` label, which should be removed |
| `step7_tenant_metadata` | A tenant has no `tenant_metadata_info`, so its Kubernetes alerts will not fire |
| `step8_tenant_namespace` | A tenant has no Pod in a namespace of its own, so its CPU, memory, disk and Pod status alerts will not fire. A namespace not named like the tenant ID has to be declared under `namespace_tenants:`. Ignore it when the workload is outside the cluster. With several clusters, run it once on each edge |

**Alertmanager**

| Check | What it means when it does not pass |
|---|---|
| `alertmanager_ready`, `alertmanager_config` | Cannot connect, or cannot read the configuration |
| `alertmanager_tenant_routes` | There are no tenant routes |
| `alertmanager_inhibit_rules`, `alertmanager_inhibit_semantics` | There are no inhibit rules, or one wrongly mutes an alert that is firing |
| `alertmanager_alerts`, `alertmanager_silences` | Cannot read the current alerts or silences |

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
da-tools byo-check alertmanager --alertmanager http://localhost:9093
```

| Code | Meaning |
|---|---|
| `0` | Nothing failed; there may be warnings |
| `1` | Something failed |
| `2` | Bad argument, Prometheus or Alertmanager cannot be reached, or a query failed |

---

#### federation-check

Check that the edges and the central cluster are connected correctly. For which one to run when, see [Several Clusters](integration/federation-integration.en.md#verify).

```bash
da-tools federation-check edge|central|e2e [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `{edge\|central\|e2e}` | Check an edge, the central cluster, or everything |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus to check; for e2e, the central one | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--edge-urls <URLS>` | Addresses of the edge Prometheus servers, separated by commas; for e2e | — |
| `--edge-rules <DIR>` | The edge-rules directory rule-pack-split wrote; with it, every edge must have loaded those rules; for e2e | — |
| `--json` | Output as JSON (for CI integration) | — |

<!-- DATOOLS_ARGS_END -->

| Target | What is checked |
|---|---|
| `edge` | One edge: the cluster name, the `tenant` label, whether the series names reserved for the platform are blocked, and whether `/federate` works |
| `central` | The central cluster: whether edge data arrives, the thresholds, the recording rule results and the alerting rules |
| `e2e` | Each edge and the central cluster once, then whether each edge pulled the tenant list and whether data pairs up across clusters |

For `e2e`, give the central address in `--prometheus` and the edge addresses in `--edge-urls`.

```bash
da-tools federation-check edge --prometheus http://edge-1:9090
da-tools federation-check e2e --prometheus http://central:9090 --edge-urls http://edge-1:9090,http://edge-2:9090
```

| Code | Meaning |
|---|---|
| `0` | Nothing failed, but there may be warnings. When you automate a cutover, confirm that every item in the JSON is `pass` |
| `1` | Something failed |
| `2` | Bad argument, Prometheus cannot be reached, or a query failed |

---

#### fed-key

Create or rotate the signing key for [tenant federation](integration/tenant-federation.en.md). tenant-api signs tokens with the private key, and the federation gateway verifies them with the public key.

```bash
da-tools fed-key [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rotate` | Rotate: add the new public key to the contents of `--existing-jwks` | — |
| `--existing-jwks <PATH>` | The current public key file (JWKS); required with `--rotate` | — |
| `--jwks-out <PATH>` | Where to write the public key file | `federation-jwks.json` |
| `--namespace <NS>` | Namespace of the Secret; must be the one tenant-api runs in | `tenant-api` |
| `--secret-name <NAME>` | Name of the Secret | `tenant-federation-signing-key` |
| `--secret-key <KEY>` | Key inside the Secret | `federation-signing-key.pem` |
| `--key-bits <N>` | RSA key size in bits, at least 2048 | `2048` |

<!-- DATOOLS_ARGS_END -->

The private key is printed to stdout as a Kubernetes Secret, and the public key goes into the `--jwks-out` file. To keep the private key off your screen, the command refuses to run when stdout is a terminal.

```bash
# first time
da-tools fed-key | kubectl apply -f -

# rotate: the new public key joins the existing file, the old one stays for now
da-tools fed-key --rotate --existing-jwks federation-jwks.json > new-signing-key.secret.yaml
```

⛔ `new-signing-key.secret.yaml` holds the private key. Do not commit it to Git, and delete it once applied. When rotating, have the gateway load the new public key first, then switch tenant-api to the new private key; in the other order, newly signed tokens are rejected.

| Code | Meaning |
|---|---|
| `0` | Created |
| `2` | Bad argument, an unusable `--existing-jwks` file, a file that cannot be written, `openssl` missing, or stdout is a terminal |

---

## Environment Variables

| Variable | Purpose |
|---|---|
| `PROMETHEUS_URL` | The Prometheus address used when `--prometheus` is not given |
| `DA_LANG` | Language of the help text and some messages: `zh` or `en`. When not set, `LC_ALL` and `LANG` decide; with none of them, English |

When you run the container, pass it in with `docker run -e PROMETHEUS_URL=…`. The address depends on where the container connects from:

| Where it runs | Address |
|---|---|
| A Pod in the cluster | `http://prometheus.monitoring.svc.cluster.local:9090` (use your own Service and namespace) |
| Docker Desktop | `http://host.docker.internal:9090` |
| Docker on Linux with `--network=host` | `http://localhost:9090` |

---

## Run It in the Cluster

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: da-tools-check
  namespace: monitoring
spec:
  template:
    spec:
      containers:
        - name: da-tools
          image: ghcr.io/vencil/da-tools:v0.0.0-dev
          env:
            - name: PROMETHEUS_URL
              value: "http://prometheus.monitoring.svc.cluster.local:9090"
          args: ["check-alert", "MariaDBHighConnections", "db-a"]
      restartPolicy: Never
  backoffLimit: 0
```
