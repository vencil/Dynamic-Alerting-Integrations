package main

// ============================================================
// Hierarchical scan + reload metrics
// ============================================================
//
// Three metrics exposed in addition to the per-scrape collector output:
//
//   da_config_scan_duration_seconds        (Histogram)
//     buckets 1ms, 5ms, 10ms, 50ms, 100ms, 500ms, 1s, 5s,
//             10s, 30s, 60s, 120s (the last four)
//     observed once per conf.d tree scan (scanDirTreeAt, both planes; #1568)
//
//   da_config_reload_trigger_total         (CounterVec, labels=[reason])
//     reason ∈ {source, defaults, new, delete}
//     incremented by diffAndReload per-tenant classification (hierarchical
//     plane only; never by the load at process start).
//
//   da_config_scan_failures_total          (CounterVec, labels=[reason])
//     reason ∈ scrape.ScanFailureReasons (closed; classifyScanFailure)
//     incremented when a watch-path scan fails — the case that applies
//     nothing and so never moves da_config_reload_trigger_total.
//
//   da_config_unreadable_files             (GaugeVec, labels=[reason])
//     reason ∈ scrape.UnreadableFileReasons (pkg/config's UnreadableFile reasons)
//     re-Set by every walk to that walk's TreeScan.Unreadable.
//
//   da_config_defaults_unusable            (GaugeVec, labels=[reason])
//     reason ∈ scrape.DefaultsUnusableReasons
//     parse_failure re-Set by every directory-mode commit
//     (SetDefaultsParseFailures), unreadable by every walk
//     (SetUnreadableFiles).
//
//   da_config_values_not_served            (GaugeVec, labels=[reason])
//     reason ∈ valuesNotServedReasons
//     re-Set by every commit (auditValuesNotServed).
//
//   da_config_metadata_string_form         (Gauge)
//     re-Set by every commit (metadataStringFormOf).
//
//   da_config_profile_routing_keys         (Gauge)
//     re-Set by every commit (profileRoutingKeysOf).
//
//   da_config_retired_key                  (GaugeVec, labels=[key])
//     key ∈ config.RetiredThresholdKeys (closed; the registry's retired_keys)
//     re-Set by every commit (retiredKeyUsesOf).
//
//   da_config_defaults_change_noop_total   (Counter)
//     incremented when a defaults file changed but no dependent tenant's
//     merged_hash moved (ADR-201 "quiet defaults edit") and the edit is
//     cosmetic only — shadowed cases count in
//     da_config_defaults_shadowed_total below.
//
//   da_config_defaults_shadowed_total      (Counter)
//     incremented when a defaults file change *would* have moved a
//     tenant's effective config except every changed key is overridden by
//     that tenant's source YAML. Counted apart from
//     da_config_defaults_change_noop_total so ops can quantify how often
//     the inheritance system blocks would-be blast.
//
//   da_config_blast_radius_tenants_affected (HistogramVec)
//     labels = [reason, scope, effect]
//       reason ∈ {source, defaults, new, delete}    (forced is filtered: it
//                                                   maps to per-tenant
//                                                   reasons inside
//                                                   diffAndReload)
//       scope  ∈ {global, domain, region, env, tenant, unknown}
//       effect ∈ {applied, shadowed, cosmetic, unknown}
//     buckets = [1, 5, 25, 100, 500, 1000, 2500, 5000, 10000]
//     observed once per (reason, scope, effect) bucket per
//     diffAndReload tick, with N = tenants in that bucket.
//
// These metrics are defined as package-level state (not emitted by the
// ThresholdCollector.Collect path) because they carry cumulative state —
// a scrape reads the running totals. The custom collector is still needed
// for the dynamic-label user_threshold etc.; the standard registry
// handles the counters/histograms below.
//
// Why a separate registration function instead of init():
//   - Makes the registration explicit at the call site (MetricsHandler)
//     which is the sole owner of the prometheus.Registry lifecycle.
//   - Lets tests freely create+discard metrics without polluting
//     DefaultRegisterer with duplicate-registration panics.
//   - Survives parallel t.Run (the "unique registry per test" pattern is
//     the documented escape hatch for TestMain-free packages).

import (
	"errors"
	"fmt"
	"log"
	"path"
	"strings"
	"sync"
	"time"

	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/pkg/confdmount"
	"github.com/vencil/threshold-exporter/pkg/confdname"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// configMetrics is the exporter's handle on its config metrics: the
// *scrape.ConfigMetrics set (definitions, zero-valued series and
// registration order live there), with the methods the reload pipeline and
// the tree walker write through. It holds no metric of its own.
type configMetrics struct {
	*scrape.ConfigMetrics
}

// da_config_scan_failures_total{reason}: the closed set is
// scrape.ScanFailureReasons. ⛔ classifyScanFailure maps every scan error
// onto one of them, so the counter has at most that many series whatever
// the error text says (the error names files and tenant ids; none of that
// reaches a label).
//
// Every reason is counted the same way, in BOTH directory modes: the
// per-tick change check (detectChange) fails, every tick, and tickOnce logs
// `WARN: cannot check config <dir>: …` (followed by `hierarchical scan: `
// once a _defaults.yaml has been seen anywhere in the tree — the mode is
// sticky). No reload is scheduled, so -scan-debounce plays no part, and the
// tree is frozen at the last good config. A reload scheduled before the
// failure appeared fails its own scan and counts once more
// (reloadScan).
//   - duplicate_tenant: the walk succeeded but one tenant id is declared in
//     two files (*config.DuplicateTenantError, TreeScan.Conflict).
//   - walk_error: the error config.ScanDirTree itself returns — the root
//     cannot be statted or is not a directory. (Its WalkDir callback never
//     returns an error, so the walk erroring is not a further source; see
//     the walkErr branch in pkg/config/tree_scan.go.)
//   - root_unreadable: the root is a directory but could not be
//     listed (TreeScan.RootWalkErr, e.g. permission denied), so the walk saw
//     nothing, or only part of the root.
//   - empty_tree: the walk kept no config file — every file was
//     deleted, or none of them could be read.
//   - mount_decode: with -config-decode-dir, the path-encoded
//     ConfigMap mount could not be decoded into the decode directory
//     (confdmount.Materialize: a key outside the encoding, a key that is
//     not a regular file, a decode directory this decoder does not own, a
//     write the disk refused). The walk never runs. The mount itself
//     missing or not a directory is walk_error, and a mount that cannot
//     be listed is root_unreadable (*confdmount.MountRootError), as in
//     plain mode.
//   - encoded_mount: WITHOUT -config-decode-dir, the config
//     directory carries the path-encoding marker key
//     (*confdmount.EncodedRootError) — the chart's
//     thresholdConfig.pathEncoded and the mounted ConfigMap disagree.
//     The walk never runs.
//
// Neither is a walk_error, which reads as "the config directory is missing"
// and sends the operator to the wrong place.
//
// root_unreadable and empty_tree are scan failures, not clean scans: a clean
// scan stamps da_config_last_scan_complete_unixtime_seconds, and the
// hierarchical reload would count every tenant as reload_trigger{delete}
// before its commit refused the empty tree — a frozen tree
// ConfigScanFailing could not see. scanVerdict rejects them before any reload
// is scheduled, and config.ScanDirTree does not stamp the gauge for them
// (TreeScan.Usable).
//
// Per-entry stat / read / list problems below the root are NOT scan
// failures: the walker drops the entry and the rest of the tree applies
// (da_config_unreadable_files counts them), and parse failures have their
// own counter, da_config_parse_failure_total.
// unusableTreeError is the scan error scanVerdict returns for a walk that
// succeeded but yields no tree the exporter may apply. reason is
// scrape.ScanFailureReasonRootUnreadable or scrape.ScanFailureReasonEmptyTree.
type unusableTreeError struct {
	reason string
	root   string
	cause  error // TreeScan.RootWalkErr for root_unreadable; nil otherwise
}

func (e *unusableTreeError) Error() string {
	if e.reason == scrape.ScanFailureReasonRootUnreadable {
		return fmt.Sprintf("cannot list config directory %s: %v (previous config kept)", e.root, e.cause)
	}
	return fmt.Sprintf("no .yaml files found in %s (previous config kept)", e.root)
}

func (e *unusableTreeError) Unwrap() error { return e.cause }

// scanVerdict is the watch path's whole-tree judgement of a scan that
// config.ScanDirTree returned without error: nil when the tree may be
// applied, otherwise the scan error to log and count (classifyScanFailure).
// Shared by detectChange and reloadScan so the two scans of a
// changed tick cannot judge one tree differently. ⚠️ ScanDirTree's
// last-scan-gauge stamp asks the same three questions (TreeScan.Usable);
// TestScanVerdict_AgreesWithUsable keeps them in step.
func scanVerdict(scan *treeScan, root string) error {
	switch {
	case scan.Conflict != nil:
		return scan.Conflict
	case scan.RootWalkErr != nil:
		return &unusableTreeError{reason: scrape.ScanFailureReasonRootUnreadable, root: root, cause: scan.RootWalkErr}
	case len(scan.Files) == 0:
		return &unusableTreeError{reason: scrape.ScanFailureReasonEmptyTree, root: root}
	}
	return nil
}

// classifyScanFailure maps a scan error onto the closed reason set above.
func classifyScanFailure(err error) string {
	var dup *DuplicateTenantError
	if errors.As(err, &dup) {
		return scrape.ScanFailureReasonDuplicateTenant
	}
	var unusable *unusableTreeError
	if errors.As(err, &unusable) {
		return unusable.reason
	}
	// The mount itself missing or unlistable is what the plain walk
	// calls walk_error / root_unreadable — checked before mount_decode,
	// which wraps it.
	var root *confdmount.MountRootError
	if errors.As(err, &root) {
		if root.Missing {
			return scrape.ScanFailureReasonWalkError
		}
		return scrape.ScanFailureReasonRootUnreadable
	}
	var decode *mountDecodeError
	if errors.As(err, &decode) {
		return scrape.ScanFailureReasonMountDecode
	}
	var encoded *confdmount.EncodedRootError
	if errors.As(err, &encoded) {
		return scrape.ScanFailureReasonEncodedMount
	}
	return scrape.ScanFailureReasonWalkError
}

// Default metric instance used by the production server. Tests that want
// isolation construct a fresh instance via newConfigMetrics() (or the
// freshMetrics test helper) and inject it on the consumer via
// ConfigManager.SetMetrics or scanDirTreeAt's metrics parameter. Reading
// from the singleton via getConfigMetrics is the only legitimate
// production access path.
var (
	configMetricsOnce sync.Once
	configMetricsInst *configMetrics
)

// newConfigMetrics builds a fresh set of metrics without registering them.
// Callers must MustRegister on an isolated prometheus.Registry.
func newConfigMetrics() *configMetrics {
	return &configMetrics{scrape.NewConfigMetrics()}
}

// getConfigMetrics returns the active instance, allocating the default on
// first use. Safe for concurrent access: sync.Once guarantees the write in
// Do happens-before every return, so no additional mutex is needed (the
// instance is never reassigned).
func getConfigMetrics() *configMetrics {
	configMetricsOnce.Do(func() {
		configMetricsInst = newConfigMetrics()
	})
	return configMetricsInst
}

// ─────────────────────────────────────────────────────────────────────
// Method-form helpers on *configMetrics (#4a).
//
// Every metric mutation goes through a method on the receiver so the
// caller bumps a specific instance's counter with no global indirection.
// The two consumers are: (1) ConfigManager, which holds its own
// *configMetrics field and reaches it via m.getMetrics() — tests inject a
// fresh instance via SetMetrics and assert against it without racing the
// package-level singleton; (2) the tree walker (scanDirTreeAt) and the flat
// parse helpers, which receive a *configMetrics parameter that production
// wiring fills from m.getMetrics() and tests fill with freshMetrics.
//
// There are deliberately NO top-level singleton wrapper functions here
// (a `func Name(...) { getConfigMetrics().Name() }` twin per method):
// writing to the global singleton bypasses the injection seam, so a caller
// that reached for a wrapper would silently write past the injected
// instance. Reading the singleton is confined to the wiring call sites
// above; mutation is method-only.
// ─────────────────────────────────────────────────────────────────────

// IncParseFailure bumps the parse-failure counter for a specific file
// basename. Call sites and the resulting unit:
//   - the tree scan (pkg/config parseTenantDecls, via config.ScanObserver):
//     a non-_-prefixed tenant file the one decode (config.ParseConfigFile)
//     rejects — ONCE per scan; the flat plane reuses that verdict and does
//     not count again;
//   - the flat parse (parsePartialConfig) or the nested syntax probe
//     (reportUnparseableNestedPlatformFile): a `_`-prefixed file, which the
//     walker never parses — once per flat commit;
//   - emitParseFailureSignal (config_debounce.go): a broken defaults file in
//     a tenant's chain, ONCE PER AFFECTED TENANT on every merged_hash
//     recompute — intentional, the count is the blast radius (a broken root
//     `_defaults.yaml` above 3 tenants reads 4 after one cold Load; pinned by
//     TestADefaultsParseFailureCountsOncePlusOncePerTenant).
//
// ⚠️ "Per scan" is not "per reload": a watch tick that detects a change scans
// twice (detectChange, then the debounced reload), so a broken tenant file
// moves the counter by 2 on such a tick. file_basename
// (not full path) is used as the label to keep cardinality bounded
// in practice — same tenant name across domains sums to one series.
//
// ⛔ NIL-RECEIVER SAFE, like the other two config.ScanObserver methods
// (ObserveScanElapsed, SetLastScanComplete). It is the second line of
// defence against the typed-nil trap: scanObserverFor already turns a nil
// *configMetrics into a true nil interface, but pkg/config is imported by
// other modules and a caller that skips that conversion must get "nothing
// counted", not a panic. Pinned by TestScanDirTree_NilConfigMetrics.
func (cm *configMetrics) IncParseFailure(fileBasename string) {
	if cm == nil {
		return
	}
	// A conf.d file name is data, and Linux allows any bytes in it; a label
	// value that is not valid UTF-8 makes WithLabelValues panic. The
	// sanitised name still counts the failure; U+FFFD marks the bad bytes.
	c, err := cm.ParseFailures.GetMetricWithLabelValues(strings.ToValidUTF8(fileBasename, "\uFFFD"))
	if err != nil {
		log.Printf("WARN: da_config_parse_failure_total not incremented for file %q: %v", fileBasename, err)
		return
	}
	c.Inc()
}

// IncParseRefused bumps da_config_parse_refused_total for a parse failure
// that is parse-tree's refusal (ADR-203 step 6), labelled by the file
// basename and the parsetree.Kind. Every caller has just called
// IncParseFailure for the same file, so the unit is that counter's.
// Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) IncParseRefused(fileBasename, kind string) {
	if cm == nil {
		return
	}
	c, err := cm.ParseRefused.GetMetricWithLabelValues(strings.ToValidUTF8(fileBasename, "\uFFFD"), kind)
	if err != nil {
		log.Printf("WARN: da_config_parse_refused_total not incremented for file %q: %v", fileBasename, err)
		return
	}
	c.Inc()
}

// ObserveScanElapsed records one already-measured scan duration into
// da_config_scan_duration_seconds. It is the config.ScanObserver method the
// conf.d walker (pkg/config.ScanDirTree) calls: the walker takes its
// own t0 so no closure crosses the interface — a returned closure escaped
// to the heap there and cost one alloc per scan on the fast path.
// Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) ObserveScanElapsed(d time.Duration) {
	if cm == nil {
		return
	}
	cm.ScanDuration.Observe(d.Seconds())
}

// IncReloadTrigger bumps the reload counter for the given reason. Safe
// to call with reasons not in the canonical set — Prometheus CounterVec
// will happily create a new label value (operator can watch for drift
// from the documented set in config_debounce.go).
func (cm *configMetrics) IncReloadTrigger(reason string) {
	cm.ReloadTriggers.WithLabelValues(reason).Inc()
}

// IncScanFailure counts one failed conf.d tree scan on the watch path,
// under the reason classifyScanFailure gives err. Called where the
// watch pipeline gives up on a scan: tickOnce (detectChange failed, so no
// reload is scheduled) and reloadScan (the debounced reload's
// own scan failed — a reload scheduled by an earlier clean tick, which the
// failure reached before the reload ran). A tick that fails its check
// schedules nothing, so a lasting failure moves the counter by one per
// tick, plus one for each reload that was already pending when it
// appeared. It never bumps da_config_reload_trigger_total: nothing was
// reloaded.
// Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) IncScanFailure(err error) {
	if cm == nil {
		return
	}
	cm.ScanFailures.WithLabelValues(classifyScanFailure(err)).Inc()
}

// IncReloadTriggerBy bumps the counter by N (for the batch case where
// diffAndReload reloads k tenants all with the same reason).
func (cm *configMetrics) IncReloadTriggerBy(reason string, n int) {
	if n <= 0 {
		return
	}
	cm.ReloadTriggers.WithLabelValues(reason).Add(float64(n))
}

// IncDefaultsNoop bumps the no-op counter. Called once per dependent
// tenant whose merged_hash didn't move after a defaults file changed.
func (cm *configMetrics) IncDefaultsNoop() {
	cm.DefaultsNoop.Inc()
}

// IncDefaultsNoopBy bumps the no-op counter by N. Used by diffAndReload
// which computes the batch size without per-tenant allocations.
func (cm *configMetrics) IncDefaultsNoopBy(n int) {
	if n <= 0 {
		return
	}
	cm.DefaultsNoop.Add(float64(n))
}

// IncDefaultsShadowed bumps the shadowed-defaults counter — called once
// per dependent tenant whose merged_hash didn't move because every
// changed defaults key is overridden by that tenant's source YAML.
// Distinct from IncDefaultsNoop, which counts only cosmetic edits.
func (cm *configMetrics) IncDefaultsShadowed() {
	cm.DefaultsShadowed.Inc()
}

// IncDefaultsShadowedBy bumps the shadowed counter by N for the batch
// case (mirror of IncDefaultsNoopBy).
func (cm *configMetrics) IncDefaultsShadowedBy(n int) {
	if n <= 0 {
		return
	}
	cm.DefaultsShadowed.Add(float64(n))
}

// ObserveBlastRadius records one (reason, scope, effect) bucket
// observation for the blast-radius histogram. n is the count of
// tenants in this bucket for the current diffAndReload tick.
//
// n <= 0 is silently no-op (caller can pass an empty bucket without
// guarding) so the per-tick group-by emission loop in diffAndReload
// can iterate over a sparse map without conditional logic.
func (cm *configMetrics) ObserveBlastRadius(reason scrape.BlastReason, scope scrape.BlastScope, effect scrape.BlastEffect, n int) {
	if n <= 0 {
		return
	}
	cm.BlastRadius.WithLabelValues(string(reason), string(scope), string(effect)).Observe(float64(n))
}

// ObserveReloadDuration records one diffAndReload elapsed-time sample.
// Called from fireDebounced wrapper around diffAndReload
// and from the synchronous-fallback path in triggerDebouncedReload so
// every reload contributes one sample regardless of debounce mode.
func (cm *configMetrics) ObserveReloadDuration(d time.Duration) {
	cm.ReloadDuration.Observe(d.Seconds())
}

// ObserveDebounceBatch records one debounce-window batch-size sample.
// Called once per fireDebounced with the count of triggers
// collapsed into the window. Synchronous fallback (m.debounce.window=0)
// does NOT contribute to this histogram — it has no batching semantics
// to observe, and folding "1" samples in would skew the p50 baseline
// that ops use to detect debounce regressions.
func (cm *configMetrics) ObserveDebounceBatch(n int) {
	if n < 0 {
		return
	}
	cm.DebounceBatch.Observe(float64(n))
}

// SetLastScanComplete records the wall-clock unix seconds at successful
// conf.d tree scan completion (stamped by scanDirTreeAt on
// every clean scan, both planes, every tick). The e2e harness reads
// this gauge as anchor T1 in the 5-anchor measurement model; production
// uses `time() - <gauge>` for stuck-scanner alerting.
//
// Called only on success — error paths leave the gauge at its previous
// value so a transient scan failure does not look like a successful
// completion. Tests that want a clean baseline observe via freshMetrics
// + m.SetMetrics injection (see config_metrics_test.go).
// Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) SetLastScanComplete(t time.Time) {
	if cm == nil {
		return
	}
	cm.LastScanComplete.Set(float64(t.Unix()))
}

// SetLastReloadComplete records the wall-clock unix seconds at the
// successful diffAndReload completion (post atomic-swap).
// E2E harness reads this gauge as anchor T2.
//
// Called only on success path — see SetLastScanComplete docstring.
func (cm *configMetrics) SetLastReloadComplete(t time.Time) {
	cm.LastReloadComplete.Set(float64(t.Unix()))
}

// SetConfigInfo installs hash as da_config_info's config_hash. Called by
// installConfig inside the lock window that writes lastHash, so the series
// never names another install than lastHash does. It is not atomic with the
// rest of /metrics: a scrape that overlaps an install can pair the new hash
// with threshold series the collector read before it.
func (cm *configMetrics) SetConfigInfo(hash string) {
	if cm == nil || cm.ConfigInfo == nil {
		return
	}
	cm.ConfigInfo.Set(hash)
}

// SetValidUntil records the committed config's ValidUntil — the next
// threshold `expires:` it was merged before — as unix seconds; 0
// when there is none. Called at every commit (commitConfig).
func (cm *configMetrics) SetValidUntil(t time.Time, ok bool) {
	if cm == nil || cm.ValidUntil == nil {
		return
	}
	if !ok {
		cm.ValidUntil.Set(0)
		return
	}
	cm.ValidUntil.Set(float64(t.Unix()))
}

// IncFreeOSMemory bumps the FreeOSMemory-call counter — called once per
// reload cycle when the -free-os-mem-after-reload lever is enabled.
// The counter stays at 0 for the default (lever-off) deployment, so a
// non-zero value is itself the signal that the experimental return-to-OS
// path is active.
func (cm *configMetrics) IncFreeOSMemory() {
	cm.FreeOSMemory.Inc()
}

// SetSubtreeUndeliverableTenants publishes the current number of tenants
// inheriting a subtree-only key the collector cannot emit. Called
// from ConfigManager.auditSubtreeUndeliverable on every config commit,
// including the healthy case (n == 0) — the zero write is what lets the
// gauge recover once the key is declared at the root. See
// config_subtree_undeliverable.go for why this is a gauge rather than a
// counter, and why the condition does not fail the load.
func (cm *configMetrics) SetSubtreeUndeliverableTenants(n int) {
	cm.SubtreeUndeliverableTenants.Set(float64(n))
}

// SetValuesNotServed publishes da_config_values_not_served{reason}:
// counts holds every reason of valuesNotServedReasons (countValuesNotServed).
// Called from ConfigManager.auditValuesNotServed on every config commit,
// including the healthy one, so a fixed tree reads 0 again. A reason outside
// the closed set is ignored. Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) SetValuesNotServed(counts map[string]int) {
	if cm == nil {
		return
	}
	for _, r := range valuesNotServedReasons {
		cm.ValuesNotServed.WithLabelValues(r).Set(float64(counts[r]))
	}
}

// SetMetadataStringForm publishes da_config_metadata_string_form:
// the number of entries of the committed config that write `_metadata` as a
// string (metadataStringFormOf). Called on every commit, including the
// healthy one, so a fixed tree reads 0 again. Nil-receiver safe.
func (cm *configMetrics) SetMetadataStringForm(n int) {
	if cm == nil {
		return
	}
	cm.MetadataStringForm.Set(float64(n))
}

// SetProfileRoutingKeys publishes da_config_profile_routing_keys:
// the number of routing-layer keys the threshold profiles of the committed
// config write (profileRoutingKeysOf). Called on every commit, including the
// healthy one, so a fixed tree reads 0 again. Nil-receiver safe.
func (cm *configMetrics) SetProfileRoutingKeys(n int) {
	if cm == nil {
		return
	}
	cm.ProfileRoutingKeys.Set(float64(n))
}

// SetRetiredKeys publishes da_config_retired_key: per retired threshold key,
// 1 when written holds it, else 0. Called on every commit, including the
// healthy one, so a key returns to 0 once no file writes it. Nil receiver is
// a no-op.
func (cm *configMetrics) SetRetiredKeys(written map[string]bool) {
	if cm == nil {
		return
	}
	for _, key := range config.RetiredThresholdKeys() {
		v := 0.0
		if written[key] {
			v = 1
		}
		cm.RetiredKey.WithLabelValues(key).Set(v)
	}
}

// SetBuiltinDefaultStates publishes da_config_builtin_default_state:
// for every key of the built-in table, 1 on the series of its state in
// states (config.BuiltinStatesOf of the committed config) and 0 on the
// other states'. Called on every commit, so a key whose state changes moves
// its 1 in the same scrape. A key states does not name (none today: the
// derivation names every key of the table) keeps every series at 0.
// Nil-receiver safe.
func (cm *configMetrics) SetBuiltinDefaultStates(states map[string]config.BuiltinDefaultState) {
	if cm == nil {
		return
	}
	for _, key := range config.BuiltinDefaultKeys() {
		st, ok := states[key]
		for _, state := range config.BuiltinStates() {
			v := 0.0
			if ok && st.State == state {
				v = 1
			}
			cm.BuiltinDefaultState.WithLabelValues(key, state).Set(v)
		}
	}
}

// SetConfigShape publishes the two whole-tree size maxima of the config
// just committed: da_config_max_tenants_per_file and
// da_config_max_mapping_keys. Called on every commit, including one that
// shrinks the tree, so the gauges follow the config down as well as up.
func (cm *configMetrics) SetConfigShape(s configShape) {
	cm.MaxTenantsPerFile.Set(float64(s.maxTenantsPerFile))
	cm.MaxMappingKeys.Set(float64(s.maxMappingKeys))
}

// SetInitialLoadDuration records how long the startup load took.
// Called once, by LoadInitial, when that load succeeds.
func (cm *configMetrics) SetInitialLoadDuration(d time.Duration) {
	cm.InitialLoadDuration.Set(d.Seconds())
}

// SetUnreadableFiles publishes one walk's TreeScan.Unreadable as
// da_config_unreadable_files{reason} AND as the `unreadable` half of
// da_config_defaults_unusable (the `_defaults` files among those entries,
// stat_error / read_error / special_file only). Every series is re-Set, the
// absent ones to 0, so both follow the tree back down once the files are
// readable again.
//
// ⛔ The defaults half is set HERE, per walk, not at commit. A dropped entry
// is in no TreeScan map, so it is not a change-detection input (hierarchical
// mode compares Files' count and hashes, flat mode the Composite): deleting
// a dangling `_defaults.yaml`, or adding one beside a tree that does not
// otherwise move, changes nothing a reload would be scheduled for — a value
// set at commit would stay stale in both directions (a critical alert that
// never resolves, or one that never fires). The walk always knows.
//
// Called by scanDirTreeAt on every walk that returns a scan — including one
// scanVerdict then rejects, so a tree whose every file is unreadable shows
// them beside scan_failures{empty_tree}. A walk that itself fails (the root
// is missing or not a directory) returns no scan and leaves both as they
// were; scan_failures{walk_error} and ConfigScanFailing cover that state.
// Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) SetUnreadableFiles(us []config.UnreadableFile) {
	if cm == nil {
		return
	}
	var stat, read, walk, special, defaults int
	for _, u := range us {
		switch u.Reason {
		case config.UnreadableStatError:
			stat++
		case config.UnreadableReadError:
			read++
		case config.UnreadableSpecialFile:
			special++
		case config.UnreadableWalkError:
			walk++
			continue // a directory, never a defaults file
		}
		if confdname.IsDefaults(path.Base(u.RelKey)) {
			defaults++
		}
	}
	cm.UnreadableFiles.WithLabelValues(config.UnreadableStatError).Set(float64(stat))
	cm.UnreadableFiles.WithLabelValues(config.UnreadableReadError).Set(float64(read))
	cm.UnreadableFiles.WithLabelValues(config.UnreadableWalkError).Set(float64(walk))
	cm.UnreadableFiles.WithLabelValues(config.UnreadableSpecialFile).Set(float64(special))
	cm.DefaultsUnusable.WithLabelValues(scrape.DefaultsUnusableReasonUnreadable).Set(float64(defaults))
}

// SetDefaultsParseFailures publishes the `parse_failure` half of
// da_config_defaults_unusable: how many `_defaults` files the config
// being committed rejected as unparseable. parseFailed is the commit's
// flatScanState.parseFailed (scan keys). Only `_defaults` files count
// (confdname.IsDefaults, the predicate the walker classifies with), at any
// level: a nested one drops its subtree's block the way the root one drops
// everybody's.
//
// Set at commit, unlike the `unreadable` half (see SetUnreadableFiles),
// because only the flat build parses a `_` file — and here commit-time is
// exact: a broken file IS in Files with its hash, so fixing, replacing or
// deleting it moves the hash or the file count, which schedules the reload
// whose commit re-Sets this. Held for as long as the file stays broken —
// da_config_parse_failure_total, by contrast, moves only when a reload reads
// the file, so an increase() over it decays to 0 while the defaults are
// still gone.
// The same list re-Sets da_config_platform_files_unusable: the root
// platform files other than `_defaults` among them (rootPlatformFilesIn).
// Nil-receiver safe (see IncParseFailure).
func (cm *configMetrics) SetDefaultsParseFailures(parseFailed []string) {
	if cm == nil {
		return
	}
	var broken int
	for _, k := range parseFailed {
		if confdname.IsDefaults(path.Base(k)) {
			broken++
		}
	}
	cm.DefaultsUnusable.WithLabelValues(scrape.DefaultsUnusableReasonParseFailure).Set(float64(broken))
	cm.PlatformFilesUnusable.Set(float64(rootPlatformFilesIn(parseFailed)))
}

// SetLastReloadSuccessful re-Sets da_config_last_reload_successful:
// 1 when the last load or reload attempt left a committed config that answers
// for the source, 0 when it failed. Nil-receiver safe.
func (cm *configMetrics) SetLastReloadSuccessful(ok bool) {
	if cm == nil {
		return
	}
	v := 0.0
	if ok {
		v = 1
	}
	cm.LastReloadSuccessful.Set(v)
}

// rootPlatformFilesIn counts the scan keys of keys that are root platform
// files other than `_defaults`: a `_`-prefixed name at the conf.d
// root. Such a file may carry `profiles:` (any platform file may, see
// applyBoundaryRules) and `tenants:` entries; a nested one is never merged.
func rootPlatformFilesIn(keys []string) int {
	n := 0
	for _, k := range keys {
		if base := path.Base(k); base == k && confdname.IsReserved(base) && !confdname.IsDefaults(base) {
			n++
		}
	}
	return n
}
