package scrape

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// da_config_scan_failures_total{reason} label values: a closed set, so the
// counter has at most this many series whatever a scan error says. Package
// main's classifyScanFailure maps every watch-path scan error onto one.
const (
	ScanFailureReasonDuplicateTenant = "duplicate_tenant"
	ScanFailureReasonWalkError       = "walk_error"
	ScanFailureReasonRootUnreadable  = "root_unreadable"
	ScanFailureReasonEmptyTree       = "empty_tree"
	ScanFailureReasonMountDecode     = "mount_decode"
	ScanFailureReasonEncodedMount    = "encoded_mount"
)

// ScanFailureReasons is the closed set above, in a fixed order.
var ScanFailureReasons = []string{
	ScanFailureReasonDuplicateTenant,
	ScanFailureReasonWalkError,
	ScanFailureReasonRootUnreadable,
	ScanFailureReasonEmptyTree,
	ScanFailureReasonMountDecode,
	ScanFailureReasonEncodedMount,
}

// UnreadableFileReasons is da_config_unreadable_files{reason}: pkg/config's
// closed UnreadableFile.Reason set, used as is, so the label, TreeScan.
// Unreadable and da-guard's `unreadable` output say the same word.
var UnreadableFileReasons = []string{
	config.UnreadableStatError,
	config.UnreadableReadError,
	config.UnreadableWalkError,
	config.UnreadableSpecialFile,
}

// da_config_defaults_unusable{reason} label values, a closed set:
//   - parse_failure: a `_defaults` file the flat build rejected, so its
//     whole block is dropped (ADR-201).
//   - unreadable: a `_defaults` file the walk dropped with stat_error,
//     read_error or special_file (TreeScan.Unreadable). A defaults file
//     inside a directory the walk could not list is unknown to it; that
//     directory is da_config_unreadable_files{reason="walk_error"}.
const (
	DefaultsUnusableReasonParseFailure = "parse_failure"
	DefaultsUnusableReasonUnreadable   = "unreadable"
)

// DefaultsUnusableReasons is the closed set above, in a fixed order.
var DefaultsUnusableReasons = []string{
	DefaultsUnusableReasonParseFailure,
	DefaultsUnusableReasonUnreadable,
}

// ConfigMetrics is the set of config / reload metrics the exporter registers
// beside its collector. Package main's configMetrics wraps one and mutates it
// through its methods; this package owns the definitions, the series that
// exist at 0 from the first scrape, and the registration order, so da-guard
// served-values registers the same set.
type ConfigMetrics struct {
	ScanDuration       prometheus.Histogram
	ReloadTriggers     *prometheus.CounterVec
	DefaultsNoop       prometheus.Counter
	ParseFailures      *prometheus.CounterVec   // per-file YAML parse failures
	DefaultsShadowed   prometheus.Counter       // shadowed defaults change (apart from DefaultsNoop)
	BlastRadius        *prometheus.HistogramVec // per-tick (reason,scope,effect) tenants-affected distribution
	ReloadDuration     prometheus.Histogram     // end-to-end diffAndReload elapsed (debounce window → atomic swap done)
	DebounceBatch      prometheus.Histogram     // count of triggers coalesced per fired window (debounce effectiveness)
	LastScanComplete   prometheus.Gauge         // wall-clock unix seconds at most-recent successful conf.d tree scan completion (e2e harness anchor T1; production stuck-detection)
	LastReloadComplete prometheus.Gauge         // wall-clock unix seconds at most-recent successful diffAndReload completion (e2e harness anchor T2; production stuck-detection)
	ValidUntil         prometheus.Gauge         // #4263: unix seconds of the committed config's next threshold `expires:` (0: none)
	FreeOSMemory       prometheus.Counter       // #459: count of explicit runtime/debug.FreeOSMemory() calls after reload (opt-in -free-os-mem-after-reload; 0 when lever disabled)
	// State-coded gauge: tenants that inherit a key existing ONLY in a
	// subtree `_defaults.yaml`, which /effective reports and the collector
	// cannot emit (was the #1521 divergence gauge until #1957 removed
	// its other cause). Gauge, not counter: the value is the CURRENT size of
	// the set, so declaring the key at the root drives it back to 0. A
	// counter could only ever say "it happened N times", where N tracks
	// reload frequency rather than misconfiguration severity. Set on every
	// commitConfig — see config_subtree_undeliverable.go.
	SubtreeUndeliverableTenants prometheus.Gauge
	// The two size axes that drive the cold-load parse cost —
	// the widest `tenants:` block in any one file, and the largest key
	// count of any one mapping the flat plane decodes. Whole-tree maxima,
	// NOT per-file series: a conf.d tree can hold thousands of files, and
	// a file-name label would make the gauge's cardinality track the tree.
	// Re-Set on every config commit (see config_shape.go).
	MaxTenantsPerFile prometheus.Gauge
	MaxMappingKeys    prometheus.Gauge
	// Wall-clock seconds of the startup load (LoadInitial). A
	// gauge, not a sample in ReloadDuration: the startup load happens once
	// per process and is a different operation (cold scan, every
	// merged_hash) from the debounced reload that histogram's p99 describes.
	InitialLoadDuration prometheus.Gauge
	// Conf.d tree scans that failed on the watch path, by reason. A
	// failed scan applies nothing and so never reaches
	// da_config_reload_trigger_total; without this counter a running
	// exporter whose tree stopped scanning (every later edit ignored, the
	// last good config still served) has no series to alert on. reason is a
	// closed set — ScanFailureReasons.
	ScanFailures *prometheus.CounterVec
	// State-coded gauges, re-Set rather than incremented, so a fixed
	// tree reads 0 again. UnreadableFiles is the conf.d entries the most
	// recent walk could not stat, read or list, or refused as a special file
	// (TreeScan.Unreadable), by
	// that list's closed reason set; DefaultsUnusable is the `_defaults`
	// files the exporter cannot use (parse_failure per commit, unreadable
	// per walk), by reason
	// (DefaultsUnusableReasons). Before them an unreadable tenant
	// file, or an unreadable root `_defaults.yaml`, left no series at all,
	// and a broken one left only a counter that stops rising after the one
	// reload that read it.
	UnreadableFiles  *prometheus.GaugeVec
	DefaultsUnusable *prometheus.GaugeVec
	// The root platform files other than `_defaults` (`_profiles.yaml`
	// and any root `_*.yaml`, which may carry `profiles:` and `tenants:`
	// entries) the committed config could not parse — state, re-Set by every
	// directory-mode commit, beside DefaultsUnusable's parse_failure.
	PlatformFilesUnusable prometheus.Gauge
	// Whether the last config load or reload attempt left a
	// committed config that answers for the source (1) or failed (0) —
	// every mode, single-file included.
	LastReloadSuccessful prometheus.Gauge
	// State-coded gauge, re-Set on every config commit: the values
	// of the committed config /metrics does not serve as written, by the
	// not_served reason (config.ValueNotServedReasons).
	ValuesNotServed *prometheus.GaugeVec
	// State-coded gauge, re-Set on every config commit: the
	// `tenants:` / `profiles:` entries of the committed config that write
	// `_metadata` as a string. The exporter still reads them; the write
	// side (tenant-api, the conf.d schema lint) refuses the form.
	MetadataStringForm prometheus.Gauge
	// State-coded gauge, re-Set on every config commit: the
	// routing-layer keys (`_severity_dedup`, `_routing*`) the threshold
	// profiles of the committed config write. The exporter does not apply
	// them.
	ProfileRoutingKeys prometheus.Gauge

	// RetiredKey is 1 for a retired threshold key the committed config still
	// writes, 0 for every other one; state, re-Set on every commit.
	RetiredKey *prometheus.GaugeVec
	// The parse failures that are parse-tree's
	// refusal, by file_basename and parse-tree kind. Every one is also a
	// da_config_parse_failure_total increment; a counter of its own so that
	// series keeps its one label (alert rules and patch-config key it by
	// file_basename alone).
	ParseRefused *prometheus.CounterVec
	// The built-in defaults table this binary was
	// compiled with, as an info series carrying its digest — the one the
	// platform rule pack's BuiltinDefaultsDigestMismatch compares with the
	// digest of the registry the pack was generated from. Set once, here.
	BuiltinDefaultsInfo *prometheus.GaugeVec
	// Per built-in key, which of config.BuiltinStates() the committed
	// config gives it — one series per (key, state), 1 for the key's state
	// and 0 for the others. Re-Set on every config commit; no series until
	// the first commit. No tenant label.
	BuiltinDefaultState *prometheus.GaugeVec
	// da_config_info{config_hash}: the installed config's identity (see
	// config_info.go). Set at every install, inside its lock window.
	ConfigInfo *ConfigInfo
}

// NewConfigMetrics builds a fresh set without registering it.
func NewConfigMetrics() *ConfigMetrics {
	s := &ConfigMetrics{
		ScanDuration: prometheus.NewHistogram(prometheus.HistogramOpts{
			Name: "da_config_scan_duration_seconds",
			Help: "Duration of one conf.d tree scan (ADR-200). Observed once per scan: every watch tick and every load, both planes. Buckets reach 120s: a single file with tens of thousands of keys in one mapping scans in seconds to minutes, and da_config_max_mapping_keys names that shape.",
			// Buckets tuned for 1000-tenant scans on ext4 (p50 ~20ms, p99
			// ~150ms in the benchmark) plus slack for FUSE/NFS mounts.
			// 10/30/60/120 appended — a cold scan of one file whose
			// single mapping holds tens of thousands of keys was measured at
			// 4.8s (33k keys) and 77s (130k keys), which the old 5s top-end
			// folded into +Inf. Appending buckets leaves the value of every
			// existing `le` series unchanged.
			Buckets: []float64{0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5, 10, 30, 60, 120},
		}),
		ReloadTriggers: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "da_config_reload_trigger_total",
			Help: "Count of tenants that directory-mode reloads judged changed, one per tenant and reload, labeled by what changed (source, defaults, new, delete). Counted only on in-place reloads, once the process has seen a _defaults.yaml: the load at process start is not counted, so a config change rolled out by restarting the pods never shows here.",
		}, []string{"reason"}),
		DefaultsNoop: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "da_config_defaults_change_noop_total",
			Help: "Count of _defaults.yaml changes that did NOT move any dependent tenant's merged_hash AND were not shadowed by a tenant override — i.e. cosmetic edits (comment-only, key reordering, or unrelated-key change). A change that a tenant override blocks is counted by da_config_defaults_shadowed_total instead; read that counter for how often inheritance blocked a defaults change.",
		}),
		ParseFailures: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "da_config_parse_failure_total",
			Help: "Count of per-file YAML parse failures during the conf.d scan, incremented by the reload that reads the broken file. Label file_basename names the tenant or defaults file that is broken. Alerts: ConfigParseFailure (more than 5 in 1h for one basename other than _defaults.yaml) and ConfigDefaultsParseFailure (any increase for _defaults.yaml, critical). The counter stops rising after that one reload; for a _defaults.yaml or a root platform file, da_config_defaults_unusable and da_config_platform_files_unusable hold the state for as long as the file stays broken.",
		}, []string{"file_basename"}),
		ParseRefused: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "da_config_parse_refused_total",
			Help: "Count of the parse failures (da_config_parse_failure_total, same unit) whose cause is da-guard parse-tree's verdict that the file cannot be read (ADR-203 §2) — every kind of its closed list, a syntax error and a repeated key included, as well as the shapes YAML readers may read differently (a second document, a tag outside the allowed set such as !!binary, !!set or the non-specific !, a byte order mark past the start of the file, a null key). A parse failure of a file parse-tree reads (the exporter's typed decode refusing a value) moves da_config_parse_failure_total only. Labels: file_basename, and kind — parse-tree's closed set (syntax_error, duplicate_key, multiple_documents, tag_not_allowed, non_specific_tag, bom_not_at_start, null_key, ...). Fix the file; `da-guard --config-dir <dir>` names it (exit 3)",
		}, []string{"file_basename", "kind"}),
		DefaultsShadowed: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "da_config_defaults_shadowed_total",
			Help: "Count of dependent tenants for whom a defaults change was effectively blocked because every changed key is overridden by that tenant's source YAML (ADR-201 inheritance). Distinct from da_config_defaults_change_noop_total which counts cosmetic edits with no semantic key movement. Counts tenants, not edits, and only in-place reloads: the load at process start is not counted.",
		}),
		BlastRadius: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name: "da_config_blast_radius_tenants_affected",
			Help: "Distribution of tenants affected per directory-mode reload, grouped by (reason, scope, effect): one observation per group the reload touched. " + blastRadiusLabelsHelp() + ". Only in-place reloads are observed: the load at process start is not, so a config change rolled out by restarting the pods never shows here.",
			// Buckets chosen to surface low-impact (1-5 affected) vs
			// catastrophic-blast (5000+) reloads. 2500/10000 added per
			// CHANGELOG sharding-decision: ≤2000 fine; 5000-10000 is the
			// optimization tier; >10000 is sharding territory.
			Buckets: []float64{1, 5, 25, 100, 500, 1000, 2500, 5000, 10000},
		}, []string{"reason", "scope", "effect"}),
		ReloadDuration: prometheus.NewHistogram(prometheus.HistogramOpts{
			Name: "da_config_reload_duration_seconds",
			Help: "End-to-end duration of one directory-mode reload: scan, per-tenant merge, blast-radius accounting, full rebuild of the served config and its atomic swap. Observed once per fired debounce window, or once per reload when -scan-debounce is 0. An edit is served about one debounce window plus this duration after the exporter sees it, so the p99 is the figure to compare with the debounce window and with how fresh /metrics must be.",
			// Buckets cover synthetic 1000-tenant baseline (~200ms p50,
			// ~500ms p99) + 5000-tenant tail (~1.1s) + headroom for
			// degraded FUSE / NFS mounts. 30s top-end exists so a
			// pathological reload does not silently saturate the last
			// bucket — operators want to see the actual tail.
			// 60/120/300/600 appended — one file declaring 2000-4000
			// tenants was measured reloading in 30s-3m09s, all of which the
			// old 30s top-end folded into +Inf. Appending buckets leaves the
			// value of every existing `le` series unchanged.
			Buckets: []float64{0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600},
		}),
		DebounceBatch: prometheus.NewHistogram(prometheus.HistogramOpts{
			Name: "da_config_debounce_batch_size",
			Help: "Number of reload triggers coalesced into one fired debounce window (-scan-debounce). Observed once per fired window, so the sample count is the number of reloads the debounce ran. p50 == 1 means debounce never coalesces (window may be too short or fsnotify storms are absent); p99 climbing past ~50 signals an event-storm pathology worth investigating.",
			// Bucket boundaries chosen to surface (a) the typical 1-2
			// case (single-file edits), (b) the K8s symlink-rotation
			// case (3-10 fsnotify events per ConfigMap update), and
			// (c) git-sync batch case (10-200 files in one rsync
			// burst — exactly the scenario B-7 stress-tests).
			Buckets: []float64{1, 2, 5, 10, 25, 50, 100, 250, 500},
		}),
		LastScanComplete: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_last_scan_complete_unixtime_seconds",
			Help: "Wall-clock unix seconds at the most recent successful conf.d tree scan completion (both planes; every watch tick and load). 0 means no scan has completed yet. time() - <gauge> is how long the scanner has been stuck; ConfigScanFailing fires when scans fail and this is older than 5m.",
		}),
		LastReloadComplete: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_last_reload_complete_unixtime_seconds",
			Help: "Wall-clock unix seconds at the most recent successful directory-mode reload, stamped once the new config is swapped in. 0 means no reload has completed yet. An old value is normal while the config does not change; ConfigReloadFailing reports reloads that fail.",
		}),
		ValidUntil: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_valid_until_unixtime_seconds",
			Help: "Wall-clock unix seconds of the next threshold `expires:` the committed config was merged before: from that instant the tree answers differently and the exporter merges it again. 0 means no time-boxed threshold lies ahead. Set at every commit, every config mode. While time() - <gauge> grows past 0 (with the gauge > 0) the merge at the expiry did not commit, so the exporter still serves the previous answer. Alert: ConfigExpiryRebuildOverdue (gauge > 0 and more than 5m in the past).",
		}),
		FreeOSMemory: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "da_config_free_os_memory_total",
			Help: "Count of explicit runtime/debug.FreeOSMemory() calls issued after a reload cycle. Stays 0 unless the -free-os-mem-after-reload lever is enabled. Each increment is one forced GC + return-to-OS; correlate with go_memstats_heap_released_bytes to confirm the lever is reclaiming idle heap under sustained reload pressure.",
		}),
		SubtreeUndeliverableTenants: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_subtree_undeliverable_tenants",
			Help: "Number of tenants that inherit at least one key existing ONLY in a subtree _defaults.yaml. /effective reports such a key's value, but the collector cannot emit it — it iterates the conf.d ROOT defaults and the declared surface (optional_overrides), and a nested _defaults.yaml feeds neither — so the tenant's alert on that key can never fire. Every other key of the tenant is delivered. The tenants counted are exactly those da-guard reports as subtree_default_undeliverable (the same set): not counted are a routing key (_routing_*; the route generator's --validate --strict reports it), the other _-prefixed keys (da-guard's subtree_default_reserved_key), and a key the subtree switches off in every window although the root never declares it — /metrics is then the same as with the key declared and disabled, so that is one WARN line, not this gauge. Workaround: declare the key in the ROOT _defaults.yaml or in optional_overrides. State-coded: re-Set on every config commit, so it returns to 0 once the key is declared at the root or removed. The accompanying ERROR log names the tenants, their source files and the keys. A known tenant-set exception that is NOT counted here: tenants declared in a _-prefixed file. SUGGESTED alert: > 0 for 10m — no PrometheusRule ships for it.",
		}),
		MaxTenantsPerFile: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_max_tenants_per_file",
			Help: "Largest number of tenants declared under `tenants:` in any single config file of the committed config. A whole-tree maximum, not a per-file series. Load and reload time grow faster than linearly with this number, so a file declaring thousands of tenants is the shape to split into several files. A file that failed to parse is not counted. Re-Set on every config commit.",
		}),
		MaxMappingKeys: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_max_mapping_keys",
			Help: "Largest key count of any single mapping in one config file of the committed config: `defaults`, `state_filters`, `tenants`, one tenant's overrides, `profiles`, or one profile. The YAML decoder checks duplicate keys pairwise, so decoding a mapping costs time proportional to the square of its key count. Counted on the already-decoded config, so mappings the exporter does not decode into it (unknown keys, nested `_`-prefixed files, sections dropped by the file-placement rules) are not counted, nor is a file that failed to parse. Re-Set on every config commit.",
		}),
		InitialLoadDuration: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_initial_load_duration_seconds",
			Help: "Wall-clock seconds the startup config load took. Set once, when that load succeeds. The HTTP server (and so /metrics, /health and /ready) starts only after it, so a startup probe must allow at least this long. Reloads are measured by da_config_reload_duration_seconds instead.",
		}),
		ScanFailures: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "da_config_scan_failures_total",
			Help: "Count of conf.d tree scans that failed on the watch path: the per-tick change check and the debounced reload's scan, directory mode only. A failed scan applies nothing: the exporter keeps serving the last good config, /ready stays 200 and da_config_reload_trigger_total does not move, so while this keeps rising every later edit is ignored. reason is a closed set: duplicate_tenant (one tenant id declared in two files; both directory modes), walk_error (the config directory is missing or not a directory), root_unreadable (the config directory exists but cannot be listed, e.g. permission denied), empty_tree (the walk kept no config file: all deleted, or none readable), mount_decode (-config-decode-dir could not decode the path-encoded ConfigMap mount; the mount itself missing or unlistable is walk_error / root_unreadable, as without it) or encoded_mount (the config directory carries the path-encoding marker but -config-decode-dir is not set); all six exist at 0 from the first scrape. One increment per failed scan, i.e. about one per watch tick while the condition lasts. Alert: ConfigScanFailing (failures, and da_config_last_scan_complete_unixtime_seconds older than 5m).",
		}, []string{"reason"}),
		UnreadableFiles: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "da_config_unreadable_files",
			Help: "Number of config-named conf.d entries the most recent tree walk dropped because it could not use them, by reason: stat_error (the entry, or a symlink's target, cannot be statted), read_error (statted, but the bytes cannot be read, e.g. permission denied), walk_error (a directory below the root cannot be listed; one per directory, whatever it holds) or special_file (the entry, or a symlink's target, is not a regular file — a FIFO, a socket or a device — and is never opened). The tenants of a dropped file are not served, while every other tenant keeps reloading. Re-Set by every walk that completes, so it returns to 0 once the files are readable again; a walk that itself fails (the config directory is missing or not a directory) keeps the previous value, and ConfigScanFailing fires for that state (da_config_scan_failures_total{reason=\"walk_error\"}). All four reasons exist at 0 from the first scrape. The root directory is not counted here: an unlistable root fails the scan instead (da_config_scan_failures_total{reason=\"root_unreadable\"}). Alert: ConfigFilesUnreadable (> 0 for 10m).",
		}, []string{"reason"}),
		DefaultsUnusable: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "da_config_defaults_unusable",
			Help: "Number of _defaults.yaml files (either spelling, any level) the exporter cannot use, by reason: parse_failure (the file does not parse, so its whole defaults block is dropped, ADR-201; re-Set by every config commit) or unreadable (it cannot be statted or read, or is a special file; re-Set by every walk that completes, like da_config_unreadable_files — a walk that itself fails keeps the previous value while ConfigScanFailing fires). A root one drops every tenant's inherited defaults, and every user_threshold series that comes only from them disappears. A _defaults.yaml inside a directory that cannot be listed is not counted (the walk never sees it); that directory is da_config_unreadable_files{reason=\"walk_error\"} (alert ConfigFilesUnreadable, critical). Unlike da_config_parse_failure_total, which moves only when a reload reads the file, this keeps its value for as long as the file stays unusable and returns to 0 once it is usable again; both reasons exist at 0 from the first scrape. Alert: ConfigDefaultsUnusable (> 0 for 10m).",
		}, []string{"reason"}),
		PlatformFilesUnusable: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_platform_files_unusable",
			Help: "Number of root platform files other than _defaults.yaml — _profiles.yaml and any other root _*.yaml, either spelling, each of which may carry profiles: and tenants: entries — that the committed config could not parse. Everything such a file carries is dropped: every tenant that elects one of its profiles loses the thresholds the profile gives, and every tenants: entry it holds is not applied. Re-Set by every directory-mode config commit, so it keeps its value for as long as the file stays broken and returns to 0 once it parses again (da_config_parse_failure_total, by contrast, moves only on the reload that reads the file). A nested _*.yaml is never merged and is not counted; a _defaults.yaml is da_config_defaults_unusable; an unreadable file is da_config_unreadable_files. Exists at 0 from the first scrape. Alert: ConfigPlatformFilesUnusable (> 0 for 10m).",
		}),
		LastReloadSuccessful: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_last_reload_successful",
			Help: "Whether the last config load or reload attempt succeeded, in every mode: 1 when it committed a config, or found the source unchanged from the committed one; 0 when it failed — in single-file mode the file cannot be read or does not parse, in directory mode the tree cannot be scanned or the reload returned an error (an emptied tree, a tenant declared twice, ...; ConfigScanFailing names the scan cause). On 0 the exporter keeps serving the last good config, so /metrics looks healthy while edits are ignored. Re-Set by every attempt, so it holds while the failure lasts and returns to 1 once a reload succeeds or the source is put back as committed. A file of a directory tree that does not parse is dropped while the rest reloads, which is not a failed reload: da_config_defaults_unusable, da_config_platform_files_unusable and da_config_unreadable_files report those. The exporter exits if its first load fails, so 1 is the value from the first scrape. Alert: ConfigReloadFailing (== 0 for 10m).",
		}),
		ValuesNotServed: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "da_config_values_not_served",
			Help: "Number of threshold values in the committed config that /metrics does not serve as written, by reason: " +
				config.ValueNotServedReasonsHelp() + ". Counted per (tenant, key), for threshold keys only. The verdicts are the resolver's and the build's own, the same ones `da-guard effective` reports as not_served and `da-guard` as value_not_served. State-coded: re-Set on every config commit, so it returns to 0 once the values are fixed; every reason exists at 0 from the first scrape. The accompanying WARN (once per change of the set) names tenant, key and reason; `da-guard effective` names the file of each. Alert: ConfigValuesNotServed (> 0 for 10m).",
		}, []string{"reason"}),
		MetadataStringForm: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_metadata_string_form",
			Help: "Number of `tenants:` and `profiles:` entries in the committed config that write `_metadata` as a string rather than a mapping. The exporter does not read such a string: every field of the entry reads empty, so its metadata is not served; the conf.d schema lint fails on it, and tenant-api refuses a write whose target tenant section writes the form, so a tenant whose own section in its file uses it cannot be edited through tenant-api until that section is rewritten as a mapping; a counted non-empty profile or root platform-file entry leaves every tenant inheriting it with unreadable labels (an empty string `_metadata: \"\"` is counted but reads as no metadata, not as unreadable), which tenant-api treats as unknown: such tenants are hidden from scope-restricted readers and only a platform administrator can write them until the entry is rewritten. Counted per file of the committed config, so an entry written in two files counts twice; a file that failed to parse is not counted. State-coded: re-Set on every config commit, so it returns to 0 once every entry is a mapping. The accompanying WARN (once per commit) names the entries. Informational — no PrometheusRule ships for it.",
		}),
		ProfileRoutingKeys: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "da_config_profile_routing_keys",
			Help: "Number of routing-layer keys (`_severity_dedup`, and every key starting with `_routing`) written in the threshold profiles (`profiles:`) of the committed config, counted per (file, profile, key); the exporter does not fill them into any tenant. Why, and where they belong: da-guard's routing_in_unread_location (docs/cli-reference.md#guard). State-coded: re-Set on every config commit, so it returns to 0 once the profiles no longer write them. The accompanying ERROR (once per commit) names file, profile and key. SUGGESTED alert: > 0 for 10m — no PrometheusRule ships for it.",
		}),
		RetiredKey: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "da_config_retired_key",
			Help: "Whether the committed config still writes a retired threshold key, one series per key this binary knows as retired: 1 while any file writes it, 0 otherwise. No shipped rule reads a retired key, so a value written for it alerts on nothing. Counted wherever a file gives it a value: a defaults: block at any level, a tenant or a profile, with or without dimensions; a `<key>_critical` counts as <key>, unless the critical key is itself registered as retired. A file that did not parse is not counted. The key set is compiled in from the threshold registry, so it grows only with the release. State-coded: re-Set on every config commit, so it returns to 0 once no file writes the key; every key exists at 0 from the first scrape. The accompanying WARN (once per commit) names up to 20 places and what to write instead. Alert: ConfigRetiredThresholdKey (> 0 for 10m).",
		}, []string{"key"}),
		BuiltinDefaultsInfo: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "da_config_builtin_defaults_info",
			Help: "The built-in defaults table this binary was compiled with: the default-armed thresholds and their platform values, which every reader of conf.d lays under the root _defaults.yaml. Info metric, always 1; the label digest names the table (the first 12 hex digits of its SHA-256; `da-guard effective` prints the same digest under builtin_defaults.digest). tenant-api serves its own as tenant_api_builtin_defaults_info. The platform rule pack carries the digest of the threshold registry it was generated from and fires BuiltinDefaultsDigestMismatch while a component's digest differs from it, or the threshold-exporter serves no such series (a release older than the built-in layer).",
		}, []string{"digest"}),
		BuiltinDefaultState: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "da_config_builtin_default_state",
			Help: "Per default-armed threshold of the built-in table, what the committed config does with it: one series per (key, state), 1 for the key's state and 0 for the others. state is a closed set: builtin (the root _defaults.yaml gives the key no value, so the built-in layer gives the platform's), overridden (the root defaults: gives it a number every tenant inherits), opted_out (the root defaults: writes it as \"disable\", which every tenant inherits) or withheld (the root _defaults.yaml cannot be read, so the built-in layer is withheld and the key has no value at the root; ConfigDefaultsUnusable fires for that). A subdirectory _defaults.yaml or a tenant file may still override or disable the key below the root; `da-guard effective` names those. No tenant label. Re-Set on every config commit; no series before the first commit. Informational — no PrometheusRule ships for it.",
		}, []string{"key", "state"}),
		ConfigInfo: NewConfigInfo(),
	}
	s.BuiltinDefaultsInfo.WithLabelValues(config.BuiltinDefaultsDigest()).Set(1)
	// Every reason of each closed label set exists at 0 from the first
	// scrape, so the first failure is an increase() Prometheus can see (a
	// series born at 1 has no earlier sample to rise from) and a healthy
	// exporter shows 0.
	for _, r := range ScanFailureReasons {
		s.ScanFailures.WithLabelValues(r)
	}
	for _, r := range UnreadableFileReasons {
		s.UnreadableFiles.WithLabelValues(r)
	}
	for _, r := range DefaultsUnusableReasons {
		s.DefaultsUnusable.WithLabelValues(r)
	}
	for _, r := range config.ValueNotServedReasons() {
		s.ValuesNotServed.WithLabelValues(r)
	}
	for _, k := range config.RetiredThresholdKeys() {
		s.RetiredKey.WithLabelValues(k)
	}
	return s
}

// Collectors is the set in the exporter's registration order.
func (s *ConfigMetrics) Collectors() []prometheus.Collector {
	return []prometheus.Collector{
		s.ScanDuration,
		s.ReloadTriggers,
		s.DefaultsNoop,
		s.ParseFailures,
		s.DefaultsShadowed,
		s.BlastRadius,
		s.ReloadDuration,
		s.DebounceBatch,
		s.LastScanComplete,
		s.LastReloadComplete,
		s.ValidUntil,
		s.FreeOSMemory,
		s.SubtreeUndeliverableTenants,
		s.MaxTenantsPerFile,
		s.MaxMappingKeys,
		s.InitialLoadDuration,
		s.ScanFailures,
		s.UnreadableFiles,
		s.DefaultsUnusable,
		s.PlatformFilesUnusable,
		s.LastReloadSuccessful,
		s.ValuesNotServed,
		s.MetadataStringForm,
		s.ProfileRoutingKeys,
		s.RetiredKey,
		s.ParseRefused,
		s.BuiltinDefaultsInfo,
		s.BuiltinDefaultState,
		s.ConfigInfo,
	}
}
