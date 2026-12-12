package main

// #2028: `max_metrics_per_tenant` never took effect in directory mode — the
// mode the Helm chart runs — because mergePartialInto never copied it. It now
// does, from the ROOT `_defaults.yaml` only (owner decision on #2028: one
// global cap, not inherited per subtree). Every other place it can be written
// is ignored LOUDLY, and a tenant file is stripped for the security reason in
// applyBoundaryRules: the cap bounds what one tenant can make the exporter
// emit, so a tenant must not be able to raise it for itself.

import (
	"bytes"
	"log"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// rootDefaultsWithCap has three default keys, so a cap of 2 truncates every
// tenant by exactly one metric — the end-to-end effect, not just the field.
const rootDefaultsWithCap = `defaults:
  cap_a: 1
  cap_b: 2
  cap_c: 3
max_metrics_per_tenant: 2
`

func loadCapFixture(t *testing.T, dir string) (*ConfigManager, *bytes.Buffer) {
	t.Helper()
	var logBuf bytes.Buffer
	m := NewConfigManager(dir)
	t.Cleanup(m.Close)
	m.SetLogger(log.New(&logBuf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	return m, &logBuf
}

func TestRootDefaultsCapTakesEffectInDirectoryMode(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"), rootDefaultsWithCap)
	writeFile(t, filepath.Join(dir, "tenant-a.yaml"), "tenants:\n  t-a:\n    cap_a: \"5\"\n")

	m, _ := loadCapFixture(t, dir)
	cfg := m.GetConfig()
	if cfg.MaxMetricsPerTenant != 2 {
		t.Fatalf("MaxMetricsPerTenant = %d, want 2 from the root _defaults.yaml — "+
			"directory mode is dropping the field again (#2028)", cfg.MaxMetricsPerTenant)
	}
	// End to end: the cap is what ResolveAt truncates to, not just a field.
	res, _ := cfg.Resolve(fixedNow, config.ResolveOptions{})
	stats := res.Stats
	// 3 metrics of the fixture plus one default row per built-in key
	// (#3832), against a cap of 2.
	if got, want := stats.PerTenantOverLimit["t-a"], 1+builtinKeysNotIn(); got != want {
		t.Errorf("PerTenantOverLimit[t-a] = %d, want %d (%d metrics against a cap of 2)", got, want, want+2)
	}
}

func TestWithoutTheKeyTheBuiltInCapStillApplies(t *testing.T) {
	// Control for the test above: same tree minus the key → field stays 0,
	// i.e. DefaultMaxMetricsPerTenant, and nobody is over the limit.
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"), strings.Replace(rootDefaultsWithCap, "max_metrics_per_tenant: 2\n", "", 1))
	writeFile(t, filepath.Join(dir, "tenant-a.yaml"), "tenants:\n  t-a:\n    cap_a: \"5\"\n")

	m, _ := loadCapFixture(t, dir)
	cfg := m.GetConfig()
	if cfg.MaxMetricsPerTenant != 0 {
		t.Fatalf("MaxMetricsPerTenant = %d, want 0 (unset → built-in)", cfg.MaxMetricsPerTenant)
	}
	if res, _ := cfg.Resolve(fixedNow, config.ResolveOptions{}); res.Stats.PerTenantOverLimit["t-a"] != 0 {
		t.Errorf("t-a over limit without a configured cap: %v", res.Stats.PerTenantOverLimit)
	}
}

func TestATenantFileCannotRaiseItsOwnCap(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"), rootDefaultsWithCap)
	// Top-level key in a TENANT file: raise the ceiling for everyone, or
	// (negative) switch truncation off.
	writeFile(t, filepath.Join(dir, "tenant-a.yaml"), "max_metrics_per_tenant: -1\ntenants:\n  t-a:\n    cap_a: \"5\"\n")

	m, logs := loadCapFixture(t, dir)
	if got := m.GetConfig().MaxMetricsPerTenant; got != 2 {
		t.Errorf("MaxMetricsPerTenant = %d, want the root's 2 — a tenant file changed the platform cap", got)
	}
	if want := "WARN: max_metrics_per_tenant found in tenant-a.yaml — platform-scoped"; !strings.Contains(logs.String(), want) {
		t.Errorf("missing %q — the operator must learn the key is ignored.\nlogs:\n%s", want, logs.String())
	}
}

func TestANonCarrierPlatformFileCannotSetTheCap(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"), rootDefaultsWithCap)
	// `_profiles.yaml` sorts AFTER `_defaults.yaml`; were it merged, it would win.
	writeFile(t, filepath.Join(dir, "_profiles.yaml"), "max_metrics_per_tenant: 9999\nprofiles:\n  gold:\n    cap_a: \"7\"\n")
	writeFile(t, filepath.Join(dir, "tenant-a.yaml"), "tenants:\n  t-a:\n    cap_a: \"5\"\n")

	m, logs := loadCapFixture(t, dir)
	if got := m.GetConfig().MaxMetricsPerTenant; got != 2 {
		t.Errorf("MaxMetricsPerTenant = %d, want the root carrier's 2", got)
	}
	if want := "WARN: max_metrics_per_tenant found in _profiles.yaml — not a defaults carrier"; !strings.Contains(logs.String(), want) {
		t.Errorf("missing %q.\nlogs:\n%s", want, logs.String())
	}
}

func TestANestedDefaultsCapIsIgnoredLoudly(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"), rootDefaultsWithCap)
	sub := filepath.Join(dir, "team-x")
	if err := os.MkdirAll(sub, 0o755); err != nil {
		t.Fatal(err)
	}
	writeFile(t, filepath.Join(sub, "_defaults.yaml"), "defaults:\n  cap_a: 4\nmax_metrics_per_tenant: 9999\n")
	writeFile(t, filepath.Join(sub, "tenant-x.yaml"), "tenants:\n  t-x:\n    cap_b: \"6\"\n")

	m, logs := loadCapFixture(t, dir)
	if got := m.GetConfig().MaxMetricsPerTenant; got != 2 {
		t.Errorf("MaxMetricsPerTenant = %d, want the ROOT's 2 — a subtree carrier must not set the global cap", got)
	}
	if want := "WARN: max_metrics_per_tenant found in"; !strings.Contains(logs.String(), want) ||
		!strings.Contains(logs.String(), filepath.Join("team-x", "_defaults.yaml")) {
		t.Errorf("a nested cap must be reported, not dropped in silence.\nlogs:\n%s", logs.String())
	}
}

// TestTheCapSurvivesATenantOnlyReload: the global cap is still in force after
// a tenant-only edit reloads through the watch path.
//
// ⚠️ SINCE #1577 THIS PINS THE WATCH PATH, NOT THE GUARD IT WAS WRITTEN FOR.
// It used to drive the removed `IncrementalLoad()` into config.PatchTenants, which
// copies platform-scoped fields from the previous config one by one — a field
// it forgets is correct after Load and gone after the first tenant edit.
// `max_metrics_per_tenant` is honoured only from a ROOT `_defaults` carrier,
// and any carrier makes the reload hierarchical (sticky), so the watch path
// never reaches config.PatchTenants with a cap to carry: the reload here is a full
// flat rebuild. MEASURED: setting config.PatchTenants' `MaxMetricsPerTenant` to 0
// leaves this test green. #2593 settled that copy: incrementalLoadFrom now
// refuses any scan holding a carrier, so on the incremental path the cap is
// always 0 and the copy carries nothing. It stays because it is free and keeps
// config.PatchTenants a pure "prev with tenants patched".
func TestTheCapSurvivesATenantOnlyReload(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"), rootDefaultsWithCap)
	tenant := filepath.Join(dir, "tenant-a.yaml")
	writeFile(t, tenant, "tenants:\n  t-a:\n    cap_a: \"5\"\n")

	m, _ := loadCapFixture(t, dir)
	if got := m.GetConfig().MaxMetricsPerTenant; got != 2 {
		t.Fatalf("premise: MaxMetricsPerTenant after Load = %d, want 2", got)
	}

	writeFile(t, tenant, "tenants:\n  t-a:\n    cap_a: \"6\"\n")
	if err := watchReload(m); err != nil {
		t.Fatalf("reload: %v", err)
	}
	cfg := m.GetConfig()
	if got := cfg.Tenants["t-a"]["cap_a"].Default; got != "6" {
		t.Fatalf("premise: the tenant edit did not land (cap_a = %q), so this run proves nothing", got)
	}
	if cfg.MaxMetricsPerTenant != 2 {
		t.Errorf("MaxMetricsPerTenant = %d after a tenant-only reload, want 2 — the watch path's reload dropped it", cfg.MaxMetricsPerTenant)
	}
}

func TestRemovingTheKeyRestoresTheBuiltInCap(t *testing.T) {
	dir := t.TempDir()
	defaults := filepath.Join(dir, "_defaults.yaml")
	writeFile(t, defaults, rootDefaultsWithCap)
	writeFile(t, filepath.Join(dir, "tenant-a.yaml"), "tenants:\n  t-a:\n    cap_a: \"5\"\n")

	m, _ := loadCapFixture(t, dir)
	writeFile(t, defaults, strings.Replace(rootDefaultsWithCap, "max_metrics_per_tenant: 2\n", "", 1))
	if err := watchReload(m); err != nil {
		t.Fatalf("reload: %v", err)
	}
	if got := m.GetConfig().MaxMetricsPerTenant; got != 0 {
		t.Errorf("MaxMetricsPerTenant = %d after removing the key, want 0 (built-in)", got)
	}
}
