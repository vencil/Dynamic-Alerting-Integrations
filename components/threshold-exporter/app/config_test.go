package main

// Core test fixtures + loader-domain residuals after the PR-2 split.
// Houses:
//   - SV / SVScheduled — ScheduledValue builders used by every sibling
//     *_test.go file (Go same-package _test.go files share helpers)
//   - writeTestFile — directory-mode YAML helper, ditto
//   - ConfigManagerBasics — single-file Load + state-filter Load
//   - UtilityFunctionsAndHelpers — duration parsing, IsDisabled,
//     ClampDuration, FormatDuration_NoDay,
//     LogConfigStats_Format, WatchLoop_Integration
//   - ConfigSourceDetectionAndReload — DetectConfigSource +
//     FailSafeReload_InvalidYAML
//
// Subject-themed tests live in:
//   config_resolve_test.go     · Resolve / ResolveAt / StateFilter / ParseMetricKey
//   config_dimensional_test.go · exact + regex dimensional labels
//   config_three_state_test.go · ScheduledValue + time windows
//   config_silent_mode_test.go · _silent_mode + _state_maintenance
//   config_metadata_test.go    · _metadata + ValidateTenantKeys
//   config_routing_test.go     · _routing_profiles
//   config_loaddir_test.go     · LoadDirAt directory-mode tests
//   config_incremental_test.go · watch-path reload (watchReload) / scanDirFileHashes

import (
	"bytes"
	"fmt"
	"log"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
	"gopkg.in/yaml.v3"
)

// SV is a test helper to create a scalar ScheduledValue.
func SV(s string) ScheduledValue {
	return ScheduledValue{Default: s}
}

// SVYAML is a test helper to create a ScheduledValue from YAML text, as a
// conf.d file's value is decoded (ScheduledValue.UnmarshalYAML): a mapping or
// sequence comes out structured (#3638), a scalar as the scalar it is.
func SVYAML(text string) ScheduledValue {
	var sv ScheduledValue
	if err := yaml.Unmarshal([]byte(text), &sv); err != nil {
		panic(fmt.Sprintf("SVYAML(%q): %v", text, err))
	}
	return sv
}

// SVScheduled is a test helper to create a ScheduledValue with time-window overrides.
func SVScheduled(def string, overrides ...TimeWindowOverride) ScheduledValue {
	return ScheduledValue{Default: def, Overrides: overrides}
}

// newTestLogger returns a logger that writes into the returned buffer with no
// prefix or flags. Per-test capture keeps parallel tests from racing on the
// global stdlib logger (#4b); pair it with mgr.SetLogger to route the code
// under test's log output onto the buffer for assertion.
func newTestLogger() (*log.Logger, *bytes.Buffer) {
	buf := &bytes.Buffer{}
	return log.New(buf, "", 0), buf
}

// region ConfigManagerBasics — single-file and directory loading

func TestConfigManager_LoadFile(t *testing.T) {
	content := `
defaults:
  mysql_connections: 80
  mysql_threads_running: 80
tenants:
  db-a:
    mysql_connections: "70"
  db-b:
    mysql_connections: "disable"
    mysql_threads_running: "40"
`
	dir := t.TempDir()
	path := testutil.WriteFileMode(t, dir, "config.yaml", content, 0600)

	mgr := NewConfigManager(path)
	if err := mgr.Load(); err != nil {
		t.Fatalf("Load failed: %v", err)
	}

	if !mgr.IsLoaded() {
		t.Error("expected IsLoaded() = true")
	}
	if mgr.Mode() != "single-file" {
		t.Errorf("expected single-file mode, got %s", mgr.Mode())
	}

	cfg := mgr.GetConfig()
	// #3832: the built-in layer goes under the file's own two defaults.
	if want := 2 + layerKeysNotIn("mysql_threads_running"); len(cfg.Defaults) != want {
		t.Errorf("expected %d defaults, got %d", want, len(cfg.Defaults))
	}
	if len(cfg.Tenants) != 2 {
		t.Errorf("expected 2 tenants, got %d", len(cfg.Tenants))
	}
}

// endregion
// region UtilityFunctionsAndHelpers — duration parsing, helper utilities, and logging

// ============================================================
// logConfigStats — unit test
// ============================================================

func TestLogConfigStats_Format(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults:     map[string]float64{"mysql_connections": 80, "mysql_threads_running": 75},
		Profiles:     map[string]map[string]ScheduledValue{"gold": {"mysql_connections": {Default: "100"}}},
		StateFilters: map[string]StateFilter{"_state_maintenance": {Reasons: []string{"CrashLoopBackOff"}, Severity: "warning"}},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"mysql_connections":  {Default: "90"},
				"_silent_mode":       {Default: "warning"},
				"_state_maintenance": {Default: "enable"}, // #3620: "1" is no longer read as on
			},
			"db-b": {
				"mysql_connections":     {Default: "85"},
				"mysql_threads_running": {Default: "70"},
			},
		},
	}

	// Per-test logger writing to a captured buffer — no global stdlib
	// state mutation, so other parallel tests never observe our log
	// stream and we never observe theirs (#4b).
	testLogger, buf := newTestLogger()

	logConfigStats(testLogger, cfg, "Test prefix")

	output := buf.String()

	// Verify all expected counts appear
	if !strings.Contains(output, "2 defaults") {
		t.Errorf("expected '2 defaults', got: %s", output)
	}
	if !strings.Contains(output, "1 profiles") {
		t.Errorf("expected '1 profiles', got: %s", output)
	}
	if !strings.Contains(output, "1 state_filters") {
		t.Errorf("expected '1 state_filters', got: %s", output)
	}
	if !strings.Contains(output, "2 tenants") {
		t.Errorf("expected '2 tenants', got: %s", output)
	}
	if !strings.Contains(output, "~3 threshold overrides") {
		t.Errorf("expected '~3 threshold overrides' (mysql_connections×2 + mysql_threads_running×1), got: %s", output)
	}
	if !strings.Contains(output, "1 state entries") {
		t.Errorf("expected '1 state entries', got: %s", output)
	}
	if !strings.Contains(output, "1 silent modes") {
		t.Errorf("expected '1 silent modes', got: %s", output)
	}
	if !strings.Contains(output, "Test prefix") {
		t.Errorf("expected prefix 'Test prefix', got: %s", output)
	}
}

// A tenant's null on a reserved key is no entry (#3341): the resolvers take
// their no-key branch for it, so the log does not count it as a state entry
// or a silent mode either. The null comes from the one decode (ParseConfigFile).
func TestLogConfigStats_TenantReservedNullIsNoEntry(t *testing.T) {
	t.Parallel()
	cfg, err := config.ParseConfigFile([]byte("tenants:\n  db-a:\n    _silent_mode: warning\n" +
		"  db-c:\n    _silent_mode: ~\n    _state_maintenance:\n    _severity_dedup: {default: null}\n"))
	if err != nil {
		t.Fatal(err)
	}
	testLogger, buf := newTestLogger()
	logConfigStats(testLogger, &cfg, "p")
	if out := buf.String(); !strings.Contains(out, "0 state entries, 1 silent modes") {
		t.Errorf("want 0 state entries / 1 silent mode (db-c's nulls are no entries), got: %s", out)
	}
}

// ============================================================
// isDisabled — direct unit tests
// ============================================================

func TestIsDisabled(t *testing.T) {
	trueCases := []string{"disable", "disabled", "off", "false"}
	for _, s := range trueCases {
		if !isDisabled(s) {
			t.Errorf("isDisabled(%q) = false, want true", s)
		}
	}
	falseCases := []string{"enable", "warning", "80", "", "true", "on"}
	for _, s := range falseCases {
		if isDisabled(s) {
			t.Errorf("isDisabled(%q) = true, want false", s)
		}
	}
}

// ============================================================
// clampDuration — direct unit tests
// ============================================================

func TestClampDuration(t *testing.T) {
	tests := []struct {
		name   string
		value  string
		param  string
		expect string
	}{
		// Within bounds — no clamping
		{"within_group_wait", "30s", "group_wait", "30s"},
		{"within_group_interval", "1m", "group_interval", "1m"},
		{"within_repeat_interval", "1h", "repeat_interval", "1h"},
		// Below minimum — clamp up
		{"below_min_group_wait", "1s", "group_wait", "5s"},
		{"below_min_repeat_interval", "10s", "repeat_interval", "1m"},
		// Above maximum — clamp down
		{"above_max_group_wait", "10m", "group_wait", "5m"},
		{"above_max_repeat_interval", "100h", "repeat_interval", "72h"},
		// Invalid value — returns empty (logged as warning, value ignored)
		{"invalid_value", "abc", "group_wait", ""},
		// #2490: Alertmanager's syntax — multi-unit in order, d/w/y, no
		// fractions, no sub-millisecond units (am_duration_matrix.json has more)
		{"multi_unit_kept", "1h30m", "repeat_interval", "1h30m"},
		{"day_unit_kept", "1d", "repeat_interval", "1d"},
		{"day_unit_clamped", "4d", "repeat_interval", "72h"},
		{"fraction_dropped", "1.5h", "repeat_interval", ""},
		{"units_out_of_order_dropped", "30m1h", "repeat_interval", ""},
		{"nanoseconds_dropped", "1ns", "group_wait", ""},
		// Unknown param — return as-is (no guardrails defined)
		{"unknown_param", "30s", "unknown_param", "30s"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := clampDuration(tt.value, tt.param, "test-tenant")
			if got != tt.expect {
				t.Errorf("clampDuration(%q, %q) = %q, want %q", tt.value, tt.param, got, tt.expect)
			}
		})
	}
}

// ============================================================
// WatchLoop Integration Test
// ============================================================

func TestWatchLoop_Integration(t *testing.T) {
	t.Parallel()
	// Create temporary directory with initial config
	dir := t.TempDir()
	configPath := filepath.Join(dir, "config.yaml")
	initialContent := `
defaults:
  mysql_connections: 80
tenants:
  db-a:
    mysql_connections: "70"
`
	writeTestFile(t, dir, "config.yaml", initialContent)

	// Create ConfigManager and load initial config
	mgr := NewConfigManager(configPath)
	if err := mgr.Load(); err != nil {
		t.Fatalf("Initial Load failed: %v", err)
	}

	// Verify initial config
	cfg := mgr.GetConfig()
	if cfg.Defaults["mysql_connections"] != 80 {
		t.Errorf("initial default: expected 80, got %.0f", cfg.Defaults["mysql_connections"])
	}

	// FakeClock + helper handles deterministic ticker registration AND
	// clean goroutine shutdown. Replaces the previous wall-clock
	// time.NewTicker poll loop + time.Sleep(200ms) tail (#4c-F).
	fakeClock, stop := startWatchLoopWithFakeClock(t, mgr, 100*time.Millisecond)
	defer stop()

	// Modify config file
	updatedContent := `
defaults:
  mysql_connections: 90
tenants:
  db-a:
    mysql_connections: "75"
`
	writeTestFile(t, dir, "config.yaml", updatedContent)

	// Fire one tick → tickOnce → loadFile (single-file mode) → cfg
	// committed.
	fakeClock.Advance(100 * time.Millisecond)

	// State-poll for the reload to commit. Polling on observable
	// state (not on time) is the deterministic substitute for the
	// previous time.NewTicker(50ms) busy-loop with 3s deadline.
	if !waitFor(t, 3*time.Second, func() bool {
		c := mgr.GetConfig()
		return c != nil && c.Defaults["mysql_connections"] == 90
	}) {
		t.Fatalf("timeout waiting for config change; got %v",
			mgr.GetConfig().Defaults["mysql_connections"])
	}

	// Verify updated config
	cfg = mgr.GetConfig()
	if cfg.Defaults["mysql_connections"] != 90 {
		t.Errorf("updated default: expected 90, got %.0f", cfg.Defaults["mysql_connections"])
	}
	if cfg.Tenants["db-a"]["mysql_connections"].Default != "75" {
		t.Errorf("updated tenant value: expected 75, got %s", cfg.Tenants["db-a"]["mysql_connections"].Default)
	}
}

// endregion
// region ConfigSourceDetectionAndReload — config source detection and fail-safe reloading

// ============================================================
// detectConfigSource Unit Test
// ============================================================

func TestDetectConfigSource(t *testing.T) {
	tests := []struct {
		name       string
		withGitRev bool
		withEnv    bool
		wantSource string
		wantCommit string
	}{
		{"Configmap", false, false, "configmap", ""},
		{"GitSync", true, false, "git-sync", "abc123def456"},
		{"Operator", false, true, "operator", ""},
		{"GitSyncPrecedence", true, true, "git-sync", "xyz789"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			dir := t.TempDir()
			configPath := filepath.Join(dir, "config.yaml")
			writeTestFile(t, dir, "config.yaml", "defaults:\n  mysql_connections: 80\n")
			if tt.withGitRev {
				commit := "abc123def456"
				if tt.name == "GitSyncPrecedence" {
					commit = "xyz789"
				}
				writeTestFile(t, dir, ".git-revision", commit+"\n")
			}
			// t.Setenv codifies the save/restore the manual defer used to
			// do, and self-guards against t.Parallel (panics if this test or
			// a parent ever calls it) — so this test stays intentionally
			// non-parallel.
			if tt.withEnv {
				t.Setenv("OPERATOR_CRD_SOURCE", "true")
			}
			mgr := NewConfigManager(configPath)
			if err := mgr.Load(); err != nil {
				t.Fatalf("Load failed: %v", err)
			}
			info := mgr.GetConfigInfo()
			if info.ConfigSource != tt.wantSource {
				t.Errorf("expected source %s, got %s", tt.wantSource, info.ConfigSource)
			}
			if info.GitCommit != tt.wantCommit {
				t.Errorf("expected commit %s, got %s", tt.wantCommit, info.GitCommit)
			}
		})
	}
}

// ============================================================
// Fail-Safe Reload E2E Test
// ============================================================

func TestFailSafeReload_InvalidYAML(t *testing.T) {
	t.Parallel()
	// Create temp directory with valid config
	dir := t.TempDir()
	configPath := filepath.Join(dir, "config.yaml")
	validContent := `
defaults:
  mysql_connections: 80
tenants:
  db-a:
    mysql_connections: "70"
`
	writeTestFile(t, dir, "config.yaml", validContent)

	// Per-test logger so any log lines emitted during the failing
	// reload land on our buffer (not the global stdlib logger),
	// keeping this test parallel-safe (#4b).
	testLogger, buf := newTestLogger()

	// Load initial valid config
	mgr := NewConfigManager(configPath)
	mgr.SetLogger(testLogger)
	if err := mgr.Load(); err != nil {
		t.Fatalf("Initial Load failed: %v", err)
	}

	// Verify initial load
	cfg := mgr.GetConfig()
	if cfg.Defaults["mysql_connections"] != 80 {
		t.Errorf("initial config: expected 80, got %.0f", cfg.Defaults["mysql_connections"])
	}

	// Write invalid YAML
	invalidContent := `
defaults:
  mysql_connections: 80
tenants:
  db-a:
    mysql_connections: [invalid yaml here
`
	writeTestFile(t, dir, "config.yaml", invalidContent)

	// Attempt to reload
	err := mgr.Load()
	if err == nil {
		t.Fatal("expected Load to fail with invalid YAML, but got nil")
	}

	// Verify original config is preserved
	cfg = mgr.GetConfig()
	if cfg.Defaults["mysql_connections"] != 80 {
		t.Errorf("after failed reload: expected preserved config with 80, got %.0f", cfg.Defaults["mysql_connections"])
	}

	// Verify config is still marked as loaded
	if !mgr.IsLoaded() {
		t.Error("expected IsLoaded() = true after failed reload (fail-safe preserved)")
	}

	// Informational: surface whatever (if anything) was logged during
	// the failed reload. Single-file mode currently doesn't log on
	// loadFile failure — the original log.SetOutput observation here
	// has always been a no-op — but the capture stays so future log
	// additions on the failure path are visible to the test author.
	logOutput := buf.String()
	if !strings.Contains(logOutput, "ERROR") && !strings.Contains(logOutput, "error") {
		t.Logf("note: error logging may not include 'ERROR' string, log output was: %s", logOutput)
	}
}

// endregion
// region Helpers — test utility functions

// ============================================================
// Helpers
// ============================================================

// writeTestFile is a thin wrapper kept for call-site brevity (callers in
// config_silent_mode_test.go and other sibling _test.go files); delegates
// to the shared testutil.WriteFileMode with the package's 0600 convention.
func writeTestFile(t *testing.T, dir, name, content string) {
	t.Helper()
	testutil.WriteFileMode(t, dir, name, content, 0600)
}

// endregion
