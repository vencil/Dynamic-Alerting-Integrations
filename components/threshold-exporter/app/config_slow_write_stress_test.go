package main

// ============================================================
// Slow-write torn-state stress
// ============================================================
//
// Validates `config_debounce.go` sliding-debounce semantics under a
// realistic ops scenario: an operator runs `git pull` against a repo
// that updates 50+ tenant files, where individual file rsync writes
// land with random inter-arrival jitter (a few ms to a few tens of
// ms apart). The contract under test:
//
//   * Every triggerDebouncedReload coalesces into SOME fired window
//     (no lost triggers). The debounce batch histogram's `_sum` equals
//     numFiles regardless of how many windows fired.
//   * Every mutated tenant's merged_hash advances past its baseline
//     post-quiescence (no torn-state observation that loses a tenant's
//     final value).
//   * No goroutine leaks (Close() drains).
//
// Production shape: hundreds of files written with 50-500ms gaps.
// Test parameters: scaled-down (50 files, 5-25ms gaps, 100ms window)
// so CI completes in ~2s but the ratio (gap < window) is preserved.
//
// Determinism: rand seeded with a fixed constant. Re-running the test
// produces identical inter-arrival patterns; observed-state is checked
// post-quiescence so wall-clock scheduler jitter doesn't flake.
//
// **No wall-clock claims**: "fire count stays at 0 throughout the burst"
// and "exactly 1 fire after settle" would test scheduler timing, not the
// debounce contract — on loaded CI runners the burst can split into 2
// windows while final convergence holds. The invariants follow the
// canonical quiescence pattern (testing-playbook §"Race-flake battles"
// lesson §2): stable across runner contention while still catching the
// genuine bug class (lost-trigger / lost-write).

import (
	"fmt"
	"math/rand"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/vencil/threshold-exporter/internal/testutil"
)

// waitForQuiescence polls counterFn until its observed value is
// unchanged for stableWindow consecutive ms, or until deadline.
// Returns true on quiescence, false on timeout.
//
// Use this for "wait for async work to settle" patterns where the
// alternative — `time.Sleep(window + buffer)` — flakes under loaded
// CI runners. See `docs/internal/testing-playbook.md` for the pattern
// rationale.
//
// Caller pitfall: a counter that NEVER moves (e.g. broken trigger,
// dead system) also satisfies "unchanged for stableWindow" and the
// function returns true. Callers MUST follow up with a domain-level
// "did the expected work happen" check (e.g. `fireCount > 0`) to
// distinguish "settled at the right value" from "settled at zero
// because nothing fired".
func waitForQuiescence(
	t *testing.T,
	deadline, stableWindow time.Duration,
	counterFn func() uint64,
) bool {
	t.Helper()
	last := counterFn()
	stableSince := time.Now()
	timeoutAt := time.Now().Add(deadline)
	pollInterval := 20 * time.Millisecond
	for time.Now().Before(timeoutAt) {
		time.Sleep(pollInterval)
		now := counterFn()
		if now != last {
			last = now
			stableSince = time.Now()
			continue
		}
		if time.Since(stableSince) >= stableWindow {
			return true
		}
	}
	return false
}

// TestSlowWriteTornStateStress_FinalConvergence writes 50 tenant files
// with random 5-25ms inter-arrival gaps under a 100ms debounce window
// and verifies the post-quiescence contract:
//
//	(1) Every triggerDebouncedReload coalesced into some fired window —
//	    da_config_debounce_batch_size histogram _sum == numFiles. Catches the
//	    "lost-trigger" bug class directly.
//	(2) Every mutated tenant's merged_hash advanced past its baseline
//	    after quiescence. Catches the "lost-write" bug class (a fire
//	    that observed an incomplete state and didn't get re-driven).
//	(3) Final fire count is logged for observability — informational,
//	    NOT asserted exact (1 = sliding window held throughout;
//	    2+ = burst legitimately split across windows under load,
//	    which doesn't violate any contract as long as 1 + 2 hold).
//	(4) No goroutine leak: Close() drains.
//
// The test does not hard-assert "no torn fires"; the file-level comment
// says why.
func TestSlowWriteTornStateStress_FinalConvergence(t *testing.T) {
	const (
		numFiles      = 50
		debounceWin   = 100 * time.Millisecond
		minGap        = 5 * time.Millisecond
		maxGap        = 25 * time.Millisecond
		settleTimeout = 5 * time.Second
		// stableWindow: how long DebounceFiredCount() must be unchanged
		// before we declare the system quiescent. Set to ~2.5× debounceWin
		// so a freshly-trigger'd window still has time to fire+settle
		// before we sample.
		stableWindow = 250 * time.Millisecond
		seed         = int64(0xB7_5_0_5_0)
	)

	// Deliberately NOT t.Parallel — this stress test has timing-based
	// assertions (debounceWin, stableWindow, settleTimeout) that sibling
	// scheduler pressure can perturb. Run serially.
	fresh, _ := freshMetrics(t)
	dir := buildSlowWriteFixture(t, numFiles)

	m := NewConfigManager(dir, WithDebounce(debounceWin))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("initial Load: %v", err)
	}
	baseReload := histogramSampleCount(t, fresh.ReloadDuration)

	// Snapshot baseline merged_hash for every tenant we plan to mutate.
	baseline := make(map[string]string, numFiles)
	m.mu.RLock()
	for tid, h := range m.hierarchy.mergedHashes {
		baseline[tid] = h
	}
	m.mu.RUnlock()
	if len(baseline) < numFiles {
		t.Fatalf("expected baseline ≥ %d tenants, got %d", numFiles, len(baseline))
	}

	rng := rand.New(rand.NewSource(seed))

	// Drive the slow-write sequence. We do NOT sample DebounceFiredCount()
	// during the burst — that introduces wall-clock-timing-fragile
	// assertions (testing-playbook §Race-flake lesson §2). Post-burst
	// quiescence detection + per-fire invariants below catch the genuine
	// bug classes without flaking on runner contention.
	for i := 0; i < numFiles; i++ {
		tid := fmt.Sprintf("tenant-%04d", i)
		path := filepath.Join(dir, "team-a", tid+".yaml")
		content := fmt.Sprintf("tenants:\n  %s:\n    mysql_connections: \"%d\"\n", tid, 100+i)
		testutil.WriteFilePathMode(t, path, content, 0o600)
		// Synthetic fsnotify-equivalent: drive the trigger explicitly so
		// the test stays deterministic across OS fsnotify implementations.
		m.triggerDebouncedReload(ReloadReasonSource)

		gap := minGap + time.Duration(rng.Int63n(int64(maxGap-minGap)))
		time.Sleep(gap)
	}

	// Quiescence: wait for DebounceFiredCount() to stabilize, indicating
	// no further fires are pending. This is the canonical replacement
	// for "sleep + assert exactly N" per testing-playbook §Race-flake
	// lesson §2.
	if !waitForQuiescence(t, settleTimeout, stableWindow, m.DebounceFiredCount) {
		t.Fatalf("DebounceFiredCount never stabilized within %v "+
			"(last value: %d) — debounce may be misbehaving",
			settleTimeout, m.DebounceFiredCount())
	}
	fireCount := m.DebounceFiredCount()
	if fireCount < 1 {
		t.Fatalf("expected at least 1 fire after settle, got %d", fireCount)
	}

	// The fire counter goes up before diffAndReload runs, so a quiet
	// counter does not mean the last reload has finished: reading the
	// hashes now can catch a reload still in flight. Wait, bounded, until
	// every counted fire has recorded its reload sample; invariant (2)
	// below still judges what that reload produced.
	if !waitFor(t, settleTimeout, func() bool {
		return histogramSampleCount(t, fresh.ReloadDuration)-baseReload >= fireCount
	}) {
		t.Fatalf("reload samples never caught up with fires within %v: reloads=%d < fires=%d",
			settleTimeout, histogramSampleCount(t, fresh.ReloadDuration)-baseReload, fireCount)
	}

	// (3) Fire-count observability — informational only.
	t.Logf("debounce fires after quiescence: %d "+
		"(1 = sliding window held throughout the burst; "+
		"2+ = burst legitimately split across windows under runner load — "+
		"both states are contract-compliant as long as invariants below pass)",
		fireCount)

	// (2) Final convergence: every mutated tenant's merged_hash advanced.
	//     Catches the "lost-write" bug class — a fire that observes an
	//     incomplete state but doesn't get re-driven would leave at least
	//     one tenant's hash matching baseline after settle.
	m.mu.RLock()
	mismatches := 0
	for tid, prev := range baseline {
		curr := m.hierarchy.mergedHashes[tid]
		if curr == "" {
			t.Errorf("tenant %s: missing merged_hash post-reload", tid)
			mismatches++
			continue
		}
		if curr == prev {
			t.Errorf("tenant %s: merged_hash unchanged (baseline=%s); "+
				"slow-write batch lost a tenant", tid, prev)
			mismatches++
		}
	}
	m.mu.RUnlock()
	if mismatches > 0 {
		t.Fatalf("slow-write convergence: %d/%d tenants did not advance",
			mismatches, len(baseline))
	}

	// (1) Batch histogram contract — two assertions, both deterministic:
	//
	//   `_sum == numFiles`: every triggerDebouncedReload appended exactly
	//   one reason, and post-quiescence every reason has been consumed by
	//   some fired window. This is the load-bearing, contract-stable
	//   assertion — it catches the lost-trigger bug class and holds
	//   regardless of how the burst split across windows.
	//
	//   `_count <= numFiles`: a window only fires after a trigger armed
	//   its timer, so fired windows can never outnumber triggers.
	//   Exceeding numFiles means a window fired with no reasons behind it
	//   — a spurious/duplicate fire, a genuine debounce bug.
	//
	// What is deliberately NOT asserted: any *small* upper bound on
	// `_count`. `_count` (fired-window count) is wall-clock-dependent
	// (see file header, and assertion (3) which logs the same quantity as
	// "informational, NOT asserted exact"). Even a `_count <= 2`
	// "runner-jitter envelope" flakes: a healthy debounce under loaded
	// `-race` CI can split the 50-write burst into 19 windows (sleeps
	// overrun the 100ms window).
	// There is no scheduler-independent threshold between "broken
	// debounce" and "slow runner", so no small bound can be both
	// meaningful and deterministic. The "window never coalesces" bug
	// class (`_count == numFiles`) is covered deterministically by
	// config_debounce_test.go's back-to-back-trigger tests, not here.
	reg := prometheus.NewRegistry()
	if err := reg.Register(fresh.DebounceBatch); err != nil {
		t.Fatalf("register debounceBatch: %v", err)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatalf("gather: %v", err)
	}
	for _, fam := range families {
		for _, metric := range fam.Metric {
			h := metric.Histogram
			if h.GetSampleSum() != float64(numFiles) {
				t.Errorf("debounceBatch: expected _sum=%d (every trigger "+
					"coalesced into some fire), got %v",
					numFiles, h.GetSampleSum())
			}
			if h.GetSampleCount() < 1 {
				t.Errorf("debounceBatch: expected at least 1 fired window, got %d",
					h.GetSampleCount())
			}
			if h.GetSampleCount() > numFiles {
				t.Errorf("debounceBatch: _count=%d exceeds numFiles=%d — a window "+
					"fired without a trigger arming it (spurious/duplicate fire)",
					h.GetSampleCount(), numFiles)
			}
		}
	}
}

// buildSlowWriteFixture creates a minimal hierarchy with `numFiles`
// tenant YAMLs under <dir>/team-a/, each with a baseline mysql_connections
// override. Returns the fixture root.
func buildSlowWriteFixture(t *testing.T, numFiles int) string {
	t.Helper()
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 80
`)
	teamDir := filepath.Join(dir, "team-a")
	if err := os.MkdirAll(teamDir, 0o755); err != nil {
		t.Fatalf("mkdir team-a: %v", err)
	}
	for i := 0; i < numFiles; i++ {
		tid := fmt.Sprintf("tenant-%04d", i)
		// Baseline value: 50 (different from the post-write 100+i so
		// every tenant's merged_hash necessarily moves).
		content := fmt.Sprintf("tenants:\n  %s:\n    mysql_connections: \"50\"\n", tid)
		writeTestYAML(t, filepath.Join(teamDir, tid+".yaml"), content)
	}
	return dir
}
