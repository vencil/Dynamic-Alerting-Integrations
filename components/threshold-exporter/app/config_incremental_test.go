package main

// Incremental hot-reload tests — scanDirFileHashes, the watch-path reload
// (initial / modified / added / removed / no-change paths), boundary
// enforcement during reload, profile reload, defaults-modified, cache
// only-reparses-changed-files invariant, mergePartialConfigs. Split out
// of config_test.go in PR-2; shared helpers live in config_test.go.

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// region IncrementalReloading — hot-reload, file hash detection, and directory watching

// requireFlatWatchPath fails a test whose reloads are meant to exercise
// incrementalLoadFrom when the manager would not take it: the watch path
// reaches that function only while hierarchical mode is off, which a
// `_defaults` carrier anywhere in the tree turns on (sticky). Without this a
// fixture that grows a carrier silently moves its reloads onto the
// hierarchical path and its assertions stop being about the code they name.
func requireFlatWatchPath(t testing.TB, m *ConfigManager) {
	t.Helper()
	m.mu.RLock()
	hier := m.hierarchy.enabled
	m.mu.RUnlock()
	if hier {
		t.Fatal("fixture precondition: hierarchical mode is on, so the watch path never reaches incrementalLoadFrom")
	}
}

// watchReload runs ONE reload under the same lock and through the same entry
// point as the watch loop's debounced fire: reloadMu held, then diffAndReload
// (fireDebounced and the zero-window branch of triggerDebouncedReload). It is
// the synchronous test entry for "a file changed, now reload" (#1577). Unlike
// those callers it does not ObserveReloadDuration, call maybeFreeOSMemory, or
// log the ERROR line — it returns the error instead (so the reload benchmarks
// do not include maybeFreeOSMemory's cost).
//
// ⛔ IT IS NOT A RENAMED IncrementalLoad, AND THE DIFFERENCES ARE THE POINT.
// That method walked the tree and went straight to incrementalLoadFrom; the
// watch path decides first, and tests written against the method asserted on
// a path the exporter never took:
//
//   - a duplicate tenant (TreeScan.Conflict) is an error here, never served;
//   - a tree with any `_defaults` carrier is hierarchical, and reloads through
//     classifyAndCount + installNewHierarchyState (a full flat rebuild via
//     commitFlatFrom) — incrementalLoadFrom, and with it config.PatchTenants' fast
//     path, is reached only by a tree with no `_defaults` carrier at all;
//   - no flat cache yet ⇒ fullDirLoadFrom on the same scan.
//
// It does NOT run detectChange: a tick that sees no change schedules no
// reload, while this always reloads. Flat mode's own composite-hash check in
// incrementalLoadFrom makes that a no-op there; hierarchical mode recomputes.
func watchReload(m *ConfigManager) error {
	m.reloadMu.Lock()
	defer m.reloadMu.Unlock()
	_, _, err := m.diffAndReload()
	return err
}

// ============================================================
// Incremental Hot-Reload Tests (v2.1.0 §5.6)
// ============================================================

func TestScanDirFileHashes(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)

	hashes, composite, _, _, err := scanDirFileHashes(dir, nil, nil, nil)
	if err != nil {
		t.Fatalf("scanDirFileHashes failed: %v", err)
	}
	if len(hashes) != 2 {
		t.Errorf("expected 2 file hashes, got %d", len(hashes))
	}
	if _, ok := hashes["_defaults.yaml"]; !ok {
		t.Error("missing hash for _defaults.yaml")
	}
	if _, ok := hashes["db-a.yaml"]; !ok {
		t.Error("missing hash for db-a.yaml")
	}
	if composite == "" {
		t.Error("composite hash should not be empty")
	}
}

func TestScanDirFileHashes_SkipsHiddenAndSubdirs(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `defaults: {}`)
	writeTestFile(t, dir, ".hidden.yaml", `defaults: {}`)
	os.MkdirAll(filepath.Join(dir, "subdir"), 0700)
	writeTestFile(t, filepath.Join(dir, "subdir"), "extra.yaml", `defaults: {}`)

	hashes, _, _, _, err := scanDirFileHashes(dir, nil, nil, nil)
	if err != nil {
		t.Fatalf("failed: %v", err)
	}
	// ⛔ CONTRACT CHANGED BY #1521, and only one half of it. A subdirectory is
	// now DESCENDED (its tenants used to resolve through `/effective` and emit
	// no metrics at all); a dot-file is still skipped. The old assertion —
	// `len(hashes) != 1`, "hidden + subdir skipped" — conflated the two, so it
	// could not tell the fix from a regression in hidden-file handling. Assert
	// the keys, not the count.
	if _, ok := hashes["_defaults.yaml"]; !ok {
		t.Errorf("root file missing from scan: %v", scanKeysOf(hashes))
	}
	if _, ok := hashes["subdir/extra.yaml"]; !ok {
		t.Errorf("subdirectory file missing, or keyed by bare name instead of a "+
			"root-relative path (bare names collide across directories): %v",
			scanKeysOf(hashes))
	}
	if _, ok := hashes[".hidden.yaml"]; ok {
		t.Errorf("dot-files must still be skipped: %v", scanKeysOf(hashes))
	}
	if len(hashes) != 2 {
		t.Errorf("expected exactly the root file and the subdirectory file, got %v",
			scanKeysOf(hashes))
	}
}

// scanKeysOf renders a scan result for a failure message — the counts alone
// never said WHICH file went missing. Named apart from the sibling `keysOf` in
// config_simulate_test.go, which takes a different map type.
func scanKeysOf(m map[string]string) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func TestScanDirFileHashes_StableComposite(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "a.yaml", `defaults: {x: 1}`)
	writeTestFile(t, dir, "b.yaml", `tenants: {t1: {}}`)

	_, hash1, _, _, _ := scanDirFileHashes(dir, nil, nil, nil)
	_, hash2, _, _, _ := scanDirFileHashes(dir, nil, nil, nil)
	if hash1 != hash2 {
		t.Error("composite hash should be stable across calls with same content")
	}
}

func TestIncrementalLoad_InitialLoad(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("reload (initial) failed: %v", err)
	}
	if !mgr.IsLoaded() {
		t.Error("should be loaded after the first reload")
	}
	if len(mgr.flat.hashes) != 2 {
		t.Errorf("expected 2 file hashes, got %d", len(mgr.flat.hashes))
	}
	if len(mgr.flat.configs) != 2 {
		t.Errorf("expected 2 file configs, got %d", len(mgr.flat.configs))
	}
	cfg := mgr.GetConfig()
	if cfg.Defaults["mysql_connections"] != 80 {
		t.Errorf("expected default 80, got %.0f", cfg.Defaults["mysql_connections"])
	}
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "70" {
		t.Errorf("expected tenant value 70, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}
}

func TestIncrementalLoad_FileModified(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load failed: %v", err)
	}
	hash1 := mgr.lastHash

	// Modify one file
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "90"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load failed: %v", err)
	}
	if mgr.lastHash == hash1 {
		t.Error("hash should change after modification")
	}
	cfg := mgr.GetConfig()
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "90" {
		t.Errorf("expected updated value 90, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}
}

func TestIncrementalLoad_FileAdded(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load failed: %v", err)
	}
	if len(mgr.GetConfig().Tenants) != 0 {
		t.Error("expected 0 tenants initially")
	}

	// Add new tenant file
	writeTestFile(t, dir, "db-b.yaml", `
tenants:
  db-b:
    mysql_connections: "60"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load after add failed: %v", err)
	}
	cfg := mgr.GetConfig()
	if len(cfg.Tenants) != 1 {
		t.Errorf("expected 1 tenant after add, got %d", len(cfg.Tenants))
	}
	if cfg.Tenants["db-b"]["mysql_connections"].Default != "60" {
		t.Error("expected tenant db-b with value 60")
	}
	if len(mgr.flat.hashes) != 2 {
		t.Errorf("expected 2 file hashes after add, got %d", len(mgr.flat.hashes))
	}
}

func TestIncrementalLoad_FileRemoved(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)
	writeTestFile(t, dir, "db-b.yaml", `
tenants:
  db-b:
    mysql_connections: "60"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load failed: %v", err)
	}
	if len(mgr.GetConfig().Tenants) != 2 {
		t.Errorf("expected 2 tenants, got %d", len(mgr.GetConfig().Tenants))
	}

	// Remove one tenant file
	os.Remove(filepath.Join(dir, "db-b.yaml"))

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load after remove failed: %v", err)
	}
	cfg := mgr.GetConfig()
	if len(cfg.Tenants) != 1 {
		t.Errorf("expected 1 tenant after remove, got %d", len(cfg.Tenants))
	}
	if _, exists := cfg.Tenants["db-b"]; exists {
		t.Error("db-b should be removed")
	}
	if len(mgr.flat.hashes) != 2 {
		t.Errorf("expected 2 file hashes after remove, got %d", len(mgr.flat.hashes))
	}
}

// TestIncrementalLoad_NoChange: a reload over an unchanged tree commits
// nothing — lastReload does not move.
//
// ⚠️ TWO GATES, ONE PER MODE (#1577). In production nothing reloads unless a
// tick's detectChange says the tree moved, so the tick is asserted in both
// modes, with a zero debounce window so a spurious "changed" would reload
// synchronously and show up here (a real window would only arm a timer and
// leave lastReload alone either way). incrementalLoadFrom has a second gate
// of its own, the composite-hash early return; the watch path reaches it only
// for a tree with no `_defaults` carrier, so it is asserted on the flat leg
// only. A hierarchical diffAndReload has no such gate — it recomputes
// unconditionally — and asserting one there would be asserting a path
// production does not take.
func TestIncrementalLoad_NoChange(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name         string
		hierarchical bool
	}{{"flat", false}, {"hierarchical", true}} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			if tc.hierarchical {
				writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
			}
			writeTestFile(t, dir, "acme.yaml", `
tenants:
  acme:
    mysql_connections: "70"
`)

			mgr := NewConfigManager(dir, WithDebounce(0))
			mgr.SetLogger(log.New(io.Discard, "", 0))
			if err := watchReload(mgr); err != nil {
				t.Fatalf("initial load failed: %v", err)
			}
			if got := mgr.hierarchy.enabled; got != tc.hierarchical {
				t.Fatalf("fixture precondition: hierarchical mode = %v, want %v", got, tc.hierarchical)
			}
			reload1 := mgr.LastReload()

			// Small delay so a spurious reload would move LastReload measurably.
			time.Sleep(10 * time.Millisecond)

			mgr.tickOnce()
			if !mgr.LastReload().Equal(reload1) {
				t.Error("a tick over an unchanged tree reloaded (detectChange reported a change that is not there)")
			}
			if !tc.hierarchical {
				if err := watchReload(mgr); err != nil {
					t.Fatalf("no-change reload failed: %v", err)
				}
				// composite hash unchanged → incrementalLoadFrom's early return
				if !mgr.LastReload().Equal(reload1) {
					t.Error("lastReload should not update when nothing changed")
				}
			}
		})
	}
}

// TestLoadThenIncrementalNoChange pins the first-tick no-spurious-reload
// contract from the production entry point. Load() is what boots the exporter;
// the watch loop's first tick then runs detectChange against what Load
// committed. Because Load shares fullDirLoad's composite-hash construction
// (hash-of-hashes) and populates the flat cache and the hierarchy hashes,
// that first tick sees nothing moved and schedules no reload. Before the
// convergence Load built a byte composite that never matched what the tick
// recomputed, forcing a full reload on every cold start.
//
// ⚠️ BOTH MODES, because detectChange compares different things in each
// (#1577): the composite hash in flat mode — the comparison the convergence
// fixed — and the per-file hierarchy hashes once a `_defaults` carrier turns
// hierarchical mode on. The tick runs with a zero debounce window so a
// spurious change reloads synchronously and moves LastReload.
func TestLoadThenIncrementalNoChange(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name         string
		hierarchical bool
	}{{"flat", false}, {"hierarchical", true}} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			if tc.hierarchical {
				writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
			}
			writeTestFile(t, dir, "acme.yaml", `
tenants:
  acme:
    mysql_connections: "70"
`)

			mgr := NewConfigManager(dir, WithDebounce(0))
			mgr.SetLogger(log.New(io.Discard, "", 0))
			if err := mgr.Load(); err != nil {
				t.Fatalf("Load failed: %v", err)
			}
			if got := mgr.hierarchy.enabled; got != tc.hierarchical {
				t.Fatalf("fixture precondition: hierarchical mode = %v, want %v", got, tc.hierarchical)
			}
			reload1 := mgr.LastReload()
			hash1 := mgr.lastHash
			if hash1 == "" {
				t.Fatal("Load did not set a composite hash")
			}

			// Small delay so a spurious reload would move LastReload measurably.
			time.Sleep(10 * time.Millisecond)

			mgr.tickOnce()
			if !mgr.LastReload().Equal(reload1) {
				t.Error("first tick after Load reloaded despite no file change (spurious first-tick reload regressed)")
			}
			if mgr.lastHash != hash1 {
				t.Errorf("lastHash changed on a no-op tick: %q -> %q", hash1, mgr.lastHash)
			}
		})
	}
}

func TestIncrementalLoad_SingleFileModeFallback(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	path := filepath.Join(dir, "config.yaml")
	writeTestFile(t, dir, "config.yaml", `
defaults:
  mysql_connections: 80
tenants:
  db-a:
    mysql_connections: "70"
`)

	mgr := NewConfigManager(path)
	// Should fall back to full Load for single-file mode
	if err := watchReload(mgr); err != nil {
		t.Fatalf("reload (single-file) failed: %v", err)
	}
	if !mgr.IsLoaded() {
		t.Error("should be loaded")
	}
	// fileHashes should remain nil (single-file mode doesn't use incremental)
	if mgr.flat.hashes != nil {
		t.Error("fileHashes should be nil for single-file mode")
	}
}

func TestIncrementalLoad_BoundaryEnforcement(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load failed: %v", err)
	}

	// Add a tenant file that violates boundary (contains defaults)
	writeTestFile(t, dir, "db-a.yaml", `
defaults:
  mysql_connections: 999
tenants:
  db-a:
    mysql_connections: "70"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load failed: %v", err)
	}
	cfg := mgr.GetConfig()
	// defaults from tenant file should be ignored
	if cfg.Defaults["mysql_connections"] != 80 {
		t.Errorf("expected defaults 80 (boundary enforced), got %.0f", cfg.Defaults["mysql_connections"])
	}
}

// TestIncrementalLoad_ProfilesAfterIncremental: a `_profiles.yaml` edit reaches
// the tenant that uses the profile. No `_defaults` carrier on purpose (#1577):
// with one, the watch path reloads hierarchically and the incremental
// full-rebuild branch this pins is never taken.
func TestIncrementalLoad_ProfilesAfterIncremental(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_profiles.yaml", `
profiles:
  high-load:
    mysql_connections: "100"
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    _profile: "high-load"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load failed: %v", err)
	}
	requireFlatWatchPath(t, mgr)
	cfg := mgr.GetConfig()
	// Profile should be applied
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "100" {
		t.Errorf("expected profile value 100, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}

	// Modify profile
	writeTestFile(t, dir, "_profiles.yaml", `
profiles:
  high-load:
    mysql_connections: "120"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load failed: %v", err)
	}
	cfg = mgr.GetConfig()
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "120" {
		t.Errorf("expected updated profile value 120, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}
}

func TestMergePartialConfigs_Empty(t *testing.T) {
	t.Parallel()
	merged := config.MergePartialConfigs(map[string]ThresholdConfig{}, nil)
	if len(merged.Defaults) != 0 || len(merged.Tenants) != 0 {
		t.Error("empty merge should produce empty config")
	}
}

func TestMergePartialConfigs_DeterministicOrder(t *testing.T) {
	t.Parallel()
	configs := map[string]ThresholdConfig{
		"b.yaml": {
			Defaults: map[string]float64{"mysql_connections": 90},
		},
		"a.yaml": {
			Defaults: map[string]float64{"mysql_connections": 80},
		},
	}
	// b.yaml sorts after a.yaml, so b's value should win
	merged := config.MergePartialConfigs(configs, nil)
	if merged.Defaults["mysql_connections"] != 90 {
		t.Errorf("expected 90 (b.yaml wins), got %.0f", merged.Defaults["mysql_connections"])
	}
}

func TestApplyBoundaryRules_DefaultsFile(t *testing.T) {
	t.Parallel()
	partial := ThresholdConfig{
		Defaults:     map[string]float64{"x": 1},
		StateFilters: map[string]StateFilter{"f": {Severity: "warning"}},
	}
	config.ApplyBoundaryRules("_defaults.yaml", &partial, nil)
	if len(partial.Defaults) != 1 {
		t.Error("defaults file should keep its defaults")
	}
	if len(partial.StateFilters) != 1 {
		t.Error("defaults file should keep its state_filters")
	}
}

func TestApplyBoundaryRules_TenantFile(t *testing.T) {
	t.Parallel()
	partial := ThresholdConfig{
		Defaults:     map[string]float64{"x": 1},
		StateFilters: map[string]StateFilter{"f": {Severity: "warning"}},
		Profiles:     map[string]map[string]ScheduledValue{"p": {"k": SV("v")}},
	}
	config.ApplyBoundaryRules("db-a.yaml", &partial, nil)
	if partial.Defaults != nil {
		t.Error("tenant file defaults should be cleared")
	}
	if partial.StateFilters != nil {
		t.Error("tenant file state_filters should be cleared")
	}
	if partial.Profiles != nil {
		t.Error("tenant file profiles should be cleared")
	}
}

func TestFullDirLoad_InitializesCache(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)

	mgr := NewConfigManager(dir)
	if err := mgr.fullDirLoad(); err != nil {
		t.Fatalf("fullDirLoad failed: %v", err)
	}
	if len(mgr.flat.hashes) != 2 {
		t.Errorf("expected 2 file hashes, got %d", len(mgr.flat.hashes))
	}
	if len(mgr.flat.configs) != 2 {
		t.Errorf("expected 2 file configs, got %d", len(mgr.flat.configs))
	}
}

// TestIncrementalLoad_MultiOp verifies correct handling when multiple
// operations occur in a single reload cycle: add + modify + remove.
func TestIncrementalLoad_MultiOp(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
  mysql_threads_running: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)
	writeTestFile(t, dir, "db-b.yaml", `
tenants:
  db-b:
    mysql_connections: "60"
`)
	writeTestFile(t, dir, "db-c.yaml", `
tenants:
  db-c:
    mysql_connections: "50"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load: %v", err)
	}
	if len(mgr.GetConfig().Tenants) != 3 {
		t.Fatalf("expected 3 tenants initially, got %d", len(mgr.GetConfig().Tenants))
	}

	// Simultaneously: modify db-a, remove db-b, add db-d
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "99"
    mysql_threads_running: "95"
`)
	os.Remove(filepath.Join(dir, "db-b.yaml"))
	writeTestFile(t, dir, "db-d.yaml", `
tenants:
  db-d:
    mysql_connections: "40"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("multi-op incremental: %v", err)
	}
	cfg := mgr.GetConfig()

	// Should have 3 tenants: db-a (modified), db-c (unchanged), db-d (added)
	if len(cfg.Tenants) != 3 {
		t.Errorf("expected 3 tenants after multi-op, got %d", len(cfg.Tenants))
	}
	if _, exists := cfg.Tenants["db-b"]; exists {
		t.Error("db-b should have been removed")
	}
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "99" {
		t.Errorf("db-a mysql_connections: expected 99, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}
	if cfg.Tenants["db-a"]["mysql_threads_running"].Default != "95" {
		t.Errorf("db-a mysql_threads_running: expected 95, got %s", cfg.Tenants["db-a"]["mysql_threads_running"].Default)
	}
	if cfg.Tenants["db-c"]["mysql_connections"].Default != "50" {
		t.Errorf("db-c should be unchanged at 50, got %s", cfg.Tenants["db-c"]["mysql_connections"].Default)
	}
	if cfg.Tenants["db-d"]["mysql_connections"].Default != "40" {
		t.Errorf("db-d should be added with 40, got %s", cfg.Tenants["db-d"]["mysql_connections"].Default)
	}

	// Verify cache consistency
	if len(mgr.flat.hashes) != 4 { // _defaults + db-a + db-c + db-d
		t.Errorf("expected 4 file hashes, got %d", len(mgr.flat.hashes))
	}
}

// TestIncrementalLoad_ScheduledValues verifies that scheduled (time-window)
// values survive incremental reload correctly.
func TestIncrementalLoad_ScheduledValues(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  container_cpu: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    container_cpu:
      default: "80"
      overrides:
        - window: "22:00-06:00"
          value: "95"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load: %v", err)
	}
	cfg := mgr.GetConfig()
	sv := cfg.Tenants["db-a"]["container_cpu"]
	if sv.Default != "80" {
		t.Errorf("expected default 80, got %s", sv.Default)
	}
	if len(sv.Overrides) != 1 || sv.Overrides[0].Window != "22:00-06:00" {
		t.Errorf("expected 1 override with window 22:00-06:00, got %+v", sv.Overrides)
	}

	// Modify the schedule via incremental reload
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    container_cpu:
      default: "85"
      overrides:
        - window: "00:00-06:00"
          value: "disable"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load: %v", err)
	}
	cfg = mgr.GetConfig()
	sv = cfg.Tenants["db-a"]["container_cpu"]
	if sv.Default != "85" {
		t.Errorf("expected updated default 85, got %s", sv.Default)
	}
	if len(sv.Overrides) != 1 || sv.Overrides[0].Value != "disable" {
		t.Errorf("expected override with disable, got %+v", sv.Overrides)
	}
}

// TestIncrementalLoad_DefaultsModified verifies that modifying _defaults.yaml
// propagates correctly through incremental reload.
func TestIncrementalLoad_DefaultsModified(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
  mysql_threads_running: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load: %v", err)
	}
	cfg := mgr.GetConfig()
	if cfg.Defaults["mysql_threads_running"] != 80 {
		t.Fatalf("expected default mysql_threads_running 80, got %.0f", cfg.Defaults["mysql_threads_running"])
	}

	// Modify defaults — add a new metric
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
  mysql_threads_running: 85
  container_memory: 90
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load: %v", err)
	}
	cfg = mgr.GetConfig()
	if cfg.Defaults["mysql_threads_running"] != 85 {
		t.Errorf("expected updated mysql_threads_running 85, got %.0f", cfg.Defaults["mysql_threads_running"])
	}
	if cfg.Defaults["container_memory"] != 90 {
		t.Errorf("expected new container_memory 90, got %.0f", cfg.Defaults["container_memory"])
	}
	// Tenant override should be unaffected
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "70" {
		t.Errorf("tenant override should survive, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}
}

// TestIncrementalLoad_CacheOnlyReparses verifies that only changed files
// get re-parsed, not the entire directory.
func TestIncrementalLoad_CacheOnlyReparses(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
`)
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)
	writeTestFile(t, dir, "db-b.yaml", `
tenants:
  db-b:
    mysql_connections: "60"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load: %v", err)
	}

	// Record cache state for db-b (unchanged file)
	oldDbBConfig := mgr.flat.configs["db-b.yaml"]
	oldDbBHash := mgr.flat.hashes["db-b.yaml"]

	// Only modify db-a
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections: "99"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("incremental load: %v", err)
	}

	// db-b's cache entry should remain identical (same hash → not re-parsed)
	if mgr.flat.hashes["db-b.yaml"] != oldDbBHash {
		t.Error("db-b hash should not change")
	}
	newDbBConfig := mgr.flat.configs["db-b.yaml"]
	if newDbBConfig.Tenants["db-b"]["mysql_connections"].Default != oldDbBConfig.Tenants["db-b"]["mysql_connections"].Default {
		t.Error("db-b config should be preserved from cache")
	}

	// db-a should be updated
	if mgr.GetConfig().Tenants["db-a"]["mysql_connections"].Default != "99" {
		t.Errorf("db-a should be updated to 99")
	}
}

// TestIncrementalLoad_TenantMovedBetweenFiles reproduces the latent
// fast-path bug where a tenant relocating from one file to another in a
// SINGLE tenant-only incremental reload wrongly disappears: the patch
// path overwrote the tenant from the added file, then unconditionally
// dropped it again because its old file was removed. The incremental
// result must equal the full-rebuild result (a fresh load of the same
// final directory), which keeps the tenant.
func TestIncrementalLoad_TenantMovedBetweenFiles(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	// No `_defaults` carrier (#1577): with one the watch path reloads
	// hierarchically, a full rebuild, and config.PatchTenants never runs.
	// db-a initially lives in pool-1.yaml.
	writeTestFile(t, dir, "pool-1.yaml", `
tenants:
  db-a:
    mysql_connections: "70"
`)

	mgr := NewConfigManager(dir)
	if err := watchReload(mgr); err != nil {
		t.Fatalf("initial load: %v", err)
	}
	if mgr.GetConfig().Tenants["db-a"]["mysql_connections"].Default != "70" {
		t.Fatalf("setup: expected db-a=70 in pool-1")
	}
	requireFlatWatchPath(t, mgr)

	// Single reload: remove pool-1.yaml AND add pool-2.yaml carrying db-a.
	// Both are tenant files (no underscore) → the tenant-only patch path
	// is taken, exercising the buggy overwrite-then-delete sequence.
	os.Remove(filepath.Join(dir, "pool-1.yaml"))
	writeTestFile(t, dir, "pool-2.yaml", `
tenants:
  db-a:
    mysql_connections: "75"
`)

	if err := watchReload(mgr); err != nil {
		t.Fatalf("move-reload incremental load: %v", err)
	}
	got := mgr.GetConfig()

	// Full-rebuild reference: a fresh manager loading the SAME final dir.
	ref := NewConfigManager(dir)
	if err := watchReload(ref); err != nil { // fresh → fullDirLoad
		t.Fatalf("reference full load: %v", err)
	}
	want := ref.GetConfig()

	// The moved tenant must survive (the core regression).
	if _, exists := got.Tenants["db-a"]; !exists {
		t.Errorf("db-a wrongly dropped after move (incremental); full-rebuild keeps it with value %q",
			want.Tenants["db-a"]["mysql_connections"].Default)
	}
	// Incremental must match full-rebuild exactly (tenant set + value).
	if len(got.Tenants) != len(want.Tenants) {
		t.Errorf("tenant count: incremental=%d, full-rebuild=%d", len(got.Tenants), len(want.Tenants))
	}
	if got.Tenants["db-a"]["mysql_connections"].Default != want.Tenants["db-a"]["mysql_connections"].Default {
		t.Errorf("db-a value: incremental=%q, full-rebuild=%q",
			got.Tenants["db-a"]["mysql_connections"].Default,
			want.Tenants["db-a"]["mysql_connections"].Default)
	}
	if want.Tenants["db-a"]["mysql_connections"].Default != "75" {
		t.Errorf("sanity: expected moved db-a=75 from pool-2, got %q", want.Tenants["db-a"]["mysql_connections"].Default)
	}
}

// TestTheIncrementalReloadRefusesACarrierScan pins the invariant #2593 put at
// the top of incrementalLoadFrom: a scan holding a `_defaults` carrier is
// refused and the previous config stays live. The watch path never hands it
// one (a carrier sends the reload down the hierarchical path), and the code
// that used to cope with one — the root-carrier redirect, the refused-set
// recomputation — was deleted on that strength, so a caller that breaks the
// precondition must fail loudly rather than merge a carrier the function no
// longer knows how to select. The scan is built by hand because no production
// caller can produce it; the second half is the control that the same tree
// reloads fine through the watch path.
func TestTheIncrementalReloadRefusesACarrierScan(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "tenant-a.yaml", "tenants:\n  t-a:\n    mysql_connections: \"70\"\n")
	m := NewConfigManager(dir)
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := watchReload(m); err != nil {
		t.Fatalf("cold reload: %v", err)
	}
	requireFlatWatchPath(t, m)
	before := m.GetConfig()

	writeTestFile(t, dir, "_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
	writeTestFile(t, dir, "tenant-a.yaml", "tenants:\n  t-a:\n    mysql_connections: \"71\"\n")
	m.mu.RLock()
	prior := m.flat.tree
	m.mu.RUnlock()
	scan, err := scanDirTree(m.path, prior, m.getMetrics(), m.getLogger())
	if err != nil {
		t.Fatalf("scan: %v", err)
	}
	if len(scan.Defaults) == 0 {
		t.Fatal("fixture precondition: the scan holds no carrier, so it tests nothing")
	}
	m.reloadMu.Lock()
	err = m.incrementalLoadFrom(scan)
	m.reloadMu.Unlock()
	if err == nil || !strings.Contains(err.Error(), "`_defaults` carrier") {
		t.Fatalf("incrementalLoadFrom accepted a carrier scan (err=%v)", err)
	}
	if got := m.GetConfig(); got != before {
		t.Fatalf("a refused reload replaced the config: t-a=%q, Defaults=%v",
			got.Tenants["t-a"]["mysql_connections"].Default, got.Defaults)
	}

	// Control: the watch path takes the same tree hierarchically.
	if err := watchReload(m); err != nil {
		t.Fatalf("watch reload of the carrier tree: %v", err)
	}
	cfg := m.GetConfig()
	if got := cfg.Tenants["t-a"]["mysql_connections"].Default; got != "71" {
		t.Errorf("after the watch reload t-a = %q, want 71", got)
	}
	if got := cfg.Defaults["mysql_connections"]; got != 80 {
		t.Errorf("after the watch reload Defaults[mysql_connections] = %v, want 80", got)
	}
}

// TestTheIncrementalReloadRefusesACarrierMissingFromTheCarrierSet: the
// refusal asks the file names too, not only `scan.Defaults`. The scan is a
// walker that filed a carrier in `Files` but not in `Defaults` — a state no
// walker produces today, built by emptying `Defaults` by hand. The deleted
// root-carrier redirect would have caught that file by name; the refusal must
// as well, or removing the redirect lost a defence.
func TestTheIncrementalReloadRefusesACarrierMissingFromTheCarrierSet(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestFile(t, dir, "tenant-a.yaml", "tenants:\n  t-a:\n    mysql_connections: \"70\"\n")
	m := NewConfigManager(dir)
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := watchReload(m); err != nil {
		t.Fatalf("cold reload: %v", err)
	}
	requireFlatWatchPath(t, m)
	before := m.GetConfig()

	writeTestFile(t, dir, "_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
	writeTestFile(t, dir, "tenant-a.yaml", "tenants:\n  t-a:\n    mysql_connections: \"71\"\n")
	m.mu.RLock()
	prior := m.flat.tree
	m.mu.RUnlock()
	scan, err := scanDirTree(m.path, prior, m.getMetrics(), m.getLogger())
	if err != nil {
		t.Fatalf("scan: %v", err)
	}
	if scan.Files["_defaults.yaml"] == nil {
		t.Fatal("fixture precondition: the carrier is not in scan.Files, so it tests nothing")
	}
	scan.Defaults = map[string]bool{} // the walker defect this guards against

	m.reloadMu.Lock()
	err = m.incrementalLoadFrom(scan)
	m.reloadMu.Unlock()
	if err == nil || !strings.Contains(err.Error(), "_defaults.yaml") {
		t.Fatalf("incrementalLoadFrom accepted a scan whose files hold a carrier (err=%v)", err)
	}
	if got := m.GetConfig(); got != before {
		t.Fatalf("a refused reload replaced the config: t-a=%q, Defaults=%v",
			got.Tenants["t-a"]["mysql_connections"].Default, got.Defaults)
	}
}

// endregion
