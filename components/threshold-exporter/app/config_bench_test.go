package main

import (
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// silenceLogs suppresses log output for the duration of the benchmark,
// eliminating ~732KB of noise from per-load log lines (100 tenants × N iterations).
func silenceLogs(b *testing.B) {
	b.Helper()
	orig := log.Writer()
	log.SetOutput(io.Discard)
	b.Cleanup(func() { log.SetOutput(orig) })
}

// ── Helpers ─────────────────────────────────────────────────

// buildScalarConfig creates a ThresholdConfig with N tenants, each having
// simple scalar thresholds (the v0.1.0 baseline case).
func buildScalarConfig(numTenants int) *ThresholdConfig {
	defaults := map[string]float64{
		"mysql_connections":          80,
		"mysql_threads_running":      80,
		"container_cpu":              80,
		"container_memory":           85,
		"oracle_sessions_active":     200,
		"oracle_tablespace_used_pct": 85,
		"db2_connections_active":     200,
		"db2_bufferpool_hit_ratio":   0.95,
	}
	tenants := make(map[string]map[string]ScheduledValue, numTenants)
	for i := 0; i < numTenants; i++ {
		name := fmt.Sprintf("tenant-%04d", i)
		tenants[name] = map[string]ScheduledValue{
			"mysql_connections":          SV(fmt.Sprintf("%d", 50+i%100)),
			"mysql_threads_running":      SV(fmt.Sprintf("%d", 60+i%40)),
			"oracle_sessions_active":     SV(fmt.Sprintf("%d", 100+i%200)),
			"oracle_tablespace_used_pct": SV(fmt.Sprintf("%d", 75+i%20)),
			"db2_connections_active":     SV(fmt.Sprintf("%d", 100+i%150)),
		}
	}
	return &ThresholdConfig{Defaults: defaults, Tenants: tenants}
}

// buildMixedConfig creates a ThresholdConfig with N tenants, each having
// a mix of scalar, regex dimensional, and scheduled thresholds.
func buildMixedConfig(numTenants int) *ThresholdConfig {
	defaults := map[string]float64{
		"mysql_connections":          80,
		"mysql_threads_running":      80,
		"container_cpu":              80,
		"container_memory":           85,
		"oracle_sessions_active":     200,
		"oracle_tablespace_used_pct": 85,
		"db2_connections_active":     200,
		"db2_bufferpool_hit_ratio":   0.95,
	}
	tenants := make(map[string]map[string]ScheduledValue, numTenants)
	for i := 0; i < numTenants; i++ {
		name := fmt.Sprintf("tenant-%04d", i)
		t := map[string]ScheduledValue{
			// Scalar
			"mysql_connections":      SV(fmt.Sprintf("%d", 50+i%100)),
			"mysql_threads_running":  SV(fmt.Sprintf("%d", 60+i%40)),
			"oracle_sessions_active": SV(fmt.Sprintf("%d", 100+i%200)),
			"db2_connections_active": SV(fmt.Sprintf("%d", 100+i%150)),
			// Regex dimensional
			`oracle_tablespace_used_pct{tablespace_name=~"USERS|DATA.*"}`: SV("90"),
			`db2_bufferpool_hit_ratio{bufferpool_name=~"IBMDEFAULT.*"}`:   SV("0.90"),
			// Scheduled (time-window overrides)
			"container_cpu": SVScheduled("80",
				TimeWindowOverride{Window: "22:00-06:00", Value: "95"},
			),
			"container_memory": SVScheduled("85",
				TimeWindowOverride{Window: "02:00-05:00", Value: "disable"},
			),
		}
		tenants[name] = t
	}
	return &ThresholdConfig{Defaults: defaults, Tenants: tenants}
}

// ── Benchmarks ──────────────────────────────────────────────

func BenchmarkResolve_10Tenants_Scalar(b *testing.B) {
	cfg := buildScalarConfig(10)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(fixedNow)
	}
}

func BenchmarkResolve_100Tenants_Scalar(b *testing.B) {
	cfg := buildScalarConfig(100)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(fixedNow)
	}
}

func BenchmarkResolve_1000Tenants_Scalar(b *testing.B) {
	cfg := buildScalarConfig(1000)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(fixedNow)
	}
}

func BenchmarkResolveAt_10Tenants_Mixed(b *testing.B) {
	cfg := buildMixedConfig(10)
	now := time.Date(2026, 2, 28, 14, 0, 0, 0, time.UTC)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(now)
	}
}

func BenchmarkResolveAt_100Tenants_Mixed(b *testing.B) {
	cfg := buildMixedConfig(100)
	now := time.Date(2026, 2, 28, 14, 0, 0, 0, time.UTC)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(now)
	}
}

func BenchmarkResolveAt_1000Tenants_Mixed(b *testing.B) {
	cfg := buildMixedConfig(1000)
	now := time.Date(2026, 2, 28, 14, 0, 0, 0, time.UTC)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(now)
	}
}

func BenchmarkResolveAt_NightWindow_1000Tenants(b *testing.B) {
	cfg := buildMixedConfig(1000)
	// 03:00 — inside the 02:00-05:00 window for container_memory disable
	now := time.Date(2026, 2, 28, 3, 0, 0, 0, time.UTC)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveAt(now)
	}
}

// buildSilentConfig creates a ThresholdConfig with N tenants, each with
// a mix of silent mode settings for benchmarking ResolveSilentModes.
func buildSilentConfig(numTenants int) *ThresholdConfig {
	modes := []string{"warning", "critical", "all", "disable"}
	tenants := make(map[string]map[string]ScheduledValue, numTenants)
	for i := 0; i < numTenants; i++ {
		name := fmt.Sprintf("tenant-%04d", i)
		tenants[name] = map[string]ScheduledValue{
			"_silent_mode": SV(modes[i%len(modes)]),
		}
	}
	return &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants:  tenants,
	}
}

func BenchmarkResolveSilentModes_1000(b *testing.B) {
	cfg := buildSilentConfig(1000)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		cfg.ResolveSilentModesAt(fixedNow)
	}
}

// ── Incremental Reload Benchmarks (v2.1.0 §5.6) ────────────

// buildDirConfig creates a temporary directory with N tenant YAML files
// plus a _defaults.yaml, suitable for benchmarking directory-mode reload.
// Each tenant has 8 metrics (matching real-world config density) including
// scalar, regex dimensional, and scheduled overrides.
func buildDirConfig(b *testing.B, numTenants int) string {
	b.Helper()
	dir := b.TempDir()

	defaults := `defaults:
  mysql_connections: 80
  mysql_threads_running: 80
  container_cpu: 80
  container_memory: 85
  oracle_sessions_active: 200
  oracle_tablespace_used_pct: 85
  db2_connections_active: 200
  db2_bufferpool_hit_ratio: 0.95
`
	os.WriteFile(filepath.Join(dir, "_defaults.yaml"), []byte(defaults), 0600)

	for i := 0; i < numTenants; i++ {
		name := fmt.Sprintf("tenant-%04d.yaml", i)
		content := fmt.Sprintf(`tenants:
  tenant-%04d:
    mysql_connections: "%d"
    mysql_threads_running: "%d"
    container_cpu:
      default: "%d"
      overrides:
        - window: "22:00-06:00"
          value: "95"
    container_memory: "%d"
    oracle_sessions_active: "%d"
    oracle_tablespace_used_pct: "%d"
    db2_connections_active: "%d"
    db2_bufferpool_hit_ratio: "0.%d"
`,
			i,
			50+i%100,  // mysql_connections
			60+i%40,   // mysql_threads_running
			70+i%30,   // container_cpu
			80+i%15,   // container_memory
			100+i%200, // oracle_sessions_active
			75+i%20,   // oracle_tablespace_used_pct
			100+i%150, // db2_connections_active
			90+i%9,    // db2_bufferpool_hit_ratio
		)
		os.WriteFile(filepath.Join(dir, name), []byte(content), 0600)
	}
	return dir
}

// BenchmarkFullDirLoad_100 benchmarks full directory load with 100 tenants.
func BenchmarkFullDirLoad_100(b *testing.B) {
	dir := buildDirConfig(b, 100)
	silenceLogs(b)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		mgr := NewConfigManager(dir)
		if err := mgr.fullDirLoad(); err != nil {
			b.Fatal(err)
		}
	}
}

// BenchmarkIncrementalLoad_100_NoChange benchmarks a watch tick when
// nothing has changed (should be near-zero cost after hash check).
//
// ⚠️ THE TICK, NOT A RELOAD (#1577). When nothing moved, production runs
// detectChange and schedules nothing; it never calls diffAndReload. This
// used to drive the removed `IncrementalLoad()`, whose cost on an unchanged
// tree was the same shape — one walk, then a hash compare — so the tick is
// the production counterpart, not a reload a quiet tree never pays for.
// benchNoChangeTick pins that the tick really is a no-op on this tree.
func BenchmarkIncrementalLoad_100_NoChange(b *testing.B) {
	dir := buildDirConfig(b, 100)
	silenceLogs(b)
	mgr := NewConfigManager(dir, WithDebounce(0))
	if err := mgr.fullDirLoad(); err != nil {
		b.Fatal(err)
	}
	benchNoChangeTick(b, mgr)
}

// benchNoChangeTick times mgr.tickOnce over an unchanged tree. The manager
// must have a zero debounce window, so a tick that wrongly sees a change
// reloads synchronously instead of arming a timer the loop never waits for;
// a pre-loop probe then fails the bench if the tick reloaded at all.
func benchNoChangeTick(b *testing.B, mgr *ConfigManager) {
	b.Helper()
	if mgr.debounce.window != 0 {
		b.Fatal("benchNoChangeTick needs a zero debounce window (NewConfigManager(dir, WithDebounce(0)))")
	}
	before := mgr.LastReload()
	mgr.tickOnce()
	if !mgr.LastReload().Equal(before) {
		b.Fatal("NoChange probe: a tick over the unchanged tree reloaded — this bench would time a reload, not a tick")
	}
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		mgr.tickOnce()
	}
}

// BenchmarkIncrementalLoad_100_OneFileChanged benchmarks the watch path's
// reload when exactly one tenant file has changed out of 100.
//
// ⚠️ NOT THE TENANT-PATCH FAST PATH SINCE #1577. It used to drive the removed
// `IncrementalLoad()`, which took incrementalLoadFrom's tenant patch on this
// tree. The watch path does not: buildDirConfig writes a `_defaults.yaml`, so
// every reload is the hierarchical one (a full flat rebuild). That is what
// production pays for this edit; figures from before #1577 are not
// comparable (measured with -count=30 on one box: allocs/op 1845 → 2592
// here, 16287 → 20669 for the 1000-tenant variant).
func BenchmarkIncrementalLoad_100_OneFileChanged(b *testing.B) {
	dir := buildDirConfig(b, 100)
	silenceLogs(b)
	mgr := NewConfigManager(dir)
	if err := mgr.fullDirLoad(); err != nil {
		b.Fatal(err)
	}
	targetFile := filepath.Join(dir, "tenant-0050.yaml")
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		// Modify one file each iteration (full 8-metric content)
		content := fmt.Sprintf("tenants:\n  tenant-0050:\n    mysql_connections: \"%d\"\n    mysql_threads_running: \"%d\"\n    container_cpu: \"%d\"\n    container_memory: \"%d\"\n",
			50+i%100, 60+i%40, 70+i%30, 80+i%15)
		os.WriteFile(targetFile, []byte(content), 0600)
		if err := watchReload(mgr); err != nil {
			b.Fatal(err)
		}
	}
}

// BenchmarkScanDirTree_100_Cold benchmarks the walker with no prior: every
// file is read, hashed and its tenant declarations parsed — the shape of a
// Load or of the first tick after a restart.
func BenchmarkScanDirTree_100_Cold(b *testing.B) {
	benchScanDirTreeCold(b, buildDirConfig(b, 100))
}

// backdateFiles sets all YAML files in dir to 10 seconds in the past,
// ensuring the mtime guard's 2-second freshness window allows cache hits.
func backdateFiles(b *testing.B, dir string) {
	b.Helper()
	past := time.Now().Add(-10 * time.Second)
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		if !e.IsDir() {
			os.Chtimes(filepath.Join(dir, e.Name()), past, past)
		}
	}
}

// BenchmarkScanDirTree_100_Warm benchmarks the walker fed the prior scan of
// an unchanged, backdated tree: every file takes the mtime fast-path (stat
// only — no read, no hash, no parse), the shape of a quiet watch tick.
func BenchmarkScanDirTree_100_Warm(b *testing.B) {
	dir := buildDirConfig(b, 100)
	backdateFiles(b, dir)
	benchScanDirTreeWarm(b, dir)
}

// benchScanDirTreeCold / benchScanDirTreeWarm drive scanDirTree the way the
// manager does (its own metrics instance, the package logger). They replaced
// the ScanDirFileHashes_* / ScanDirHierarchical_* benches when #1568 reduced
// those walkers to test-only projections (scan_wrappers_test.go): a bench
// on a projection measured code that does not ship. ⚠️ Cold includes the
// tenant-declaration parse the walker now does for both planes, so its
// numbers are NOT comparable with the retired ScanDirFileHashes_* series.
func benchScanDirTreeCold(b *testing.B, dir string) {
	b.Helper()
	silenceLogs(b)
	metrics := newConfigMetrics()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, err := scanDirTree(dir, nil, metrics, nil); err != nil {
			b.Fatal(err)
		}
	}
}

// benchScanDirTreeWarm expects dir to already be backdated beyond
// config.TreeScanMtimeGuard (the caller's job) so the prior's stats match and
// every file takes the fast-path. It checks that once before timing: a
// "warm" bench that silently re-reads the tree would report the cold cost
// under the warm name.
func benchScanDirTreeWarm(b *testing.B, dir string) {
	b.Helper()
	silenceLogs(b)
	metrics := newConfigMetrics()
	prior, err := scanDirTree(dir, nil, metrics, nil)
	if err != nil {
		b.Fatal(err)
	}
	probe, err := scanDirTree(dir, prior, metrics, nil)
	if err != nil {
		b.Fatal(err)
	}
	reread := 0
	for _, f := range probe.Files {
		if !f.Reused {
			reread++
		}
	}
	if reread != 0 {
		b.Fatalf("warm bench is not warm: %d/%d files were re-read (fixture not backdated past the mtime guard?)", reread, len(probe.Files))
	}
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, err := scanDirTree(dir, prior, metrics, nil); err != nil {
			b.Fatal(err)
		}
	}
}

// BenchmarkMergePartialConfigs_100 benchmarks the merge phase from cache.
func BenchmarkMergePartialConfigs_100(b *testing.B) {
	dir := buildDirConfig(b, 100)
	silenceLogs(b)
	mgr := NewConfigManager(dir)
	mgr.fullDirLoad()
	configs := mgr.flat.configs
	exists := config.TenantExistenceFor(configs, mgr.flat.tree)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		config.MergePartialConfigs(configs, exists)
	}
}

// ── 1000-Tenant Incremental Benchmarks ──────────────────────

func BenchmarkFullDirLoad_1000(b *testing.B) {
	dir := buildDirConfig(b, 1000)
	silenceLogs(b)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		mgr := NewConfigManager(dir)
		if err := mgr.fullDirLoad(); err != nil {
			b.Fatal(err)
		}
	}
}

// BenchmarkIncrementalLoad_1000_NoChange and ..._OneFileChanged are pinned
// to Reread mode (#2344): fixture mtimes are set an hour into the future
// before the first load, so TreeScanMtimeGuard never admits the stat-only
// fast-path and every tick re-reads and re-hashes all 1000 files. Unpinned,
// buildDirConfig's fresh b.TempDir() left files inside the 2s guard only
// until the loop crossed that mark, so the reported mode depended on
// -benchtime and ordering (main, standalone: NoChange 16107 allocs/op @1s,
// 10659/10218 @3s — a mixture). The flat family's Warm path is
// ..._NoChange_MtimeGuard; each mode now has exactly one bench.
//
// ⚠️ Same name, different path: the hierarchy family's
// BenchmarkDiffAndReload_Hierarchical_*_NoChange is pinned to WARM (#2048,
// config_hierarchy_bench_test.go). Flat ..._NoChange here is REREAD. Do not
// read the two "NoChange" numbers as the same mode.
//
// A watch tick, not a reload — see BenchmarkIncrementalLoad_100_NoChange.
func BenchmarkIncrementalLoad_1000_NoChange(b *testing.B) {
	dir := buildDirConfig(b, 1000)
	silenceLogs(b)
	setFixtureMtimes(b, dir, time.Now().Add(time.Hour))
	mgr := NewConfigManager(dir, WithDebounce(0))
	if err := mgr.fullDirLoad(); err != nil {
		b.Fatal(err)
	}
	requireRereadMode(b, mgr, dir)
	benchNoChangeTick(b, mgr)
}

// BenchmarkIncrementalLoad_1000_NoChange_MtimeGuard measures NoChange with
// mtime guard active (files backdated so stat-only path fires). A watch
// tick, not a reload — see BenchmarkIncrementalLoad_100_NoChange.
func BenchmarkIncrementalLoad_1000_NoChange_MtimeGuard(b *testing.B) {
	dir := buildDirConfig(b, 1000)
	silenceLogs(b)
	backdateFiles(b, dir)
	mgr := NewConfigManager(dir, WithDebounce(0))
	if err := mgr.fullDirLoad(); err != nil {
		b.Fatal(err)
	}
	benchNoChangeTick(b, mgr)
}

// BenchmarkIncrementalLoad_1000_OneFileChanged: Reread mode, see the note
// above ..._NoChange. The hierarchical reload since #1577 — see
// BenchmarkIncrementalLoad_100_OneFileChanged. The per-iteration os.WriteFile gives tenant-0500.yaml a
// current mtime, not the pinned future one; that file is inside the guard
// either way, and the other 999 stay pinned. The pre-loop probe checks both
// halves: the tree is in Reread mode, and a rewrite is still detected.
func BenchmarkIncrementalLoad_1000_OneFileChanged(b *testing.B) {
	dir := buildDirConfig(b, 1000)
	silenceLogs(b)
	setFixtureMtimes(b, dir, time.Now().Add(time.Hour))
	mgr := NewConfigManager(dir)
	if err := mgr.fullDirLoad(); err != nil {
		b.Fatal(err)
	}
	targetFile := filepath.Join(dir, "tenant-0500.yaml")
	requireRereadMode(b, mgr, dir)
	mgr.mu.RLock()
	before := mgr.lastHash
	mgr.mu.RUnlock()
	if err := os.WriteFile(targetFile, []byte("tenants:\n  tenant-0500:\n    mysql_connections: \"1\"\n"), 0600); err != nil {
		b.Fatal(err)
	}
	if err := watchReload(mgr); err != nil {
		b.Fatal(err)
	}
	mgr.mu.RLock()
	after := mgr.lastHash
	mgr.mu.RUnlock()
	if after == before {
		b.Fatal("OneFileChanged probe: rewriting tenant-0500.yaml did not change the config hash")
	}
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		content := fmt.Sprintf("tenants:\n  tenant-0500:\n    mysql_connections: \"%d\"\n    mysql_threads_running: \"%d\"\n    container_cpu: \"%d\"\n    container_memory: \"%d\"\n",
			50+i%100, 60+i%40, 70+i%30, 80+i%15)
		os.WriteFile(targetFile, []byte(content), 0600)
		if err := watchReload(mgr); err != nil {
			b.Fatal(err)
		}
	}
}

// requireRereadMode fails the bench unless a scan against mgr's retained
// prior re-reads every file: the check that a Reread bench is not silently
// measuring the fast-path (the mirror of benchScanDirTreeWarm's check).
// ⚠️ It runs right after the fixture is written, so it would also pass on an
// UNPINNED fixture (still inside the 2s guard at that moment): it catches a
// fixture that is already warm, not a missing pin. The pin itself is shown
// by allocs/op staying equal across -benchtime 1s and 3s.
func requireRereadMode(b *testing.B, mgr *ConfigManager, dir string) {
	b.Helper()
	mgr.mu.RLock()
	prior := mgr.flat.tree
	mgr.mu.RUnlock()
	probe, err := scanDirTree(dir, prior, newConfigMetrics(), nil)
	if err != nil {
		b.Fatal(err)
	}
	reused := 0
	for _, f := range probe.Files {
		if f.Reused {
			reused++
		}
	}
	if reused != 0 {
		b.Fatalf("reread bench is not rereading: %d/%d files took the mtime fast-path (fixture mtimes not pinned into the future?)", reused, len(probe.Files))
	}
}

func BenchmarkScanDirTree_1000_Cold(b *testing.B) {
	benchScanDirTreeCold(b, buildDirConfig(b, 1000))
}

// BenchmarkScanDirTree_1000_Warm: the stat-only fast-path at 1000 tenants.
func BenchmarkScanDirTree_1000_Warm(b *testing.B) {
	dir := buildDirConfig(b, 1000)
	backdateFiles(b, dir)
	benchScanDirTreeWarm(b, dir)
}

func BenchmarkMergePartialConfigs_1000(b *testing.B) {
	dir := buildDirConfig(b, 1000)
	silenceLogs(b)
	mgr := NewConfigManager(dir)
	mgr.fullDirLoad()
	configs := mgr.flat.configs
	exists := config.TenantExistenceFor(configs, mgr.flat.tree)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		config.MergePartialConfigs(configs, exists)
	}
}
