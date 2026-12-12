package main

import (
	"fmt"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/jonboulle/clockwork"

	"github.com/vencil/threshold-exporter/pkg/confdname"
	"github.com/vencil/threshold-exporter/pkg/config"
	"github.com/vencil/threshold-exporter/pkg/tenantid"
)

// ============================================================
// ConfigManager — supports both single-file and directory mode
// ============================================================

// flatScanState bundles the v2.1.0 incremental-reload caches used by the
// flat-mode pipeline (`scanDirTreeAt` + `incrementalLoadFrom`). Per-file
// SHA-256 + parsed partial config + mtime fast-path stat. nil maps when
// the manager is in single-file mode or has not yet completed its first
// directory scan.
type flatScanState struct {
	hashes  map[string]string          // filename → SHA-256
	configs map[string]ThresholdConfig // filename → parsed partial config
	mtimes  map[string]fileStat        // filename → mtime+size for quick skip (v2.1.0)

	// tree is the *treeScan the last COMMIT was built from — or a later quiet
	// tick's scan of the same bytes (adoptQuietScan, #4632) — and the prior of
	// the next scan (#1568). It is retained here, next to `hashes` and
	// `configs`, and installed with them by installConfig. Correctness of
	// the partial reuse in commitFlatFrom does not depend on that pairing —
	// the reuse is gated on `hashes[k] == scan.Files[k].Hash`, so a prior
	// from an older commit only costs a disk read per file whose bytes the
	// walker did not cache. Keeping the three together is what makes the
	// quiet tick stat-only: every unchanged file is a fast-path hit AND a
	// partial-cache hit.
	//
	// ⛔ It is the scan itself, never a prior rebuilt from `hashes`+`mtimes`
	// (the shape the flat wrapper in scan_wrappers_test.go still uses): a
	// rebuilt prior carries no tenant declarations, so the mtime fast-path
	// would drop every unchanged tenant from the hierarchy on every quiet
	// tick.
	tree *treeScan

	// parseFailed is the sorted scan keys (root-relative slash paths, the
	// keys of `hashes`) of the files whose bytes in this commit's scan did
	// not parse (#2069) — those bytes are not in the config, and neither are
	// the tenants the file declared (on every load path since #1980): the
	// walker's TreeFile.ParseFailed, plus the `_`-prefixed files the flat
	// build rejected. It is served by GET /api/v1/config/identity next to
	// lastHash.
	//
	// ⛔ IT TRAVELS WITH THE COMMIT, NOT BESIDE IT. installConfig writes
	// m.flat, m.lastHash and m.lastReload in ONE lock window, and the
	// identity accessor reads them in one RLock; a reader therefore never
	// pairs this set with another reload's hash. reloadMu (#2122) orders
	// reloads but readers never take it, so a set published in a window of
	// its own would still be readable beside the previous commit's hash;
	// the pairing is guaranteed by the shared lock window, not by reload
	// ordering. da_config_parse_failure_total cannot stand in for
	// it: that counter is bumped by every scan of a broken file, before and
	// without any commit (#2132).
	parseFailed []string

	// rejected is config.RejectedShownCache.Shown of the commit's scan and build
	// (#2065): tenant → key → the effective resolver's value_rejected or
	// spelling_duplicate (#2031) verdict on it. Read by the values-not-served audit
	// (config_values_not_served.go). On the flat incremental path, whose tree
	// holds no `_defaults` file, only spelling_duplicate.
	rejected map[string]map[string]string
}

// hierarchyState bundles the v2.7.0+ ADR-016/017 hierarchical-mode caches.
// `enabled` is auto-detected on first load: if the tree walk finds at
// least one `_defaults.yaml` at any depth AND the top-level scan path is a
// directory, we keep hierarchical state populated alongside the flat
// state. A reload always produces both views from ONE walk (#1568), so
// the two can no longer disagree about which files exist.
//
// When `enabled` is false, diffAndReload falls back to incrementalLoadFrom
// (flat path). The state is still populated by a cold load of a tree that
// has tenants, and each flat incremental commit keeps tenantSources and
// hashes current and drops the merged_hash of a tenant whose source moved:
// it is the prior the tick that enables hierarchical mode classifies
// against. graph, parsedDefaults, platform and profiles are the cold load's.
//
// All fields atomic-swap together at the end of diffAndReload under
// `ConfigManager.mu.Lock()`. A desync between, e.g., `hashes[X]=H_new`
// and `parsedDefaults[X]=parse(H_old)` would cause
// classifyDefaultsNoOpEffect (Issue #61) to compute against the wrong
// baseline. See `installNewHierarchyState` in config_debounce.go.
//
// Memory: ~432 `_defaults.yaml` × ~2KB parsed dict ≈ 1MB at the
// 1000-tenant baseline; scales linearly with tree size.
type hierarchyState struct {
	enabled        bool
	tenantSources  map[string]string         // tenantID → absolute tenant file path
	hashes         map[string]string         // absolute Clean path → 64-char SHA-256
	mergedHashes   map[string]string         // tenantID → 16-char merged_hash
	graph          *InheritanceGraph         // defaults↔tenants dependency map
	parsedDefaults map[string]map[string]any // absolute Clean path → parsed defaults dict
	// platform is the root platform files' `tenants:` blocks the
	// mergedHashes above were computed with (#2019), in merge order.
	platform []config.PlatformTenants
	// profiles is the root platform files' `profiles:` set the mergedHashes
	// above were computed with (#2117) — a tenant's `_profile` fills in keys
	// on /metrics (ApplyProfiles), so it is part of what merged_hash hashes.
	profiles *config.PlatformProfiles
	// withholdBuiltin is the last commit's TreeScan.RootBuiltinWithheld
	// (#3832): merged_hash leaves the built-in layer out while it holds.
	withholdBuiltin bool
	// mergeRetry is the tenants whose merged_hash recompute failed to READ
	// a file on a reload tick (#2100). Their mergedHashes entry is the
	// last-known-good value, but hashes/graph/platform above already hold
	// that tick's inputs — so detectChange compares equal on the next tick
	// and no reload runs. tickOnce retries these tenants on every tick that
	// detects no change (retryFailedMergedHashes), and classifyTenant does
	// on a tick that does reload. nil = none.
	//
	// ⛔ Every writer builds a new map (copy-on-write) — the same for
	// mergedHashes — because snapshotPriorState hands both out to readers
	// that use them after m.mu is released.
	mergeRetry map[string]struct{}
	// gen counts installs of this state (reload, cold load, merged_hash
	// retry). retryFailedMergedHashes installs only if it is unchanged since
	// its snapshot, so a result computed from a superseded state is dropped.
	//
	// It is the SECOND guard, behind reloadMu: every reload holds reloadMu,
	// and so does the retry, so under today's lock order the only install
	// that can land between the retry's snapshot and its install is a
	// direct Load (the cold path takes no reloadMu) — which production runs
	// only at startup, before WatchLoop. No production path reaches it
	// today. It stays because it is what keeps a retry from overwriting a
	// newer state if an install ever runs outside reloadMu (a future caller
	// of Load, or a change to the lock order). Pinned by
	// TestReload_MergeRetry_ParkedAcrossDirectLoad, which calls Load
	// directly; not exercised by any production-path test.
	gen uint64

	// unreachableInherited is tenantID → sorted keys that the tenant's
	// subtree defaults chain supplies but that NO emitter can iterate
	// (absent from both `cfg.Defaults` and `cfg.OptionalOverrides`):
	// config.FlatBuild.UndeliverableKeys, the set da-guard's
	// subtree_default_undeliverable reads too (#3379).
	//
	// ⛔ It lives HERE, next to tenantSources, so the undeliverable audit reads
	// both from one lock window. Pairing reload N's config with reload
	// N+1's diagnosis is exactly the failure the tenantSources snapshot
	// exists to prevent. (#1569) reloadMu (#2122) now keeps reloads from
	// overlapping, but the one-window read is still what guarantees the
	// pair: the hierarchy plane and the config are installed in different
	// m.mu windows even within one reload.
	unreachableInherited map[string][]string
}

// debouncerState bundles the v2.7.0 Phase 3 burst-coalescing fields.
// `window` controls fsnotify storm absorption (50-200ms K8s ConfigMap
// symlink rotation + safety margin). 0 disables debouncing and restores
// the v2.6.0 behavior (immediate reload per detected diff).
//
// `mu` is a separate mutex from `ConfigManager.mu` so a long-running
// reload doesn't block trigger registration; trigger accumulation is
// fast (just append to pendingReasons + reset timer).
type debouncerState struct {
	window         time.Duration
	timer          clockwork.Timer // current pending reload; nil when idle
	mu             sync.Mutex      // guards timer + pendingReasons
	pendingReasons []string        // accumulates reload triggers during a window
	fired          uint64          // count of fires; read via DebounceFiredCount()
	// expiryTimer reloads at the committed config's ValidUntil (#4263):
	// the next `expires:` of the tree, after which the tree answers
	// differently and must be merged again. Guarded by mu.
	expiryTimer clockwork.Timer
}

// builtinCommit is what one load did with the built-in defaults layer
// (#3832): the keys it gave the platform's value (config.MergeFlatAt's
// seeded keys, FlatBuild.BuiltinSeeded) and whether the layer was withheld
// (TreeScan.RootBuiltinWithheld). commitConfig turns it into
// da_config_builtin_default_state (#3831) through config.BuiltinStatesOf.
type builtinCommit struct {
	seeded   []string
	withheld bool
}

// ConfigManager handles loading and hot-reloading the config.
// Supports two modes:
//   - Single-file mode (legacy): reads one YAML file
//   - Directory mode: scans all *.yaml files in a directory and deep-merges
//
// In directory mode, ConfigManager supports incremental hot-reload (v2.1.0):
// per-file SHA-256 tracking + parsed config cache → only changed files are
// re-parsed on each reload cycle, then all cached partials are merged.
type ConfigManager struct {
	path  string // file path or directory path
	isDir bool   // true = directory mode
	// decodeSrc is the path-encoded ConfigMap mount that path is decoded
	// from before each walk (-config-decode-dir, #4266; config_decode.go).
	// "" = path is read as it is.
	decodeSrc  string
	mu         sync.RWMutex
	config     *ThresholdConfig
	loaded     bool
	lastReload time.Time
	lastHash   string // SHA-256 composite hash for change detection

	// builtin is what the committed config did with the built-in layer
	// (#3831): installed with m.config in installConfig's lock window, and
	// read by the tenant-only patch of the flat incremental reload, whose
	// Defaults are the previous commit's.
	builtin builtinCommit

	// Config info metric state (v2.3.0)
	configSource string // "configmap", "operator", or "git-sync"
	gitCommit    string // git commit hash from .git-revision file, or ""

	// afterCommitUnlock is a TEST-ONLY seam fired by commitConfig as the
	// first statement after installConfig releases m.mu (#1521). Nil in
	// production. Read inside that same lock window so a concurrent
	// SetAfterCommitUnlockForTest can never race the read; per-manager
	// rather than package-level so `t.Parallel()` tests do not share it.
	afterCommitUnlock func()

	// afterHierarchyInstall is a TEST-ONLY seam fired by
	// installNewHierarchyState between its two lock windows: after the
	// hierarchy plane is installed and m.mu released, before commitFlatFrom
	// installs the service config (#2122). Nil in production. Read inside
	// the first window, per-manager — same contract as afterCommitUnlock.
	afterHierarchyInstall func()

	// reloadMu serialises whole reloads (#2122). A hierarchical reload
	// writes the manager in TWO m.mu windows (installNewHierarchyState:
	// hierarchy plane, then the service config via commitFlatFrom). Two
	// overlapping reloads could interleave hierW → hierB → flatB → flatW:
	// the collector then serves W while m.hierarchy.hashes says B, and
	// detectChange (which compares against hierarchy.hashes) never sees a
	// reason to reload again, so it does not heal. Holding reloadMu across
	// the whole reload makes the two windows of one reload contiguous
	// relative to any other reload.
	//
	// ⛔ Taken ONLY at the outermost reload entries (fireDebounced, the
	// window<=0 branch of triggerDebouncedReload, and the single-file
	// tick's reload, #4263) — and, in decode mode (#4266), around the watch
	// tick's decode of the ConfigMap mount and its walk (detectChange), the
	// one write to the tree a reload reads. sync.Mutex is not
	// reentrant, and the reload internals call each other (diffAndReload →
	// Load, incrementalLoadFrom → fullDirLoadFrom, …), so taking it lower
	// down would self-deadlock. Lock order: reloadMu is the OUTERMOST lock —
	// it is acquired while holding none of m.mu, debounce.mu or
	// undeliverable.mu, and each of those is taken and released inside it.
	// Scrapes only take m.mu, so they never wait on it.
	reloadMu sync.Mutex

	// undeliverable tracks what the subtree-undeliverable audit last put in
	// the log, so a persistent condition is stated once per change instead of
	// once per config commit. See config_subtree_undeliverable.go.
	undeliverable undeliverableLogState
	// disabledUndeclared is the same memory for the WARN about a subtree
	// `disable` of a key with no root value to serve (#3379): stated once
	// per change of that set, like the ERROR above.
	disabledUndeclared undeliverableLogState

	// valuesNotServed tracks what the values-not-served audit last put in
	// the log (#2065); see config_values_not_served.go.
	valuesNotServed valuesNotServedLogState
	// keysUnread is the same memory for the line naming the keys no row of
	// this exporter reads (ADR-038 §11); see config_values_not_served.go.
	keysUnread valuesNotServedLogState
	// valuesNotServedCache keeps the audit's per-tenant verdicts between
	// commits (#2065); see config_values_not_served.go.
	valuesNotServedCache valuesNotServedCache
	// rejectedShown is the config.RejectedShownCache kept across commits, so
	// a reload resolves only the tenants under a refused value whose files
	// moved (#2065).
	rejectedShown config.RejectedShownCache

	// onReloadTenantParse is a test seam, nil in production (#2153): called
	// once per tenant-file parse a reload tick's merges make (classifyAndCount
	// → tenantFilesOnce.onParse). On this manager, not a package global, so a
	// parallel test observes only its own manager's ticks. Set it before the
	// tick; it is read on the reloading goroutine.
	onReloadTenantParse func(absPath string)

	// reloadMergeRead is a test seam, nil in production (#2100): the file
	// read a reload tick's merged_hash recompute makes — the tenant file and
	// every defaults-chain file (classifyAndCount → tenantFilesOnce.read).
	// nil means config.ReadConfFile. It exists so a test can fail exactly the
	// recompute's read while the tree scan (which carries an unmoved file by
	// its mtime, unread) succeeds — the shape of a transient read failure.
	// Per-manager, set before the tick, read on the reloading goroutine —
	// same contract as onReloadTenantParse.
	reloadMergeRead func(absPath string) ([]byte, error)

	// walkNow is the conf.d walk's clock, nil in production (= time.Now;
	// #4458): the instant the mtime fast-path ages a file's KERNEL mtime
	// against (config.TreeScanMtimeGuard). Deliberately not `clock`: a
	// clockwork.FakeClock is not comparable to kernel mtimes, so wiring the
	// walk to it would turn every fake-clock test into a cold re-read. A
	// test that depends on whether a file is inside or past the guard sets
	// it from the file's own mtime (pinWalkClock), so the verdict no longer
	// rides on how long the test took or on what the wall clock reads.
	// It is the walk's whole clock (ScanOptions.Now), so it also stamps
	// ObserveScanElapsed and SetLastScanComplete: a test that pins it reads
	// the file's mtime back from the last-scan-complete gauge.
	// Per-manager, set before the tick, read on the reloading goroutine —
	// same contract as onReloadTenantParse.
	walkNow func() time.Time

	// clock abstracts time.NewTicker / time.AfterFunc so tests can drive
	// the WatchLoop ticker + debounce timer deterministically with a
	// clockwork.FakeClock instead of time.Sleep'ing for real wall-clock
	// elapses. Production constructors plug in clockwork.NewRealClock();
	// test code uses SetClock to swap in a FakeClock and then
	// `Advance(window)` to fire timers synchronously. Origin: TRK-011
	// deeper applied to exporter (mirrors PR #354 in tenant-api).
	//
	// #3368: it is also the instant every schedule resolve of this manager
	// reads (Now) — /metrics, /config and the values-not-served audit — so
	// a test that sets a fake one pins `window:` / `expires:` for all three.
	// Guarded by mu: read through getClock, written by SetClock.
	clock clockwork.Clock

	// metrics is this manager's *configMetrics instance. Production
	// constructors plug in the package-level singleton via
	// getConfigMetrics() so production behavior is unchanged. Tests can
	// swap a fresh instance via SetMetrics for parallel-safe observation
	// — foundation for #4a (drop withIsolatedMetrics global swap).
	//
	// Until follow-up PRs convert all ConfigManager methods + scanner
	// signatures to use this field, the global getConfigMetrics()
	// helpers are still in use by callsites. The field exists today
	// as the injection seam.
	metrics *configMetrics

	// logger is this manager's *log.Logger instance. Production
	// constructors plug in log.Default() so production behavior is
	// unchanged (every log.Printf in the package code today writes to
	// log.Default's writer; routing through m.logger is a no-op for
	// production). Tests can swap a per-test logger writing to a
	// captured bytes.Buffer via SetLogger for parallel-safe log
	// capture — foundation for #4b (drop log.SetOutput global swap).
	//
	// Until follow-up PRs convert all log.Printf callsites in package
	// methods to m.getLogger().Printf and add WithLogger variants for
	// scanner free functions, the package-level log.Default() is still
	// the routing destination. The field exists today as the injection
	// seam.
	logger *log.Logger

	// freeOSMemAfterReload, when true, makes the reload pipeline call
	// runtime/debug.FreeOSMemory() after each diffAndReload so the Go
	// runtime returns idle heap pages to the OS instead of holding the
	// high-water mark. Opt-in lever for #459 (sys_bytes / heap_idle creep
	// under sustained reload); default false = unchanged behavior. Set
	// once at startup from the -free-os-mem-after-reload flag, before
	// WatchLoop starts.
	freeOSMemAfterReload bool

	// Sub-struct field groups — v2.8.0 PR-5 decomposed the original
	// 14-mixed-fields ConfigManager into named concerns. Field accesses
	// across the codebase use `m.flat.X` / `m.hierarchy.X` / `m.debounce.X`
	// for clarity at the call site.
	flat      flatScanState
	hierarchy hierarchyState
	debounce  debouncerState
}

// DefaultDebounceWindow is the default burst-coalescing window (the
// --scan-debounce flag's default). Chosen to match fsnotify storms from K8s ConfigMap volume
// symlink rotation (~50-200ms) with a safety margin; tunable via the
// --scan-debounce flag (see main.go) and overridable for tests via
// NewConfigManagerWithDebounce.
const DefaultDebounceWindow = 300 * time.Millisecond

// NewConfigManagerWithDebounce constructs a ConfigManager with a custom
// debounce window. Pass 0 to disable debouncing (WatchLoop reloads
// synchronously on every detected diff, matching v2.6.0 behavior). Used by
// tests to inject a 1ms window for deterministic batch assertions.
func NewConfigManagerWithDebounce(path string, debounceWindow time.Duration) *ConfigManager {
	info, err := os.Stat(path)
	isDir := err == nil && info.IsDir()

	return &ConfigManager{
		path:     path,
		isDir:    isDir,
		clock:    clockwork.NewRealClock(),
		metrics:  getConfigMetrics(),
		logger:   log.Default(),
		debounce: debouncerState{window: debounceWindow},
	}
}

// SetClock swaps the clock used by WatchLoop's ticker + the debounce
// timer, and the instant Now returns (the scrape's, #3368). Test-only — production code constructs managers via
// NewConfigManagerWithDebounce which installs a real clock. Calling
// this AFTER WatchLoop has started is undefined (the ticker is bound
// to whichever clock was current at NewTicker time).
func (m *ConfigManager) SetClock(c clockwork.Clock) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.clock = c
}

// getClock returns the manager's clock, read under m.mu like every other
// access to it; a manager built without one (a test's struct literal) gets
// a real clock installed on first use. Never call it with m.mu held.
func (m *ConfigManager) getClock() clockwork.Clock {
	m.mu.RLock()
	c := m.clock
	m.mu.RUnlock()
	if c != nil {
		return c
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.clock == nil {
		m.clock = clockwork.NewRealClock()
	}
	return m.clock
}

// SetMetrics swaps the *configMetrics instance this manager bumps.
// Test-only — production code receives the package-level singleton
// from the constructor. Tests use this to inject a fresh instance for
// parallel-safe observation; mirrors SetClock. Foundation for #4a.
func (m *ConfigManager) SetMetrics(metrics *configMetrics) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.metrics = metrics
}

// getMetrics returns m.getMetrics(), lazy-initializing to the global
// singleton if the constructor was bypassed (test struct-literal
// pattern). Always returns a non-nil pointer so callers can write
// `m.getMetrics().IncReloadTrigger(...)` without nil-panic worry.
func (m *ConfigManager) getMetrics() *configMetrics {
	m.mu.RLock()
	mm := m.metrics
	m.mu.RUnlock()
	if mm != nil {
		return mm
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.metrics == nil {
		m.metrics = getConfigMetrics()
	}
	return m.metrics
}

// SetLogger swaps the *log.Logger this manager writes Printf calls to.
// Test-only — production code receives log.Default() from the
// constructor. Tests use this to inject a per-test logger writing to a
// captured bytes.Buffer for parallel-safe log capture; mirrors
// SetMetrics. Foundation for #4b.
func (m *ConfigManager) SetLogger(logger *log.Logger) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.logger = logger
}

// SetAfterCommitUnlockForTest installs a callback fired by commitConfig
// as the FIRST statement after installConfig releases m.mu (#1521).
//
// ⛔ Test-only, and narrow on purpose. It exists to make one specific
// regression observable: the commit-time audit (config_subtree_undeliverable.go,
// the #1521 divergence audit until #1957) must judge the state it
// just installed against the hierarchy AS IT STOOD IN THAT LOCK WINDOW,
// not against whatever the live manager holds by the time the audit runs.
// Adversarial review measured that moving that read back outside the lock
// left the entire package green, so the invariant had no test at all. A
// callback here lets a test change the live hierarchy in exactly the
// instant that separates the two implementations.
//
// Per-manager rather than package-level so `t.Parallel()` tests never
// share it, and read back under m.mu (in installConfig) so setting it
// cannot race the read.
func (m *ConfigManager) SetAfterCommitUnlockForTest(fn func()) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.afterCommitUnlock = fn
}

// SetAfterHierarchyInstallForTest installs a callback fired by
// installNewHierarchyState after the hierarchy plane is installed and m.mu
// released, and before commitFlatFrom installs the service config (#2122).
//
// ⛔ Test-only. It pins a reload in the one instant where the two planes
// disagree, which is what lets a test start a second reload there and
// prove reloadMu keeps it out. Without a hook that instant is a few
// microseconds wide and a race test would pass by luck either way.
// Per-manager and read back under m.mu, like SetAfterCommitUnlockForTest.
func (m *ConfigManager) SetAfterHierarchyInstallForTest(fn func()) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.afterHierarchyInstall = fn
}

// getLogger returns m.logger, lazy-initializing to log.Default() if
// the constructor was bypassed (test struct-literal pattern). Always
// returns a non-nil pointer so callers can write
// `m.getLogger().Printf(...)` without nil-panic worry. Mirrors
// getMetrics.
func (m *ConfigManager) getLogger() *log.Logger {
	m.mu.RLock()
	lg := m.logger
	m.mu.RUnlock()
	if lg != nil {
		return lg
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.logger == nil {
		m.logger = log.Default()
	}
	return m.logger
}

// SetFreeOSMemAfterReload toggles the post-reload runtime/debug.FreeOSMemory()
// call (#459). Production wires this from the -free-os-mem-after-reload flag
// in main(); call it before WatchLoop starts. Default (never called) is
// false, preserving the pre-#459 behavior where the Go runtime decides
// return-to-OS pacing on its own.
func (m *ConfigManager) SetFreeOSMemAfterReload(enabled bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.freeOSMemAfterReload = enabled
}

// freeOSMemEnabled reads the lever under RLock. Mirrors getMetrics/getLogger:
// the flag is set once before WatchLoop starts, but the read happens on the
// reload goroutine, so the RLock keeps the race detector quiet against a
// test that toggles it concurrently.
func (m *ConfigManager) freeOSMemEnabled() bool {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.freeOSMemAfterReload
}

// Mode returns "directory" or "single-file" for diagnostics.
func (m *ConfigManager) Mode() string {
	if m.isDir {
		return "directory"
	}
	return "single-file"
}

// commitConfig installs a freshly-loaded ThresholdConfig + composite
// hash into the manager under m.mu.Lock, then runs the post-commit
// hooks (config-source detection + stats log). Shared by Load,
// fullDirLoad, and incrementalLoadFrom — every loader's "atomic swap"
// step now goes through this single seam.
//
// flatScan.hashes != nil signals "I have a new flat-scan snapshot to
// install"; nil leaves m.flat untouched (single-file Load path). The
// snapshot is shallow-copied into m.flat — caller may mutate after
// commitConfig returns.
//
// logHeader is the human-readable banner inserted into the
// "Config loaded (...)" log line.
func (m *ConfigManager) commitConfig(cfg *ThresholdConfig, hash string, flatScan *flatScanState, builtin builtinCommit, logHeader string) {
	// Detect config source mode and git commit (v2.3.0). Refreshed on
	// every commit because git-sync may rotate .git-revision between
	// reloads. Done BEFORE the lock so the .git-revision disk read never
	// blocks scrape readers; the results are then written under m.mu so
	// GetConfigInfo (RLock) never observes an unsynchronised write, and
	// config + config-info land in one consistent lock window.
	configSource, gitCommit := m.detectConfigSource()

	hierTenantSources, unreachableInherited, parsedDefaults, afterUnlock := m.installConfig(
		cfg, hash, flatScan, builtin, configSource, gitCommit)
	if afterUnlock != nil {
		// Test-only seam, and it must stay the FIRST statement after the
		// swap: it exists so a test can mutate the live hierarchy in the
		// one instant that separates "snapshot taken inside the lock" from
		// "snapshot taken afterwards". Anything inserted above it that
		// reads m.hierarchy would slip past the check.
		afterUnlock()
	}
	// #4263: the tree answers differently from its next `expires:` on —
	// merged again then (armExpiryReload); the instant is exported, so a
	// merge that does not commit is told (ConfigExpiryRebuildOverdue).
	m.armExpiryReload(cfg)
	m.getMetrics().SetValidUntil(cfg.ValidUntil())

	logConfigStats(m.getLogger(), cfg, logHeader)
	warnInvalidTenantIDs(m.getLogger(), cfg)

	// #2153: the size maxima of what was just committed. Directory mode
	// measures the per-file partials; single-file Load measures its one
	// file itself, before ApplyProfiles folds profile keys into the tenant
	// maps (the merged cfg here would overstate a tenant's own mapping).
	// #2859: the entries that still write `_metadata` as a string.
	publishMetadataStringForm(m.getMetrics(), m.getLogger(), metadataStringFormOf(cfg, flatScan))
	// #3269: the reserved keys written with a schedule, whose `default`
	// alone is read.
	defaultOnly, notApplied := scheduledReservedOf(cfg, flatScan, m.path, parsedDefaults)
	warnScheduledReserved(m.getLogger(), defaultOnly, notApplied)
	// #2914: routing-layer keys in a threshold profile, which the expansion
	// ignores.
	publishProfileRoutingKeys(m.getMetrics(), m.getLogger(), profileRoutingKeysOf(cfg, flatScan, m.path))
	// #3831: what this config does with each built-in key, by the one
	// derivation `da-guard effective` reports too (config.BuiltinStatesOf).
	m.getMetrics().SetBuiltinDefaultStates(config.BuiltinStatesOf(cfg, builtin.seeded, builtin.withheld))
	if flatScan != nil {
		m.getMetrics().SetConfigShape(configShapeOfFiles(flatScan.configs))
		// #2592: the `_defaults` files this commit could not parse — state,
		// not an event, so a broken root `_defaults.yaml` stays visible for
		// as long as its block is missing. The UNREADABLE ones are set per
		// walk instead (scanDirTreeAt → SetUnreadableFiles): a dropped file is
		// not a change-detection input, so no commit follows its removal.
		m.getMetrics().SetDefaultsParseFailures(flatScan.parseFailed)
	}

	// #1521: the flat scanner that produced `cfg` is not recursive while
	// the hierarchical scanner behind the committed hierarchy
	// (tenantSources / mergedHashes) is. Compare the two
	// tenant populations here — this is the only site in the package that
	// assigns m.config, so hooking the audit in means every publishing
	// path (Load, fullDirLoad, incrementalLoadFrom, and diffAndReload via
	// installNewHierarchyState → fullDirLoad) is covered by construction
	// rather than by remembering to add a call. Observability only: it
	// never fails the commit — see config_subtree_undeliverable.go for why not.
	m.auditSubtreeUndeliverable(hierTenantSources, unreachableInherited, logHeader)

	// #2065: the values this config holds that /metrics does not serve as
	// written — the resolver's own record and the build's refused subtree
	// values — as da_config_values_not_served{reason} and one WARN per
	// change. Outside m.mu, like the audit above; never on the scrape path.
	m.auditValuesNotServed(cfg, flatScan, logHeader)
}

// installConfig performs the atomic swap under m.mu and RETURNS the
// hierarchical tenant population and the parsed subtree defaults as they
// stood at that instant, together with the test-only after-unlock hook read
// in the same window.
//
// ⛔ The first return value is the whole reason this function exists, and
// the reason it is a return value rather than a comment. An earlier
// revision assigned m.config here and let the caller read
// m.hierarchy.tenantSources afterwards, outside the lock. Reloads were not
// serialised then — `fireDebounced` sets `debounce.timer = nil`, unlocks,
// and only then calls diffAndReload — so the audit could pair reload N's
// cfg with reload N+1's hierarchy and name a HEALTHY tenant as having no
// metrics, from the one check whose entire value is being trustworthy
// about that. reloadMu (#2122) now keeps reloads from overlapping, but it
// is held only by the debounced/synchronous reload entries, not by every
// caller of commitConfig; the snapshot keeps the audit's pair correct by
// construction instead of by the call graph.
//
// ⛔ The fix was originally a comment saying "read this inside the lock",
// and adversarial review measured what that was worth: moving the read
// back out to its own RLock left the whole package green — no test could
// tell. Returning the snapshot moves the invariant into the signature,
// where deleting it is an edit a reviewer sees rather than one that looks
// like tidying. `TestDivergenceAudit_SnapshotIsTakenInsideTheLockWindow`
// covers the remaining shape (a re-read placed after the swap).
func (m *ConfigManager) installConfig(
	cfg *ThresholdConfig, hash string, flatScan *flatScanState, builtin builtinCommit,
	configSource, gitCommit string,
) (hierTenantSources map[string]string, unreachable map[string][]string, parsedDefaults map[string]map[string]any, afterUnlock func()) {
	at := m.Now() // before the lock: Now takes m.mu
	m.mu.Lock()
	defer m.mu.Unlock()
	m.config = cfg
	m.builtin = builtin
	m.loaded = true
	m.lastReload = at
	m.lastHash = hash
	if flatScan != nil {
		m.flat = *flatScan
	}
	m.configSource = configSource
	m.gitCommit = gitCommit
	return m.hierarchy.tenantSources, m.hierarchy.unreachableInherited, m.hierarchy.parsedDefaults, m.afterCommitUnlock
}

// Load loads config from either a single file or a directory.
//
// Directory mode delegates to the single fullDirLoad path also used by the
// watch loop's cold start (no flat cache yet → fullDirLoadFrom on the
// reload's own scan). Sharing it means the
// initial commit uses the same composite-hash construction (scanDirTreeAt
// hash-of-hashes) that the first watch tick recomputes — so the first tick no
// longer sees a phantom change against a differently-built byte composite — and
// the flat cache plus the retained scan are populated up front so the next
// tick can take the mtime fast-path instead of a full rebuild. fullDirLoad
// already runs the same ApplyProfiles + issue-#127 duplicate-tenant reject +
// commitConfig sequence this path used to inline (mergePartialConfigs
// initialises every map).
//
// #4414: every call re-Sets da_config_last_reload_successful — 1 when it
// commits, 0 when it fails (the last good config keeps serving).
func (m *ConfigManager) Load() (err error) {
	defer func() { m.getMetrics().SetLastReloadSuccessful(err == nil) }()
	if m.isDir {
		return m.fullDirLoad()
	}

	cfg, hash, err := loadFile(m.path)
	if err != nil {
		return err
	}

	// Ensure maps are initialized (single-file loadFile may leave them nil).
	if cfg.Defaults == nil {
		cfg.Defaults = make(map[string]float64)
	}
	if cfg.Tenants == nil {
		cfg.Tenants = make(map[string]map[string]ScheduledValue)
	}
	if cfg.StateFilters == nil {
		cfg.StateFilters = make(map[string]StateFilter)
	}
	if cfg.Profiles == nil {
		cfg.Profiles = make(map[string]map[string]ScheduledValue)
	}
	// #2153: measured before ApplyProfiles — see commitConfig.
	shape := configShapeOf(&cfg)

	// #3832: the single file is the root carrier, read and parsed (an
	// error returned above), so the built-in layer goes under its values —
	// after the shape, which is the file's as written.
	// The built-in layer and the profiles (v1.12.0), with the file's
	// `expires:` decided at this instant (#4263, config.SingleFileAt).
	cfg, seeded := config.SingleFileAt(cfg, m.Now(), m.getLogger().Printf)
	// #3556: directory mode logs this in applyBoundaryRules; the single file
	// applies no boundary rules, so it is logged here.
	config.WarnRefusedDimensionBases(m.path, cfg.Dimensions, m.getLogger())

	m.commitConfig(&cfg, hash, nil, builtinCommit{seeded: seeded}, fmt.Sprintf("Config loaded (%s)", m.Mode()))
	m.getMetrics().SetConfigShape(shape)
	return nil
}

// anyNestedKey reports whether any scan key names a file below the conf.d
// root. Keys are root-relative slash paths since #1521, so a separator IS the
// test — no path parsing required.
func anyNestedKey(groups ...[]string) bool {
	for _, g := range groups {
		for _, name := range g {
			if strings.Contains(name, "/") {
				return true
			}
		}
	}
	return false
}

// incrementalLoadFrom is the flat plane's incremental reload: it diffs the
// scan's per-file hashes against the cached state, re-parses only
// changed/added files, drops deleted ones, then rebuilds the merged config
// from the cached partials. Its only caller is scanAndCheckHierarchical
// (config_debounce.go), which hands it the scan it took to decide the path —
// so a flat-mode reload tick walks the tree once — and only after that scan
// passed the duplicate-tenant check (TreeScan.Conflict) and a flat cache was
// found to exist.
//
// ⛔ THERE IS NO SECOND ENTRY ON PURPOSE (#1577). `IncrementalLoad()` used to
// be one: a public method that walked the tree and called this directly,
// skipping the Conflict check the watch path runs first. No production code
// called it, but sixteen test files did, so they asserted on a path the
// exporter never takes — measured, it served a tenant declared in two files
// (err=nil, flat and hierarchical alike) while a full Load and the watch path
// both reject that tree. Tests drive reloads through diffAndReload now; a
// test that needs this function's behaviour on a state the watch path refuses
// to reach must build that scan itself and say so.
//
// ⛔ EVERY KEY BELOW IS A ROOT-RELATIVE SLASH PATH (scan.relHashes()), never
// the hierarchy plane's absolute keys: `anyNestedKey` and
// `isNestedPlatformFile` read a separator as "below the root", so an
// absolute key would make every file nested, redirect every reload into
// fullDirLoadFrom, and say nothing — no error, no WARN.
//
// ⛔ A SCAN WITH A `_defaults` CARRIER IS REFUSED, NOT HANDLED (#2593). The
// caller enters here only when `len(scan.Defaults) == 0` and hierarchical
// mode is off, and the walker puts every `IsDefaults` file — root or nested,
// selected or not, parseable or not — into `scan.Files` and `scan.Defaults`
// in the same step, so this scan holds no carrier key. Nor does the cached
// prior: every commit of a scan that held one went through fullDirLoadFrom
// or installNewHierarchyState, both of which turn hierarchical mode on, and
// it never turns off. So changed/added/removed never name a carrier here,
// and the code that used to handle one — the #1674 root-carrier redirect and
// the #1569 refused-set recomputation — could not run in production; it was
// reached only through the removed `IncrementalLoad()` and is gone. With no
// carrier, `Defaults`, `StateFilters`, `OptionalOverrides` and
// `MaxMetricsPerTenant` are empty on this path (applyBoundaryRules strips
// them from every other file), and the refused set has nothing to derive
// from. A scan that breaks this is a caller bug: refusing it keeps the
// previous config live, where proceeding would merge a carrier this function
// no longer knows how to select.
//
// ⚠️ BOTH HALVES OF THE SCAN ARE ASKED. `scan.Defaults` is what the caller
// branches on; the per-key test over `scan.Keys` asks the name itself
// (confdname.IsDefaults — the predicate the walker and the deleted redirect
// both used), so a walker that one day files a carrier in `Files` without
// `Defaults` is refused here too, where the deleted redirect would have
// caught it. One pass over a slice with no allocation, paid once per reload.
func (m *ConfigManager) incrementalLoadFrom(scan *treeScan) error {
	if len(scan.Defaults) != 0 {
		return fmt.Errorf(
			"incremental reload of %s was handed a scan with %d `_defaults` carrier(s); "+
				"only a tree with none reloads incrementally — refusing (previous config kept)",
			m.path, len(scan.Defaults))
	}
	for _, k := range scan.Keys {
		if confdname.IsDefaults(config.ScanKeyBase(k)) {
			return fmt.Errorf(
				"incremental reload of %s was handed a scan whose files include the `_defaults` carrier %s "+
					"but whose carrier set is empty; only a tree with none reloads incrementally — "+
					"refusing (previous config kept)",
				m.path, k)
		}
	}
	m.mu.RLock()
	prevHash := m.lastHash
	m.mu.RUnlock()

	// Quick check FIRST: composite hash unchanged → no work needed. The
	// three projection maps below are ~1000 entries each on a 1000-tenant
	// tree; building them before this check charged every quiet tick for
	// maps it then threw away (the bench gate's +37% bytes on
	// IncrementalLoad_1000_NoChange_MtimeGuard).
	compositeHash := scan.Composite
	// #4263: an unchanged tree is merged again once the committed config
	// has reached its next `expires:` (it answered for an earlier instant).
	if compositeHash == prevHash && !m.expiredCommit() {
		return nil
	}
	newHashes, newMtimes, dataCache := scan.RelHashes(), scan.RelMtimes(), scan.DataCache()

	// ⛔ A SCAN THAT FINDS NOTHING IS AN ERROR, NEVER AN EMPTY CONFIG.
	// `fullDirLoad` has always treated `len(perFileHashes) == 0` as a hard
	// error; this path did not, and the asymmetry was a silent total outage.
	// `diffFileHashes` classifies every known file as REMOVED, the merge of
	// nothing commits cleanly, and the watch loop logs
	// "Config reloaded (incremental, 0 changed, 0 added, N removed)" at INFO.
	// Measured on a symlinked `-config-dir` re-pointed at a directory holding
	// no YAML — an ordinary step of a blue/green or `..data` swap, no race
	// needed: the then-public `IncrementalLoad()` entry into this function
	// returned nil and `GetConfig().Tenants` went
	// from 1 to 0. Every tenant's thresholds vanish, every alert stops firing,
	// and nothing says so. (#1569 blind review.)
	//
	// Returning an error keeps the PREVIOUS config live, which is the
	// fail-safe direction: a stale threshold still protects, an absent one
	// does not.
	if len(newHashes) == 0 {
		return fmt.Errorf(
			"no .yaml files found in %s during incremental reload — refusing to "+
				"commit an empty config (previous config kept)", m.path)
	}

	// Phase 2: diff per-file hashes → identify changed/added/removed
	m.mu.RLock()
	oldHashes := m.flat.hashes
	oldConfigs := m.flat.configs
	oldParseFailed := m.flat.parseFailed
	m.mu.RUnlock()

	changed, added, removed := diffFileHashes(oldHashes, newHashes)

	// ⛔ #1521: a change under a SUBDIRECTORY takes the full path. This one is
	// not about the merge — it is about `m.hierarchy`, which this function
	// never refreshes (measured: zero references to it in this function, and
	// `tenantSources` has exactly two writers, neither on this path). A nested
	// tenant added here would land in the config with no inheritance chain
	// known for it, so `applySubtreeDefaults` could not give it the subtree
	// values `/effective` reports — presence without the right number, which is
	// the residual this ticket exists to close.
	//
	// ⚠️ Cost stated rather than hidden: nested trees lose the tenant-patch
	// fast path entirely. Flat trees — every deployment that never nests — are
	// unaffected, because no key contains a separator. The full load is fed
	// THIS scan (its hierarchy products are already there), not a second walk.
	if anyNestedKey(changed, added, removed) {
		return m.fullDirLoadFrom(scan)
	}
	// No root-carrier redirect here any more (#1674 added one, #2593 removed
	// it): a carrier cannot reach this function — see the refusal at its top.
	// The carrier selection (`_defaults.yml` becoming selected once its
	// `_defaults.yaml` sibling goes) is handled by the full load the
	// hierarchical reload runs, pinned by TestRootCarrierSelectionMovesOnReload.

	// Copy cache for mutation — deferred until after diff to avoid
	// unnecessary allocation when the per-file diff shows no changes
	// (composite hash collision or race condition edge case).
	newConfigs := make(map[string]ThresholdConfig, len(oldConfigs))
	for k, v := range oldConfigs {
		newConfigs[k] = v
	}

	// Phase 3: re-parse only changed + added files.
	// Reuse file bytes from scan phase (dataCache) to avoid double disk read.
	// ⛔ THE COPY IS LOAD-BEARING. `append(changed, added...)` reuses
	// `changed`'s backing array whenever it has spare capacity, and the sort
	// below then reorders `changed` IN PLACE. `patchFiles` further down rebuilds
	// the same list and got `[a.yaml, a.yaml]` — the changed file was never
	// applied. Measured on one reload that both adds a file and edits another:
	// `flat.configs["b.yaml"]` held the new value while the published config
	// kept the old one, with no log and no divergence ERROR; a restart gave the
	// new value. That is a K8s ConfigMap swap or a git-sync pull carrying two
	// files, which is the ordinary case.
	//
	// ⚠️ IT ONLY REPRODUCES WITH OPTIMISATIONS ON. Under `-gcflags=all=-N -l`
	// or `-race` the capacity works out differently and the alias disappears —
	// so does adding a `Printf` anywhere nearby. That is why nine rounds of
	// tests never saw it: it is invisible to exactly the builds a person
	// reaches for when investigating. Found by a randomised fast-path-vs-full-
	// load differential (9 of 300 seeds), not by reading. (#1569 blind review.)
	reparse := append(append([]string{}, changed...), added...)
	sort.Strings(reparse)
	// The files this round re-judged and rejected (see incrementalParseFailed).
	reparseFailed := make(map[string]bool)
	for _, name := range reparse {
		// Rejected by the walker on this scan: already logged and counted
		// there (see commitFlatFrom). Dropped from the cache so the merge
		// below treats it as the full load does.
		if f := scan.Files[name]; f != nil && f.ParseFailed {
			reparseFailed[name] = true
			delete(newConfigs, name)
			continue
		}
		// The walker's decode of this file, when it parsed one (#1957; see
		// commitFlatFrom). A changed or added tenant file always has one
		// unless its parse failed: its hash moved against the prior, so the
		// walker could not carry it.
		if partial, ok := scan.Partials[name]; ok {
			config.ApplyBoundaryRules(name, &partial, m.getLogger())
			newConfigs[name] = partial
			continue
		}
		fullPath := filepath.Join(m.path, name)
		data, ok := dataCache[name]
		if !ok {
			// Fallback: file not in cache (shouldn't happen, but be safe)
			var rerr error
			data, rerr = config.ReadConfFile(fullPath)
			if rerr != nil {
				m.getLogger().Printf("WARN: skip unreadable file %s: %v", fullPath, rerr)
				delete(newConfigs, name)
				continue
			}
		}
		// ⛔ A nested `_` file is scanned (change detection must see it) but
		// contributes NOTHING to the merged config. `ThresholdConfig.Defaults`
		// is ONE global map with no subtree scope, and the merge is
		// last-writer-wins over sorted keys — so `nested/_defaults.yaml` sorts
		// after the root's and would re-price every tenant in the tree,
		// including tenants in unrelated subtrees. Measured; see
		// `TestASubtreeDefaultNeverLeaksIntoTheGlobalOnes`.
		//
		// ⚠️ UNREACHABLE TODAY and kept deliberately: `anyNestedKey` above
		// redirects any change under a subdirectory to `fullDirLoad`, so no
		// nested key reaches this loop. It stays as the second line of the
		// same defence — if that redirect is ever narrowed, the leak it
		// prevents is silent. Measured unreachable: a `panic` in this branch
		// does not fire across the whole package suite.
		//
		// ⛔ NOT `parsePartialConfig`, BUT NOT SILENT EITHER. Running the full
		// parse here logs `ERROR: skip unparseable defaults/profiles file …`
		// for a tree that is entirely valid: `Defaults` is
		// `map[string]float64`, so a subtree defaults file in the SCHEDULE
		// form (`{default: "90", overrides: […]}`) — which the hierarchical
		// plane accepts and `/effective` renders — cannot decode into it.
		// Skipping outright, though, dropped the parse-failure counter and the
		// ERROR for files that are GENUINELY broken (measured: a nested
		// `_defaults.yaml` containing `defaults: [this is not a map` scored 0
		// on the counter and produced no ERROR — a severity downgrade the
		// recursion introduced). The probe below separates the two: a syntax
		// error is still counted and still loud; content this plane simply
		// does not want is skipped in silence. (#1569 blind review.)
		if config.IsNestedPlatformFile(name) {
			if probe, ok := config.ReportUnparseableNestedPlatformFile(fullPath, data, scanObserverFor(m.getMetrics()), m.getLogger()); ok {
				config.ReportNestedPlatformTenants(fullPath, probe, m.getLogger())
			} else {
				reparseFailed[name] = true
			}
			delete(newConfigs, name)
			continue
		}
		partial, ok := config.ParsePartialConfig(name, fullPath, data, scanObserverFor(m.getMetrics()), m.getLogger())
		if !ok {
			reparseFailed[name] = true
			delete(newConfigs, name)
			continue
		}
		// Apply boundary enforcement (same rules as fullDirLoad)
		config.ApplyBoundaryRules(name, &partial, m.getLogger())
		newConfigs[name] = partial
	}

	// Remove deleted files from cache
	for _, name := range removed {
		delete(newConfigs, name)
	}

	// Phase 4: merge — incremental tenant patch when only tenant files changed,
	// full rebuild when a _defaults/_profiles/_state_filters file changed.
	var merged ThresholdConfig
	// ⚠️ THE REFUSED-KEY SET (`unreachableInherited`) IS NOT RECOMPUTED HERE,
	// and that is not the stale-field bug #1569 fixed. #1569 added a
	// recomputation (`refreshRefused`) for a reload that edits a carrier; a
	// refused key needs a SUBTREE `_defaults.yaml`, and no carrier reaches
	// this function (see its top), so the set every commit on this path
	// inherits — written by commitFlatFrom over the same carrier-free tree —
	// is already empty. The recomputation could only ever rewrite empty with
	// empty; #2593 removed it. The repair-the-tree case it was written for is
	// pinned on the watch path by TestTheRefusedSetIsRefreshedWhenTheTreeIsRepaired.

	// ⛔ THE REFUSED SET'S SIBLING FIELD WENT STALE, AND THAT ONE IS LIVE.
	// #1569 named the risk while fixing `unreachableInherited` — "the
	// asymmetry between the two fields `installConfig` returns is exactly
	// the kind that becomes live later". It already was. `tenantSources` is
	// the committed hierarchy's tenant population (the one the commit-time
	// audit iterates, and the one the removed ConfigManager.Resolve read), so
	// a tenant that leaves the tree lingered there — still listed while
	// /metrics had dropped it. Until #1957 the audit then
	// reported it as a scanner divergence pointing at a parse-failure line
	// that did not exist, because nothing was broken: the operator deleted
	// the tenant. Measured both ways it can leave: removing one of two root
	// tenant files, and emptying a root file that stays on disk.
	//
	// ⛔ THE THREE CASES ARE TOLD APART BY THIS ROUND'S PARSE RESULT.
	// `newHashes` says whether the file is still on disk and `newConfigs` says
	// whether it parsed this round (upstream deletes the entry when it did
	// not), so:
	//
	//	gone from disk                 → prune (operator deleted the file)
	//	on disk, parsed, no longer declares the tenant → prune (operator deleted the tenant)
	//	on disk, did NOT parse         → prune (the file declares nothing)
	//
	// ⛔ THE THIRD ROW IS THE FULL LOAD'S VERDICT (#1957, #1980). A file that
	// fails the one decode (config.ParseConfigFile) declares no tenant on the
	// walker's verdict, and a full load drops its tenants from BOTH planes;
	// both branches of this path now drop them from the merged config too
	// (#1980 removed the tenant-only branch's "keep the last good values").
	// A tenant another file declares in the same reload is re-attributed to
	// that file by the addition loop below, which is where a full load
	// attributes it. The reachable shape is a move that broke the source: the
	// tenant's old file turns unparseable while the same reload adds it to
	// another file. To the walker the broken file declares nothing, so this
	// is no duplicate — a real cross-file duplicate never gets here, since
	// scanVerdict (scan.Conflict) rejects the whole scan on the watch path.
	//
	// Additions are attributed from the flat scan rather than left blank: a
	// tenant absent from `tenantSources` has no committed hierarchy entry
	// (no defaults chain, no merged_hash) while /metrics serves it. Never OVERWRITES an existing attribution — where
	// the two disagree about which file owns a tenant (a duplicate the fast
	// path accepts), the hierarchical one stands.
	refreshTenantSources := func() {
		scanRoot := config.AbsScanRoot(m.path)
		scanKey := func(absPath string) (string, bool) {
			rel, err := filepath.Rel(scanRoot, filepath.Clean(absPath))
			if err != nil {
				return "", false
			}
			return filepath.ToSlash(rel), true
		}
		m.mu.Lock()
		defer m.mu.Unlock()
		if m.hierarchy.tenantSources == nil {
			return // the hierarchical scan never ran; nothing to keep honest
		}
		next := make(map[string]string, len(m.hierarchy.tenantSources))
		for tid, src := range m.hierarchy.tenantSources {
			key, ok := scanKey(src)
			if !ok {
				next[tid] = src // cannot relate it to the scan — leave it alone
				continue
			}
			if _, onDisk := newHashes[key]; !onDisk {
				continue // the file is gone
			}
			partial, parsed := newConfigs[key]
			if !parsed {
				continue // the file failed to parse: it declares nothing
			}
			if _, declared := partial.Tenants[tid]; !declared {
				continue // the file parsed and no longer names this tenant
			}
			next[tid] = src
		}
		for key, partial := range newConfigs {
			// ⛔ Tenant files only. A root platform file's `tenants:` block
			// supplies per-tenant DEFAULTS and cannot attribute (or create)
			// a tenant: before this, an entry naming a tenant no tenant file
			// declares was attributed to `_defaults.yaml` here, so the
			// incremental path kept in tenantSources a tenant the full load
			// never locates.
			if config.IsPlatformKey(key) {
				continue
			}
			for tid := range partial.Tenants {
				if _, known := next[tid]; known {
					continue
				}
				next[tid] = filepath.Join(scanRoot, filepath.FromSlash(key))
			}
		}
		// The file hashes and merged_hashes are the prior the first
		// hierarchical tick (a `_defaults.yaml` appearing) classifies
		// against: keep the hashes this commit's, and keep a merged_hash
		// only for a tenant whose source file is the one, unchanged, it was
		// computed from — the others are recomputed on that tick.
		hashes := scan.AbsHashes()
		mergedHashes := make(map[string]string, len(m.hierarchy.mergedHashes))
		for tid, mh := range m.hierarchy.mergedHashes {
			src, ok := next[tid]
			if !ok || src != m.hierarchy.tenantSources[tid] || hashes[src] != m.hierarchy.hashes[src] {
				continue
			}
			mergedHashes[tid] = mh
		}
		m.hierarchy.tenantSources = next
		m.hierarchy.hashes = hashes
		m.hierarchy.mergedHashes = mergedHashes
		m.hierarchy.gen++ // an install of the state retryFailedMergedHashes snapshots
	}

	// Existence is THIS scan's verdict, on both branches (see
	// declaredTenantIDs): the patch branch can orphan a platform entry too,
	// by removing the only tenant file that declared the tenant, or by that
	// file failing to parse (#1980: its tenants are dropped, as a full load
	// drops them, so the orphan WARN is right to name them).
	exists := config.TenantExistenceFor(newConfigs, scan)
	// ONE snapshot of the published config, read under the lock, serves the
	// branch decision and the patch itself — the branch test used to read
	// m.config outside the lock, and each consumer took its own read.
	m.mu.RLock()
	prev, prevBuiltin := m.config, m.builtin
	m.mu.RUnlock()
	// #3832: this tree has no root carrier, so its merged Defaults are the
	// built-in layer exactly, or nothing while a root carrier the walk
	// cannot read withholds it (TreeScan.RootBuiltinWithheld). The patch
	// copies prev's Defaults, so it is taken only while that state holds.
	withhold := scan.RootBuiltinWithheld()
	// #4263: a patch keeps prev's merge, which decided `expires:` for
	// another instant — a tree holding a time-boxed value is merged whole.
	patchBranch := isTenantOnlyChange(changed, added, removed) && prev != nil &&
		(len(prev.Defaults) == 0) == withhold && !config.HoldsTimedValue(newConfigs)
	config.ReportPlatformOrphans(newConfigs, exists, m.getLogger())
	builtin := builtinCommit{withheld: withhold}
	if patchBranch {
		// Incremental patch: copy existing merged config, patch only affected
		// tenants. Avoids the O(N) merge for the common "1 tenant file changed"
		// case. prev is the snapshot above; patchTenants is otherwise pure.
		merged = patchTenants(prev, newConfigs, oldConfigs, changed, added, removed, exists)
		// The patch keeps prev's Defaults, so it keeps what the built-in
		// layer did to them (the branch is taken only while withhold is
		// what it was for prev).
		builtin = prevBuiltin
	} else {
		// Full rebuild: _defaults or _profiles changed, must re-merge everything
		// #4263: the tree's `expires:` decided at this instant, as
		// BuildFlatConfig decides them.
		merged, builtin.seeded = config.MergeFlatAt(newConfigs, exists, withhold, m.Now())
	}
	// ⛔ BOTH BRANCHES, NOT JUST THE REBUILD. `ApplyProfiles` used to sit inside
	// the else above, so the tenant-patch path published tenants exactly as
	// their files spell them — without the profile overlay `Resolve` expects to
	// find already merged in. Measured on a tenant whose `_profile: gold` supplies
	// mysql_connection_usage_percent=95: adding an unrelated key to that tenant's own file
	// dropped it to the platform default 80, silently, until a restart put it
	// back. A threshold LOOSENED with no signal is this ticket's own shape.
	//
	// Hoisted out of the branch rather than duplicated into it: two call sites
	// is how it drifted in the first place. Re-running is safe — ApplyProfiles
	// is fill-in-not-overwrite, so a tenant that already carries the key keeps
	// its own value. (#1569 blind review.)
	merged.ApplyProfiles()
	refreshTenantSources()

	// #2031: a tenant or platform file writing a threshold under two
	// spellings is counted here too (spelling_duplicate). This tree has no
	// `_defaults` file, so no value_rejected; the build is the merge above
	// and the partials it was merged from.
	rejected := m.rejectedShown.Shown(scan, &config.FlatBuild{Config: merged, FileConfigs: newConfigs})
	scan.ReleaseData()
	m.commitConfig(&merged, compositeHash, &flatScanState{
		hashes:      newHashes,
		configs:     newConfigs,
		mtimes:      newMtimes,
		tree:        scan,
		parseFailed: incrementalParseFailed(scan, oldParseFailed, reparse, reparseFailed),
		rejected:    rejected,
	}, builtin, fmt.Sprintf("Config reloaded (incremental, %d changed, %d added, %d removed)", len(changed), len(added), len(removed)))
	return nil
}

// incrementalParseFailed is flatScanState.parseFailed for a commit of the
// incremental path: the set BuildFlatConfig reports for a full load of the
// same tree, reached without re-judging the files this path does not re-read.
//
//   - a tenant file: the walker's verdict on THIS scan (TreeFile.ParseFailed).
//     A broken tenant file never takes the walker's fast path, so every scan
//     judges every tenant file again.
//   - a file this round re-parsed (reparse = changed + added): whether it
//     was rejected (reparseFailed).
//   - an unchanged `_`-prefixed file: the previous commit's verdict. This
//     path does not re-read it, and one that failed is absent from the
//     carried cache, so it still contributes nothing — which is exactly
//     what the set says.
//
// A removed file is in none of the three. Returns the keys sorted, nil when
// none failed.
func incrementalParseFailed(scan *treeScan, prior, reparse []string, reparseFailed map[string]bool) []string {
	judged := make(map[string]bool, len(reparse))
	for _, k := range reparse {
		judged[k] = true
	}
	set := make(map[string]struct{})
	for k := range reparseFailed {
		set[k] = struct{}{}
	}
	for _, k := range scan.Keys {
		if f := scan.Files[k]; f != nil && f.ParseFailed {
			set[k] = struct{}{}
		}
	}
	for _, k := range prior {
		if judged[k] || scan.Files[k] == nil || !strings.HasPrefix(config.ScanKeyBase(k), "_") {
			continue
		}
		set[k] = struct{}{}
	}
	if len(set) == 0 {
		return nil
	}
	out := make([]string, 0, len(set))
	for k := range set {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// diffFileHashes compares the previous and current per-file hash maps and
// classifies each file as changed (hash differs), added (new), or removed
// (gone from the new scan). Pure helper extracted from incrementalLoadFrom's
// phase 2.
func diffFileHashes(oldHashes, newHashes map[string]string) (changed, added, removed []string) {
	for name, newHash := range newHashes {
		oldHash, exists := oldHashes[name]
		if !exists {
			added = append(added, name)
		} else if newHash != oldHash {
			changed = append(changed, name)
		}
	}
	for name := range oldHashes {
		if _, exists := newHashes[name]; !exists {
			removed = append(removed, name)
		}
	}
	return changed, added, removed
}

// isTenantOnlyChange reports whether an incremental reload touched only tenant
// files — i.e. no underscore-prefixed file (_defaults.yaml / _profiles.yaml /
// _state_filters). When true, incrementalLoadFrom can patch just the affected
// tenants instead of re-merging the whole tree. Extracted from Phase 4.
//
// An underscore prefix already subsumes the specific _defaults.yaml /
// _profiles.yaml names, so the prefix test alone is sufficient.
func isTenantOnlyChange(changed, added, removed []string) bool {
	for _, group := range [][]string{changed, added, removed} {
		for _, name := range group {
			// basename: a nested `_defaults.yaml` is still a platform file, and
			// routing it into the tenant-patch fast path would apply a defaults
			// edit as if it were a tenant edit (#1521).
			if strings.HasPrefix(config.ScanKeyBase(name), "_") {
				return false
			}
		}
	}
	return true
}

// indexTenantDeclarations maps each tenant to the filenames declaring it, in
// sortFlatMergeOrder (platform files first — the order mergePartialConfigs
// merges in, so reclaimTenantFrom's "later wins" is the tenant file's win),
// built ONCE per reload.
//
// ⛔ THIS EXISTS BECAUSE THE OBVIOUS VERSION WAS QUADRATIC. `reclaimTenantFrom`
// originally rescanned and re-sorted all of `newConfigs` per patched tenant.
// With one tenant file changed that is invisible — which is the only case the
// cost comment measured — but a reload that rewrites the whole tree is
// O(tenants x files). Measured on 1000 tenant files, all changed:
// the incremental reload went 182-195 ms against a full `Load` of 80-94 ms on the
// same tree, i.e. the fast path became more than twice as slow as the rebuild
// it exists to avoid. Reachable by anything that regenerates the tree:
// `assemble_config_dir`, a bulk migration, a formatting sweep.
// (#1569 blind review.)
func indexTenantDeclarations(newConfigs map[string]ThresholdConfig) tenantDeclarations {
	names := make([]string, 0, len(newConfigs))
	for name := range newConfigs {
		names = append(names, name)
	}
	config.SortFlatMergeOrder(names)

	idx := tenantDeclarations{single: make(map[string]string, len(newConfigs))}
	for _, name := range names {
		for tenant := range newConfigs[name].Tenants {
			if _, seen := idx.single[tenant]; !seen {
				if _, dup := idx.multi[tenant]; !dup {
					idx.single[tenant] = name
					continue
				}
			}
			// Second or later declaration: promote to the slice form.
			if idx.multi == nil {
				idx.multi = map[string][]string{}
			}
			if first, wasSingle := idx.single[tenant]; wasSingle {
				idx.multi[tenant] = []string{first}
				delete(idx.single, tenant)
			}
			idx.multi[tenant] = append(idx.multi[tenant], name)
		}
	}
	return idx
}

// tenantDeclarations answers "which files declare this tenant" without paying
// for the answer where it is boring.
//
// ⛔ A `map[string][]string` COSTS A SLICE PER TENANT, and a tenant declared
// in two files is invalid — `config.RejectDuplicateTenant` refuses it on a full load
// — so the slice is waste on essentially every entry. Measured at 1000 tenants:
// the slice-per-tenant form added ~1005 allocs/op to every incremental reload
// (16242 → 17247 on BenchmarkIncrementalLoad_1000_OneFileChanged); splitting
// the rare case out brings it back. (#1569 blind review.)
type tenantDeclarations struct {
	single map[string]string   // tenant → its only declaring file
	multi  map[string][]string // tenant → sorted files, only when >1 declares it
}

// reclaimTenantFrom returns the overrides the surviving files declare for this
// tenant, and whether any file does. `sources` comes from
// indexTenantDeclarations and is in `mergePartialConfigs` order.
//
// ⛔ "IS IT STILL DECLARED" IS HALF THE QUESTION; THE OTHER HALF IS "WHOSE
// VALUE". An earlier version answered only the first, by consulting
// `patchedTenants` — the tenants reintroduced by files reparsed THIS round.
// That is "did it move in this reload", a different question again: a tenant
// declared in two files at once (invalid, hard-rejected by
// `config.RejectDuplicateTenant` on a full load, but silently accepted by this fast
// path) vanished the moment either owning file was edited, because the other
// file did not change and so was absent from `patchedTenants`.
//
// ⛔ AND SIMPLY NOT DELETING IT WAS WORSE THAN DELETING IT. Measured: with
// `a.yaml` declaring the tenant at 11 and `b.yaml` transiently at 22, dropping
// it from `b.yaml` left the merged config holding 22 — a value NO file on disk
// declares — where a restart gives 11, and where the previous behaviour at
// least emitted a divergence ERROR. Loud-and-wrong became silent-and-wrong.
//
// ⛔ THE UNION IS PER KEY, NOT WHOLE-MAP REPLACE. `mergePartialInto` copies
// key-by-key, so two files each contributing a different key both survive a
// full load. Returning just the last file's map dropped the other's: measured
// with a platform file's `tenants:` block supplying one key and the tenant's
// own file another — a legitimate shape the loader documents — one ordinary
// edit silently dropped the first key back to the platform default, and took
// the tenant's `_profile` with it.
//
// ⛔ EVERY BRANCH RETURNS A FRESH MAP, THE SINGLE-SOURCE ONE INCLUDED. It
// used to hand back `newConfigs[only].Tenants[tenant]` — the parsed partial's
// OWN map — and patchTenants hung that map in the merged config, where
// ApplyProfiles and applySubtreeDefaults write into it in place. The cached
// partial in `flat.configs` then carried the materialised profile value as
// if the tenant had written it, and every later rebuild that reused the
// partial (mergePartialConfigs on a `_profiles.yaml` edit, commitFlatFrom
// on any full load) merged that stale value back in ahead of the profile —
// a profile edit never reached a tenant that had once been served, with no
// log. The map copy is O(keys of one tenant) per patched tenant; the
// quadratic cost the note above describes was rescanning `newConfigs` per
// tenant, not this.
func reclaimTenantFrom(newConfigs map[string]ThresholdConfig, declaredIn tenantDeclarations, tenant string) (map[string]ScheduledValue, bool) {
	if only, single := declaredIn.single[tenant]; single {
		src := newConfigs[only].Tenants[tenant]
		overrides := make(map[string]ScheduledValue, len(src))
		for k, v := range src {
			overrides[k] = v
		}
		return overrides, true
	}
	sources := declaredIn.multi[tenant]
	if len(sources) == 0 {
		return nil, false
	}
	overrides := make(map[string]ScheduledValue)
	for _, name := range sources {
		// Later in sortFlatMergeOrder wins, same as mergePartialConfigs —
		// per threshold, across spellings (#2368), and `_metadata` per key
		// (#2370), as mergePartialInto does.
		config.OverlayTenantLayer(overrides, newConfigs[name].Tenants[tenant])
	}
	return overrides, true
}

// patchTenants builds a merged config from the tenant-only incremental fast
// path: it shallow-copies prev (Defaults/StateFilters/Profiles shared, Tenants
// map cloned) then overwrites tenants from changed/added files and drops
// tenants from removed files. Extracted from incrementalLoadFrom's phase 4; the
// caller reads prev under the lock, this function is otherwise pure.
//
// Two invariants keep this fast path equivalent to the full-rebuild path
// (mergePartialConfigs + ApplyProfiles):
//
//   - changed+added are applied as one sorted filename sequence, and each
//     patched tenant is rebuilt from EVERY declaring file in
//     sortFlatMergeOrder (reclaimTenantFrom), mirroring mergePartialConfigs,
//     so the last-writer is deterministic and a tenant file beats a platform
//     file's `tenants:` entry whatever either is called.
//   - a tenant "survives" only while `exists` (tenantExistenceFor, this scan)
//     holds it: removing the last tenant file that declares a tenant drops
//     it even when a platform file's `tenants:` block still names it — a
//     platform file cannot keep a tenant alive any more than it can create
//     one, which is what the full rebuild does too.
//   - a changed file that no longer parses declares NOTHING (#1980): its
//     tenants are dropped exactly as if the file had been deleted, which is
//     the full load's verdict (the walker rejects the file, #1957). There is
//     no "keep the last good values" on this path any more — that fail-safe
//     made a typo invisible on /metrics until a restart, disagreed with the
//     hierarchical reload, and kept serving a tenant whose broken file was
//     later deleted (#2022: the partial had already left the cache, so the
//     removal pass below never saw the deletion).
//   - a removed file's tenant is dropped only when this same reload did NOT
//     re-introduce it via an added/changed file. A tenant relocating from a
//     removed file into an added/changed file in the same reload must stay —
//     the full rebuild keeps it because it re-merges every surviving file.
//     Without this guard the overwrite below adds the moved tenant and the
//     removal loop then wrongly drops it again (issue #790).
//
// ⛔ THE PARAGRAPH THAT USED TO SIT HERE WAS FALSE, and both of its claims are
// what #1569 measured. It said the removal pass may "consult only the
// just-patched tenants" because "cross-file duplicate declarations are rejected
// upstream by the hierarchical scan (issue #127)". They are rejected on a FULL
// load; this fast path accepts them silently, so a live tree can hold one. Once
// it does, a tenant surviving the deletion of one declaration does NOT have to
// reappear in a changed file — the surviving file did not change. The removal
// pass therefore scans the surviving parses (`reclaimTenantFrom`), which costs
// O(|newConfigs|) per removed tenant rather than O(1), and removals are rare.
//
// ⚠️ `patchedTenants` USED TO BE BUILT HERE AND IS GONE. It recorded the
// tenants this reload reintroduced, so the removal pass could tell a deletion
// from a move. Once both removal loops consult the declaration index instead,
// nothing read it — a reviewer pointed out it had no readers left, and a
// bookkeeping set nobody reads is a claim that the code does something it does
// not. The move case is now answered by the index, which knows every file that
// declares the tenant, not just the ones reparsed this round.
func patchTenants(prev *ThresholdConfig, newConfigs, oldConfigs map[string]ThresholdConfig, changed, added, removed []string, exists map[string]struct{}) ThresholdConfig {
	merged := ThresholdConfig{
		Defaults: prev.Defaults, // shared (immutable between patches)
		// Shared for the same reason: the incremental path only re-parses the
		// tenant files that changed, so anything platform-scoped has to be
		// carried across explicitly. Omitting it would give a config that is
		// correct on a full rebuild and empty after the first incremental
		// reload — exactly the full-vs-incremental drift this function's
		// header warns about.
		OptionalOverrides: prev.OptionalOverrides,
		Dimensions:        prev.Dimensions,   // shared, platform-scoped (#3475)
		StateFilters:      prev.StateFilters, // shared
		Profiles:          prev.Profiles,     // shared
		// #2028: same obligation — without it the cap set in the root
		// `_defaults.yaml` silently fell back to the built-in one on the first
		// tenant-only reload.
		//
		// ⚠️ Since #2593, in production these four carrier-only fields
		// (Defaults, OptionalOverrides, StateFilters, MaxMetricsPerTenant)
		// are always empty here: only a `_defaults` carrier sets them, and
		// incrementalLoadFrom refuses a tree with one. They are carried
		// anyway — copying an empty value costs nothing, patchTenants stays
		// a pure "prev with tenants patched" (TestPatchTenantsCarriesOptionalOverrides
		// calls it directly), and dropping them would turn the empty maps a
		// full rebuild publishes into nil ones.
		MaxMetricsPerTenant: prev.MaxMetricsPerTenant,
		Tenants:             make(map[string]map[string]ScheduledValue, len(prev.Tenants)),
	}
	// Shallow-copy tenants map (keys only, values are immutable per-tenant maps)
	//
	// ⛔ "IMMUTABLE" IS AN OBLIGATION ON EVERY LATER STAGE, NOT A FACT. An
	// untouched tenant's inner map is the SAME OBJECT as the one inside
	// `m.config`, which `GetConfig()` has already handed to scraping
	// goroutines — verified by pointer identity across reloads. One stage
	// downstream writes into tenant maps in place: `ApplyProfiles`, which only
	// fills in, so it never changes a key that was already in the map when it
	// started, and a re-run over a map it already filled writes nothing: a
	// steady state performs no write at all and `-race` with concurrent
	// scrapes is clean. (`applySubtreeDefaults` used to be a second such
	// stage on this path; #2593 removed that call, since a tree reaching
	// this path has no subtree defaults to apply. Its own rule — fill in, and
	// delete only a key it wrote earlier in the same call, #2414 — still
	// holds where it runs.) Anything added here that overwrites or deletes a key
	// it did not just add would mutate config a scrape is reading, with no
	// test to catch it. Either keep new overlays to that rule or copy the map
	// first. (#1569 blind review, C-1.)
	for k, v := range prev.Tenants {
		merged.Tenants[k] = v
	}
	// Overwrite tenants from re-parsed (changed + added) files, applied as a
	// single sorted filename sequence so precedence matches mergePartialConfigs.
	patchFiles := append(append([]string{}, changed...), added...)
	sort.Strings(patchFiles)
	declaredIn := indexTenantDeclarations(newConfigs)
	for _, name := range patchFiles {
		if partial, ok := newConfigs[name]; ok {
			for tenant := range partial.Tenants {
				// ⛔ REBUILT FROM EVERY SOURCE, NOT FROM THIS FILE ALONE. This
				// used to be `merged.Tenants[tenant] = overrides`, which drops
				// whatever OTHER files contribute to the same tenant —
				// `mergePartialInto` unions per key, so a full load keeps them.
				// Measured on the legitimate two-source shape (a platform
				// file's `tenants:` block supplying one key, the tenant's own
				// file another): editing the tenant's file silently reverted
				// the platform-supplied key to the global default AND dropped
				// its `_profile`, which in turn made ApplyProfiles a no-op and
				// loosened a profile-supplied threshold from 95 to 60. All of
				// it silent. Found by the randomised fast-path-vs-full-load
				// differential, not by reading. (#1569 blind review.)
				//
				// ⚠️ COST, RE-MEASURED AFTER TWO WRONG VERSIONS OF THIS NOTE.
				// The first said "~3 allocations and ~16 KB per reload" — true
				// for ONE patched tenant, which is the only case it measured,
				// and badly wrong as a per-reload claim: the implementation it
				// described rescanned every file per patched tenant, so a
				// reload that rewrites the whole tree was O(tenants x files).
				// Measured at 1000 tenant files all changed: the incremental reload
				// 182-195 ms against a full `Load` of 80-94 ms on the same tree
				// — the fast path became slower than the rebuild it exists to
				// avoid. The declaration index fixed that; current figures on
				// the same box:
				//
				//	1000 files, all changed : 23-25 ms (full Load 87 ms)
				//	1000 files, one changed : 16246-16247 allocs/op
				//	                          (16242 before this PR's round 10,
				//	                           17247 with a slice per tenant)
				//
				// ⚠️ BYTES, WHICH BOTH EARLIER VERSIONS OF THIS NOTE OMITTED.
				// CI's IncrementalLoad_1000_OneFileChanged rose 2.252Mi → 2.330Mi
				// when the index landed, so the cost was attributed rather than
				// assumed: same box, same commit, index built vs index removed from
				// this loop, 5 runs each —
				//
				//	no index : 2312856-2345359 B/op, 16239-16240 allocs/op
				//	index    : 2443019-2443879 B/op, 16246-16247 allocs/op
				//
				// ⇒ ~99 KB and ~7 allocs per reload: the `map[string]string` sized
				// to len(newConfigs). Transient, freed with the patch, and paid once
				// per debounced reload rather than once per tenant.
				//
				// ⚠️ NOT TAKEN, DELIBERATELY: the index could cover only the
				// tenants named by patchFiles+removed rather than every file — ~1
				// entry in the common single-file reload. It buys back the 99 KB and
				// costs a SECOND SELECTION PREDICATE over the same tree, which is
				// the defect shape (the #1911 family) this whole PR exists to
				// close. Not worth
				// it for a transient 99 KB; recorded here so the next reader does
				// not rediscover it as a finding.
				//
				// ⚠️ It also said "the only benchmark that reaches this loop
				// with a changed file". False: BenchmarkIncrementalLoad_100_
				// OneFileChanged did too. ⚠️ Since #1577 NEITHER does: both
				// drive the watch path's reload on a tree with a `_defaults.yaml`,
				// which is the hierarchical reload, so every figure in this note
				// was measured through the removed `IncrementalLoad()` and no
				// benchmark reaches this loop today. ⚠️ And bytes/op on these benchmarks
				// is bimodal (two clusters ~32 KB apart, map bucket growth) — a
				// comment-only commit moved the CI figure — so a one-shot bytes
				// delta is never the signal on its own; the two arms above are
				// repeated 5x each for exactly that reason, and their ranges do not
				// overlap.
				// No `ok` check: `tenant` came from `partial.Tenants` and
				// `partial` came from `newConfigs`, so the index necessarily
				// has it. The earlier `if …; ok` branch could never be false —
				// a guard that cannot fire reads as a handled case and is not
				// one.
				ov, _ := reclaimTenantFrom(newConfigs, declaredIn, tenant)
				merged.Tenants[tenant] = ov
			}
		}
	}
	// ⛔ A TENANT CAN LEAVE WITHOUT ITS FILE LEAVING. The removal pass below
	// keys on deleted FILES, so deleting a tenant from a file that stays on
	// disk — or renaming one — left it live in the merged config forever:
	// measured, `tenants: {}` in a root file kept emitting the tenant after an
	// incremental reload while a restart dropped it, and a rename emitted BOTH
	// names. Alerts for a tenant the operator deleted keep firing until
	// something unrelated forces a full reload. (#1569 sweep B-2.)
	//
	// ⛔ A FILE THAT NO LONGER PARSES DECLARES NOTHING (#1980). It was deleted
	// from `newConfigs` upstream, so `newPartial` is the zero value and every
	// tenant its last good parse declared counts as no longer declared here:
	// dropped, unless another surviving file declares it (reachable: the same
	// reload moved the tenant into another file while breaking this one;
	// pinned by TestABrokenTenantFileDropsItsTenantsOnEveryReloadPath's
	// "broken while moved" case) — the same
	// verdict a full load reaches, because the walker rejects the file
	// (#1957). This used to `continue` on an unparsed file, i.e. keep the
	// file's tenants on their last good values; the owner ruled that
	// fail-safe out (#1980) — it disagreed with the hierarchical reload, the
	// full load and a restart, and it was the root of #2022.
	for _, name := range changed {
		oldPartial, hadOld := oldConfigs[name]
		if !hadOld {
			continue
		}
		newPartial := newConfigs[name] // zero value when the file did not parse
		for tenant := range oldPartial.Tenants {
			if _, stillDeclared := newPartial.Tenants[tenant]; stillDeclared {
				continue
			}
			if ov, survives := reclaimTenantFrom(newConfigs, declaredIn, tenant); survives && tenantExists(exists, tenant) {
				merged.Tenants[tenant] = ov
				continue
			}
			delete(merged.Tenants, tenant)
		}
	}
	// Remove tenants from deleted files, unless this same reload re-introduced
	// the tenant via an added/changed file (a move — see the invariant above).
	for _, name := range removed {
		if partial, ok := oldConfigs[name]; ok {
			for tenant := range partial.Tenants {
				if ov, survives := reclaimTenantFrom(newConfigs, declaredIn, tenant); survives && tenantExists(exists, tenant) {
					merged.Tenants[tenant] = ov
				} else {
					delete(merged.Tenants, tenant)
				}
			}
		}
	}
	return merged
}

// tenantExists reports whether a tenant is in the scan's existence set.
// nil means no platform `tenants:` entry is in the merge (tenantExistenceFor),
// so every tenant a surviving file declares came from a tenant file: yes.
func tenantExists(exists map[string]struct{}, tenant string) bool {
	if exists == nil {
		return true
	}
	_, ok := exists[tenant]
	return ok
}

// fullDirLoad performs a full directory load: ONE walk of the tree, then
// fullDirLoadFrom. Used for the initial load (Load). The prior is whatever the manager retained, so a
// full load on a warm manager still takes the mtime fast-path and reuses
// its parsed partials; on a cold manager every file is read and cached.
func (m *ConfigManager) fullDirLoad() error {
	// #4266: the cold path takes no reloadMu (production runs it once,
	// before WatchLoop), so the decode needs none here either.
	if err := m.prepareScanRoot(); err != nil {
		return err
	}
	m.mu.RLock()
	tree := m.flat.tree
	m.mu.RUnlock()

	scan, err := scanDirTreeAt(m.path, tree, m.getMetrics(), m.getLogger(), m.walkClock())
	if err != nil {
		return err
	}
	return m.fullDirLoadFrom(scan)
}

// fullDirLoadFrom is the full load built from a scan the caller already
// has: reject a duplicate tenant (#127), install the hierarchy state the
// scan describes, then build and commit the flat config against it. The
// two planes come from the same walk, so the audit that runs at commit
// compares two projections of one enumeration.
//
// Order matters and is the reverse of what it looks like: the hierarchy
// state goes in FIRST because installConfig hands the audit the
// tenantSources standing in the commit's lock window. Committing the new
// config against the previous tenantSources would pair this commit's
// refused keys with the previous population (and, until #1957 removed the
// presence check, reported every tenant the operator just deleted as
// divergent) until the next commit.
func (m *ConfigManager) fullDirLoadFrom(scan *treeScan) error {
	if err := config.RejectDuplicateTenant(scan); err != nil {
		return err
	}
	if len(scan.Files) == 0 {
		return fmt.Errorf("no .yaml files found in %s", m.path)
	}
	// ⚠️ Deliberately NOT scanVerdict (#2592): a root listed only in part
	// (TreeScan.RootWalkErr with some files kept) is committed here, where
	// the watch path freezes on it as root_unreadable. On the watch path a
	// previous config exists and keeping it is the fail-safe direction; a
	// cold load has none to keep, so serving the part that could be read
	// beats serving nothing. An unlistable root with NO file kept still
	// fails just above (rc 1 at startup, as before). The watch-path callers
	// of this function hand it a scan scanVerdict has already accepted.
	m.populateHierarchyStateFrom(scan)
	return m.commitFlatFrom(scan)
}

// commitFlatFrom builds the merged ThresholdConfig from a scan and commits
// it together with the flat cache, applying the subtree defaults the
// CURRENT hierarchy state (already installed by the caller) declares.
//
// The build itself is config.BuildFlatConfig (pkg/config/flat_build.go,
// #1988), which documents the prior-partial reuse; this method supplies the
// manager's prior flat cache and hierarchy snapshot and does the commit.
func (m *ConfigManager) commitFlatFrom(scan *treeScan) error {
	if len(scan.Files) == 0 {
		return fmt.Errorf("no .yaml files found in %s", m.path)
	}

	m.mu.RLock()
	priorHashes := m.flat.hashes
	priorConfigs := m.flat.configs
	m.mu.RUnlock()

	// #1521 second half: the caller just installed the inheritance graph this
	// scan produced, so each tenant's L1..Ln defaults can be materialised into
	// its own map before the commit. Read under RLock because the install
	// published them under its own Lock and released it.
	m.mu.RLock()
	var tenantDefaults map[string][]string
	if m.hierarchy.graph != nil {
		tenantDefaults = m.hierarchy.graph.TenantDefaults
	}
	parsedDefaults := m.hierarchy.parsedDefaults
	m.mu.RUnlock()
	built, err := config.BuildFlatConfig(scan, config.FlatBuildInput{
		Root:           m.path,
		PriorHashes:    priorHashes,
		PriorConfigs:   priorConfigs,
		TenantDefaults: tenantDefaults,
		ParsedDefaults: parsedDefaults,
		Obs:            scanObserverFor(m.getMetrics()),
		Logger:         m.getLogger(),
		At:             m.Now(), // #4263: the instant the tree answers for
	})
	if err != nil {
		return err
	}
	merged, fileConfigs, n, unreachable := built.Config, built.FileConfigs, built.SubtreeFilled, built.UndeliverableKeys()
	if n > 0 {
		m.getLogger().Printf(
			"INFO: applied %d inherited subtree default(s) to the collector config "+
				"(conf.d subdirectories declare defaults; without this the series "+
				"would carry the root value while /effective reports the subtree's)", n)
	}
	// #3379: a subtree `disable` of a key with no root value to serve — no
	// output changes, so a WARN (maybe a typo), not the audit's ERROR; once
	// per change of the set, like the ERROR.
	m.auditSubtreeDisabledUndeclared(built.DisabledUndeclared)
	// Published before the commit so `installConfig` can hand it to the audit
	// from the same lock window that yields tenantSources.
	m.mu.Lock()
	m.hierarchy.unreachableInherited = unreachable
	m.mu.Unlock()

	// #2065: before ReleaseData, so the files this scan read are not read
	// again; it resolves only the tenants under a refused value.
	rejectedShown := m.rejectedShown.Shown(scan, &built)
	scan.ReleaseData()
	m.commitConfig(&merged, scan.Composite, &flatScanState{
		hashes:      scan.RelHashes(),
		configs:     fileConfigs,
		mtimes:      scan.RelMtimes(),
		tree:        scan,
		parseFailed: built.ParseFailed,
		rejected:    rejectedShown,
	}, builtinCommit{seeded: built.BuiltinSeeded, withheld: built.BuiltinWithheld}, fmt.Sprintf("Config loaded (%s)", m.Mode()))
	return nil
}

// populateHierarchyStateFrom installs the graph + per-tenant merged_hash
// the scan describes onto the ConfigManager. Called by fullDirLoadFrom
// before the flat commit; the debounced reload path installs its own,
// incrementally classified, hierarchy state instead
// (installNewHierarchyState).
//
// It is a no-op if the tree holds neither a _defaults.yaml nor a tenant
// (flat mode — hierarchicalMode stays false; nothing to populate). The
// scan cannot fail here: walk errors were returned by scanDirTreeAt and a
// duplicate tenant was rejected by the caller. Merge failures and
// unreadable defaults files are logged and skipped per tenant / per file.
//
// Every merged_hash is recomputed. This is the cold-start semantics; the
// incremental reuse of unchanged tenants lives in classifyTenant, on the
// debounced path, and is not duplicated here.
//
// The inputs are THIS scan's bytes, not a second read of the tree (#1978):
// coldMergeInputs hands out TreeFile.Data (every file of a prior-less scan;
// a file a warm scan carried unread falls back to config.ReadConfFile, as before),
// and parses each defaults file ONCE for every tenant whose chain holds it
// and for the parsedDefaults cache. Measured before the change on the
// 1000-tenant four-level bench fixture: each `_defaults.yaml` was read
// 2 + (tenants below it) times and parsed 1 + (tenants below it) times —
// the root file 1002 reads / 1001 parses — and recomputeMergedHashWith was ~68%
// of fullDirLoad's CPU. The merged_hash is the same function of the same
// bytes (config.ComputeMergedHashFromChainDoc shares its two halves with
// ComputeMergedHashDoc), pinned by TestColdLoadMergedHashesMatchRecompute.
// ⚠️ What remains: each tenant file is still YAML-decoded twice — once by
// the walker into a typed ThresholdConfig (#1957; TreeScan.Partials) and
// once here into the untyped document the hash is taken over. Hashing the
// typed decode would change what is hashed (describe_tenant.py parity), so
// that second decode stays.
//
// Memory: the hashes map may be large at 1000 tenants (roughly
// tenants × 64-char strings = ~100KB). We swap the pointer rather than
// merging in place so a partial install never leaves torn state visible
// to readers of the committed hierarchy.
func (m *ConfigManager) populateHierarchyStateFrom(scan *treeScan) {
	m.populateHierarchyStateWith(scan, newColdMergeInputs(scan))
}

// populateHierarchyStateWith is populateHierarchyStateFrom over the given
// merge inputs — the seam through which a test observes the reads and
// parses one cold load makes. `in` must come from newColdMergeInputs(scan).
func (m *ConfigManager) populateHierarchyStateWith(scan *treeScan, in *coldMergeInputs) {
	tenants, defaults, graph := scan.Tenants, scan.Defaults, scan.InheritanceGraph()
	if len(defaults) == 0 && len(tenants) == 0 {
		// Empty tree or flat layout with no files we recognize. Don't
		// flip hierarchicalMode — a later add-a-_defaults-file event will
		// flip it via diffAndReload.
		return
	}

	// #2019: the root platform files' per-tenant blocks are merge input,
	// decoded once from this scan's bytes for every tenant they name.
	platform := config.LoadRootPlatformTenants(scan, nil, func(f *config.TreeFile) ([]byte, error) {
		return in.bytesOf(f.AbsPath)
	})
	// #2117: and so are their `profiles:` blocks, decoded once likewise.
	profiles := config.LoadRootPlatformProfiles(scan, func(f *config.TreeFile) ([]byte, error) {
		return in.bytesOf(f.AbsPath)
	})

	// #3832: the built-in layer is withheld from merged_hash when the root
	// carrier cannot be read, as /metrics then serves no default row.
	withholdBuiltin := scan.RootBuiltinWithheld()

	newMergedHashes := make(map[string]string, len(tenants))
	// File by file (#2153): in.tenants parses each tenant file once.
	for _, tid := range tenantsByFile(tenants) {
		srcPath := tenants[tid]
		chain := graph.TenantDefaults[tid]
		mh, mergeErr := m.coldMergedHash(tid, srcPath, chain, in, config.TenantLayers{
			Overlay:         config.PlatformOverlayFor(platform, tid),
			Profiles:        profiles,
			WithholdBuiltin: withholdBuiltin,
		})
		if mergeErr != nil {
			logMergeSkip(m.getLogger(), tid, "initial-hierarchy-scan", mergeErr)
			continue
		}
		newMergedHashes[tid] = mh
	}

	// v2.8.0 Issue #61: pre-parse every _defaults.yaml so the first
	// post-cold-start diffAndReload tick can already classify
	// shadowed-vs-cosmetic effects without a "warm-up" tick where every
	// noOp falls back to "unknown". Parse failures are logged-and-skipped
	// (not fatal — same policy as logMergeSkip above) so one broken
	// defaults file can't poison the rest of the cache. The parse is the
	// one the merge above already made (#1978): ParseDefaultsFiles takes
	// each file's bytes and chain parse from `in` instead of a third read.
	newParsedDefaults := config.ParseDefaultsFiles(defaults, in.defaultsSource, m.getLogger())

	m.mu.Lock()
	// Only flip hierarchicalMode on once we've seen a _defaults.yaml
	// somewhere. Pure-flat trees keep hierarchicalMode=false, letting
	// WatchLoop take the v2.6.0 incremental path (incrementalLoadFrom).
	if len(defaults) > 0 {
		m.hierarchy.enabled = true
	}
	m.hierarchy.tenantSources = tenants
	m.hierarchy.hashes = scan.AbsHashes()
	m.hierarchy.mergedHashes = newMergedHashes
	// A cold load recomputes every tenant from this scan, so the previous
	// state's retry set (#2100) no longer describes anything. A tenant the
	// cold merge itself could not compute is absent from newMergedHashes
	// and is NOT retried on an unchanged tree: it is recomputed on the
	// next tick that reloads (classifyTenant finds no cached value).
	m.hierarchy.mergeRetry = nil
	m.hierarchy.gen++
	m.hierarchy.graph = graph
	m.hierarchy.parsedDefaults = newParsedDefaults
	m.hierarchy.platform = platform
	m.hierarchy.profiles = profiles
	m.hierarchy.withholdBuiltin = withholdBuiltin
	m.mu.Unlock()
}

// coldMergeInputs is what one cold load merges from (#1978): the bytes the
// scan already read, keyed by absolute path, and each defaults file parsed
// on first use and then shared by every tenant chain that holds it. Used by
// one goroutine for one populateHierarchyStateFrom call and dropped with it;
// the bytes are the scan's own (released by commitFlatFrom as before), and
// the parsed blocks are the very maps the parsedDefaults cache keeps, so
// what it adds to a load's footprint is two index maps — plus the one tenant
// file's parse it holds at a time (tenantFilesOnce, #2153).
//
// ⛔ Cold load only. The debounced path (classifyTenant) keeps
// recomputeMergedHashWith's reads: it re-merges only the tenants whose inputs
// moved, and a file its scan carried unread has no bytes to hand out. It
// shares the tenant-file half (tenantFilesOnce) with this one.
type coldMergeInputs struct {
	data     map[string][]byte // AbsPath → TreeFile.Data (files this scan read)
	defaults map[string]*coldDefaultsEntry
	// tenants is the tenant file read and parsed last, shared by every
	// tenant the file declares (#2153; see tenantFilesOnce). Its zero value
	// is ready, so a literal coldMergeInputs without it works; its onParse
	// is the tenant-file half of the seams below.
	tenants tenantFilesOnce

	// Test seams, nil in production (#1978 review): called once per disk
	// read bytesOf falls back to and once per defaults parse. They live on
	// THIS value, which one populateHierarchyStateWith call owns, so a
	// parallel test observes only its own load (no process-global state).
	onDiskRead func(absPath string)
	onParse    func(absPath string)
}

// coldDefaultsEntry is one defaults file's read + parse, made once.
type coldDefaultsEntry struct {
	raw     []byte
	readErr error
	parsed  chainDefaults
}

func newColdMergeInputs(scan *treeScan) *coldMergeInputs {
	data := make(map[string][]byte, len(scan.Files))
	for _, f := range scan.Files {
		if f.Data != nil {
			data[f.AbsPath] = f.Data
		}
	}
	return &coldMergeInputs{data: data, defaults: make(map[string]*coldDefaultsEntry)}
}

// bytesOf is the scan's bytes for absPath, or a read of the file when the
// scan did not keep them (a warm fullDirLoad whose walker carried the file
// by the mtime fast-path) — the read recomputeMergedHashWith always made.
func (in *coldMergeInputs) bytesOf(absPath string) ([]byte, error) {
	if b, ok := in.data[absPath]; ok {
		return b, nil
	}
	if in.onDiskRead != nil {
		in.onDiskRead(absPath)
	}
	return config.ReadConfFile(absPath)
}

func (in *coldMergeInputs) defaultsEntry(absPath string) *coldDefaultsEntry {
	if e, ok := in.defaults[absPath]; ok {
		return e
	}
	e := &coldDefaultsEntry{}
	e.raw, e.readErr = in.bytesOf(absPath)
	if e.readErr == nil {
		e.parsed = config.ParseChainDefaults(e.raw)
		if in.onParse != nil {
			in.onParse(absPath)
		}
	}
	in.defaults[absPath] = e
	return e
}

// defaultsSource is `in` as a config.DefaultsSource: the file's bytes, its
// one chain parse, or the read error — for config.ParseDefaultsFiles.
func (in *coldMergeInputs) defaultsSource(absPath string) ([]byte, config.ChainDefaults, error) {
	e := in.defaultsEntry(absPath)
	return e.raw, e.parsed, e.readErr
}

// coldMergedHash is recomputeMergedHashWith over coldMergeInputs: the same
// merged_hash, the same error for the same bytes, and the same
// emitParseFailureSignal on a merge failure. Read errors keep their
// precedence over parse errors (recomputeMergedHashWith reads the tenant file
// and every chain file before it parses anything).
func (m *ConfigManager) coldMergedHash(tenantID, tenantFile string, defaultsChain []string, in *coldMergeInputs, layers config.TenantLayers) (string, error) {
	doc, err := in.tenants.get(tenantFile, in.bytesOf)
	if err != nil {
		return "", err
	}
	chain := make([]chainDefaults, 0, len(defaultsChain))
	for _, dp := range defaultsChain {
		e := in.defaultsEntry(dp)
		if e.readErr != nil {
			return "", e.readErr
		}
		chain = append(chain, e.parsed)
	}
	h, mergeErr := config.ComputeMergedHashFromChainDoc(doc, tenantID, chain, layers)
	if mergeErr != nil {
		emitParseFailureSignal(m.getMetrics(), m.getLogger(), tenantID, tenantFile, defaultsChain, mergeErr)
	}
	return h, mergeErr
}

// logConfigStats logs config summary with cheap counts instead of calling
// the expensive ResolveAt/ResolveStateFiltersAt/ResolveSilentModesAt.
// At 1000 tenants, this saves ~4ms per reload (ResolveAt alone costs ~2-5ms).
// The "resolved thresholds" count is estimated from tenant override counts
// rather than running the full resolution pipeline.
// logger may be nil → falls back to log.Default() (production safety).
func logConfigStats(logger *log.Logger, cfg *ThresholdConfig, prefix string) {
	if logger == nil {
		logger = log.Default()
	}
	// Cheap estimate: count total tenant overrides (each becomes ~1 resolved threshold)
	overrideCount := 0
	silentCount := 0
	stateCount := 0
	for _, overrides := range cfg.Tenants {
		for key := range overrides {
			// A tenant-side null of a reserved key is no entry (#3341):
			// the readers take their no-key branch for it.
			if _, live := config.TenantReserved(overrides, key); !live {
				continue
			}
			switch {
			case key == "_silent_mode":
				silentCount++
			case strings.HasPrefix(key, "_state_"):
				stateCount++
			case !strings.HasPrefix(key, "_"):
				overrideCount++
			}
		}
	}

	// #4163: the built-in layer's off value is no default a reader can use.
	defaultsCount := 0
	for _, v := range cfg.Defaults {
		if !config.BuiltinOffDefault(v) {
			defaultsCount++
		}
	}
	logger.Printf("%s: %d defaults, %d profiles, %d state_filters, %d tenants, ~%d threshold overrides, %d state entries, %d silent modes",
		prefix, defaultsCount, len(cfg.Profiles), len(cfg.StateFilters), len(cfg.Tenants),
		overrideCount, stateCount, silentCount)

	// #1231 c2: Errors (blocking channel — same set the tenant-api write
	// gate rejects on) first, then Notices (advisory deprecation channel).
	// Whether any reader reads a key is not judged here (ADR-038 §11): the
	// shared key verdict does; this exporter states what it reads itself
	// (auditValuesNotServed's keys-unread line).
	kv := cfg.ValidateTenantKeys()
	for _, w := range kv.Errors {
		logger.Printf("%s", w)
	}
	for _, n := range kv.Notices {
		logger.Printf("%s", n)
	}
}

// warnInvalidTenantIDs logs one WARN per tenant id of cfg that breaks the
// tenant-id rule (ADR-035 §4), citing the rule's own wording.
//
// The exporter does NOT reject such a tenant: it stays loaded and its series
// are still exported, because the gate is CI and the write side, and dropping
// a tenant at runtime would make its thresholds vanish. The WARN is the only
// trace — no metric, no alert, by decision.
//
// Called from commitConfig, the single site that assigns m.config, so every
// committed load (single-file Load, fullDirLoadFrom, incrementalLoadFrom, and
// diffAndReload via installNewHierarchyState → commitFlatFrom) warns once per
// invalid id. A tick whose content did not change commits nothing and so
// warns nothing. O(#tenants) per commit, never per scrape. A config with no
// invalid id allocates nothing per tenant; what remains is tenantid.Valid's
// regexp re-allocating its pooled match state once after a GC empties the
// pool — measured ~4 allocs / ~22 KB per commit, independent of tenant
// count (bench gate: DiffAndReload_Hierarchical_1000_* +0.5% B/op). Ids are
// sorted so the log order does not follow map iteration.
func warnInvalidTenantIDs(logger *log.Logger, cfg *ThresholdConfig) {
	var invalid []string
	for tid := range cfg.Tenants {
		if !tenantid.Valid(tid) {
			invalid = append(invalid, tid)
		}
	}
	if len(invalid) == 0 {
		return
	}
	sort.Strings(invalid)
	for _, tid := range invalid {
		logger.Printf("WARN: tenant id %q breaks the tenant-id rule; loaded and exported anyway, "+
			"rename it. %s", tid, tenantid.Description)
	}
}

// WatchLoop periodically checks for config changes and reloads.
// Change detection compares content hashes, but in directory mode a file's
// hash is only recomputed when the walker's mtime fast-path lets it through
// (pkg/config ScanDirTree: a file whose ModTime+Size match the prior scan and
// that is older than TreeScanMtimeGuard keeps its prior hash unread). K8s
// ConfigMap volumes update by swapping the `..data` symlink and leave every
// `key -> ..data/key` link untouched, so for a symlink that stat is the
// link's own lstat AND its TARGET's stat, both of which must be unchanged
// (#1969) — before that, only the link's lstat was compared and a `..data`
// swap was invisible to every tick, i.e. the swap never reloaded. Nested
// ConfigMap item paths (`team-a/x.yaml`) mount as a DIRECTORY symlink the
// walker does not follow; files under it are not loaded at all (#1972).
// Single-file mode hashes the file on every tick (no fast-path).
// The stopCh parameter allows graceful shutdown — close it to stop the loop.
//
// In directory mode, uses incremental reload (v2.1.0): per-file hash tracking
// means only changed files are re-parsed, reducing reload latency for large
// multi-tenant deployments.
func (m *ConfigManager) WatchLoop(interval time.Duration, stopCh <-chan struct{}) {
	// Tests that want a fake clock must call SetClock before WatchLoop.
	ticker := m.getClock().NewTicker(interval)
	defer ticker.Stop()

	for {
		select {
		case <-stopCh:
			m.getLogger().Println("WatchLoop stopped")
			return
		case <-ticker.Chan():
		}
		m.tickOnce()
	}
}

// tickOnce performs ONE iteration of the polling cycle (detect change →
// trigger debounced reload, OR full single-file reload). Extracted from
// WatchLoop so tests can drive the pipeline synchronously without the
// real ticker — when paired with NewConfigManagerWithDebounce(dir, 0)
// the entire detect→reload chain becomes deterministic, eliminating the
// real-time-dependent flake that motivated TRK-011.
//
// Production behavior is unchanged: WatchLoop still calls this on every
// tick and the debounce path still gates the actual reload.
func (m *ConfigManager) tickOnce() {
	if m.isDir {
		changed, reason, err := m.detectChange()
		if err != nil {
			m.getLogger().Printf("WARN: cannot check config %s: %v", m.path, err)
			// #2452: this tick applies nothing, and the tree stays frozen at
			// the last good config for as long as the scan keeps failing
			// (/ready stays 200 by decision). The counter is the only
			// alertable trace; reload_trigger_total must NOT move here.
			m.getMetrics().IncScanFailure(err)
			// #4414: no config can be loaded from the tree as it stands.
			m.getMetrics().SetLastReloadSuccessful(false)
			return
		}
		if changed {
			m.getLogger().Printf("Config changed, scheduling debounced reload...")
			// v2.7.0: route through debounce even for flat mode so an
			// ops tool that rapidly rewrites multiple files coalesces
			// into a single reload.
			m.triggerDebouncedReload(reason)
			return
		}
		// #4263: nothing moved on disk, but the committed config may have
		// reached its next `expires:` (armExpiryReload's safety net).
		// A reload already pending is left alone: re-triggering it on every
		// tick would push its timer out for good when the debounce window
		// is no shorter than the tick.
		if m.expiredCommit() && !m.debouncePending() {
			m.triggerDebouncedReload(reasonThresholdExpiry)
			return
		}
		// #4414: the tree is the committed one again (a failed reload's
		// change was reverted, say), so the committed config answers for it.
		m.getMetrics().SetLastReloadSuccessful(true)
		// #2100: nothing moved, so no reload will run — but a tenant whose
		// merged_hash a previous reload could not read is still stale.
		m.retryFailedMergedHashes()
		return
	}

	// Single-file mode: full reload (no incremental benefit)
	_, hash, err := loadFile(m.path)
	if err != nil {
		m.getLogger().Printf("WARN: cannot check config %s: %v", m.path, err)
		// #4414: the file cannot be read or parsed: no config can be
		// loaded from it, and the last good one keeps serving.
		m.getMetrics().SetLastReloadSuccessful(false)
		return
	}

	m.mu.RLock()
	changed := hash != m.lastHash
	m.mu.RUnlock()

	// #4263: an unchanged file is loaded again once the committed config no
	// longer answers for the clock (its next `expires:`, or the clock set
	// back before the last one) — unless the expiry reload is already
	// pending, which this tick would only push back.
	if !changed {
		// #4414: the file is the committed one (a broken edit reverted).
		// An expiry reload below re-Sets it again.
		m.getMetrics().SetLastReloadSuccessful(true)
	}
	if changed || (m.expiredCommit() && !m.debouncePending()) {
		m.getLogger().Printf("Config changed, reloading...")
		// The expiry timer reloads this file too (triggerDebouncedReload,
		// under reloadMu): this reload takes reloadMu as well, so an older
		// read can never commit over a newer one (#4333 review).
		m.reloadMu.Lock()
		err := m.Load()
		m.reloadMu.Unlock()
		if err != nil {
			m.getLogger().Printf("ERROR: failed to reload config: %v", err)
		}
	}
}

// detectChange runs directory-mode change detection — the flat-scan
// (v2.1.0) or hierarchical-scan (v2.8.0 A-10 fix, Issue #52) path
// depending on whether hierarchical mode has been activated for this
// config root.
//
// Both paths are ONE walk (scanDirTreeAt with the retained scan as the
// prior, so an unchanged file costs a stat, not a read); they differ in
// what they compare and in the reason they return:
//
//   - Flat: composite hash against the last commit's. Returns
//     reason=source so the debounce path emits
//     da_config_reload_trigger_total{reason="source"}.
//   - Hierarchical: per-file hash against the installed hierarchy plane's
//     (absolute keys); any file added/removed/changed constitutes a
//     change, and so does a composite that moved without one (an entry
//     that became unreadable, a NotFile: #4042). Returns reason=forced; diffAndReload will categorize the
//     actual reason via its per-tenant hash compare.
//
// In both, a duplicate tenant (TreeScan.Conflict) is a scan error.
//
// O(N) compare for hierarchical mode is acceptable: at WatchInterval
// cadence (30s default) with 1000 files it adds ~1k comparisons/30s —
// negligible.
//
// The scan is NOT retained here: the prior must stay the tree of the last
// commit (see flatScanState.tree), and a tick that detects a change
// commits nothing — the debounced reload walks again and commits that.
//
// v2.8.0 PR-3: extracted from WatchLoop so the dual-path lives in a
// named seam. Single-file mode stays inline in WatchLoop because its
// reload semantics differ (synchronous m.Load instead of debounced).
//
// Caller responsibilities: log the (warning-level) error, and on
// changed=true call triggerDebouncedReload(reason).
func (m *ConfigManager) detectChange() (bool, string, error) {
	// #4266: in decode mode the tick holds reloadMu from the decode of the
	// ConfigMap mount to the end of its walk: the decode is the one write to
	// the tree a reload reads, and the walk then sees exactly the generation
	// it decoded (a reload cannot decode a newer one under it). A kubelet
	// `..data` swap therefore reaches the tree this walk compares.
	if m.decodeSrc != "" {
		m.reloadMu.Lock()
		defer m.reloadMu.Unlock()
	}
	if err := m.prepareScanRoot(); err != nil {
		return false, "", err
	}
	m.mu.RLock()
	tree := m.flat.tree
	prevHash := m.lastHash
	hierarchical := m.hierarchy.enabled
	priorHierHashes := m.hierarchy.hashes
	m.mu.RUnlock()

	scan, err := scanDirTreeAt(m.path, tree, m.getMetrics(), m.getLogger(), m.walkClock())
	// A duplicate tenant is a scan error in BOTH modes (#2452). Flat mode
	// used to ignore the Conflict here: the composite hash still moved, so
	// every tick scheduled a reload and the reload's own scan rejected it —
	// and with -scan-debounce longer than -reload-interval each tick reset
	// the debounce timer before it could fire, so that reload never ran and
	// the duplicate was never counted. Failing here sends both modes down
	// tickOnce's WARN + IncScanFailure path, once per tick.
	//
	// #2592: so is a root that cannot be listed, or a tree with no usable
	// file (scanVerdict). Both used to read as "every file removed": the
	// tree stayed frozen anyway (the commit refuses an empty tree), but the
	// scan counted as clean and, in hierarchical mode, every tenant was
	// counted as a delete on every tick.
	if err == nil {
		err = scanVerdict(scan, m.path)
	}
	if hierarchical {
		if err != nil {
			return false, "", fmt.Errorf("hierarchical scan: %w", err)
		}
		// #4042: the walk's identity too, not only the files — an entry
		// that became unreadable, or a NotFile, changes it with no file
		// added, removed or rewritten, and config_hash (lastHash) must
		// follow the tree in this mode as it does in flat mode.
		changed := len(scan.Files) != len(priorHierHashes) || scan.Composite != prevHash
		if !changed {
			for _, f := range scan.Files {
				if priorHierHashes[f.AbsPath] != f.Hash {
					changed = true
					break
				}
			}
		}
		if !changed {
			m.adoptQuietScan(tree, scan)
		}
		return changed, ReloadReasonForced, nil
	}

	if err != nil {
		return false, "", err
	}
	if scan.Composite != prevHash {
		return true, ReloadReasonSource, nil
	}
	m.adoptQuietScan(tree, scan)
	return false, ReloadReasonSource, nil
}

// adoptQuietScan makes a quiet tick's scan the prior of the next one
// (#4632). The walk refuses the fast-path to a file its prior read while the
// mtime was inside TreeScanMtimeGuard, so the read that settles it has to
// become a prior: with flat.tree only ever set by a commit, a file the
// commit's scan read young was read again on every quiet tick until the
// next commit (decode mode writes the whole tree just before its first load,
// so that was every file).
//
// Sound because the tick found nothing changed: every file hashes as in the
// prior, so the commit's hashes/configs pair with this scan as they did with
// the old one (commitFlatFrom gates partial reuse on the hash anyway). Swapped
// only while flat.tree is still the prior this tick walked against: a commit
// that landed in between installed a newer scan, which wins.
func (m *ConfigManager) adoptQuietScan(prior, scan *treeScan) {
	scan.ReleaseData()
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.flat.tree == prior {
		m.flat.tree = scan
	}
}

func (m *ConfigManager) GetConfig() *ThresholdConfig {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.config
}

func (m *ConfigManager) IsLoaded() bool {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.loaded
}

func (m *ConfigManager) LastReload() time.Time {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.lastReload
}

// GetConfigInfo returns config source metadata for the threshold_exporter_config_info metric (v2.3.0).
func (m *ConfigManager) GetConfigInfo() ConfigInfo {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return ConfigInfo{
		ConfigSource: m.configSource,
		GitCommit:    m.gitCommit,
	}
}

// detectConfigSource determines the config source mode and git commit.
//
// Detection logic:
//  1. If .git-revision file exists adjacent to config path → "git-sync" + read commit hash
//  2. If OPERATOR_CRD_SOURCE env is set → "operator"
//  3. Default → "configmap"
//
// Called on initial load and each reload to pick up git-sync rotations.
//
// Pure w.r.t. ConfigManager state: it reads only the immutable m.path /
// m.isDir (fixed at construction) plus the filesystem/env, and RETURNS
// the detected values instead of writing m.configSource / m.gitCommit
// directly. commitConfig writes them under m.mu so concurrent
// GetConfigInfo readers never race an unsynchronised field write.
func (m *ConfigManager) detectConfigSource() (configSource, gitCommit string) {
	gitCommit = ""
	configSource = "configmap"

	// Check for .git-revision file (written by git-sync sidecar)
	var searchDir string
	if m.decodeSrc != "" {
		// #4266: the decoded tree holds no hidden file; the mount does.
		searchDir = m.decodeSrc
	} else if m.isDir {
		searchDir = m.path
	} else {
		searchDir = filepath.Dir(m.path)
	}
	revFile := filepath.Join(searchDir, ".git-revision")
	if data, err := config.ReadConfFile(revFile); err == nil {
		commit := strings.TrimSpace(string(data))
		if commit != "" {
			gitCommit = commit
			configSource = "git-sync"
		}
	}

	// Operator CRD source override (set by operator-generate sidecar or init container)
	if configSource != "git-sync" {
		if v := os.Getenv("OPERATOR_CRD_SOURCE"); v != "" {
			configSource = "operator"
		}
	}

	return configSource, gitCommit
}
