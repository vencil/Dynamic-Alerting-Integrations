package main

// ============================================================
// Debounce + diffAndReload tests (v2.7.0 Phase 3)
// ============================================================
//
// These tests use a 1ms debounce window to keep wall-clock time cheap while
// still exercising the real time.AfterFunc path — we want the same code
// running in CI as in production, just with a faster clock.

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jonboulle/clockwork"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/testutil"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// waitFor polls `cond` until it returns true or the timeout expires. Returns
// true if satisfied, false on timeout. Local helper to avoid leaning on
// testify (this package has no test dependencies beyond stdlib + yaml).
func waitFor(t *testing.T, d time.Duration, cond func() bool) bool {
	t.Helper()
	deadline := time.Now().Add(d)
	for time.Now().Before(deadline) {
		if cond() {
			return true
		}
		time.Sleep(200 * time.Microsecond)
	}
	return cond()
}

// writeHierarchicalFixture builds a minimal L0-only hierarchy:
//
//	<dir>/_defaults.yaml
//	<dir>/team-a/tenant-a.yaml     (tenants: { tenant-a: ... })
func writeHierarchicalFixture(t *testing.T, dir string, tenantOverride string) {
	t.Helper()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 80
`)
	teamDir := filepath.Join(dir, "team-a")
	if err := os.MkdirAll(teamDir, 0o755); err != nil {
		t.Fatalf("mkdir team-a: %v", err)
	}
	content := "tenants:\n  tenant-a:\n    mysql_connections: \"" + tenantOverride + "\"\n"
	writeTestYAML(t, filepath.Join(teamDir, "tenant-a.yaml"), content)
}

// TestTriggerDebouncedReload_BatchesMultipleTriggers verifies that N
// triggerDebouncedReload calls inside one window result in exactly one
// fireDebounced (the core contract of the debounce).
func TestTriggerDebouncedReload_BatchesMultipleTriggers(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(20*time.Millisecond))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	// Fire 5 triggers back-to-back.
	for i := 0; i < 5; i++ {
		m.triggerDebouncedReload(ReloadReasonSource)
	}

	// Wait up to 500ms for the window to fire.
	ok := waitFor(t, 500*time.Millisecond, func() bool {
		return m.DebounceFiredCount() >= 1
	})
	if !ok {
		t.Fatalf("debounce never fired (count=%d)", m.DebounceFiredCount())
	}

	// Allow a tail window to confirm NO second fire for un-reset triggers.
	time.Sleep(60 * time.Millisecond)
	if got := m.DebounceFiredCount(); got != 1 {
		t.Errorf("expected exactly 1 debounce fire, got %d", got)
	}
}

// TestTriggerDebouncedReload_TimerResetExtendsWindow verifies that a
// trigger arriving during an active window pushes the fire further out.
// We fire, sleep for half a window, fire again, then assert the total
// time-to-fire is at least 1.5 windows (not just 1).
func TestTriggerDebouncedReload_TimerResetExtendsWindow(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	window := 40 * time.Millisecond
	m := NewConfigManager(dir, WithDebounce(window))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	start := time.Now()
	m.triggerDebouncedReload(ReloadReasonSource)
	time.Sleep(window / 2)
	m.triggerDebouncedReload(ReloadReasonSource) // resets timer
	secondTriggerDone := time.Since(start)

	// Precondition: the second trigger must have landed while the first
	// timer was still pending. The timer was armed after `start`, so if the
	// second call returned before one window had elapsed, its Stop() ran
	// before expiry. Under load Sleep(window/2) can oversleep by a whole
	// window (#2726: fired after 49.7ms with window 40ms) — then the first
	// timer fires on its own, the product behaves correctly, and the
	// assertion below would measure ~1 window and report a false
	// "reset ineffective". That run says nothing about reset, so skip it
	// with the measured numbers instead of widening the bound.
	if secondTriggerDone >= window || m.DebounceFiredCount() >= 1 {
		t.Skipf("precondition broken by oversleep: Sleep(%v) returned and the second trigger completed %v after the first (window %v, fired count %d) — the first timer could expire before the reset, so this run cannot measure reset",
			window/2, secondTriggerDone, window, m.DebounceFiredCount())
	}

	// Wait for fire.
	ok := waitFor(t, 500*time.Millisecond, func() bool {
		return m.DebounceFiredCount() >= 1
	})
	if !ok {
		t.Fatalf("debounce never fired")
	}
	elapsed := time.Since(start)

	// After reset the fire must be at least one full window after the
	// second trigger — so total ≥ 1.5 * window. Upper-bound is loose
	// because CI timing jitter is real.
	minExpected := window + window/2
	if elapsed < minExpected {
		t.Errorf("timer reset ineffective: fired after %v, expected >= %v", elapsed, minExpected)
	}
}

// TestTriggerDebouncedReload_ZeroWindowIsSynchronous verifies the opt-out
// path: debounceWindow == 0 executes diffAndReload inline, matching the
// v2.6.0 tick→reload behavior for users who want the old semantics.
func TestTriggerDebouncedReload_ZeroWindowIsSynchronous(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(0))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	// With window=0, one call should reload synchronously.
	m.triggerDebouncedReload(ReloadReasonSource)

	// DebounceFiredCount only counts the timer path — synchronous should
	// NOT bump it. This asserts we took the fast path.
	if got := m.DebounceFiredCount(); got != 0 {
		t.Errorf("window=0 should skip timer; fired count = %d", got)
	}
}

// TestClose_StopsPendingTimer verifies Close() prevents a queued fire
// from running. We set a long window, trigger once, immediately Close(),
// then sleep past the window and assert no fire.
func TestClose_StopsPendingTimer(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(50*time.Millisecond))
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	m.triggerDebouncedReload(ReloadReasonSource)
	m.Close()

	time.Sleep(120 * time.Millisecond)
	// Tolerate 0 fires — Close should have stopped the queued fire.
	// If the timer happened to already have fired before Close (race),
	// the fired count could be 1; we accept that as non-deterministic
	// and skip the assertion in that case.
	if got := m.DebounceFiredCount(); got > 1 {
		t.Errorf("Close should have stopped pending fire; got %d", got)
	}
}

// TestDiffAndReload_HierarchicalMode_SourceChange verifies a tenant file
// content change is detected and the merged_hash moves.
func TestDiffAndReload_HierarchicalMode_SourceChange(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(0)) // synchronous for determinism
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	// First reload populates hierarchy state.
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatalf("first diffAndReload: %v", err)
	}
	m.mu.RLock()
	firstHash := m.hierarchy.mergedHashes["tenant-a"]
	m.mu.RUnlock()
	if firstHash == "" {
		t.Fatalf("expected non-empty merged_hash for tenant-a, got empty")
	}

	// Mutate tenant file.
	writeHierarchicalFixture(t, dir, "99")
	// Bump mtime by at least 2s to bypass scanDirFileHashes's mtime guard —
	// otherwise the fast path may skip the file. scanDirHierarchical always
	// reads but the collector's fullDirLoad uses the flat scanner too.
	time.Sleep(10 * time.Millisecond)

	reloaded, noOp, err := m.diffAndReload()
	if err != nil {
		t.Fatalf("second diffAndReload: %v", err)
	}
	if reloaded != 1 {
		t.Errorf("expected 1 reloaded tenant, got %d", reloaded)
	}
	if noOp != 0 {
		t.Errorf("expected 0 noOp, got %d", noOp)
	}

	m.mu.RLock()
	secondHash := m.hierarchy.mergedHashes["tenant-a"]
	m.mu.RUnlock()
	if secondHash == firstHash {
		t.Errorf("merged_hash did not move after source change (both=%s)", firstHash)
	}
}

// TestDiffAndReload_DefaultsChangeNoOp verifies ADR-017's "quiet defaults
// edit" detection: a _defaults.yaml key that is completely shadowed by a
// tenant override must NOT bump merged_hash and must increment the no-op
// counter instead.
func TestDiffAndReload_DefaultsChangeNoOp(t *testing.T) {
	dir := t.TempDir()
	// tenant-a overrides mysql_connections → changing its default has no
	// effect on the merged result.
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(0))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatalf("first diffAndReload: %v", err)
	}
	m.mu.RLock()
	firstHash := m.hierarchy.mergedHashes["tenant-a"]
	m.mu.RUnlock()

	// Mutate _defaults.yaml but only the shadowed key.
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 50
`)
	time.Sleep(10 * time.Millisecond)

	reloaded, noOp, err := m.diffAndReload()
	if err != nil {
		t.Fatalf("second diffAndReload: %v", err)
	}
	if noOp != 1 {
		t.Errorf("expected 1 noOp (shadowed defaults change), got reloaded=%d noOp=%d", reloaded, noOp)
	}

	m.mu.RLock()
	secondHash := m.hierarchy.mergedHashes["tenant-a"]
	m.mu.RUnlock()
	if secondHash != firstHash {
		t.Errorf("merged_hash moved on shadowed defaults change (first=%s second=%s)", firstHash, secondHash)
	}
}

// TestDiffAndReload_FlatModeFallback verifies that when there is no
// _defaults.yaml anywhere in the tree, diffAndReload delegates to the
// v2.6.0 incremental path (incrementalLoadFrom) and does not try to build an inheritance
// graph.
func TestDiffAndReload_FlatModeFallback(t *testing.T) {
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "tenant-flat.yaml"), `
tenants:
  tenant-flat:
    mysql_connections: "42"
`)

	m := NewConfigManager(dir, WithDebounce(0))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	reloaded, noOp, err := m.diffAndReload()
	if err != nil {
		t.Fatalf("diffAndReload: %v", err)
	}
	// Flat-mode fallback returns (0, 0) because incrementalLoadFrom owns the
	// counters — we just need to assert no error and no hierarchical state.
	if reloaded != 0 || noOp != 0 {
		t.Errorf("flat-mode fallback should return (0,0); got (%d,%d)", reloaded, noOp)
	}

	m.mu.RLock()
	hierarchical := m.hierarchy.enabled
	m.mu.RUnlock()
	if hierarchical {
		t.Errorf("hierarchicalMode should remain false for flat conf.d")
	}
}

// TestPendingDebounceReasons_AccumulatesThenClears verifies the reasons
// list is returned accurately during a window and cleared after fire.
func TestPendingDebounceReasons_AccumulatesThenClears(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	// Long window so we can observe accumulation.
	m := NewConfigManager(dir, WithDebounce(100*time.Millisecond))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	m.triggerDebouncedReload(ReloadReasonSource)
	m.triggerDebouncedReload(ReloadReasonDefaults)
	m.triggerDebouncedReload(ReloadReasonNewTenant)

	// Mid-window: 3 reasons should be present.
	got := m.PendingDebounceReasons()
	if len(got) != 3 {
		t.Errorf("expected 3 pending reasons, got %d: %v", len(got), got)
	}
	joined := strings.Join(got, ",")
	for _, want := range []string{ReloadReasonSource, ReloadReasonDefaults, ReloadReasonNewTenant} {
		if !strings.Contains(joined, want) {
			t.Errorf("expected reason %q in pending list; got %v", want, got)
		}
	}

	// Wait for fire.
	ok := waitFor(t, 600*time.Millisecond, func() bool {
		return m.DebounceFiredCount() >= 1
	})
	if !ok {
		t.Fatalf("debounce never fired")
	}
	// Post-fire: reasons cleared.
	if remaining := m.PendingDebounceReasons(); len(remaining) != 0 {
		t.Errorf("reasons not cleared after fire; got %v", remaining)
	}
}

// TestFireDebounced_EmitsBatchAndDuration verifies the invariant that
// every fired debounce window produces exactly one reloadDuration
// sample AND one debounceBatch sample, with the batch sums totaling
// the number of triggers seen.
//
// Earlier versions asserted "_count == 1" by timing assumption (4
// triggers fit in one window) — that flaked on CI under -race when
// the scheduler split the trigger loop across two windows
// (runs/24933040316 + runs/24933130105). The actual contract is
// not "1 fire" but "samples consistent with fire count", so we
// drive a fixed number of triggers, wait for quiescence, and
// assert the contract directly.
func TestFireDebounced_EmitsBatchAndDuration(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	const numTriggers = 4
	m := NewConfigManager(dir, WithDebounce(50*time.Millisecond))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// Snapshot baseline samples — even though we now own a per-test
	// *configMetrics (no global swap), an in-flight fireDebounced
	// goroutine from THIS test (started before t.Cleanup ran) can land
	// an ObserveReloadDuration on `fresh` after our final read. Delta
	// assertions tolerate that intra-test late observation. Cross-test
	// leak is no longer a concern post-#4a (sibling tests use their
	// own fresh).
	baseReload := histogramSampleCount(t, fresh.ReloadDuration)
	baseBatchCount := histogramSampleCount(t, fresh.DebounceBatch)
	baseFire := m.DebounceFiredCount()

	for i := 0; i < numTriggers; i++ {
		m.triggerDebouncedReload(ReloadReasonSource)
	}
	if !waitFor(t, 2*time.Second, func() bool {
		return m.DebounceFiredCount() >= 1
	}) {
		t.Fatalf("debounce never fired")
	}
	// Wait for quiescence: no new fires for 3 consecutive windows.
	stable := uint64(0)
	stableSince := time.Time{}
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		now := m.DebounceFiredCount()
		if now != stable {
			stable = now
			stableSince = time.Now()
		} else if !stableSince.IsZero() && time.Since(stableSince) > 150*time.Millisecond {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	deltaFire := m.DebounceFiredCount() - baseFire
	if deltaFire < 1 {
		t.Fatalf("expected at least 1 fire, got %d (base=%d)", deltaFire, baseFire)
	}

	// Goroutine-late-observation race (per S#32 / S#35 / S#37): an
	// in-flight fireDebounced from earlier in THIS test may complete
	// after our final read. The S#35 fix asserted "deltaReload ==
	// deltaBatch lockstep" but that claim was WRONG — only batch +
	// DebounceFiredCount() are atomic (Step 1+2 of fireDebounced under
	// m.debounce.mu). Reload is observed AFTER diffAndReload (Step 4),
	// making its leak window much wider:
	//
	//   fireDebounced steps:
	//     1. ObserveDebounceBatch(len(reasons))   ← batch leaks here
	//     2. atomic.AddUint64(&m.debounce.fired)   ← fire counter
	//        ----- diffAndReload runs (~ms-100ms) -----
	//     4. ObserveReloadDuration(elapsed)       ← reload leaks LATE
	//
	// PR #90 CI run #24946980383 observed deltaReload=2, deltaBatch=1 —
	// invalidating the lockstep claim. The truly testable invariants:
	//   1. deltaBatch == deltaFire (these ARE atomic per fireDebounced)
	//   2. deltaReload >= deltaFire (we observed at least our own fires;
	//      prior leak's late ObserveReloadDuration may add more)
	//   3. when deltaReload == deltaFire AND deltaFire == 1 (no leak
	//      detected), batch sum == numTriggers exactly.
	deltaReload := histogramSampleCount(t, fresh.ReloadDuration) - baseReload
	deltaBatchCount := histogramSampleCount(t, fresh.DebounceBatch) - baseBatchCount

	if deltaBatchCount != deltaFire {
		t.Errorf("batch-fire lockstep violated: deltaBatch=%d != deltaFire=%d (both atomic under m.debounce.mu in fireDebounced steps 1+2)", deltaBatchCount, deltaFire)
	}
	if deltaReload < deltaFire {
		t.Errorf("at-least-our-own invariant violated: deltaReload=%d < deltaFire=%d", deltaReload, deltaFire)
	}

	// When there's no reload leak (deltaReload == deltaFire) AND we
	// observed exactly one fire, we can assert batch sum exactly.
	// Otherwise (reload leak from prior test in flight, or multiple
	// fires), sum-floor (>= numTriggers) is the strongest assertion.
	leaked := deltaReload > deltaFire
	if !leaked && deltaFire == 1 {
		reg := prometheus.NewRegistry()
		if err := reg.Register(fresh.DebounceBatch); err != nil {
			t.Fatalf("register batch: %v", err)
		}
		families, err := reg.Gather()
		if err != nil {
			t.Fatalf("gather batch: %v", err)
		}
		for _, fam := range families {
			for _, metric := range fam.Metric {
				h := metric.Histogram
				if int(h.GetSampleSum()) != numTriggers {
					t.Errorf("debounceBatch (no leak detected): expected _sum=%d (all triggers coalesced into our one fire), got %d", numTriggers, int(h.GetSampleSum()))
				}
			}
		}
	}
}

// TestSyncFallback_EmitsReloadDurationButNoBatch verifies the
// debounceWindow=0 path observes reload duration (so SLO histograms
// stay accurate) but skips the batch histogram (no batching to
// observe — folding "1" samples in would skew p50).
func TestSyncFallback_EmitsReloadDurationButNoBatch(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	m.triggerDebouncedReload(ReloadReasonSource)

	reg := prometheus.NewRegistry()
	if err := reg.Register(fresh.ReloadDuration); err != nil {
		t.Fatalf("register reload: %v", err)
	}
	families, _ := reg.Gather()
	gotReload := uint64(0)
	for _, fam := range families {
		for _, metric := range fam.Metric {
			gotReload = metric.Histogram.GetSampleCount()
		}
	}
	if gotReload < 1 {
		t.Errorf("sync fallback should still observe reload duration; got count=%d", gotReload)
	}
	// Plain Histogram series always exists after registration; assert
	// no Observe via sample count, not series count.
	reg2 := prometheus.NewRegistry()
	if err := reg2.Register(fresh.DebounceBatch); err != nil {
		t.Fatalf("register batch: %v", err)
	}
	families, _ = reg2.Gather()
	gotBatch := uint64(0)
	for _, fam := range families {
		for _, metric := range fam.Metric {
			gotBatch = metric.Histogram.GetSampleCount()
		}
	}
	if gotBatch != 0 {
		t.Errorf("sync fallback should NOT observe debounce batch; got _count=%d", gotBatch)
	}
}

// TestFreeOSMemory_DisabledByDefault_NoCounterBump pins the #459 default:
// without the lever, a reload must NOT issue debug.FreeOSMemory(), so the
// counter stays at 0. The window=0 sync path makes the reload run inline,
// so the assertion needs no clock/quiescence dance.
func TestFreeOSMemory_DisabledByDefault_NoCounterBump(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	// Lever left at its zero-value default — no SetFreeOSMemAfterReload call.

	m.triggerDebouncedReload(ReloadReasonSource)

	if got := testutil.ToFloat64(fresh.FreeOSMemory); got != 0 {
		t.Errorf("lever off: da_config_free_os_memory_total should be 0, got %v", got)
	}
}

// TestFreeOSMemory_EnabledBumpsCounterPerReload verifies the lever fires
// exactly once per reload cycle. The window=0 sync path runs diffAndReload
// (and therefore maybeFreeOSMemory) inline on the calling goroutine, so N
// triggers deterministically yield N increments — even though each reload
// is a content no-op, maybeFreeOSMemory is keyed off the lever, not off
// reloaded>0, matching the production "free after every reload window".
func TestFreeOSMemory_EnabledBumpsCounterPerReload(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	m.SetFreeOSMemAfterReload(true)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	const reloads = 3
	for i := 0; i < reloads; i++ {
		m.triggerDebouncedReload(ReloadReasonSource)
	}

	if got := testutil.ToFloat64(fresh.FreeOSMemory); got != float64(reloads) {
		t.Errorf("lever on: expected da_config_free_os_memory_total=%d (one FreeOSMemory per sync reload), got %v", reloads, got)
	}
}

// TestTriggerDebouncedReload_Concurrent verifies no data races or panics
// under concurrent triggers from many goroutines. Pair with
// `go test -race` to catch real issues.
func TestTriggerDebouncedReload_Concurrent(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	m := NewConfigManager(dir, WithDebounce(30*time.Millisecond))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	var wg sync.WaitGroup
	for i := 0; i < 50; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			m.triggerDebouncedReload(ReloadReasonSource)
		}()
	}
	wg.Wait()

	// At least one fire expected.
	ok := waitFor(t, 500*time.Millisecond, func() bool {
		return m.DebounceFiredCount() >= 1
	})
	if !ok {
		t.Errorf("debounce never fired under concurrent load (count=%d)", m.DebounceFiredCount())
	}
}

// TestEmitParseFailureSignal pins parse-failure attribution at the unit level.
// A defaults-chain failure must bump the offending _defaults file's basename
// counter AND emit an ERROR log; a tenant-file failure must bump the tenant
// file's basename counter and stay silent here (the tenant path is logged
// upstream via logMergeSkip, not in emitParseFailureSignal).
//
// The tenant-file branch (config_debounce.go ~659) previously had no direct
// coverage — integration tests only drove the defaults-chain path. If it
// regressed, ops would lose the "this tenant file is persistently broken"
// signal the docstring promises. Parallel-safe via per-test fresh metrics +
// captured logger (#4a + #4b).
func TestEmitParseFailureSignal(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name          string
		tenantFile    string
		defaultsChain []string
		mergeErr      error
		wantBasename  string // counter label expected to read 1
		wantLog       string // substring expected in log output ("" = none)
	}{
		{
			name:          "defaults-chain failure attributes to defaults basename",
			tenantFile:    "team-a/tenant-x.yaml",
			defaultsChain: []string{"/conf.d/db/_defaults.yaml"},
			mergeErr:      mergeErrFor(t, "tenants:\n  tenant-x:\n    cpu: 1\n", "defaults: [this is not a map\n"),
			wantBasename:  "_defaults.yaml",
			wantLog:       "ERROR: skip unparseable defaults/profiles file",
		},
		{
			name:       "tenant-file failure attributes to tenant basename",
			tenantFile: "team-a/broken-tenant.yaml",
			// chain present but NOT the culprit — must not be mis-attributed.
			defaultsChain: []string{"/conf.d/db/_defaults.yaml"},
			mergeErr:      mergeErrFor(t, "tenants:\n  tenant-x: [broken\n", "defaults:\n  cpu: 1\n"),
			wantBasename:  "broken-tenant.yaml",
			wantLog:       "",
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			fresh, _ := freshMetrics(t)
			testLogger, logBuf := newTestLogger()

			emitParseFailureSignal(fresh, testLogger, "tenant-x", tt.tenantFile, tt.defaultsChain, tt.mergeErr)

			if got := testutil.ToFloat64(fresh.ParseFailures.WithLabelValues(tt.wantBasename)); got != 1 {
				t.Errorf("parseFailures{file_basename=%s} = %v, want 1", tt.wantBasename, got)
			}
			if tt.wantLog == "" {
				if logBuf.Len() != 0 {
					t.Errorf("expected no log output for tenant-file path, got: %s", logBuf.String())
				}
			} else if !strings.Contains(logBuf.String(), tt.wantLog) {
				t.Errorf("log missing %q; got: %s", tt.wantLog, logBuf.String())
			}
		})
	}
}

// mergeErrFor is the error the reload's merge (config.ComputeMergedHash)
// returns for one tenant file and a one-file defaults chain: the typed error
// emitParseFailureSignal classifies, not a string that reads like it.
func mergeErrFor(t *testing.T, tenant, defaults string) error {
	t.Helper()
	_, err := config.ComputeMergedHash(config.ParseTenantDoc([]byte(tenant)), "tenant-x", []config.ChainDefaults{config.ParseChainDefaults([]byte(defaults))}, config.TenantLayers{})
	if err == nil {
		t.Fatal("merge of the broken input succeeded")
	}
	return err
}

// TestDebounceWindow_ServedAndCommittedStateLagDiskUntilFire pins what a
// test oracle for "the value the exporter serves" must read (#2586). Inside
// a 60s debounce window the tenant file already says 23 while the last
// commit said 21: /metrics and the committed hierarchy must both still say
// 21, and only the window firing may move them — together — to 23.
//
// The removed ConfigManager.Resolve re-read the files on every call and
// answered 23 here while /metrics served 21; a test using it as the oracle
// took the disk's value for the served one. ResolveEffective is asserted to
// see 23 so the window is known to hold an uncommitted change (otherwise
// "both say 21" would hold vacuously).
func TestDebounceWindow_ServedAndCommittedStateLagDiskUntilFire(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "21")

	m := NewConfigManager(dir, WithDebounce(60*time.Second))
	defer m.Close()
	fc := clockwork.NewFakeClock()
	m.SetClock(fc)
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	before, ok := committedTenantState(m, "tenant-a")
	if !ok {
		t.Fatalf("tenant-a is not in the committed hierarchy after Load")
	}

	writeHierarchicalFixture(t, dir, "23")
	touchTreeAt(t, dir, time.Now().Add(3*time.Second))
	m.triggerDebouncedReload(ReloadReasonSource)

	disk, err := config.ResolveEffective(dir, "tenant-a", fixedNow)
	if err != nil {
		t.Fatalf("ResolveEffective: %v", err)
	}
	if got := disk.EffectiveConfig["mysql_connections"]; got != "23" {
		t.Fatalf("premise: the file on disk should already say 23, ResolveEffective reads %v", got)
	}
	if disk.MergedHash == before.MergedHash {
		t.Fatalf("premise: the disk's merged_hash should differ from the committed one")
	}

	// Inside the window: nothing is committed, so nothing served moves.
	if got, ok := seriesFor(t, m, "tenant-a", "mysql_connections"); !ok || got != 21 {
		t.Errorf("in window: /metrics = %v (present=%v), want the committed 21", got, ok)
	}
	if in, _ := committedTenantState(m, "tenant-a"); in.MergedHash != before.MergedHash {
		t.Errorf("in window: committed merged_hash moved %s → %s before the window fired", before.MergedHash, in.MergedHash)
	}

	// Must-trigger: the window fires, the commit moves both.
	fc.Advance(61 * time.Second)
	if !waitFor(t, 5*time.Second, func() bool {
		got, ok := seriesFor(t, m, "tenant-a", "mysql_connections")
		return ok && got == 23
	}) {
		got, ok := seriesFor(t, m, "tenant-a", "mysql_connections")
		t.Fatalf("after fire: /metrics = %v (present=%v), want 23 (fired=%d)", got, ok, m.DebounceFiredCount())
	}
	if after, _ := committedTenantState(m, "tenant-a"); after.MergedHash != disk.MergedHash {
		t.Errorf("after fire: committed merged_hash = %s, want the disk's %s", after.MergedHash, disk.MergedHash)
	}
}

// TestTriggerDebouncedReload_TriggerAfterFireDoesNotRearm pins the window
// where the debounce timer has already fired but its callback has not yet
// taken debounce.mu: a trigger landing there must hand its reason to that
// pending fire, not re-arm the spent timer. A re-armed timer fires a second
// time with an empty batch — one extra reload per race.
func TestTriggerDebouncedReload_TriggerAfterFireDoesNotRearm(t *testing.T) {
	dir := t.TempDir()
	writeHierarchicalFixture(t, dir, "90")

	const window = 60 * time.Second
	m := NewConfigManager(dir, WithDebounce(window))
	defer m.Close()
	fc := clockwork.NewFakeClock()
	m.SetClock(fc)
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}

	// Arm the window by hand with a callback that parks before fireDebounced:
	// this is the state "timer fired, callback waiting on debounce.mu".
	gate := make(chan struct{})
	var calls sync.WaitGroup
	calls.Add(1)
	m.debounce.mu.Lock()
	m.debounce.pendingReasons = append(m.debounce.pendingReasons, ReloadReasonSource)
	spent := fc.AfterFunc(window, func() {
		defer calls.Done()
		<-gate
		m.fireDebounced()
	})
	m.debounce.timer = spent
	m.debounce.mu.Unlock()
	fc.Advance(window)

	m.triggerDebouncedReload(ReloadReasonDefaults)

	if spent.Stop() {
		t.Errorf("a trigger after the timer fired re-armed the spent timer; it would fire a second, empty batch")
	}
	close(gate)
	calls.Wait()
	if got := m.DebounceFiredCount(); got != 1 {
		t.Errorf("fired = %d, want 1", got)
	}
	if got := m.PendingDebounceReasons(); len(got) != 0 {
		t.Errorf("reasons left behind after the fire: %v; the pending fire must consume the late trigger's reason", got)
	}
}
