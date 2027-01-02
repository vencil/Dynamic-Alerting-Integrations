# threshold-exporter 參考：端點、旗標、指標

<!-- 產生物，不要手改：說明寫在 app/ 的原始碼（路由表的 doc、旗標的 usage、指標的 HELP），改完跑 make exporter-reference。 -->

> 這頁由程式產生，列出 exporter 提供的每個端點、旗標與指標，說明沿用程式裡的英文。用法與設定寫法見 [README](README.md)。

[HTTP 端點](#http-端點) · [旗標與環境變數](#旗標與環境變數) · [指標](#指標)

## HTTP 端點

| 方法 | 路徑 | 查詢參數 | 說明 |
|---|---|---|---|
| 不限 | `/metrics` | 不讀 | Prometheus scrape. When the families cannot be gathered (two keys that produce the same series, for example) the whole scrape is a 500, so `up` drops to 0 and ThresholdExporterDown fires; the log line starting `error gathering metrics:` names the cause. |
| 不限 | `/health` | 不讀 | Liveness probe: 200 as soon as the process serves HTTP, whatever the config. |
| 不限 | `/ready` | 不讀 | Readiness probe: 200 once a config is loaded, 503 before. |
| GET | `/api/v1/config` | `at` | The resolved config and the tenant list as text, for debugging. `at` (RFC 3339) resolves time windows and expiries at that instant instead of now. |
| POST | `/api/v1/tenants/simulate` | 不接受 | Merge preview: a JSON body with `tenant_id`, `tenant_yaml` and `defaults_chain_yaml` (root first), the YAML in base64, answers the merged config, its `merged_hash` and the inheritance chain. Nothing is written and the served config does not change. Only those files are read: a profile defined in `_profiles.yaml` and the `tenants:` entries of root platform files are not applied. A tenant file or root `_defaults.yaml` the exporter would skip on load is a 400 whose `error` names it, before the 404 for a `tenant_id` the file does not declare. A YAML syntax error in a `_defaults.yaml` below the root is also a 400, although the exporter only drops that level when it loads. The body is strict JSON: a repeated, unknown or differently cased key, trailing data and bytes that are not UTF-8 are a 400. |

- 有寫方法的端點：其他方法回 405 並帶 `Allow`（`GET` 也接受 `HEAD`）；沒列出的查詢參數、同名參數出現兩次、空值或格式不對回 400。
- 只有 `POST` 端點收請求本文；其他端點收到非空的本文回 400。

## 旗標與環境變數

同一列的環境變數有值時蓋過旗標。

| 旗標 | 環境變數 | 預設 | 說明 |
|---|---|---|---|
| `-config` | `CONFIG_PATH` | （空） | Path to a single config file (legacy mode); -config-dir wins when both are set |
| `-config-decode-dir` | `CONFIG_DECODE_DIR` | （空） | Decode the path-encoded ConfigMap mounted at -config-dir into this directory (empty or made by the decoder, never a symlink) and load the tree from there; a mount without the encoding marker is copied as is. Unset, a mount that carries the marker is refused and the last good config stays. Chart value thresholdConfig.pathEncoded |
| `-config-dir` | `CONFIG_DIR` | （空） | Path to the conf.d directory (recommended). With neither -config-dir nor -config: /etc/threshold-exporter/conf.d when that directory exists, else /etc/threshold-exporter/config.yaml |
| `-free-os-mem-after-reload` | — | `false` | Call runtime/debug.FreeOSMemory() after each reload to return idle heap to the OS, at the cost of one more GC per reload; only worth it under sustained frequent reloads |
| `-listen` | `LISTEN_ADDR` | `:8080` | HTTP listen address |
| `-own-shards` | — | （空） | Run as the shard-owner init container: make -own-shards-as an owner of these ConfigMaps (space separated), write the outcome to -shard-owner-status and exit 0 |
| `-own-shards-as` | — | （空） | The ReplicaSet -own-shards adds as an owner |
| `-reload-interval` | — | `30s` | How often the config is checked for changes |
| `-scan-debounce` | — | `300ms` | Window that merges a burst of conf.d changes into one reload (0: reload on every detected change) |
| `-shard-owner-status` | — | （空） | Read the shard-owner init container's status file at start and serve it as da_shard_owner_unowned_shards (unset: the gauge is not served) |
| — | `GOMEMLIMIT` | — | Soft memory limit, applied by the Go runtime; the exporter only logs it at start. |
| — | `OPERATOR_CRD_SOURCE` | — | When not empty, `threshold_exporter_config_info` reports `config_source="operator"` (unless a `.git-revision` file makes it `git-sync`). Changes nothing else. |

## 指標

`/metrics` 另外送出 Go runtime（`go_*`）與 scrape handler（`promhttp_*`）的標準指標，不列在這裡。

| 指標 | 型別 | label |
|---|---|---|
| [`user_severity_dedup`](#user_severity_dedup) | gauge | `mode`、`tenant` |
| [`user_silent_mode`](#user_silent_mode) | gauge | `target_severity`、`tenant` |
| [`user_slo_objective`](#user_slo_objective) | gauge | `recipe_id`、`tenant` |
| [`user_state_filter`](#user_state_filter) | gauge | `filter`、`severity`、`tenant` |
| [`user_threshold`](#user_threshold) | gauge | 依設定，見說明 |
| [`user_threshold_unset`](#user_threshold_unset) | gauge | `key`、`pack`、`tenant` |
| [`tenant_expected_exporter`](#tenant_expected_exporter) | gauge | 依設定，見說明 |
| [`tenant_metadata_info`](#tenant_metadata_info) | gauge | `owner`、`runbook_url`、`tenant`、`tier` |
| [`da_config_blast_radius_tenants_affected`](#da_config_blast_radius_tenants_affected) | histogram | `effect`、`reason`、`scope` |
| [`da_config_builtin_default_state`](#da_config_builtin_default_state) | gauge | `key`、`state` |
| [`da_config_builtin_defaults_info`](#da_config_builtin_defaults_info) | gauge | `digest` |
| [`da_config_debounce_batch_size`](#da_config_debounce_batch_size) | histogram | — |
| [`da_config_defaults_change_noop_total`](#da_config_defaults_change_noop_total) | counter | — |
| [`da_config_defaults_shadowed_total`](#da_config_defaults_shadowed_total) | counter | — |
| [`da_config_defaults_unusable`](#da_config_defaults_unusable) | gauge | `reason` |
| [`da_config_event`](#da_config_event) | gauge | `event`、`metric_key`、`reason`、`target_severity`、`tenant` |
| [`da_config_free_os_memory_total`](#da_config_free_os_memory_total) | counter | — |
| [`da_config_info`](#da_config_info) | gauge | `config_hash` |
| [`da_config_initial_load_duration_seconds`](#da_config_initial_load_duration_seconds) | gauge | — |
| [`da_config_last_reload_complete_unixtime_seconds`](#da_config_last_reload_complete_unixtime_seconds) | gauge | — |
| [`da_config_last_reload_successful`](#da_config_last_reload_successful) | gauge | — |
| [`da_config_last_scan_complete_unixtime_seconds`](#da_config_last_scan_complete_unixtime_seconds) | gauge | — |
| [`da_config_max_mapping_keys`](#da_config_max_mapping_keys) | gauge | — |
| [`da_config_max_tenants_per_file`](#da_config_max_tenants_per_file) | gauge | — |
| [`da_config_metadata_string_form`](#da_config_metadata_string_form) | gauge | — |
| [`da_config_parse_failure_total`](#da_config_parse_failure_total) | counter | `file_basename` |
| [`da_config_parse_refused_total`](#da_config_parse_refused_total) | counter | `file_basename`、`kind` |
| [`da_config_platform_files_unusable`](#da_config_platform_files_unusable) | gauge | — |
| [`da_config_profile_routing_keys`](#da_config_profile_routing_keys) | gauge | — |
| [`da_config_reload_duration_seconds`](#da_config_reload_duration_seconds) | histogram | — |
| [`da_config_reload_trigger_total`](#da_config_reload_trigger_total) | counter | `reason` |
| [`da_config_retired_key`](#da_config_retired_key) | gauge | `key` |
| [`da_config_scan_duration_seconds`](#da_config_scan_duration_seconds) | histogram | — |
| [`da_config_scan_failures_total`](#da_config_scan_failures_total) | counter | `reason` |
| [`da_config_subtree_undeliverable_tenants`](#da_config_subtree_undeliverable_tenants) | gauge | — |
| [`da_config_unreadable_files`](#da_config_unreadable_files) | gauge | `reason` |
| [`da_config_valid_until_unixtime_seconds`](#da_config_valid_until_unixtime_seconds) | gauge | — |
| [`da_config_values_not_served`](#da_config_values_not_served) | gauge | `reason` |
| [`da_custom_alert_parse_errors`](#da_custom_alert_parse_errors) | gauge | `tenant` |
| [`da_expected_cluster`](#da_expected_cluster) | gauge | `expected_cluster` |
| [`da_partition_owner`](#da_partition_owner) | gauge | 依設定，見說明 |
| [`da_shard_owner_unowned_shards`](#da_shard_owner_unowned_shards) | gauge | `replicaset` |
| [`da_tenant_metrics_over_limit`](#da_tenant_metrics_over_limit) | gauge | `tenant` |
| [`da_tenant_namespace`](#da_tenant_namespace) | gauge | `tenant`、`tenant_namespace` |
| [`threshold_exporter_config_info`](#threshold_exporter_config_info) | gauge | `config_source`、`git_commit` |

### `user_severity_dedup`

Always 1 for a tenant with severity dedup on: while a critical alert fires, the warning notifications of the same metric_group are suppressed. A tenant that disables it has no series. The generated Alertmanager inhibit rules do the suppressing and do not read this series.

### `user_silent_mode`

Always 1 while the tenant's silent mode is active, one series per silenced target_severity. The alerts still fire and are recorded; only their notifications are suppressed, by Alertmanager inhibit rules.

### `user_slo_objective`

Tenant-declared SLO objective percentage for a slo_burn_rate custom alert (ADR-105 §11). One series per active declaration; objective:"disable" emits none.

### `user_state_filter`

Always 1 while a state filter (alerts on a state such as CrashLoopBackOff rather than on a number) is on for the tenant; no series while it is off.

### `user_threshold`

A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as &lt;label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.

### `user_threshold_unset`

Always 1: a threshold key the platform ships no value for that serves this tenant no threshold and that it does not disable; only tenants whose state filter unset_thresholds is on (off by default; `_state_unset_thresholds: enable` turns it on). The alert reading it stays silent until the tenant writes a threshold or disable. Each rule pack raises &lt;Pack>ThresholdNotConfigured (info, e.g. RedisThresholdNotConfigured) for its keys while its exporter reports for the tenant.

### `tenant_expected_exporter`

Liveness expectation (always 1) for each entry a tenant declares in _expected_exporters: {tenant, pack} for an exporter kind written alone (an exporter of that kind answering in any cluster is enough), {tenant, pack, expected_cluster} for kind@cluster (one must answer in that cluster). LHS of the TenantExporterAbsent anti-join: it fires for each declared (tenant, pack) no live exporter of that kind reports for. One series per entry; a tenant that declares nothing has none.

### `tenant_metadata_info`

The tenant's _metadata as labels. Info metric, always 1; alert annotations query it for the runbook, the owner and the tier.

### `da_config_blast_radius_tenants_affected`

Distribution of tenants affected per directory-mode reload, grouped by (reason, scope, effect): one observation per group the reload touched. reason=source/defaults/new/delete; scope=global/domain/region/env/tenant/unknown (widest changed defaults level for reason=defaults; tenant for source/new/delete); effect=applied (merged_hash moved) / shadowed (defaults change blocked by tenant override) / cosmetic (no semantic key change) / unknown (merged_hash steady, shadowed vs cosmetic not determinable: the tenant file or a changed defaults file has no parse). Only in-place reloads are observed: the load at process start is not, so a config change rolled out by restarting the pods never shows here.

### `da_config_builtin_default_state`

Per default-armed threshold of the built-in table, what the committed config does with it: one series per (key, state), 1 for the key's state and 0 for the others. state is a closed set: builtin (the root _defaults.yaml gives the key no value, so the built-in layer gives the platform's), overridden (the root defaults: gives it a number every tenant inherits), opted_out (the root defaults: writes it as "disable", which every tenant inherits) or withheld (the root _defaults.yaml cannot be read, so the built-in layer is withheld and the key has no value at the root; ConfigDefaultsUnusable fires for that). A subdirectory _defaults.yaml or a tenant file may still override or disable the key below the root; `da-guard effective` names those. No tenant label. Re-Set on every config commit; no series before the first commit. Informational — no PrometheusRule ships for it.

### `da_config_builtin_defaults_info`

The built-in defaults table this binary was compiled with: the default-armed thresholds and their platform values, which every reader of conf.d lays under the root _defaults.yaml. Info metric, always 1; the label digest names the table (the first 12 hex digits of its SHA-256; `da-guard effective` prints the same digest under builtin_defaults.digest). tenant-api serves its own as tenant_api_builtin_defaults_info. The platform rule pack carries the digest of the threshold registry it was generated from and fires BuiltinDefaultsDigestMismatch while a component's digest differs from it, or the threshold-exporter serves no such series (a release older than the built-in layer).

### `da_config_debounce_batch_size`

Number of reload triggers coalesced into one fired debounce window (-scan-debounce). Observed once per fired window, so the sample count is the number of reloads the debounce ran. p50 == 1 means debounce never coalesces (window may be too short or fsnotify storms are absent); p99 climbing past ~50 signals an event-storm pathology worth investigating.

### `da_config_defaults_change_noop_total`

Count of _defaults.yaml changes that did NOT move any dependent tenant's merged_hash AND were not shadowed by a tenant override — i.e. cosmetic edits (comment-only, key reordering, or unrelated-key change). A change that a tenant override blocks is counted by da_config_defaults_shadowed_total instead; read that counter for how often inheritance blocked a defaults change.

### `da_config_defaults_shadowed_total`

Count of dependent tenants for whom a defaults change was effectively blocked because every changed key is overridden by that tenant's source YAML (ADR-201 inheritance). Distinct from da_config_defaults_change_noop_total which counts cosmetic edits with no semantic key movement. Counts tenants, not edits, and only in-place reloads: the load at process start is not counted.

### `da_config_defaults_unusable`

Number of _defaults.yaml files (either spelling, any level) the exporter cannot use, by reason: parse_failure (the file does not parse, so its whole defaults block is dropped, ADR-201; re-Set by every config commit) or unreadable (it cannot be statted or read, or is a special file; re-Set by every walk that completes, like da_config_unreadable_files — a walk that itself fails keeps the previous value while ConfigScanFailing fires). A root one drops every tenant's inherited defaults, and every user_threshold series that comes only from them disappears. A _defaults.yaml inside a directory that cannot be listed is not counted (the walk never sees it); that directory is da_config_unreadable_files{reason="walk_error"} (alert ConfigFilesUnreadable, critical). Unlike da_config_parse_failure_total, which moves only when a reload reads the file, this keeps its value for as long as the file stays unusable and returns to 0 once it is usable again; both reasons exist at 0 from the first scrape. Alert: ConfigDefaultsUnusable (> 0 for 10m).

### `da_config_event`

Config lifecycle event (1=event active). Emitted when timed config expires. Labels identify tenant, event type and reason; target_severity is set for silence_expired and metric_key for threshold_expired, each empty for the other events.

### `da_config_free_os_memory_total`

Count of explicit runtime/debug.FreeOSMemory() calls issued after a reload cycle. Stays 0 unless the -free-os-mem-after-reload lever is enabled. Each increment is one forced GC + return-to-OS; correlate with go_memstats_heap_released_bytes to confirm the lever is reclaiming idle heap under sustained reload pressure.

### `da_config_info`

The config this exporter serves. Info metric, always 1; the label config_hash names it: in directory mode the identity of the conf.d walk (one record per kept file, its root-relative key and SHA-256, so a rename is another config), the value `da-guard parse-tree` and every da-guard document's config_hash report for the same tree; in single-file mode the SHA-256 of the file's bytes. Replaced at every config install, so a reload that left a file out because it did not parse still moves it (da_config_parse_failure_total names that file). No series before the first install. To tell whether a pod serves the tree you wrote, compare this label with `da-guard parse-tree --config-dir <that tree>`'s config_hash.

### `da_config_initial_load_duration_seconds`

Wall-clock seconds the startup config load took. Set once, when that load succeeds. The HTTP server (and so /metrics, /health and /ready) starts only after it, so a startup probe must allow at least this long. Reloads are measured by da_config_reload_duration_seconds instead.

### `da_config_last_reload_complete_unixtime_seconds`

Wall-clock unix seconds at the most recent successful directory-mode reload, stamped once the new config is swapped in. 0 means no reload has completed yet. An old value is normal while the config does not change; ConfigReloadFailing reports reloads that fail.

### `da_config_last_reload_successful`

Whether the last config load or reload attempt succeeded, in every mode: 1 when it committed a config, or found the source unchanged from the committed one; 0 when it failed — in single-file mode the file cannot be read or does not parse, in directory mode the tree cannot be scanned or the reload returned an error (an emptied tree, a tenant declared twice, ...; ConfigScanFailing names the scan cause). On 0 the exporter keeps serving the last good config, so /metrics looks healthy while edits are ignored. Re-Set by every attempt, so it holds while the failure lasts and returns to 1 once a reload succeeds or the source is put back as committed. A file of a directory tree that does not parse is dropped while the rest reloads, which is not a failed reload: da_config_defaults_unusable, da_config_platform_files_unusable and da_config_unreadable_files report those. The exporter exits if its first load fails, so 1 is the value from the first scrape. Alert: ConfigReloadFailing (== 0 for 10m).

### `da_config_last_scan_complete_unixtime_seconds`

Wall-clock unix seconds at the most recent successful conf.d tree scan completion (both planes; every watch tick and load). 0 means no scan has completed yet. time() - &lt;gauge> is how long the scanner has been stuck; ConfigScanFailing fires when scans fail and this is older than 5m.

### `da_config_max_mapping_keys`

Largest key count of any single mapping in one config file of the committed config: `defaults`, `state_filters`, `tenants`, one tenant's overrides, `profiles`, or one profile. The YAML decoder checks duplicate keys pairwise, so decoding a mapping costs time proportional to the square of its key count. Counted on the already-decoded config, so mappings the exporter does not decode into it (unknown keys, nested `_`-prefixed files, sections dropped by the file-placement rules) are not counted, nor is a file that failed to parse. Re-Set on every config commit.

### `da_config_max_tenants_per_file`

Largest number of tenants declared under `tenants:` in any single config file of the committed config. A whole-tree maximum, not a per-file series. Load and reload time grow faster than linearly with this number, so a file declaring thousands of tenants is the shape to split into several files. A file that failed to parse is not counted. Re-Set on every config commit.

### `da_config_metadata_string_form`

Number of `tenants:` and `profiles:` entries in the committed config that write `_metadata` as a string rather than a mapping. The exporter does not read such a string: every field of the entry reads empty, so its metadata is not served; the conf.d schema lint fails on it, and tenant-api refuses a write whose target tenant section writes the form, so a tenant whose own section in its file uses it cannot be edited through tenant-api until that section is rewritten as a mapping; a counted non-empty profile or root platform-file entry leaves every tenant inheriting it with unreadable labels (an empty string `_metadata: ""` is counted but reads as no metadata, not as unreadable), which tenant-api treats as unknown: such tenants are hidden from scope-restricted readers and only a platform administrator can write them until the entry is rewritten. Counted per file of the committed config, so an entry written in two files counts twice; a file that failed to parse is not counted. State-coded: re-Set on every config commit, so it returns to 0 once every entry is a mapping. The accompanying WARN (once per commit) names the entries. Informational — no PrometheusRule ships for it.

### `da_config_parse_failure_total`

Count of per-file YAML parse failures during the conf.d scan, incremented by the reload that reads the broken file. Label file_basename names the tenant or defaults file that is broken. Alerts: ConfigParseFailure (more than 5 in 1h for one basename other than _defaults.yaml) and ConfigDefaultsParseFailure (any increase for _defaults.yaml, critical). The counter stops rising after that one reload; for a _defaults.yaml or a root platform file, da_config_defaults_unusable and da_config_platform_files_unusable hold the state for as long as the file stays broken.

### `da_config_parse_refused_total`

Count of the parse failures (da_config_parse_failure_total, same unit) whose cause is da-guard parse-tree's verdict that the file cannot be read (ADR-203 §2) — every kind of its closed list, a syntax error and a repeated key included, as well as the shapes YAML readers may read differently (a second document, a tag outside the allowed set such as !!binary, !!set or the non-specific !, a byte order mark past the start of the file, a null key). A parse failure of a file parse-tree reads (the exporter's typed decode refusing a value) moves da_config_parse_failure_total only. Labels: file_basename, and kind — parse-tree's closed set (syntax_error, duplicate_key, multiple_documents, tag_not_allowed, non_specific_tag, bom_not_at_start, null_key, ...). Fix the file; `da-guard --config-dir <dir>` names it (exit 3)

### `da_config_platform_files_unusable`

Number of root platform files other than _defaults.yaml — _profiles.yaml and any other root _\*.yaml, either spelling, each of which may carry profiles: and tenants: entries — that the committed config could not parse. Everything such a file carries is dropped: every tenant that elects one of its profiles loses the thresholds the profile gives, and every tenants: entry it holds is not applied. Re-Set by every directory-mode config commit, so it keeps its value for as long as the file stays broken and returns to 0 once it parses again (da_config_parse_failure_total, by contrast, moves only on the reload that reads the file). A nested _\*.yaml is never merged and is not counted; a _defaults.yaml is da_config_defaults_unusable; an unreadable file is da_config_unreadable_files. Exists at 0 from the first scrape. Alert: ConfigPlatformFilesUnusable (> 0 for 10m).

### `da_config_profile_routing_keys`

Number of routing-layer keys (`_severity_dedup`, and every key starting with `_routing`) written in the threshold profiles (`profiles:`) of the committed config, counted per (file, profile, key); the exporter does not fill them into any tenant. Why, and where they belong: da-guard's routing_in_unread_location (docs/cli-reference.md#guard). State-coded: re-Set on every config commit, so it returns to 0 once the profiles no longer write them. The accompanying ERROR (once per commit) names file, profile and key. SUGGESTED alert: > 0 for 10m — no PrometheusRule ships for it.

### `da_config_reload_duration_seconds`

End-to-end duration of one directory-mode reload: scan, per-tenant merge, blast-radius accounting, full rebuild of the served config and its atomic swap. Observed once per fired debounce window, or once per reload when -scan-debounce is 0. An edit is served about one debounce window plus this duration after the exporter sees it, so the p99 is the figure to compare with the debounce window and with how fresh /metrics must be.

### `da_config_reload_trigger_total`

Count of tenants that directory-mode reloads judged changed, one per tenant and reload, labeled by what changed (source, defaults, new, delete). Counted only on in-place reloads, once the process has seen a _defaults.yaml: the load at process start is not counted, so a config change rolled out by restarting the pods never shows here.

### `da_config_retired_key`

Whether the committed config still writes a retired threshold key, one series per key this binary knows as retired: 1 while any file writes it, 0 otherwise. No shipped rule reads a retired key, so a value written for it alerts on nothing. Counted wherever a file gives it a value: a defaults: block at any level, a tenant or a profile, with or without dimensions; a `<key>_critical` counts as &lt;key>, unless the critical key is itself registered as retired. A file that did not parse is not counted. The key set is compiled in from the threshold registry, so it grows only with the release. State-coded: re-Set on every config commit, so it returns to 0 once no file writes the key; every key exists at 0 from the first scrape. The accompanying WARN (once per commit) names up to 20 places and what to write instead. Alert: ConfigRetiredThresholdKey (> 0 for 10m).

### `da_config_scan_duration_seconds`

Duration of one conf.d tree scan (ADR-200). Observed once per scan: every watch tick and every load, both planes. Buckets reach 120s: a single file with tens of thousands of keys in one mapping scans in seconds to minutes, and da_config_max_mapping_keys names that shape.

### `da_config_scan_failures_total`

Count of conf.d tree scans that failed on the watch path: the per-tick change check and the debounced reload's scan, directory mode only. A failed scan applies nothing: the exporter keeps serving the last good config, /ready stays 200 and da_config_reload_trigger_total does not move, so while this keeps rising every later edit is ignored. reason is a closed set: duplicate_tenant (one tenant id declared in two files; both directory modes), walk_error (the config directory is missing or not a directory), root_unreadable (the config directory exists but cannot be listed, e.g. permission denied), empty_tree (the walk kept no config file: all deleted, or none readable), mount_decode (-config-decode-dir could not decode the path-encoded ConfigMap mount; the mount itself missing or unlistable is walk_error / root_unreadable, as without it) or encoded_mount (the config directory carries the path-encoding marker but -config-decode-dir is not set); all six exist at 0 from the first scrape. One increment per failed scan, i.e. about one per watch tick while the condition lasts. Alert: ConfigScanFailing (failures, and da_config_last_scan_complete_unixtime_seconds older than 5m).

### `da_config_subtree_undeliverable_tenants`

Number of tenants that inherit at least one key existing ONLY in a subtree _defaults.yaml. /effective reports such a key's value, but the collector cannot emit it — it iterates the conf.d ROOT defaults and the declared surface (optional_overrides), and a nested _defaults.yaml feeds neither — so the tenant's alert on that key can never fire. Every other key of the tenant is delivered. The tenants counted are exactly those da-guard reports as subtree_default_undeliverable (the same set): not counted are a routing key (_routing_\*; the route generator's --validate --strict reports it), the other _-prefixed keys (da-guard's subtree_default_reserved_key), and a key the subtree switches off in every window although the root never declares it — /metrics is then the same as with the key declared and disabled, so that is one WARN line, not this gauge. Workaround: declare the key in the ROOT _defaults.yaml or in optional_overrides. State-coded: re-Set on every config commit, so it returns to 0 once the key is declared at the root or removed. The accompanying ERROR log names the tenants, their source files and the keys. A known tenant-set exception that is NOT counted here: tenants declared in a _-prefixed file. SUGGESTED alert: > 0 for 10m — no PrometheusRule ships for it.

### `da_config_unreadable_files`

Number of config-named conf.d entries the most recent tree walk dropped because it could not use them, by reason: stat_error (the entry, or a symlink's target, cannot be statted), read_error (statted, but the bytes cannot be read, e.g. permission denied), walk_error (a directory below the root cannot be listed; one per directory, whatever it holds) or special_file (the entry, or a symlink's target, is not a regular file — a FIFO, a socket or a device — and is never opened). The tenants of a dropped file are not served, while every other tenant keeps reloading. Re-Set by every walk that completes, so it returns to 0 once the files are readable again; a walk that itself fails (the config directory is missing or not a directory) keeps the previous value, and ConfigScanFailing fires for that state (da_config_scan_failures_total{reason="walk_error"}). All four reasons exist at 0 from the first scrape. The root directory is not counted here: an unlistable root fails the scan instead (da_config_scan_failures_total{reason="root_unreadable"}). Alert: ConfigFilesUnreadable (> 0 for 10m).

### `da_config_valid_until_unixtime_seconds`

Wall-clock unix seconds of the next threshold `expires:` the committed config was merged before: from that instant the tree answers differently and the exporter merges it again. 0 means no time-boxed threshold lies ahead. Set at every commit, every config mode. While time() - &lt;gauge> grows past 0 (with the gauge > 0) the merge at the expiry did not commit, so the exporter still serves the previous answer. Alert: ConfigExpiryRebuildOverdue (gauge > 0 and more than 5m in the past).

### `da_config_values_not_served`

Number of threshold values in the committed config that /metrics does not serve as written, by reason: value_unparsed (a tenant value that is not a number the exporter reads, or whose `:severity` is not warning or critical, e.g. `70:high` or `70:`; the platform default is served instead), value_unparsed_dropped (the same for a `_critical`, dimensional or optional_overrides key, which has no default to fall back to: no series is served), window_invalid (a schedule override whose `window:` is not a UTC HH:MM-HH:MM with start different from end; that window never applies), value_rejected (a subtree _defaults.yaml value that is not threshold-shaped and is the value the tenant is shown; the tenant keeps a shallower level's value), and spelling_duplicate (a second spelling of a dimensional key the same mapping also writes (its labels in another order or spacing); only the other one is served). Counted per (tenant, key), for threshold keys only. The verdicts are the resolver's and the build's own, the same ones `da-guard effective` reports as not_served and `da-guard` as value_not_served. State-coded: re-Set on every config commit, so it returns to 0 once the values are fixed; every reason exists at 0 from the first scrape. The accompanying WARN (once per change of the set) names tenant, key and reason; `da-guard effective` names the file of each. Alert: ConfigValuesNotServed (> 0 for 10m).

### `da_custom_alert_parse_errors`

Per-tenant count of malformed _custom_alerts entries dropped at resolve time (ADR-105): a series for every tenant whose _custom_alerts serves at least one alert or drops at least one entry. 0 = all parsed+validated. Fail-loud: a silently-skipped custom alert surfaces here. The tenant-api write check and da-guard's custom_alert_rejected finding refuse these first; this is the defense-in-depth last line for a direct-push bypass.

### `da_expected_cluster`

A cluster whose tenant exporters must reach the central Prometheus (always 1), one series per cluster id listed under clusters in the root _defaults.yaml; no series when it lists none (ADR-401).

### `da_partition_owner`

Partition handover (always 1) for each _partition_owners entry: the series of the owner (tenant) in database db_name with that partition label value belong to partition_tenant (ADR-110).

### `da_shard_owner_unowned_shards`

Shards (ADR-207) the shard-owner init container could not add this pod's ReplicaSet (label replicaset) to as an owner: 0 when it owns every one; -1, replicaset empty, when the init container's status file could not be read. A shard no pod of a ReplicaSet made it an owner of can be garbage-collected while that ReplicaSet is still retained, and a rollback to it, or a new pod of it after older ReplicaSets are pruned, finds the shard missing.

### `da_tenant_metrics_over_limit`

State-coded magnitude of per-tenant cardinality cap-hit: max(0, count - max_metrics_per_tenant), where count is the user_threshold series the tenant's config produces; the series past the cap are not served. 0 means the tenant fits under the cap. Recomputed on every scrape, so a tenant removed from the config has no series from the next scrape. NOT a counter — a tenant stuck 100-over-limit reports 100 for as long as the truncation persists (does not inflate with scrape frequency). Alert: > 0 per-tenant (TenantMetricsOverLimit, warning); count without (tenant)(... > 0) > 50 as a defaults-storm sentinel (DefaultsTruncationStorm, critical).

### `da_tenant_namespace`

A Kubernetes namespace of the tenant (always 1), one series per namespace: the ones namespace_tenants in the root _defaults.yaml gives it, or the namespace named like the tenant id when no entry names the tenant or that namespace (ADR-402).

### `threshold_exporter_config_info`

Where the configuration comes from. Info metric, always 1. config_source is git-sync (a .git-revision file lies beside the config, and git_commit is its content), operator (OPERATOR_CRD_SOURCE is set) or configmap; git_commit is empty for the last two.
