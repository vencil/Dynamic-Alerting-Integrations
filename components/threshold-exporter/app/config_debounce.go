package main

// ============================================================
// Debounced reload + hierarchical diff
// ============================================================
//
// This file wires the single conf.d tree walk (pkg/config/tree_scan.go) and the
// deep merge + dual-hash engine (config_inheritance.go) into ConfigManager's
// WatchLoop via a burst-coalescing debounce window.
//
// Why a debounce:
//
//   - K8s ConfigMap volumes update via symlink rotation which fires several
//     fsnotify events back-to-back in a ~50-200ms window (kubelet does
//     ..data/..2026_04_18/… rename dance). Naive reload on each event causes
//     N partial loads where N-1 are stale.
//   - git-sync and operator batch writes can drop 10+ files inside a single
//     rsync burst. Debouncing collapses those into one full rehash.
//   - Tests need deterministic batching; a 1ms window via
//     NewConfigManager(path, WithDebounce(time.Millisecond)) lets us fire N
//     events fast and assert exactly one reload.
//
// Why it lives beside the ConfigManager struct (package main) and not inside
// the public pkg/config: the debounce state is intrinsic to the running
// daemon's reload loop — library consumers (tenant-api) don't need it.
//
// Interaction with the flat incremental path (incrementalLoadFrom):
//
//   - When hierarchicalMode == false, diffAndReload delegates to
//     incrementalLoadFrom (fed the scan it already took) so legacy flat
//     conf.d/ layouts keep their existing semantics untouched.
//   - When hierarchicalMode == true, diffAndReload owns the reload pipeline
//     end-to-end: ONE scan → diff → per-tenant merged_hash → atomic swap of
//     hierarchy.mergedHashes + hierarchy.graph, then commitFlatFrom on the SAME scan
//     for the ThresholdConfig view consumed by the collector (#1568: a
//     reload tick walks the tree once).
//
// Close() stops the debounce timer, so a pending reload cannot fire after
// shutdown. The timer is an AfterFunc timer rather than a timer plus a
// receiving goroutine, which avoids the receive-channel race documented in
// the "Stop + drain" Go FAQ.

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"log"
	"path/filepath"
	"runtime/debug"
	"slices"
	"sync/atomic"
	"time"

	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// Reload trigger reasons — label values for the
// da_config_reload_trigger_total CounterVec.
//
// Kept as constants (not an enum type) so the metric label and the log line
// always agree string-for-string. Python describe_tenant.py doesn't emit
// these; they are Go-exporter internal observability.
const (
	ReloadReasonSource    = string(scrape.BlastReasonSource)    // a tenant YAML changed
	ReloadReasonDefaults  = string(scrape.BlastReasonDefaults)  // a _defaults.yaml changed
	ReloadReasonNewTenant = string(scrape.BlastReasonNewTenant) // scan discovered a tenant ID absent previously
	ReloadReasonDelete    = string(scrape.BlastReasonDelete)    // a tenant file disappeared
	// ReloadReasonForced is a debounce trigger only (detectChange's
	// hierarchical verdict, before the tick attributes each tenant): never a
	// blast-radius reason.
	ReloadReasonForced = "forced"
)

// triggerDebouncedReload records a reload trigger and arms (or resets) the
// debounce timer. Thread-safe: multiple goroutines may call concurrently.
//
// Behavior:
//   - First call: starts timer; timer fires diffAndReload after
//     m.debounce.window elapsed.
//   - Subsequent calls within the window: reset the timer — the reload
//     slides forward, keeping the total batch bounded by the slowest caller.
//   - m.debounce.window == 0: synchronous fallback. Calls diffAndReload
//     inline, for call-sites that explicitly opt out (e.g. first-load
//     bootstrap).
//
// `reason` is appended to pendingReasons for collector metrics. Deliberately
// unfiltered for duplicates — a storm of 10 "source" events is itself a
// signal and we want to count them as 10 increments.
func (m *ConfigManager) triggerDebouncedReload(reason string) {
	clock := m.getClock()
	if m.debounce.window <= 0 {
		// Synchronous fallback — used by tests that need no timer and by
		// the initial Load() bootstrap where we don't want to gate startup
		// on a timer. Observe reload duration so callers using the
		// zero-window opt-out still feed the reload-duration histogram.
		m.recordReason(reason)
		// Outermost reload entry → take reloadMu here (see the field doc in
		// config.go). debounce.mu is not held at this point.
		m.reloadMu.Lock()
		t0 := time.Now()
		_, _, err := m.diffAndReload()
		m.getMetrics().ObserveReloadDuration(time.Since(t0))
		m.reloadMu.Unlock()
		if err != nil {
			m.getLogger().Printf("ERROR: synchronous reload failed: %v", err)
		}
		m.maybeFreeOSMemory()
		return
	}

	m.debounce.mu.Lock()
	m.debounce.pendingReasons = append(m.debounce.pendingReasons, reason)
	if m.debounce.timer == nil {
		// First event in this window — arm the timer.
		m.debounce.timer = clock.AfterFunc(m.debounce.window, m.fireDebounced)
		m.debounce.mu.Unlock()
		return
	}
	// Subsequent event: slide the window. Stop() returning false means the
	// timer has fired and its fireDebounced is waiting on debounce.mu (a
	// completed fire would have cleared m.debounce.timer). That fire will
	// take the reason appended above, so the spent timer must not be
	// re-armed: a Reset on it would schedule a second, empty fire.
	if m.debounce.timer.Stop() {
		m.debounce.timer.Reset(m.debounce.window)
	}
	m.debounce.mu.Unlock()
}

// recordReason appends to pendingReasons under debounce.mu. Exported as a
// method (not inlined) so the synchronous fallback path and the regular
// path share identical reason-list semantics.
func (m *ConfigManager) recordReason(reason string) {
	m.debounce.mu.Lock()
	m.debounce.pendingReasons = append(m.debounce.pendingReasons, reason)
	m.debounce.mu.Unlock()
}

// fireDebounced is invoked by time.AfterFunc when the debounce window
// elapses. It swaps out the pending reasons under the mutex (so new
// triggers arriving during the reload accumulate into the next batch),
// then runs diffAndReload without holding the mutex so a long reload does
// not block new triggers.
//
// Because debounce.timer is cleared before the reload runs, a trigger that
// arrives mid-reload arms a NEW timer, and that timer can fire while this
// reload is still running. The reload therefore runs under reloadMu:
// the second fire waits for the first to finish instead of
// committing between our walk and our commit. It is taken only after
// debounce.mu is released — reloadMu is the outermost lock, and holding
// debounce.mu while waiting on it would also stall every trigger for the
// length of a reload.
func (m *ConfigManager) fireDebounced() {
	m.debounce.mu.Lock()
	// Snapshot reasons and clear state so concurrent triggerDebouncedReload
	// calls start a fresh window.
	reasons := m.debounce.pendingReasons
	m.debounce.pendingReasons = nil
	m.debounce.timer = nil
	m.debounce.mu.Unlock()

	// Observe debounce batch size (effectiveness signal)
	// before the reload so the sample lands even if diffAndReload
	// errors out. Sample count == fire count by construction.
	m.getMetrics().ObserveDebounceBatch(len(reasons))
	atomic.AddUint64(&m.debounce.fired, 1)
	// t0 is taken after the lock so the reload-duration histogram keeps
	// measuring the reload, not the time spent queued behind another one.
	m.reloadMu.Lock()
	t0 := time.Now()
	_, _, err := m.diffAndReload()
	m.getMetrics().ObserveReloadDuration(time.Since(t0))
	m.reloadMu.Unlock()
	if err != nil {
		m.getLogger().Printf("ERROR: debounced reload failed: %v", err)
	}
	m.maybeFreeOSMemory()
}

// maybeFreeOSMemory returns idle heap pages to the OS after a reload when
// the -free-os-mem-after-reload lever is on. No-op by default.
//
// debug.FreeOSMemory() forces a GC and an immediate scavenge, so it is
// deliberately called OUTSIDE m.mu and only once per fired reload window
// (not per affected tenant). It runs even on reload error: a failed reload
// still allocated scan/parse buffers whose backing pages are exactly what
// we want returned. The cost is one extra STW GC per reload, which is
// acceptable because production reload cadence is hours-to-days; the lever
// exists so the #459 soak can quantify whether aggressive return-to-OS
// bounds the sys_bytes / heap_idle high-water creep.
func (m *ConfigManager) maybeFreeOSMemory() {
	if !m.freeOSMemEnabled() {
		return
	}
	debug.FreeOSMemory()
	m.getMetrics().IncFreeOSMemory()
}

// DebounceFiredCount returns how many debounce windows have fired since
// construction. Test-only accessor; production code should not rely on
// this for correctness. Uses atomic load so callers don't need the mutex.
func (m *ConfigManager) DebounceFiredCount() uint64 {
	return atomic.LoadUint64(&m.debounce.fired)
}

// PendingDebounceReasons returns a snapshot of the current debounce
// window's accumulated reasons. Test-only; callers should not mutate.
func (m *ConfigManager) PendingDebounceReasons() []string {
	m.debounce.mu.Lock()
	defer m.debounce.mu.Unlock()
	out := make([]string, len(m.debounce.pendingReasons))
	copy(out, m.debounce.pendingReasons)
	return out
}

// Close releases the debounce timer to prevent goroutine leaks on graceful
// shutdown. Safe to call multiple times. Does NOT wait for a pending
// fireDebounced call to finish — the caller should have already closed the
// WatchLoop stop channel first.
//
// Stopping debounce.timer is the contract main's shutdown relies on. If
// production Main gains a SIGTERM path that can't guarantee WatchLoop is
// done, we'd need to add a wait group here; for now the 15s HTTP shutdown
// grace in main.go overshoots any debounce window comfortably.
func (m *ConfigManager) Close() {
	m.debounce.mu.Lock()
	if m.debounce.timer != nil {
		m.debounce.timer.Stop()
		m.debounce.timer = nil
	}
	m.debounce.pendingReasons = nil
	if m.debounce.expiryTimer != nil {
		m.debounce.expiryTimer.Stop()
		m.debounce.expiryTimer = nil
	}
	m.debounce.mu.Unlock()
}

// reasonThresholdExpiry is the reload reason of a tree whose committed
// config has reached its ValidUntil.
const reasonThresholdExpiry = "threshold_expiry"

// armExpiryReload schedules a reload at cfg's ValidUntil — the next
// `expires:` of the tree, from which on the committed config no longer
// answers for the instant — replacing any earlier schedule. The
// reload goes through triggerDebouncedReload, so it takes reloadMu like any
// other and scrapes never wait on it; until it commits (the debounce window
// plus one build) the previous config is served. No ValidUntil: none.
func (m *ConfigManager) armExpiryReload(cfg *ThresholdConfig) {
	clock := m.getClock()
	m.debounce.mu.Lock()
	defer m.debounce.mu.Unlock()
	if m.debounce.expiryTimer != nil {
		m.debounce.expiryTimer.Stop()
		m.debounce.expiryTimer = nil
	}
	until, ok := cfg.ValidUntil()
	if !ok {
		return
	}
	d := until.Sub(clock.Now())
	if d < 0 {
		d = 0
	}
	m.debounce.expiryTimer = clock.AfterFunc(d, func() { m.triggerDebouncedReload(reasonThresholdExpiry) })
}

// walkClock is the clock this manager's conf.d walks age mtimes against:
// walkNow when a test set one, the wall clock otherwise (see walkNow).
func (m *ConfigManager) walkClock() func() time.Time {
	if m.walkNow == nil {
		return time.Now
	}
	return m.walkNow
}

// debouncePending reports whether a debounced reload is scheduled and has
// not fired yet.
func (m *ConfigManager) debouncePending() bool {
	m.debounce.mu.Lock()
	defer m.debounce.mu.Unlock()
	return m.debounce.timer != nil
}

// expiredCommit reports whether the committed config no longer answers for
// the manager's clock (ValidAt): past its next `expires:` — the watch tick's
// safety net under armExpiryReload — or before the last one it saw pass (the
// clock set back).
func (m *ConfigManager) expiredCommit() bool {
	return !m.GetConfig().ValidAt(m.Now())
}

// reloadPriorState bundles every m.* hierarchy field captured under
// RLock at the start of diffAndReload. Snapshotting up-front lets the
// I/O below run lock-free so /metrics scrapes (which take RLock via
// GetConfig) aren't blocked by YAML parses or disk reads.
type reloadPriorState struct {
	hashes           map[string]string
	mergedHashes     map[string]string
	tenantSources    map[string]string
	parsedDefaults   map[string]map[string]any // shadow-vs-cosmetic baseline
	hierarchicalMode bool
	// tree is the last commit's scan, the prior of this tick's walk
	// (flatScanState.tree). It carries the mtimes the fast-path compares
	// against AND the tenant declarations it must carry across.
	tree *treeScan
	// graph is the last commit's inheritance graph. classifyTenant compares
	// each tenant's prior defaults chain (path sequence) against this tick's:
	// a chain whose MEMBERSHIP changed — a `_defaults` file deleted, or the
	// selected carrier of a co-located `.yaml`/`.yml` pair switching to a
	// file whose hash was already known — moves merged_hash even though no
	// entry of the new chain changed hash. nil before hierarchical
	// mode first commits.
	graph *InheritanceGraph
	// platform is the last commit's root platform files' `tenants:`
	// blocks: the second input set classifyTenant compares, and
	// the decode cache this tick's LoadRootPlatformTenants reuses by hash.
	platform []config.PlatformTenants
	// profiles is the last commit's root platform files' `profiles:` set:
	// what this tick's is compared with, and reused as is when no
	// root platform file moved.
	profiles *config.PlatformProfiles
	// withholdBuiltin is the last commit's TreeScan.RootBuiltinWithheld:
	// merged_hash left the built-in layer out.
	withholdBuiltin bool
	// mergeRetry is the tenants the last tick could not recompute because
	// a read failed: recomputed on this tick even if nothing that
	// feeds them moved.
	mergeRetry map[string]struct{}
}

// reloadScanState bundles the hierarchy projection of this tick's scan
// (hierarchyScanOf) when the tick reloads on the hierarchical plane, plus
// the scan itself so the flat view is rebuilt from the same walk.
type reloadScanState struct {
	tenants  map[string]string
	defaults map[string]bool
	hashes   map[string]string
	graph    *InheritanceGraph
	tree     *treeScan
	// platform is this tick's root platform files' `tenants:` blocks;
	// platformMoved is platformFilesMoved(prior, this) — false on
	// the common tick, which skips the per-tenant comparison.
	platform      []config.PlatformTenants
	platformMoved bool
	// profiles is this tick's root platform files' `profiles:` set
	// — the prior's own pointer when no root platform file moved,
	// so the common tick decodes nothing. changedProfiles is
	// config.ChangedProfiles(prior, this): nil on every tick where no
	// profile's content moved, which skips the per-tenant question.
	profiles        *config.PlatformProfiles
	changedProfiles map[string]struct{}
	// withholdBuiltin is this tick's TreeScan.RootBuiltinWithheld;
	// withholdMoved: it differs from the prior commit's, so every
	// tenant's merged_hash is computed again (the chain may not have moved:
	// an unreadable `_defaults.yml` beside a readable `_defaults.yaml`).
	withholdBuiltin, withholdMoved bool
}

// reloadResult bundles classifyAndCount's output for installNewHierarchyState
// and the diffAndReload return value. blast-radius histogram observations
// are emitted inside classifyAndCount before it returns; this struct only
// carries the state the install step needs to atom-swap.
type reloadResult struct {
	newMergedHashes   map[string]string
	newParsedDefaults map[string]map[string]any
	// newMergeRetry is this tick's failed-read tenants, installed
	// as hierarchy.mergeRetry. nil = none.
	newMergeRetry map[string]struct{}
	reloaded      int
	noOp          int
}

// snapshotPriorState reads every m.* field that diffAndReload needs into
// a local struct under RLock, then releases the lock so subsequent disk
// I/O + YAML parses run unblocked from /metrics scrapers.
//
// Never hold m.mu across recomputeMergedHashWith — long holds stall
// scrapes.
func (m *ConfigManager) snapshotPriorState() reloadPriorState {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return reloadPriorState{
		hashes:           m.hierarchy.hashes,
		mergedHashes:     m.hierarchy.mergedHashes,
		tenantSources:    m.hierarchy.tenantSources,
		parsedDefaults:   m.hierarchy.parsedDefaults,
		graph:            m.hierarchy.graph,           // #1964: prior chain membership
		platform:         m.hierarchy.platform,        // #2019: prior platform per-tenant blocks
		profiles:         m.hierarchy.profiles,        // #2117: prior profiles
		withholdBuiltin:  m.hierarchy.withholdBuiltin, // #3832
		mergeRetry:       m.hierarchy.mergeRetry,      // #2100: failed-read tenants to retry
		hierarchicalMode: m.hierarchy.enabled,
		tree:             m.flat.tree,
	}
}

// reloadScan is a reload tick's walk: ONE scanDirTreeAt with the retained
// prior, judged by scanVerdict. A failed scan is logged and counted here;
// the caller applies nothing.
func (m *ConfigManager) reloadScan(prior reloadPriorState) (*treeScan, error) {
	// The caller holds reloadMu, so the tree this reload walks and
	// later re-reads is the generation decoded here.
	var scan *treeScan
	scanErr := m.prepareScanRoot()
	if scanErr == nil {
		scan, scanErr = scanDirTreeAt(m.path, prior.tree, m.getMetrics(), m.getLogger(), m.walkClock())
	}
	if scanErr == nil {
		scanErr = scanVerdict(scan, m.path) // duplicate tenant, unlistable root, empty tree
	}
	if scanErr != nil {
		// The wording names no mode. This scan runs before the plane
		// is chosen (the choice needs its result), so it fails the same way
		// in both, and naming either one would send a flat-mode operator
		// looking for a `_defaults.yaml` that is not there.
		m.getLogger().Printf("ERROR: scan failed: %v", scanErr)
		m.getMetrics().IncScanFailure(scanErr) // #2452
		return nil, scanErr
	}
	return scan, nil
}

// reloadFlat is the flat plane's reload of a scan: incremental against the
// flat cache, or — with no cache yet to diff against — a full load of the
// same scan, so the flat tick does not walk again.
func (m *ConfigManager) reloadFlat(scan *treeScan) error {
	m.mu.RLock()
	hasCache := len(m.flat.hashes) > 0
	m.mu.RUnlock()
	var err error
	if hasCache {
		err = m.incrementalLoadFrom(scan)
	} else {
		err = m.fullDirLoadFrom(scan)
	}
	if err != nil {
		m.getLogger().Printf("ERROR: incremental load failed: %v", err)
	}
	return err
}

// hierarchyScanOf is the hierarchy projection of this tick's scan.
func hierarchyScanOf(scan *treeScan, prior reloadPriorState) reloadScanState {
	platform := config.LoadRootPlatformTenants(scan, prior.platform, readTreeFile)
	platformMoved := platformFilesMoved(prior.platform, platform)
	// The profiles come from the same files. Unmoved files ⇒ the
	// prior set as is (no decode on the common tick); moved ⇒ decoded
	// again and compared, per profile name.
	// No prior set (hierarchical mode not yet committed) ⇒ nothing to
	// compare against: every tenant is computed fresh on that tick anyway.
	profiles, changedProfiles := prior.profiles, map[string]struct{}(nil)
	if platformMoved || profiles == nil {
		profiles = config.LoadRootPlatformProfiles(scan, readTreeFile)
		if prior.profiles != nil {
			changedProfiles = config.ChangedProfiles(prior.profiles, profiles)
		}
	}
	withhold := scan.RootBuiltinWithheld() // #3832
	return reloadScanState{
		tenants:         scan.Tenants,
		defaults:        scan.Defaults,
		hashes:          scan.AbsHashes(),
		graph:           scan.InheritanceGraph(),
		tree:            scan,
		platform:        platform,
		platformMoved:   platformMoved,
		profiles:        profiles,
		changedProfiles: changedProfiles,
		withholdBuiltin: withhold,
		withholdMoved:   withhold != prior.withholdBuiltin,
	}
}

// reloadHierarchical is the hierarchical plane's reload of a scan:
// per-tenant classification against the prior, then one commit of both
// planes.
func (m *ConfigManager) reloadHierarchical(prior reloadPriorState, tree *treeScan) (reloaded, noOp int, err error) {
	scan := hierarchyScanOf(tree, prior)
	result := m.classifyAndCount(prior, scan)
	if err := m.installNewHierarchyState(scan, result); err != nil {
		return result.reloaded, result.noOp, err
	}
	return result.reloaded, result.noOp, nil
}

// reloadEmissionKey is the group-by key for the per-tick blast-radius
// histogram: each tenant contributes one increment to exactly one
// (reason, scope, effect) bucket, and classifyAndCount emits a single
// Observe(N=count) per non-empty bucket afterwards. Preserves dimensional
// detail (a tick can fire applied/shadowed/cosmetic concurrently) without
// conflating distinct events into one sample.
type reloadEmissionKey struct {
	reason scrape.BlastReason
	scope  scrape.BlastScope
	effect scrape.BlastEffect
}

// rebuildParsedDefaults rebuilds the parsedDefaults cache for a reload tick:
// it reuses the prior parse for any defaults file whose hash did
// not move and re-parses the rest. Read/parse failures are log-and-skip (same
// policy as coldHierarchyWith cold start). Extracted from classifyAndCount.
func (m *ConfigManager) rebuildParsedDefaults(prior reloadPriorState, scan reloadScanState) map[string]map[string]any {
	out := make(map[string]map[string]any, len(scan.defaults))
	for dp := range scan.defaults {
		if scan.hashes[dp] == prior.hashes[dp] {
			if cached, ok := prior.parsedDefaults[dp]; ok && cached != nil {
				out[dp] = cached
				continue
			}
		}
		b, rerr := config.ReadConfFile(dp)
		if rerr != nil {
			m.getLogger().Printf("WARN: parsedDefaults: read %q: %v", dp, rerr)
			continue
		}
		parsed, perr := config.ParseDefaultsBytes(b)
		if perr != nil {
			m.getLogger().Printf("WARN: parsedDefaults: parse %q: %v", dp, perr)
			continue
		}
		out[dp] = parsed
	}
	return out
}

// classifyTenant classifies one tenant during a reload tick into its
// reload/no-op category, updating res (merged_hash, reloaded/noOp counters) and
// the per-tick emission buckets, and emitting the trigger/shadowed/noop
// counters. Extracted verbatim from the classifyAndCount per-tenant loop body;
// res is mutated through the pointer, buckets through the shared map.
//
// tenantFiles is this tick's tenant files, each read and parsed once for
// every tenant it declares — classifyAndCount's, dropped with it.
func (m *ConfigManager) classifyTenant(tid, srcPath string, prior reloadPriorState, scan reloadScanState, res *reloadResult, buckets map[reloadEmissionKey]int, tenantFiles *tenantFilesOnce) {
	prevSrc, wasKnown := prior.tenantSources[tid]
	sourceChanged := !wasKnown || prevSrc != srcPath || scan.hashes[srcPath] != prior.hashes[srcPath]

	defaultsChain := scan.graph.TenantDefaults[tid]
	// scopePaths: the defaults files whose change this tick feeds the
	// tenant — chain entries whose hash moved, plus any path that
	// left or joined the chain. Hash comparison alone misses a membership
	// change: deleting a `_defaults` file, or a co-located `.yaml`/`.yml`
	// pair switching its selected carrier to a file whose hash was already
	// in prior.hashes, leaves every entry of the NEW chain hash-stable while
	// the merge input changed.
	scopePaths := hashChangedChainPaths(defaultsChain, scan.hashes, prior.hashes)
	membershipChanged := false
	var removedPaths, addedPaths []string
	if prior.graph != nil {
		// A tenant absent from the prior graph compares as an empty chain;
		// a genuinely new tenant is already sourceChanged, so this only
		// adds signal for tenants that were known.
		priorChain := prior.graph.TenantDefaults[tid]
		if !slices.Equal(priorChain, defaultsChain) {
			membershipChanged = true
			removedPaths, addedPaths = chainMembershipDelta(priorChain, defaultsChain)
			scopePaths = append(scopePaths, removedPaths...)
			scopePaths = append(scopePaths, addedPaths...)
		}
	}
	// The root platform files' entries for this tenant are merge
	// input too, outside the chain. Compared only on a tick where some
	// root platform file moved, and then per tenant — an edit to another
	// tenant's entry does not touch this one.
	var overlayKeys []string
	if scan.platformMoved {
		var overlayPaths []string
		overlayPaths, overlayKeys = platformOverlayDelta(prior.platform, scan.platform, tid)
		scopePaths = append(scopePaths, overlayPaths...)
	}
	// So are the root platform files' `profiles:` — for a tenant
	// whose `_profile` names a profile this tick changed. Asked only on a
	// tick where some profile's content moved; a changed tenant file is
	// recomputed (and attributed to its source) anyway.
	var profileKeys []string
	if len(scan.changedProfiles) > 0 && !sourceChanged {
		var profilePaths []string
		profilePaths, profileKeys = profileDeltaFor(tid, srcPath, prior, scan)
		scopePaths = append(scopePaths, profilePaths...)
	}
	defaultsChanged := membershipChanged || len(scopePaths) > 0
	_, retrying := prior.mergeRetry[tid]

	if !sourceChanged && !defaultsChanged && !retrying && !scan.withholdMoved {
		// Reuse cached merged_hash — nothing that feeds this tenant moved.
		if prev, ok := prior.mergedHashes[tid]; ok {
			res.newMergedHashes[tid] = prev
			return
		}
		// No cached value (first scan after enabling hierarchical mode).
		// Fall through to compute.
	}

	overlay := config.PlatformOverlayFor(scan.platform, tid)
	mh, mergeErr := m.recomputeMergedHashWith(tid, srcPath, defaultsChain, config.TenantLayers{Overlay: overlay, Profiles: scan.profiles, WithholdBuiltin: scan.withholdBuiltin}, tenantFiles)
	if mergeErr != nil {
		// A failed READ is not a fact about the inputs this tick
		// commits (their hashes come from the scan), so the tenant is
		// marked for retry: by tickOnce's retryFailedMergedHashes on a
		// tick that finds no change, or here on one that reloads. A parse/merge
		// error is a fact about those bytes: retrying unchanged bytes
		// fails the same way, so it is not retried (and its parse-failure
		// signal is not re-emitted every tick). One attempt per tick; the
		// skip line is written when the failure starts, not on every
		// retry that fails again.
		if isMergeReadError(mergeErr) {
			if res.newMergeRetry == nil {
				res.newMergeRetry = make(map[string]struct{})
			}
			res.newMergeRetry[tid] = struct{}{}
			if !retrying {
				logMergeSkip(m.getLogger(), tid, "debounced-reload", mergeErr)
			}
		} else {
			logMergeSkip(m.getLogger(), tid, "debounced-reload", mergeErr)
		}
		// Preserve any prior merged_hash we had so the committed
		// hierarchy keeps the last-known-good value. Absent prior
		// → mark empty (tenant will read as merge-failing).
		if prev, ok := prior.mergedHashes[tid]; ok {
			res.newMergedHashes[tid] = prev
		}
		return
	}
	res.newMergedHashes[tid] = mh
	if retrying {
		m.getLogger().Printf("INFO: merged_hash for tenant=%s recomputed after an earlier read failure", tid)
	}
	// A retry that catches up with nothing moved on disk is not a reload:
	// neither branch below fires, so the reload attribution (triggers,
	// no-op/shadowed, blast radius) is what it was before #2100 — the
	// failing tick never counted this tenant, and neither does this one.

	if sourceChanged {
		res.reloaded++
		if wasKnown {
			m.getMetrics().IncReloadTrigger(ReloadReasonSource)
			buckets[reloadEmissionKey{scrape.BlastReasonSource, scrape.BlastScopeTenant, scrape.BlastEffectApplied}]++
		} else {
			m.getMetrics().IncReloadTrigger(ReloadReasonNewTenant)
			buckets[reloadEmissionKey{scrape.BlastReasonNewTenant, scrape.BlastScopeTenant, scrape.BlastEffectApplied}]++
		}
	} else if defaultsChanged {
		scope := widestPathScope(scopePaths, m.path)
		if scope == "" {
			// Defensive: defaultsChanged was true but no path was
			// attributed. Only reachable when the chain was reordered
			// with identical membership and hashes — fall back to unknown.
			scope = scrape.BlastScopeUnknown
		}
		if prev, ok := prior.mergedHashes[tid]; ok && prev == mh {
			// Defaults file changed but the resulting merged_hash
			// didn't — "quiet defaults edit". It splits into shadowed (tenant override blocked the change)
			// vs cosmetic (comment/reorder/whitespace).
			//
			// A chain-membership change whose merged_hash did not
			// move lands here too. The classifier counts a file that left
			// the chain as withdrawing every key it set and a file that
			// joined as applying every key it sets — except a same-directory
			// carrier switch, diffed old carrier vs new — so a removal the
			// tenant overrides reads as shadowed and one another chain
			// entry already supplies reads as cosmetic — same two effects,
			// no new label.
			res.noOp++
			tenantBytes, err := config.ReadConfFile(srcPath)
			var effect scrape.BlastEffect
			if err == nil {
				effect, err = classifyDefaultsNoOpEffect(
					tenantBytes, tid, defaultsChain,
					prior.parsedDefaults, res.newParsedDefaults,
					scan.hashes, prior.hashes,
					removedPaths, addedPaths,
					overlayKeys, overlay,
					profileKeys, scan.profiles,
				)
			}
			if err != nil {
				m.getLogger().Printf("WARN: tenant=%s: defaults change left merged_hash steady; its effect not determined: %v", tid, err)
				effect = scrape.BlastEffectUnknown
			}
			switch effect {
			case scrape.BlastEffectShadowed:
				m.getMetrics().IncDefaultsShadowed()
			case scrape.BlastEffectCosmetic:
				m.getMetrics().IncDefaultsNoop()
			}
			buckets[reloadEmissionKey{scrape.BlastReasonDefaults, scope, effect}]++
		} else {
			res.reloaded++
			m.getMetrics().IncReloadTrigger(ReloadReasonDefaults)
			buckets[reloadEmissionKey{scrape.BlastReasonDefaults, scope, scrape.BlastEffectApplied}]++
		}
	}
}

// classifyAndCount is the heart of the reload pipeline:
//
//  1. Maintain parsedDefaults cache incrementally — reuse prior parse for
//     any defaults file whose hash didn't move.
//  2. For each tenant, classify into one of:
//     - source-changed         (sourceChanged=true) → applied
//     - new tenant             (wasKnown=false)     → applied
//     - defaults-changed-applied (merged_hash moved) → applied
//     - defaults-changed-noop  (merged_hash steady) → cosmetic | shadowed
//     - clean                  (nothing moved)      → reuse cached merged_hash
//  3. Account deleted tenants — previously known, absent now → applied.
//  4. Emit one ObserveBlastRadius per non-empty (reason, scope, effect)
//     bucket so a tick that fires multiple effect classes preserves the
//     dimensional detail.
//
// Counter increments (IncReloadTrigger / IncDefaultsShadowed /
// IncDefaultsNoop / ObserveBlastRadius) are side-effects emitted here
// — installNewHierarchyState only does the atomic swap.
func (m *ConfigManager) classifyAndCount(prior reloadPriorState, scan reloadScanState) reloadResult {
	res := reloadResult{
		newMergedHashes: make(map[string]string, len(scan.tenants)),
	}
	for tid := range scan.tenants {
		res.newMergedHashes[tid] = "" // filled below
	}

	// Rebuild the parsedDefaults cache, reusing unchanged parses.
	res.newParsedDefaults = m.rebuildParsedDefaults(prior, scan)

	// Per-tick group-by buckets for the blast-radius histogram (see
	// reloadEmissionKey); each tenant increments exactly one bucket.
	buckets := make(map[reloadEmissionKey]int)

	// One read + parse per tenant file for this tick's merges, not
	// one per tenant it declares — tenants visited file by file. This tick
	// only: the next tick starts empty, so no parse outlives its bytes.
	tenantFiles := &tenantFilesOnce{onParse: m.onReloadTenantParse, read: m.reloadMergeRead, recorded: m.recordedTenantDocs(scan.tree)}
	for _, tid := range tenantsByFile(scan.tenants) {
		m.classifyTenant(tid, scan.tenants[tid], prior, scan, &res, buckets, tenantFiles)
	}

	// Detect deleted tenants — previously known, absent now. Deletions
	// don't get a merged_hash but we do account them in the reload count
	// so the caller can emit a counter.
	for tid := range prior.tenantSources {
		if _, stillKnown := scan.tenants[tid]; !stillKnown {
			res.reloaded++
			m.getMetrics().IncReloadTrigger(ReloadReasonDelete)
			buckets[reloadEmissionKey{scrape.BlastReasonDelete, scrape.BlastScopeTenant, scrape.BlastEffectApplied}]++
		}
	}

	// Emit one observation per non-empty bucket. Order
	// doesn't matter for Histogram observations; the per-key Observe
	// is the only state mutation.
	for k, n := range buckets {
		m.getMetrics().ObserveBlastRadius(k.reason, k.scope, k.effect, n)
	}

	return res
}

// installNewHierarchyState builds the hierarchy plane this tick classified
// and commits it together with the ThresholdConfig view rebuilt from the SAME
// scan (commitFlatFrom), in one m.mu window, then stamps the last-reload
// gauge. The flat build parses YAML outside the lock, so the debounce
// goroutine never gates scrapes on it.
//
// The hierarchy plane is built FIRST and handed to the flat build:
// commitFlatFrom materialises subtree defaults from its graph and parsed
// defaults, which must be this tick's, not the last one's, or a tenant added
// under a subtree would carry the root value for one reload; and the
// commit-time audit judges the config against its tenantSources.
//
// ⛔ The prior this tick classified against was read before the scan, so a
// second reload must not commit in between: it would install a newer tree,
// and this one's commit would then replace it with an older one. The
// caller's reload entry holds reloadMu for exactly that reason; this
// function does not take it itself because it runs inside diffAndReload,
// below the outermost entry.
//
// The only way the flat commit can fail after a successful scan — an
// empty tree — is checked before anything is built, so a failure leaves
// both planes on the previous state.
//
// SetLastReloadComplete is stamped strictly post
// commit so the gauge cannot advance ahead of observable state.
func (m *ConfigManager) installNewHierarchyState(scan reloadScanState, result reloadResult) error {
	if len(scan.tree.Files) == 0 {
		err := fmt.Errorf("no .yaml files found in %s", m.path)
		m.getLogger().Printf("ERROR: flat rebuild inside diffAndReload refused: %v", err)
		return err
	}

	next := hierarchyState{
		enabled:         true,
		tenantSources:   scan.tenants,
		hashes:          scan.hashes,
		mergedHashes:    result.newMergedHashes,
		graph:           scan.graph,
		parsedDefaults:  result.newParsedDefaults,
		platform:        scan.platform,
		profiles:        scan.profiles,
		withholdBuiltin: scan.withholdBuiltin,
		mergeRetry:      result.newMergeRetry,
	}

	// Test-only seam (nil in production): the tick has classified and not
	// yet committed, which is the instant #2122's regression test parks a
	// reload in.
	m.mu.RLock()
	beforeCommit := m.beforeReloadCommit
	m.mu.RUnlock()
	if beforeCommit != nil {
		beforeCommit()
	}

	if err := m.commitFlatFrom(scan.tree, &next); err != nil {
		m.getLogger().Printf("ERROR: flat rebuild (commitFlatFrom) inside diffAndReload failed: %v", err)
		return err
	}

	m.getMetrics().SetLastReloadComplete(time.Now())
	return nil
}

// diffAndReload computes the set of tenants whose merged_hash changed
// since the previous scan and rebuilds the relevant state. Returns the
// count of tenants actually reloaded and the count of no-op defaults
// changes (a defaults file changed but none of its dependent tenants'
// merged_hash moved — the "quiet defaults edit" case described in
// ADR-017 Decision 7).
//
// The reload is four named steps:
//
//  1. snapshotPriorState        — RLock-and-copy m.* hierarchy fields +
//     the retained *treeScan (the prior)
//  2. reloadScan + dirPlaneFor  — ONE scanDirTreeAt; the flat plane
//     (incrementalLoadFrom on that same scan)
//     if neither hierarchical mode is active
//     nor `_defaults.yaml` was found
//     (sticky once flipped)
//  3. classifyAndCount          — per-tenant dirty detection +
//     effect classification
//     (applied / shadowed / cosmetic) +
//     blast-radius bucket emission
//  4. installNewHierarchyState  — commitFlatFrom on the same scan, which
//     installs the hierarchy plane and the
//     config in one lock window, then the
//     SetLastReloadComplete stamp
//
// The mode's configSource runs it (single-file mode has no hierarchical
// concept: reloadSingleFile). Never hold m.mu across
// recomputeMergedHashWith — long holds stall /metrics scrapes.
func (m *ConfigManager) diffAndReload() (reloaded, noOp int, err error) {
	// A reload that returns without error leaves a committed config
	// that answers for the tree (committed now, or nothing to commit).
	defer func() { m.getMetrics().SetLastReloadSuccessful(err == nil) }()
	return m.src().reload(m)
}

// reloadSingleFile is diffAndReload in single-file mode, which has no
// hierarchical concept: load the file again.
func (m *ConfigManager) reloadSingleFile() (reloaded, noOp int, err error) {
	if err := m.Load(); err != nil {
		m.getLogger().Printf("ERROR: single-file reload failed: %v", err)
		return 0, 0, err
	}
	return 1, 0, nil
}

// reloadDir is diffAndReload in directory mode: snapshot the prior, walk
// once, and hand the scan to the plane that reloads it — hierarchical once
// the installed state is (sticky) or the scan finds a `_defaults` file,
// flat otherwise.
func (m *ConfigManager) reloadDir() (reloaded, noOp int, err error) {
	prior := m.snapshotPriorState()
	scan, err := m.reloadScan(prior)
	if err != nil {
		return 0, 0, err
	}
	return dirPlaneFor(prior.hierarchicalMode || len(scan.Defaults) > 0).reload(m, prior, scan)
}

// recomputeMergedHashWith reads the tenant file + each file in its defaults
// chain, then merges and hashes them, taking the tenant file and the chain
// files from tenantFiles: each read and parsed on the first tenant
// that needs it this pass, reused for the rest. Same errors in the same order — the tenant
// file's read error first, then the chain's, then the chain's parse errors,
// then the tenant file's (config.ParseChainDefaults keeps a syntax error
// until config.ComputeMergedHash's merge reaches that file).
//
// Returns empty string + error if the tenant file or any chain entry is
// unreadable; the merge itself errors only on parse failures,
// which are returned to the caller.
//
// When the merge fails on a defaults-chain
// parse error, classify the offending file, increment
// `da_config_parse_failure_total` and ERROR-log it: a broken
// `_defaults.yaml` drops the entire defaults block, and the upstream
// `WARN: skipping merged_hash for tenant=X` line (logMergeSkip) alone is
// too easy to miss.
// Per-tenant duplication is intentional: ops alerts on the metric
// (`sum(rate(da_config_parse_failure_total{file_basename="_defaults.yaml"}
// [5m])) > 0`) and the count itself is the blast-radius signal.
//
// `layers` is the tenant's root-platform-file entries (#2019,
// config.PlatformOverlayFor) and the tree's profiles — part of what
// merged_hash is a hash of.
func (m *ConfigManager) recomputeMergedHashWith(tenantID, tenantFile string, defaultsChain []string, layers config.TenantLayers, tenantFiles *tenantFilesOnce) (string, error) {
	read := tenantFiles.reader()
	doc, err := tenantFiles.get(tenantFile, read)
	if err != nil {
		return "", mergeReadError{err}
	}
	chain := make([]config.ChainDefaults, 0, len(defaultsChain))
	for _, dp := range defaultsChain {
		e := tenantFiles.chainEntry(dp, read)
		if e.readErr != nil {
			return "", mergeReadError{e.readErr}
		}
		chain = append(chain, e.parsed)
	}
	h, mergeErr := config.ComputeMergedHash(doc, tenantID, chain, layers)
	if mergeErr != nil {
		emitParseFailureSignal(m.getMetrics(), m.getLogger(), tenantID, tenantFile, defaultsChain, mergeErr)
	}
	return h, mergeErr
}

// retryFailedMergedHashes recomputes the merged_hash of each tenant in
// hierarchy.mergeRetry and installs the ones that now succeed. It is
// tickOnce's path for a tick whose detectChange found nothing: the failing
// reload already committed that tick's inputs, so no reload will run again
// until some other input moves, and this is the only thing that catches the
// tenant up.
//
// Deliberately NOT a reload: no scan, no debounce, no commitFlatFrom (the
// flat config was committed by the failing tick itself — only merged_hash
// is behind), and none of the reload metrics (triggers, blast radius,
// debounce batch / fired count, reload duration, last-reload stamp). While
// the read keeps failing, a tick costs one recompute per marked tenant and
// writes nothing to the log (the skip line was written when the failure
// started); the tick that succeeds writes one INFO line per tenant.
//
// A reload in progress owns the retry set (classifyTenant retries it), so
// this path runs only if it can take reloadMu without waiting — the guard
// that keeps it from interleaving with a reload (pinned by
// TestReload_MergeRetry_ParkedAcrossReload). It also installs only if
// hierarchy.gen is unchanged since its snapshot: a second guard, for an
// install that takes no reloadMu (a direct Load); see the gen field for why
// no production path reaches it today and why it is kept.
func (m *ConfigManager) retryFailedMergedHashes() {
	m.mu.RLock()
	pending := len(m.hierarchy.mergeRetry)
	m.mu.RUnlock()
	if pending == 0 {
		return
	}
	if !m.reloadMu.TryLock() {
		return
	}
	defer m.reloadMu.Unlock()

	m.mu.RLock()
	gen := m.hierarchy.gen
	retry := m.hierarchy.mergeRetry
	sources := m.hierarchy.tenantSources
	graph := m.hierarchy.graph
	platform := m.hierarchy.platform
	profiles := m.hierarchy.profiles
	withhold := m.hierarchy.withholdBuiltin
	tree := m.flat.tree
	m.mu.RUnlock()

	subset := make(map[string]string, len(retry))
	for tid := range retry {
		subset[tid] = sources[tid]
	}
	recovered := make(map[string]string, len(retry))
	done := make(map[string]struct{}, len(retry)) // leaves the retry set
	tenantFiles := &tenantFilesOnce{onParse: m.onReloadTenantParse, read: m.reloadMergeRead, recorded: m.recordedTenantDocs(tree)}
	for _, tid := range tenantsByFile(subset) {
		src, known := sources[tid]
		if !known {
			done[tid] = struct{}{}
			continue
		}
		var chain []string
		if graph != nil {
			chain = graph.TenantDefaults[tid]
		}
		mh, err := m.recomputeMergedHashWith(tid, src, chain, config.TenantLayers{Overlay: config.PlatformOverlayFor(platform, tid), Profiles: profiles, WithholdBuiltin: withhold}, tenantFiles)
		if err != nil {
			if isMergeReadError(err) {
				continue // still unreadable: stays marked, already logged
			}
			// Read now, but the bytes do not merge: retrying them again
			// cannot change that. Same outcome as a reload's parse
			// failure — last-known-good kept, not retried.
			logMergeSkip(m.getLogger(), tid, "merged-hash-retry", err)
			done[tid] = struct{}{}
			continue
		}
		recovered[tid] = mh
		done[tid] = struct{}{}
	}
	if len(done) == 0 {
		return
	}

	m.mu.Lock()
	if m.hierarchy.gen != gen {
		// Something installed meanwhile without reloadMu (a direct Load —
		// see hierarchyState.gen); its state, and its own retry set,
		// supersede what this was computed from.
		m.mu.Unlock()
		return
	}
	hashes := make(map[string]string, len(m.hierarchy.mergedHashes)+len(recovered))
	for tid, h := range m.hierarchy.mergedHashes {
		hashes[tid] = h
	}
	for tid, h := range recovered {
		hashes[tid] = h
	}
	var next map[string]struct{}
	for tid := range retry {
		if _, ok := done[tid]; ok {
			continue
		}
		if next == nil {
			next = make(map[string]struct{})
		}
		next[tid] = struct{}{}
	}
	m.hierarchy.mergedHashes = hashes
	m.hierarchy.mergeRetry = next
	m.hierarchy.gen++
	m.mu.Unlock()

	for tid := range recovered {
		m.getLogger().Printf("INFO: merged_hash for tenant=%s recomputed after an earlier read failure", tid)
	}
}

// mergeReadError marks a recomputeMergedHashWith error as a failed file
// read rather than a parse/merge failure of the bytes read: the
// reload retries the former on the next tick. Transparent otherwise —
// same message, and errors.Is/As see the read error through Unwrap.
type mergeReadError struct{ err error }

func (e mergeReadError) Error() string { return e.err.Error() }
func (e mergeReadError) Unwrap() error { return e.err }

func isMergeReadError(err error) bool {
	var re mergeReadError
	return errors.As(err, &re)
}

// tenantFilesOnce is the tenant file one merge pass (a cold load, or one
// reload tick) read and parsed last: the next tenant of the same file reuses
// that read and parse (config.ParseTenantDoc) instead of its own. A file
// whose bytes the typed decode already read is not parsed at all: its
// record (recorded) is the parse, when the bytes read are the ones it was
// decoded from.
// Before it a file declaring T tenants was read and parsed T times per pass,
// each parse paying yaml.v3's duplicate-key check over the whole `tenants:`
// mapping — quadratic in T.
//
// ONE file is held, not every file of the pass: the passes visit tenants
// grouped by file (tenantsByFile), so one slot parses each file once, while
// memory stays that of one parsed file, as before — a map of every parsed
// file would hold the whole tree's decoded documents until the pass ends.
// A caller that interleaves files is still correct, it only parses again.
// The defaults files of the pass are held differently (chain): every one,
// since every tenant chain draws on the same few levels.
//
// ⛔ Lifetime: ONE pass. The owner (coldHierarchyWith's
// coldMergeInputs, classifyAndCount's local) drops it with the pass, so a
// parse never outlives the bytes it was taken from and there is nothing to
// invalidate across reloads. One held path names one read: the tenants after
// the first reuse that read — including its error.
//
// Isolation between the tenants sharing one parse: config.TenantDoc hands
// each merge a deep copy of that tenant's own block (see its comment); the
// shared document is never written after the parse.
//
// Not safe for concurrent use: both passes merge on one goroutine. The zero
// value is ready to use.
type tenantFilesOnce struct {
	path    string // the held file; "" = none
	doc     *config.TenantDoc
	readErr error
	// onParse is a test seam, nil in production: called once per parse.
	onParse func(absPath string)
	// recorded is the record of absPath decoded from bytes b
	// (recordedTenantDocs), or nil: b is then parsed. nil: every file is.
	recorded func(absPath string, b []byte) *config.TenantDoc
	// read is a test seam, nil in production (= config.ReadConfFile): the read
	// recomputeMergedHashWith makes for the tenant file AND for each
	// defaults-chain file of the same merge. Set from
	// ConfigManager.reloadMergeRead.
	read func(string) ([]byte, error)
	// chain is the pass's defaults files, each read and parsed once for
	// every tenant chain that holds it; made on first use.
	chain defaultsOnce
}

// chainEntry is the defaults file absPath of this pass, read with read on
// first use.
func (t *tenantFilesOnce) chainEntry(absPath string, read func(string) ([]byte, error)) *defaultsEntry {
	if t.chain == nil {
		t.chain = make(defaultsOnce)
	}
	return t.chain.get(absPath, read, nil)
}

// reader is t.read, or config.ReadConfFile when no seam is set.
func (t *tenantFilesOnce) reader() func(string) ([]byte, error) {
	if t.read != nil {
		return t.read
	}
	return config.ReadConfFile
}

// get is absPath's parsed document, reading it with read unless it is the
// held file.
func (t *tenantFilesOnce) get(absPath string, read func(string) ([]byte, error)) (*config.TenantDoc, error) {
	if t.path != "" && t.path == absPath {
		return t.doc, t.readErr
	}
	t.path, t.doc, t.readErr = absPath, nil, nil
	b, err := read(absPath)
	if err != nil {
		t.readErr = err
		return nil, err
	}
	if t.recorded != nil {
		if d := t.recorded(absPath, b); d != nil {
			t.doc = d
			return d, nil
		}
	}
	t.doc = config.ParseTenantDoc(b)
	if t.onParse != nil {
		t.onParse(absPath)
	}
	return t.doc, nil
}

// recordedTenantDocs is the record lookup of a merge pass over scan
// (tenantFilesOnce.recorded): the tenant file's tenants as written, taken
// from the typed decode that already read it — this scan's
// (TreeScan.Partials) or, for a file the scan carried unread, the last
// commit's (flatScanState.configs) — when b, the bytes the pass read, are
// the ones that decode read (config.ThresholdConfig.WrittenTenantsOf). nil
// otherwise: the pass parses b, as before. So merged_hash reads the same
// document either way, and keeps its own read and its errors: a file the
// typed decode refuses has no record, and bytes that changed since the
// decode, or that it never saw, are parsed.
//
// Taken before the commit it runs ahead of (classifyAndCount, coldHierarchyWith):
// configs is the commit before this pass, as commitFlatFrom reads it.
func (m *ConfigManager) recordedTenantDocs(scan *treeScan) func(absPath string, b []byte) *config.TenantDoc {
	if scan == nil {
		return nil
	}
	m.mu.RLock()
	configs := m.flat.configs
	m.mu.RUnlock()
	return func(absPath string, b []byte) *config.TenantDoc {
		rel, err := filepath.Rel(scan.AbsRoot, absPath)
		if err != nil {
			return nil
		}
		rel = filepath.ToSlash(rel)
		cfg, ok := scan.Partials[rel]
		if !ok {
			if cfg, ok = configs[rel]; !ok {
				return nil
			}
		}
		return cfg.WrittenTenantsOf(bytesSum(scan.Files[rel], b))
	}
}

// bytesSum is the SHA-256 of b (hex, TreeFile.Hash's form): f.Hash when b
// is f.Data itself — a cold load hands out the bytes the walk hashed — else
// computed.
func bytesSum(f *config.TreeFile, b []byte) string {
	if f != nil && f.Data != nil && len(f.Data) == len(b) && (len(b) == 0 || &f.Data[0] == &b[0]) {
		return f.Hash
	}
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

// tenantsByFile is tenants' IDs grouped by source file — every tenant of a
// file next to the others — the order in which tenantFilesOnce parses each
// file once. Grouped, not sorted: it runs on every reload tick, a no-change
// tick included, and a sort whose comparator looks up two map entries per
// comparison cost that tick more than grouping does (bench gate on #2255).
// Counted then placed into one pre-sized slice, not appended per file: a
// slice per file grew hundreds of allocations per tick (bench gate on
// #2261). Neither the file order nor the order within a file is defined; a
// merge pass's result does not depend on it (each tenant's merge is
// independent; the maps it fills are keyed by tenant), which was Go's
// random map order before.
func tenantsByFile(tenants map[string]string) []string {
	next := make(map[string]int) // file → its tenants' count, then next slot
	for _, file := range tenants {
		next[file]++
	}
	start := 0
	for file, n := range next {
		next[file] = start
		start += n
	}
	ids := make([]string, len(tenants))
	for tid, file := range tenants {
		ids[next[file]] = tid
		next[file]++
	}
	return ids
}

// emitParseFailureSignal classifies a merged_hash merge error and, if
// it's a defaults-chain parse failure, emits the structured signal pair
// (metric + ERROR log) that ops dashboards depend on. Tenant-file parse
// errors stay at WARN via logMergeSkip — those are per-tenant noise,
// not infra-wide.
//
// The errors come from config.ComputeMergedHash (recomputeMergedHashWith
// and coldMergedHash); config.ChainParseIndex names the chain index of a
// defaults parse failure, which maps back to defaultsChain[i] for filename
// attribution, and config.IsTenantParseError names a tenant-file one.
//
// metrics + logger are plumbed in (not the package globals) so the
// caller's ConfigManager.metrics + ConfigManager.logger instances are
// the routed ones — foundation for per-test isolation (#4a + #4b).
// Either may be nil → falls back to the package singleton.
func emitParseFailureSignal(metrics *configMetrics, logger *log.Logger, tenantID, tenantFile string, defaultsChain []string, mergeErr error) {
	if metrics == nil {
		metrics = getConfigMetrics()
	}
	if logger == nil {
		logger = log.Default()
	}
	if i, ok := config.ChainParseIndex(mergeErr); ok && i >= 0 && i < len(defaultsChain) {
		dp := defaultsChain[i]
		metrics.IncParseFailure(filepath.Base(dp))
		incParseRefused(metrics, filepath.Base(dp), mergeErr)
		logger.Printf(
			"ERROR: skip unparseable defaults/profiles file %q (chain index %d) for tenant=%s: %v (entire block dropped — fix file or remove)",
			dp, i, tenantID, mergeErr,
		)
		return
	}
	// Tenant-file parse failure: kept at WARN-class via the upstream
	// logMergeSkip caller path; still bump the per-file counter so ops
	// can detect persistently broken tenant files.
	if config.IsTenantParseError(mergeErr) {
		metrics.IncParseFailure(filepath.Base(tenantFile))
		incParseRefused(metrics, filepath.Base(tenantFile), mergeErr)
	}
}

// incParseRefused adds the parse-tree kind of a merge error that is
// parse-tree's refusal (config.UnreadableKindOf, ADR-036 step 6) to
// da_config_parse_refused_total; any other error adds nothing.
func incParseRefused(metrics *configMetrics, fileBasename string, mergeErr error) {
	if kind, ok := config.UnreadableKindOf(mergeErr); ok {
		metrics.IncParseRefused(fileBasename, string(kind))
	}
}
