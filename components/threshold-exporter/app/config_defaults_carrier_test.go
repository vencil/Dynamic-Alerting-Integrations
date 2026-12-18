package main

// config_defaults_carrier_test.go — the FLAT plane's half of the root
// carrier contract: what reaches the one global `Defaults` map served on
// /metrics must be exactly what the inheritance chain (/effective,
// describe_tenant) reads at the root — one carrier, chosen by the shared selection, and nothing
// from any other `_` file.
//
// Measured on main 98d2184e before this change (the fixtures below are
// those measurements):
//
//	A  _defaults-multidb.yaml / _profiles.yaml `defaults:` blocks were merged
//	   into GetConfig().Defaults (…999, …777) while the chain was
//	   [_defaults.yaml] — /metrics served keys /effective never showed.
//	B  _defaults.yaml + _defaults.yml at the root: flat Defaults
//	   {cpu_pct:90 disk_pct:4 mem_pct:70} (the .yml overwrote), exporter
//	   chain [_defaults.yaml] merged {cpu_pct:50 disk_pct:4}.
//
// Seams: logger via SetLogger (per-test buffer); no globals.

import (
	"bytes"
	"log"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
)

func chainBases(chain []string) []string {
	out := make([]string, 0, len(chain))
	for _, p := range chain {
		out = append(out, filepath.Base(p))
	}
	return out
}

// A: a root `_` file that is not the defaults carrier cannot
// contribute defaults / state_filters / optional_overrides, and says so.
func TestNonCarrierRootUnderscoreFileCannotSmuggleDefaults(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  cpu_pct: 50\n")
	testutil.WriteFile(t, filepath.Join(dir, "_defaults-multidb.yaml"), `defaults:
  multidb_replica_lag_pct: 999
state_filters:
  smuggled_filter:
    reasons: ["CrashLoopBackOff"]
    severity: "warning"
optional_overrides:
  - smuggled_optional
`)
	testutil.WriteFile(t, filepath.Join(dir, "_profiles.yaml"), `defaults:
  profiles_smuggled_pct: 777
profiles:
  gold:
    cpu_pct: "70"
`)
	testutil.WriteFile(t, filepath.Join(dir, "tenant-a.yaml"), "tenants:\n  t-a:\n    mem_pct: \"60\"\n")

	var logBuf bytes.Buffer
	m := NewConfigManager(dir)
	defer m.Close()
	m.SetLogger(log.New(&logBuf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	cfg := m.GetConfig()

	// Control: the carrier's own key IS served — so an empty map below is not
	// the explanation for the smuggled keys' absence.
	// The built-in layer lies under the carrier's values; the
	// question is which file's values joined it.
	if want := withBuiltinDefaults(map[string]float64{"cpu_pct": 50}); !sameDefaults(cfg.Defaults, want) {
		t.Errorf("GetConfig().Defaults = %v, want %v — only the defaults carrier may feed the global map", cfg.Defaults, want)
	}
	if _, ok := cfg.StateFilters["smuggled_filter"]; ok {
		t.Errorf("state_filters from a non-carrier `_` file reached the config: %v", cfg.StateFilters)
	}
	for _, k := range cfg.OptionalOverrides {
		if k == "smuggled_optional" {
			t.Errorf("optional_overrides from a non-carrier `_` file reached the config: %v", cfg.OptionalOverrides)
		}
	}
	// Profiles keep their allowance from any platform file (unchanged).
	if _, ok := cfg.Profiles["gold"]; !ok {
		t.Errorf("profiles from _profiles.yaml were dropped; #1676 must not touch them: %v", cfg.Profiles)
	}

	logs := logBuf.String()
	for _, want := range []string{
		"WARN: defaults found in _defaults-multidb.yaml — not a defaults carrier",
		"WARN: state_filters found in _defaults-multidb.yaml — not a defaults carrier",
		"WARN: optional_overrides found in _defaults-multidb.yaml — platform-scoped, not a defaults carrier",
		"WARN: defaults found in _profiles.yaml — not a defaults carrier",
	} {
		if !strings.Contains(logs, want) {
			t.Errorf("missing WARN %q — an operator must learn the block is ignored.\nlogs:\n%s", want, logs)
		}
	}

	ec, ok := committedTenantState(m, "t-a")
	if !ok {
		t.Fatalf("t-a is not in the committed hierarchy")
	}
	if got := chainBases(ec.DefaultsChain); !reflect.DeepEqual(got, []string{"_defaults.yaml"}) {
		t.Errorf("exporter chain = %v, want [_defaults.yaml]", got)
	}
}

// B: a root `.yaml` + `.yml` pair is ONE file on every plane.
func TestRootCarrierPairIsOneFileOnEveryPlane(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  cpu_pct: 50\n  disk_pct: 4\n")
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yml"), "defaults:\n  cpu_pct: 90\n  mem_pct: 70\n")
	testutil.WriteFile(t, filepath.Join(dir, "tenant-b.yaml"), "tenants:\n  t-b: {}\n")

	var logBuf bytes.Buffer
	m := NewConfigManager(dir)
	defer m.Close()
	m.SetLogger(log.New(&logBuf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	if want := withBuiltinDefaults(map[string]float64{"cpu_pct": 50, "disk_pct": 4}); !sameDefaults(m.GetConfig().Defaults, want) {
		t.Errorf("flat Defaults = %v, want %v (the chain's carrier only)", m.GetConfig().Defaults, want)
	}
	if n := strings.Count(logBuf.String(), "defaults carriers"); n != 1 {
		t.Errorf("want exactly one multi-carrier WARN on Load, got %d:\n%s", n, logBuf.String())
	}
	if !strings.Contains(logBuf.String(), "only _defaults.yaml is read, _defaults.yml is ignored") {
		t.Errorf("multi-carrier WARN does not name the chosen and the ignored file:\n%s", logBuf.String())
	}

	// Exporter hierarchy plane and pkg/config's /effective plane: one chain,
	// one merged hash.
	ec, ok := committedTenantState(m, "t-b")
	if !ok {
		t.Fatalf("t-b is not in the committed hierarchy")
	}
	if got := chainBases(ec.DefaultsChain); !reflect.DeepEqual(got, []string{"_defaults.yaml"}) {
		t.Errorf("exporter chain = %v, want [_defaults.yaml]", got)
	}
	pe, err := config.ResolveEffective(dir, "t-b", fixedNow)
	if err != nil {
		t.Fatalf("ResolveEffective: %v", err)
	}
	if !reflect.DeepEqual(pe.DefaultsChain, []string{"_defaults.yaml"}) || pe.MergedHash != ec.MergedHash {
		t.Errorf("/effective chain=%v hash=%s, exporter chain=%v hash=%s — the planes disagree",
			pe.DefaultsChain, pe.MergedHash, chainBases(ec.DefaultsChain), ec.MergedHash)
	}

	// ⛔ Not on the quiet tick: a misconfigured tree must not WARN on every
	// watch tick.
	logBuf.Reset()
	if changed, _, err := m.detectChange(); err != nil || changed {
		t.Fatalf("quiet detectChange: changed=%v err=%v", changed, err)
	}
	if strings.Contains(logBuf.String(), "defaults carriers") {
		t.Errorf("multi-carrier WARN fired on a quiet watch tick:\n%s", logBuf.String())
	}

	// The selection moves on reload: with the `.yaml` gone the `.yml` is the
	// carrier, and its cached partial must not have been stripped.
	if err := os.Remove(filepath.Join(dir, "_defaults.yaml")); err != nil {
		t.Fatal(err)
	}
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatalf("diffAndReload: %v", err)
	}
	if want := withBuiltinDefaults(map[string]float64{"cpu_pct": 90, "mem_pct": 70}); !sameDefaults(m.GetConfig().Defaults, want) {
		t.Errorf("after removing _defaults.yaml, flat Defaults = %v, want %v", m.GetConfig().Defaults, want)
	}
}

// The WARN says the unselected carrier "is ignored on every plane"; that must
// be true of EVERY section it carries, not only the three carrier-only ones:
// its `profiles:` and `tenants:` must not reach /metrics either.
func TestUnselectedRootCarrierIsIgnoredWhole(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  cpu_pct: 50\n")
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yml"), `defaults:
  cpu_pct: 90
profiles:
  gold:
    cpu_pct: "70"
tenants:
  t-ghost:
    cpu_pct: "10"
`)
	testutil.WriteFile(t, filepath.Join(dir, "tenant-e.yaml"), "tenants:\n  t-e: {}\n")

	var logBuf bytes.Buffer
	m := NewConfigManager(dir)
	defer m.Close()
	m.SetLogger(log.New(&logBuf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	cfg := m.GetConfig()
	if _, ok := cfg.Profiles["gold"]; ok {
		t.Errorf("profile from the unselected _defaults.yml reached /metrics: %v", cfg.Profiles)
	}
	if _, ok := cfg.Tenants["t-ghost"]; ok {
		t.Errorf("tenant from the unselected _defaults.yml reached /metrics: %v", cfg.Tenants)
	}
	if got := cfg.Defaults["cpu_pct"]; got != 50 {
		t.Errorf("control: cpu_pct = %v, want 50 from the selected _defaults.yaml", got)
	}
	if _, ok := cfg.Tenants["t-e"]; !ok {
		t.Errorf("control: the ordinary tenant is missing: %v", cfg.Tenants)
	}
	if !strings.Contains(logBuf.String(), "_defaults.yml is ignored on every plane") {
		t.Errorf("multi-carrier WARN missing:\n%s", logBuf.String())
	}
}

// A reload re-merges from CACHED partials; the selection must be applied at
// merge time, not baked into the cache.
//
// This pins the watch path, not incrementalLoadFrom: any `_defaults` carrier
// makes the reload hierarchical (sticky), so the reload here is a full flat
// rebuild, and incrementalLoadFrom refuses any scan holding a carrier.
func TestRootCarrierSelectionMovesOnReload(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  cpu_pct: 50\n")
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yml"), "defaults:\n  cpu_pct: 90\n")
	testutil.WriteFile(t, filepath.Join(dir, "tenant-c.yaml"), "tenants:\n  t-c: {}\n")

	m := NewConfigManager(dir)
	defer m.Close()
	m.SetLogger(log.New(&bytes.Buffer{}, "", 0))
	if err := watchReload(m); err != nil {
		t.Fatalf("reload (cold): %v", err)
	}
	if got := m.GetConfig().Defaults["cpu_pct"]; got != 50 {
		t.Fatalf("cold: cpu_pct = %v, want 50", got)
	}
	if err := os.Remove(filepath.Join(dir, "_defaults.yaml")); err != nil {
		t.Fatal(err)
	}
	if err := watchReload(m); err != nil {
		t.Fatalf("reload (after removal): %v", err)
	}
	if got := m.GetConfig().Defaults["cpu_pct"]; got != 90 {
		t.Errorf("after removing _defaults.yaml: cpu_pct = %v, want 90 from _defaults.yml", got)
	}
}

// The root holds two carriers and the UNSELECTED one changes, with nothing
// added or removed: the served value must not move.
//
// This pins the watch path, not incrementalLoadFrom: any `_defaults` carrier
// makes the reload hierarchical (sticky), so the reload here is a full flat
// rebuild, and incrementalLoadFrom refuses any scan holding a carrier.
func TestEditingTheUnselectedRootCarrierChangesNothing(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  cpu_pct: 50\n")
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yml"), "defaults:\n  cpu_pct: 90\n")
	testutil.WriteFile(t, filepath.Join(dir, "tenant-f.yaml"), "tenants:\n  t-f: {}\n")

	m := NewConfigManager(dir)
	defer m.Close()
	m.SetLogger(log.New(&bytes.Buffer{}, "", 0))
	if err := watchReload(m); err != nil {
		t.Fatalf("reload (cold): %v", err)
	}
	testutil.WriteFile(t, filepath.Join(dir, "_defaults.yml"), "defaults:\n  cpu_pct: 91\n")
	if err := watchReload(m); err != nil {
		t.Fatalf("reload (after editing _defaults.yml): %v", err)
	}
	if want := withBuiltinDefaults(map[string]float64{"cpu_pct": 50}); !sameDefaults(m.GetConfig().Defaults, want) {
		t.Errorf("after editing the unselected _defaults.yml, Defaults = %v, want %v", m.GetConfig().Defaults, want)
	}
}

// A case-variant carrier alone is THE carrier on both planes: the flat plane
// serves its defaults and the chain lists it, so neither plane may match
// carrier names by exact lower-case spelling only.
func TestUpperCaseRootCarrierFeedsFlatAndChain(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	testutil.WriteFile(t, filepath.Join(dir, "_DEFAULTS.YAML"), "defaults:\n  cpu_pct: 50\n")
	testutil.WriteFile(t, filepath.Join(dir, "tenant-d.yaml"), "tenants:\n  t-d: {}\n")

	m := NewConfigManager(dir)
	defer m.Close()
	m.SetLogger(log.New(&bytes.Buffer{}, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	if got := m.GetConfig().Defaults["cpu_pct"]; got != 50 {
		t.Errorf("flat cpu_pct = %v, want 50", got)
	}
	ec, ok := committedTenantState(m, "t-d")
	if !ok {
		t.Fatalf("t-d is not in the committed hierarchy")
	}
	if got := chainBases(ec.DefaultsChain); !reflect.DeepEqual(got, []string{"_DEFAULTS.YAML"}) {
		t.Errorf("exporter chain = %v, want [_DEFAULTS.YAML]", got)
	}
}
