package main

// Three-state + scheduled value tests — UTC time-window overrides,
// scalar/structured ScheduledValue YAML round-trip, FirstMatchWins
// semantics, cross-midnight windows, ResolveAt at arbitrary times.
// Split out of config_test.go in PR-2; shared helpers live in
// config_test.go.

import (
	"sort"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"gopkg.in/yaml.v3"
)

// region ScheduledValuesAndTimeWindows — YAML parsing, time-window resolution, and scheduled overrides

// ============================================================
// Phase 11 B4: Scheduled Value / Time-Window Override Tests
// ============================================================

func TestScheduledValue_UnmarshalYAML_Scalar(t *testing.T) {
	t.Parallel()
	content := `
tenants:
  db-a:
    mysql_connections: "70"
    mysql_threads_running: "disable"
`
	var cfg ThresholdConfig
	if err := yaml.Unmarshal([]byte(content), &cfg); err != nil {
		t.Fatalf("unmarshal failed: %v", err)
	}

	sv := cfg.Tenants["db-a"]["mysql_connections"]
	if sv.Default != "70" {
		t.Errorf("expected Default=70, got %q", sv.Default)
	}
	if len(sv.Overrides) != 0 {
		t.Errorf("expected 0 overrides for scalar, got %d", len(sv.Overrides))
	}
}

func TestScheduledValue_UnmarshalYAML_Structured(t *testing.T) {
	t.Parallel()
	content := `
tenants:
  db-a:
    mysql_connections:
      default: "70"
      overrides:
        - window: "01:00-09:00"
          value: "1000"
        - window: "22:00-06:00"
          value: "500"
`
	var cfg ThresholdConfig
	if err := yaml.Unmarshal([]byte(content), &cfg); err != nil {
		t.Fatalf("unmarshal failed: %v", err)
	}

	sv := cfg.Tenants["db-a"]["mysql_connections"]
	if sv.Default != "70" {
		t.Errorf("expected Default=70, got %q", sv.Default)
	}
	if len(sv.Overrides) != 2 {
		t.Fatalf("expected 2 overrides, got %d", len(sv.Overrides))
	}
	if sv.Overrides[0].Window != "01:00-09:00" || sv.Overrides[0].Value != "1000" {
		t.Errorf("override[0]: got %+v", sv.Overrides[0])
	}
	if sv.Overrides[1].Window != "22:00-06:00" || sv.Overrides[1].Value != "500" {
		t.Errorf("override[1]: got %+v", sv.Overrides[1])
	}
}

func TestScheduledValue_UnmarshalYAML_MixedFormats(t *testing.T) {
	t.Parallel()
	content := `
tenants:
  db-a:
    mysql_connections: "70"
    mysql_threads_running:
      default: "80"
      overrides:
        - window: "01:00-09:00"
          value: "disable"
`
	var cfg ThresholdConfig
	if err := yaml.Unmarshal([]byte(content), &cfg); err != nil {
		t.Fatalf("unmarshal failed: %v", err)
	}

	if cfg.Tenants["db-a"]["mysql_connections"].Default != "70" {
		t.Error("scalar format broken")
	}
	if cfg.Tenants["db-a"]["mysql_threads_running"].Default != "80" {
		t.Error("structured format default broken")
	}
	if len(cfg.Tenants["db-a"]["mysql_threads_running"].Overrides) != 1 {
		t.Error("structured format overrides broken")
	}
}

func TestScheduledValue_ResolveValue_NoOverrides(t *testing.T) {
	t.Parallel()
	sv := SV("70")
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC) // 03:00 UTC
	if got := sv.ResolveValue(now); got != "70" {
		t.Errorf("expected 70, got %q", got)
	}
}

func TestScheduledValue_ResolveValue_WindowMatch(t *testing.T) {
	t.Parallel()
	sv := SVScheduled("70",
		TimeWindowOverride{Window: "01:00-09:00", Value: "1000"},
	)

	// 03:00 UTC — inside window
	inside := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	if got := sv.ResolveValue(inside); got != "1000" {
		t.Errorf("at 03:00 (inside window), expected 1000, got %q", got)
	}

	// 12:00 UTC — outside window
	outside := time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)
	if got := sv.ResolveValue(outside); got != "70" {
		t.Errorf("at 12:00 (outside window), expected 70, got %q", got)
	}
}

func TestScheduledValue_ResolveValue_CrossMidnight(t *testing.T) {
	t.Parallel()
	sv := SVScheduled("70",
		TimeWindowOverride{Window: "22:00-06:00", Value: "500"},
	)

	// 23:00 UTC — inside (after start)
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 23, 0, 0, 0, time.UTC)); got != "500" {
		t.Errorf("at 23:00, expected 500, got %q", got)
	}

	// 03:00 UTC — inside (before end)
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)); got != "500" {
		t.Errorf("at 03:00, expected 500, got %q", got)
	}

	// 12:00 UTC — outside
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)); got != "70" {
		t.Errorf("at 12:00, expected 70, got %q", got)
	}

	// 06:00 UTC — boundary (end is exclusive)
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 6, 0, 0, 0, time.UTC)); got != "70" {
		t.Errorf("at 06:00 (boundary), expected 70, got %q", got)
	}

	// 22:00 UTC — boundary (start is inclusive)
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 22, 0, 0, 0, time.UTC)); got != "500" {
		t.Errorf("at 22:00 (boundary), expected 500, got %q", got)
	}
}

func TestScheduledValue_ResolveValue_FirstMatchWins(t *testing.T) {
	t.Parallel()
	sv := SVScheduled("70",
		TimeWindowOverride{Window: "01:00-09:00", Value: "1000"},
		TimeWindowOverride{Window: "03:00-06:00", Value: "2000"},
	)

	// 04:00 UTC — matches both, first wins
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 4, 0, 0, 0, time.UTC)); got != "1000" {
		t.Errorf("at 04:00, expected 1000 (first match), got %q", got)
	}
}

func TestScheduledValue_ResolveValue_DisableWindow(t *testing.T) {
	t.Parallel()
	sv := SVScheduled("70",
		TimeWindowOverride{Window: "01:00-09:00", Value: "disable"},
	)

	// 03:00 UTC — inside window, should resolve to "disable"
	if got := sv.ResolveValue(time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)); got != "disable" {
		t.Errorf("at 03:00, expected disable, got %q", got)
	}
}

func TestResolveAt_ScheduledOverride(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"mysql_connections": SVScheduled("70",
					TimeWindowOverride{Window: "01:00-09:00", Value: "1000"},
				),
			},
		},
	}

	// During backup window
	inside := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	resolved := cfg.ResolveAt(inside)
	if len(resolved) != 1 {
		t.Fatalf("expected 1, got %d", len(resolved))
	}
	if resolved[0].Value != 1000 {
		t.Errorf("during backup window, expected 1000, got %.0f", resolved[0].Value)
	}

	// Outside backup window
	outside := time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)
	resolved = cfg.ResolveAt(outside)
	if len(resolved) != 1 {
		t.Fatalf("expected 1, got %d", len(resolved))
	}
	if resolved[0].Value != 70 {
		t.Errorf("outside backup window, expected 70, got %.0f", resolved[0].Value)
	}
}

func TestResolveAt_ScheduledDisable(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"mysql_connections": SVScheduled("70",
					TimeWindowOverride{Window: "01:00-09:00", Value: "disable"},
				),
			},
		},
	}

	// During window — disabled
	inside := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	resolved := cfg.ResolveAt(inside)
	if len(resolved) != 0 {
		t.Errorf("during disable window, expected 0, got %d: %+v", len(resolved), resolved)
	}

	// Outside window — normal
	outside := time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)
	resolved = cfg.ResolveAt(outside)
	if len(resolved) != 1 || resolved[0].Value != 70 {
		t.Errorf("outside disable window, expected value=70, got %+v", resolved)
	}
}

func TestResolveAt_ScheduledCritical(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"mysql_connections":          SV("70"),
				"mysql_connections_critical": SVScheduled("120", TimeWindowOverride{Window: "01:00-09:00", Value: "200"}),
			},
		},
	}

	// During window — critical should be 200
	inside := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	resolved := cfg.ResolveAt(inside)
	sort.Slice(resolved, func(i, j int) bool { return resolved[i].Severity < resolved[j].Severity })

	if len(resolved) != 2 {
		t.Fatalf("expected 2, got %d: %+v", len(resolved), resolved)
	}
	if resolved[0].Severity != "critical" || resolved[0].Value != 200 {
		t.Errorf("expected critical=200, got %s=%.0f", resolved[0].Severity, resolved[0].Value)
	}

	// Outside window — critical should be 120
	outside := time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)
	resolved = cfg.ResolveAt(outside)
	sort.Slice(resolved, func(i, j int) bool { return resolved[i].Severity < resolved[j].Severity })

	if len(resolved) != 2 {
		t.Fatalf("expected 2, got %d", len(resolved))
	}
	if resolved[0].Severity != "critical" || resolved[0].Value != 120 {
		t.Errorf("expected critical=120, got %s=%.0f", resolved[0].Severity, resolved[0].Value)
	}
}

func TestResolveAt_ScheduledWithYAML(t *testing.T) {
	t.Parallel()
	content := `
defaults:
  mysql_connections: 80
tenants:
  db-a:
    mysql_connections:
      default: "70"
      overrides:
        - window: "01:00-09:00"
          value: "1000"
  db-b:
    mysql_connections: "50"
`
	dir := t.TempDir()
	path := testutil.WriteFileMode(t, dir, "config.yaml", content, 0600)

	mgr := NewConfigManager(path)
	if err := mgr.Load(); err != nil {
		t.Fatalf("Load failed: %v", err)
	}

	cfg := mgr.GetConfig()

	// During backup window
	inside := time.Date(2026, 1, 15, 3, 0, 0, 0, time.UTC)
	// #3832: the built-in rows are not this test's.
	resolved := dropBuiltinRows(cfg.ResolveAt(inside))
	sort.Slice(resolved, func(i, j int) bool { return resolved[i].Tenant < resolved[j].Tenant })

	if len(resolved) != 2 {
		t.Fatalf("expected 2, got %d: %+v", len(resolved), resolved)
	}
	if resolved[0].Tenant != "db-a" || resolved[0].Value != 1000 {
		t.Errorf("db-a during window: expected 1000, got %.0f", resolved[0].Value)
	}
	if resolved[1].Tenant != "db-b" || resolved[1].Value != 50 {
		t.Errorf("db-b: expected 50, got %.0f", resolved[1].Value)
	}

	// Outside window
	outside := time.Date(2026, 1, 15, 12, 0, 0, 0, time.UTC)
	resolved = dropBuiltinRows(cfg.ResolveAt(outside))
	sort.Slice(resolved, func(i, j int) bool { return resolved[i].Tenant < resolved[j].Tenant })

	if resolved[0].Tenant != "db-a" || resolved[0].Value != 70 {
		t.Errorf("db-a outside window: expected 70, got %.0f", resolved[0].Value)
	}
}

// endregion
// region ScheduledValueStringAndMerge — backward compatibility and directory loading with scheduled values

// ============================================================
// Backward Compatibility: ScheduledValue.String()
// ============================================================

func TestScheduledValue_String(t *testing.T) {
	t.Parallel()
	sv := SV("70")
	if sv.String() != "70" {
		t.Errorf("expected 70, got %q", sv.String())
	}

	sv2 := SVScheduled("80", TimeWindowOverride{Window: "01:00-09:00", Value: "1000"})
	if sv2.String() != "80" {
		t.Errorf("expected 80 (default), got %q", sv2.String())
	}
}

// ============================================================
// B4: Directory Mode + ScheduledValue Merge
// ============================================================

func TestConfigManager_LoadDir_ScheduledValueMerge(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	// _defaults.yaml: platform-managed defaults
	writeTestFile(t, dir, "_defaults.yaml", `
defaults:
  mysql_connections: 80
  mysql_threads_running: 80
`)

	// db-a.yaml: tenant with mixed scalar + structured ScheduledValue
	writeTestFile(t, dir, "db-a.yaml", `
tenants:
  db-a:
    mysql_connections:
      default: "70"
      overrides:
        - window: "01:00-09:00"
          value: "1000"
    mysql_threads_running: "90"
`)

	// db-b.yaml: tenant with regex dimensional (scalar only, using double quotes for consistency)
	writeTestFile(t, dir, "db-b.yaml", `
tenants:
  db-b:
    "oracle_tablespace{tablespace=~\"SYS.*\"}": "95"
`)

	manager := NewConfigManager(dir)
	if err := manager.Load(); err != nil {
		t.Fatalf("Load failed: %v", err)
	}

	cfg := manager.GetConfig()
	if cfg == nil {
		t.Fatal("expected config to be loaded")
	}

	// Verify defaults loaded
	if cfg.Defaults["mysql_connections"] != 80 {
		t.Errorf("expected default mysql_connections=80, got %v", cfg.Defaults["mysql_connections"])
	}

	// Verify db-a structured ScheduledValue
	dbA, ok := cfg.Tenants["db-a"]
	if !ok {
		t.Fatal("expected tenant db-a")
	}
	sv := dbA["mysql_connections"]
	if sv.Default != "70" {
		t.Errorf("expected db-a mysql_connections default=70, got %q", sv.Default)
	}
	if len(sv.Overrides) != 1 {
		t.Errorf("expected 1 override, got %d", len(sv.Overrides))
	}
	if sv.Overrides[0].Window != "01:00-09:00" || sv.Overrides[0].Value != "1000" {
		t.Errorf("unexpected override: %+v", sv.Overrides[0])
	}

	// Verify db-a scalar ScheduledValue
	if dbA["mysql_threads_running"].Default != "90" {
		t.Errorf("expected db-a mysql_threads_running=90, got %q", dbA["mysql_threads_running"].Default)
	}

	// Verify db-b regex dimensional
	dbB, ok := cfg.Tenants["db-b"]
	if !ok {
		t.Fatal("expected tenant db-b")
	}
	key := `oracle_tablespace{tablespace=~"SYS.*"}`
	if dbB[key].Default != "95" {
		t.Errorf("expected db-b %s=95, got %q", key, dbB[key].Default)
	}

	// Verify mode is directory
	if manager.Mode() != "directory" {
		t.Errorf("expected directory mode, got %q", manager.Mode())
	}
}

// endregion
