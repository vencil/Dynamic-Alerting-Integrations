package config

// truncation_test.go — deterministic cardinality-cap truncation (ADR-024 §Consequences).
//
// The per-tenant cardinality cap in Resolve truncates a tenant's
// resolved-threshold slice when it exceeds max_metrics_per_tenant. The slice
// is built by iterating Go maps (Defaults + tenant overrides), whose order is
// randomized per process. Before ADR-024 the truncation kept whatever subset
// happened to be appended first → an over-cap tenant lost a DIFFERENT subset
// on every scrape → surviving alert series flapped (Prometheus alert flapping
// + PagerDuty repeat-fire). These tests pin the fix: truncation now sorts the
// segment by a stable key first, protecting unversioned / default thresholds
// and dropping explicitly-versioned ones from the lexicographic tail.

import (
	"fmt"
	"sort"
	"testing"
)

// thresholdIdentity renders a resolved threshold as a stable string so a
// survivor SET can be compared across scrapes.
func thresholdIdentity(r ResolvedThreshold) string {
	v := r.CustomLabels["version"]
	if v == "" {
		v = r.RegexLabels["version"]
	}
	return fmt.Sprintf("%s/%s/%s/version=%s/val=%.0f", r.Component, r.Metric, r.Severity, v, r.Value)
}

func survivorSet(result []ResolvedThreshold) []string {
	out := make([]string, 0, len(result))
	for _, r := range result {
		out = append(out, thresholdIdentity(r))
	}
	sort.Strings(out)
	return out
}

// TestResolveAtWithStats_DeterministicTruncation is the core anti-flapping
// repro: an over-cap tenant mixing 3 unversioned (protected) thresholds and 4
// explicitly-versioned ones, resolved many times. Go randomizes map iteration
// order PER range statement, so repeated calls in one process exercise
// different append orders — exactly the flapping condition. The survivor set
// MUST be identical every time, the unversioned thresholds MUST always
// survive, and the dropped versions MUST be the lexicographic tail (v3, v4).
func TestResolveAtWithStats_DeterministicTruncation(t *testing.T) {
	t.Parallel()

	newCfg := func() *ThresholdConfig {
		return &ThresholdConfig{
			Dimensions: map[string][]string{"container_cpu": {"version"}},
			Defaults: map[string]float64{
				"redis_memory":  80, // unversioned → tier 0, protected
				"redis_cpu":     70,
				"redis_latency": 60,
			},
			// ADR-038 §11: a dimensional key is served only with its base named;
			// declared (no value), so the base adds no row of its own.
			OptionalOverrides: []string{"container_cpu"},
			Tenants: map[string]map[string]ScheduledValue{
				"t": {
					`container_cpu{version="v1"}`: {Default: "81"},
					`container_cpu{version="v2"}`: {Default: "82"},
					`container_cpu{version="v3"}`: {Default: "83"},
					`container_cpu{version="v4"}`: {Default: "84"},
				},
			},
			MaxMetricsPerTenant: 5, // 3 unversioned + 4 versioned = 7 → drop 2
		}
	}

	now := fixedNow

	// Expected survivors: 3 unversioned + v1 + v2 (lexicographically first two
	// versions). v3 / v4 are the dropped tail.
	wantSurvivors := []string{
		"container/cpu/warning/version=v1/val=81",
		"container/cpu/warning/version=v2/val=82",
		"redis/cpu/warning/version=/val=70",
		"redis/latency/warning/version=/val=60",
		"redis/memory/warning/version=/val=80",
	}
	sort.Strings(wantSurvivors)

	var first []string
	const iterations = 40
	for i := 0; i < iterations; i++ {
		result, stats := rowsAndStats(newCfg().Resolve(now, ResolveOptions{}))

		if len(result) != 5 {
			t.Fatalf("iter %d: resolved %d thresholds, want 5 (cap)", i, len(result))
		}
		if stats.PerTenantOverLimit["t"] != 2 {
			t.Fatalf("iter %d: over-limit magnitude = %d, want 2", i, stats.PerTenantOverLimit["t"])
		}

		got := survivorSet(result)
		if i == 0 {
			first = got
			if !equalStringSlices(got, wantSurvivors) {
				t.Fatalf("survivor set = %v, want %v", got, wantSurvivors)
			}
			continue
		}
		// The whole point: identical survivors on every scrape (no flapping).
		if !equalStringSlices(got, first) {
			t.Fatalf("iter %d: survivor set flapped\n got: %v\nfirst: %v", i, got, first)
		}
	}
}

// TestResolveAtWithStats_ExplicitDefaultVersionProtected verifies that an
// explicit version="default" threshold is treated as tier 0 (protected),
// alongside unversioned ones — only non-default versions are truncated.
func TestResolveAtWithStats_ExplicitDefaultVersionProtected(t *testing.T) {
	t.Parallel()

	cfg := &ThresholdConfig{
		Dimensions:        map[string][]string{"container_cpu": {"version"}},
		OptionalOverrides: []string{"container_cpu"}, // the base named: ADR-038 §11
		Tenants: map[string]map[string]ScheduledValue{
			"t": {
				`container_cpu{version="default"}`: {Default: "50"}, // tier 0, protected
				`container_cpu{version="v1"}`:      {Default: "81"},
				`container_cpu{version="v2"}`:      {Default: "82"},
				`container_cpu{version="v3"}`:      {Default: "83"},
			},
		},
		MaxMetricsPerTenant: 2, // 4 produced → keep 2
	}

	now := fixedNow
	for i := 0; i < 40; i++ {
		result, _ := rowsAndStats(cfg.Resolve(now, ResolveOptions{}))
		if len(result) != 2 {
			t.Fatalf("iter %d: got %d, want 2", i, len(result))
		}
		got := survivorSet(result)
		// default (tier 0) + v1 (lexicographically-first version) survive.
		want := []string{
			"container/cpu/warning/version=default/val=50",
			"container/cpu/warning/version=v1/val=81",
		}
		sort.Strings(want)
		if !equalStringSlices(got, want) {
			t.Fatalf("iter %d: survivors = %v, want %v", i, got, want)
		}
	}
}

// TestTruncationSortKey_TierOrdering pins the two-tier contract directly on the
// unexported key function.
func TestTruncationSortKey_TierOrdering(t *testing.T) {
	t.Parallel()

	unversioned := ResolvedThreshold{Component: "c", Metric: "m", Severity: "warning"}
	defaultVer := ResolvedThreshold{Component: "c", Metric: "m", Severity: "warning",
		CustomLabels: map[string]string{"version": "default"}}
	v2 := ResolvedThreshold{Component: "c", Metric: "m", Severity: "warning",
		CustomLabels: map[string]string{"version": "v2"}}
	v2regex := ResolvedThreshold{Component: "c", Metric: "m", Severity: "warning",
		RegexLabels: map[string]string{"version": "v.*"}}

	// Tier 0 (unversioned, default) must sort strictly before tier 1 (versioned).
	if truncationSortKey(unversioned) >= truncationSortKey(v2) {
		t.Errorf("unversioned key %q must sort before versioned %q",
			truncationSortKey(unversioned), truncationSortKey(v2))
	}
	if truncationSortKey(defaultVer) >= truncationSortKey(v2) {
		t.Errorf("version=default key %q must sort before version=v2 %q",
			truncationSortKey(defaultVer), truncationSortKey(v2))
	}
	// Regex version label is also treated as versioned (tier 1).
	if truncationSortKey(unversioned) >= truncationSortKey(v2regex) {
		t.Errorf("unversioned must sort before regex-versioned")
	}
	// Determinism: identical input → identical key.
	k1 := truncationSortKey(v2)
	k2 := truncationSortKey(v2)
	if k1 != k2 {
		t.Error("truncationSortKey not deterministic for identical input")
	}
}

// TestResolveAtWithStats_TruncationDropsLegacyTwinBeforeCanonical (#1231
// review F3 = C2): the transition-window legacy twin must never outlive its
// canonical row across the cardinality-cap boundary. A twin sorts under its
// CANONICAL identity plus a trailing twin rank — immediately after the row it
// shadows — so a cut inside the pair drops the twin (the only row rule packs
// no longer consume) and keeps the canonical; a cut above the pair drops both.
// The alias pair here is authored with the canonical spelling only: the twin
// is emitted by resolve itself, no deprecated key needed in the fixture.
func TestResolveAtWithStats_TruncationDropsLegacyTwinBeforeCanonical(t *testing.T) {
	t.Parallel()

	newCfg := func(limit int) *ThresholdConfig {
		return &ThresholdConfig{
			// mysql_threads_running is an alias target → canonical row + legacy
			// twin; mysql_connections is a plain key. 3 rows total.
			Defaults: map[string]float64{
				"mysql_threads_running": 30,
				"mysql_connections":     50,
			},
			Tenants:             map[string]map[string]ScheduledValue{"t": {}},
			MaxMetricsPerTenant: limit,
		}
	}

	now := fixedNow

	// (a) Boundary splits the twin pair (cap=2): canonical lives, twin dies.
	// Before the twin-aware sort key the twin's LEGACY identity ("cpu")
	// sorted ahead of the canonical ("threads_running") within the same tier,
	// so the survivor was the shadow nobody consumes and the dead row was the
	// only one with a consumer.
	wantSplit := []string{
		"mysql/connections/warning/version=/val=50",
		"mysql/threads_running/warning/version=/val=30",
	}
	sort.Strings(wantSplit)
	for i := 0; i < 40; i++ {
		result, _ := rowsAndStats(newCfg(2).Resolve(now, ResolveOptions{}))
		got := survivorSet(result)
		if !equalStringSlices(got, wantSplit) {
			t.Fatalf("iter %d: cut inside the twin pair must keep the canonical row\n got: %v\nwant: %v",
				i, got, wantSplit)
		}
	}

	// (b) Pair fully under the cap (cap=3): both members live.
	wantAll := []string{
		"mysql/connections/warning/version=/val=50",
		"mysql/cpu/warning/version=/val=30",
		"mysql/threads_running/warning/version=/val=30",
	}
	sort.Strings(wantAll)
	result, _ := rowsAndStats(newCfg(3).Resolve(now, ResolveOptions{}))
	if got := survivorSet(result); !equalStringSlices(got, wantAll) {
		t.Fatalf("pair under cap must keep both rows\n got: %v\nwant: %v", got, wantAll)
	}

	// (c) Boundary above the pair (cap=1): canonical and twin die together.
	wantNone := []string{"mysql/connections/warning/version=/val=50"}
	result, _ = rowsAndStats(newCfg(1).Resolve(now, ResolveOptions{}))
	if got := survivorSet(result); !equalStringSlices(got, wantNone) {
		t.Fatalf("cut above the pair must drop canonical and twin together\n got: %v\nwant: %v", got, wantNone)
	}
}

func equalStringSlices(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
