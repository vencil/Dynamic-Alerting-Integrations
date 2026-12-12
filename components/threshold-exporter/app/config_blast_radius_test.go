package main

// ============================================================
// Issue #61 — blast-radius histogram integration tests
// ============================================================
//
// These tests exercise the diffAndReload emission pipeline end-to-end:
// fixture → cold Load (populates parsedDefaults) → mutate → diffAndReload
// → assert (reason, scope, effect, N) bucket observations.
//
// Each test runs with its own freshMetrics (routed via SetMetrics) +
// t.TempDir so counters don't bleed across runs (especially under
// -count=N -race) and tests can run in parallel.

import (
	"log"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/testutil"
	dto "github.com/prometheus/client_model/go"
)

// blastRadiusSample looks up the (sampleCount, sampleSum) of the
// blast-radius histogram series matching the given (reason, scope,
// effect) label set, by gathering on a freshly registered copy. Returns
// (0, 0) if the series doesn't exist (no observation was made for that
// combo) — distinguishable from "exists with zero count" because Observe
// always increments sampleCount; a never-observed series is just absent.
func blastRadiusSample(t *testing.T, m *configMetrics, reason, scope, effect string) (uint64, float64) {
	t.Helper()
	reg := prometheus.NewRegistry()
	if err := reg.Register(m.BlastRadius); err != nil {
		t.Fatalf("register blastRadius: %v", err)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatalf("gather: %v", err)
	}
	for _, fam := range families {
		if fam.GetName() != "da_config_blast_radius_tenants_affected" {
			continue
		}
		for _, metric := range fam.Metric {
			if labelMatch(metric.Label, "reason", reason) &&
				labelMatch(metric.Label, "scope", scope) &&
				labelMatch(metric.Label, "effect", effect) {
				h := metric.Histogram
				return h.GetSampleCount(), h.GetSampleSum()
			}
		}
	}
	return 0, 0
}

func labelMatch(labels []*dto.LabelPair, name, value string) bool {
	for _, p := range labels {
		if p.GetName() == name && p.GetValue() == value {
			return true
		}
	}
	return false
}

// writeBlastRadiusFixture builds a 2-tenant tree:
//
//	<dir>/_defaults.yaml                       (3 global defaults)
//	<dir>/team-a/tenant-overrides.yaml         (overrides mysql_connections)
//	<dir>/team-a/tenant-naive.yaml             (overrides redis_connections)
//
// kafka_lag is a "neutral" key: NEITHER tenant overrides it, so a
// defaults-change to kafka_lag is applied to both. The other two keys
// (mysql / redis) each have exactly one tenant overriding, which lets
// the shadowed-vs-applied split tests target one or the other.
//
// All defaults sit at the root, so scope is always "global" for any
// defaults-change event in this fixture.
func writeBlastRadiusFixture(t *testing.T, dir string) {
	t.Helper()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 80
  redis_connections: 50
  kafka_lag: 1000
`)
	teamDir := filepath.Join(dir, "team-a")
	if err := os.MkdirAll(teamDir, 0o755); err != nil {
		t.Fatalf("mkdir team-a: %v", err)
	}
	writeTestYAML(t, filepath.Join(teamDir, "tenant-overrides.yaml"), `
tenants:
  tenant-overrides:
    mysql_connections: "999"
`)
	writeTestYAML(t, filepath.Join(teamDir, "tenant-naive.yaml"), `
tenants:
  tenant-naive:
    redis_connections: "60"
`)
}

// reloadOnce drives one diff-and-reload cycle and returns the (reloaded,
// noOp) tuple, failing the test on error.
func reloadOnce(t *testing.T, m *ConfigManager) (int, int) {
	t.Helper()
	r, n, err := m.diffAndReload()
	if err != nil {
		t.Fatalf("diffAndReload: %v", err)
	}
	return r, n
}

// TestBlastRadius_AppliedOnDefaultsChange — mutate a defaults key that
// neither tenant overrides → both tenants get effect=applied, one
// observation in (defaults, global, applied) with N=1 each (separate
// trips because we do two reloads, but in production a single tick
// would group them — the second reload here is the operative one).
//
// We trigger ONE post-change reload so the assertion is: count=1,
// sum=2 (two tenants in the bucket for that single observation).
func TestBlastRadius_AppliedOnDefaultsChange(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// Change kafka_lag — neither tenant overrides it → both applied.
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 80
  redis_connections: 50
  kafka_lag: 5000
`) // kafka_lag 1000 → 5000

	reloadOnce(t, m)

	count, sum := blastRadiusSample(t, fresh, "defaults", "global", "applied")
	if count != 1 {
		t.Errorf("expected 1 observation in (defaults, global, applied), got count=%d", count)
	}
	if sum != 2 {
		t.Errorf("expected sum=2 (both tenants applied), got %v", sum)
	}
	// And no shadowed/cosmetic observations.
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "shadowed"); c != 0 {
		t.Errorf("unexpected shadowed observation: %d", c)
	}
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "cosmetic"); c != 0 {
		t.Errorf("unexpected cosmetic observation: %d", c)
	}
}

// TestBlastRadius_ShadowedSplitFromApplied — change ONLY mysql_connections.
// tenant-overrides has its own override → shadowed (1).
// tenant-naive does not → merged_hash moves → applied (1).
// Two distinct observations, one per (effect) bucket.
func TestBlastRadius_ShadowedSplitFromApplied(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// Change mysql_connections only (tenant-overrides shadows it; tenant-naive applies it).
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 200
  redis_connections: 50
  kafka_lag: 1000
`)

	reloadOnce(t, m)

	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "applied"); c != 1 || sum != 1 {
		t.Errorf("applied: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "shadowed"); c != 1 || sum != 1 {
		t.Errorf("shadowed: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "cosmetic"); c != 0 {
		t.Errorf("unexpected cosmetic observation: %d", c)
	}
}

// TestBlastRadius_CosmeticOnCommentEdit — rewrite the defaults file
// with identical content + a YAML comment so the file hash moves but
// no key changes. Both tenants land in cosmetic.
func TestBlastRadius_CosmeticOnCommentEdit(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// Comment-only edit: file hash moves, parsed dict identical.
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
# Touched by ops formatter run at 2026-04-25 — no semantic change.
defaults:
  mysql_connections: 80
  redis_connections: 50
  kafka_lag: 1000
`)

	reloadOnce(t, m)

	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "cosmetic"); c != 1 || sum != 2 {
		t.Errorf("cosmetic: want count=1 sum=2, got count=%d sum=%v", c, sum)
	}
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "applied"); c != 0 {
		t.Errorf("unexpected applied observation: %d", c)
	}
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "shadowed"); c != 0 {
		t.Errorf("unexpected shadowed observation: %d", c)
	}
}

// TestBlastRadius_MixedTickEmitsThreeDistinctBuckets — single tick
// produces three distinct (reason, scope, effect) buckets:
//
//	source/tenant/applied      — tenant-naive's own YAML mutated.
//	defaults/global/shadowed   — defaults mysql_connections changed but
//	                             tenant-overrides has its own override.
//	defaults/global/applied    — defaults mysql_connections changed and
//	                             tenant-third has no mysql override, so
//	                             merged_hash moves.
//
// PR #69 follow-up: pre-fix the test only emitted two buckets
// (source/applied + shadowed) because there was no tenant for whom the
// defaults change resolved as `applied`. Adding tenant-third (which
// overrides redis_connections only) closes the gap.
func TestBlastRadius_MixedTickEmitsThreeDistinctBuckets(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	// Add a third tenant that overrides redis_connections only — so a
	// defaults-side mysql_connections change reaches it as `applied`
	// (no override on the changed key).
	writeTestYAML(t, filepath.Join(dir, "team-a", "tenant-third.yaml"), `
tenants:
  tenant-third:
    redis_connections: "65"
`)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// (a) Source change for tenant-naive — reason=source, sourceChanged
	// branch wins over the defaults branch in diffAndReload, so this
	// tenant does NOT contribute to the defaults bucket.
	writeTestYAML(t, filepath.Join(dir, "team-a", "tenant-naive.yaml"), `
tenants:
  tenant-naive:
    redis_connections: "75"
`)
	// (b) Defaults mysql_connections change — shadowed by tenant-overrides
	//     (has its own mysql override), applied for tenant-third
	//     (no mysql override).
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
defaults:
  mysql_connections: 250
  redis_connections: 50
  kafka_lag: 1000
`)

	reloadOnce(t, m)

	if c, sum := blastRadiusSample(t, fresh, "source", "tenant", "applied"); c != 1 || sum != 1 {
		t.Errorf("source/tenant/applied: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "shadowed"); c != 1 || sum != 1 {
		t.Errorf("defaults/global/shadowed: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "applied"); c != 1 || sum != 1 {
		t.Errorf("defaults/global/applied: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "cosmetic"); c != 0 {
		t.Errorf("unexpected cosmetic observation: %d", c)
	}
}

// TestBlastRadius_DeleteEmitsDeleteBucket — remove a tenant file → one
// observation in (delete, tenant, applied) with sum=1.
func TestBlastRadius_DeleteEmitsDeleteBucket(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// Delete tenant-naive.
	if err := os.Remove(filepath.Join(dir, "team-a", "tenant-naive.yaml")); err != nil {
		t.Fatalf("remove tenant-naive: %v", err)
	}

	reloadOnce(t, m)

	if c, sum := blastRadiusSample(t, fresh, "delete", "tenant", "applied"); c != 1 || sum != 1 {
		t.Errorf("delete/tenant/applied: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
}

// TestBlastRadius_NewTenantEmitsNewBucket — add a new tenant file → one
// observation in (new, tenant, applied).
func TestBlastRadius_NewTenantEmitsNewBucket(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// Add a third tenant.
	writeTestYAML(t, filepath.Join(dir, "team-a", "tenant-fresh.yaml"), `
tenants:
  tenant-fresh:
    mysql_connections: "111"
`)

	reloadOnce(t, m)

	if c, sum := blastRadiusSample(t, fresh, "new", "tenant", "applied"); c != 1 || sum != 1 {
		t.Errorf("new/tenant/applied: want count=1 sum=1, got count=%d sum=%v", c, sum)
	}
}

// TestBlastRadius_UnchangedTickEmitsNothing — a diffAndReload with no
// underlying file mutation produces zero observations across the board.
func TestBlastRadius_UnchangedTickEmitsNothing(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	reloadOnce(t, m) // no mutations

	// Walk all observed series — none should exist for this metric.
	reg := prometheus.NewRegistry()
	if err := reg.Register(fresh.BlastRadius); err != nil {
		t.Fatalf("register: %v", err)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatalf("gather: %v", err)
	}
	for _, fam := range families {
		if fam.GetName() == "da_config_blast_radius_tenants_affected" && len(fam.Metric) != 0 {
			t.Errorf("expected zero observed series, got %d", len(fam.Metric))
		}
	}
}

// TestBlastRadius_UndeterminedEffectIsUnknownAndLogged — a defaults edit
// that leaves merged_hash steady, on a tick that has no prior parse of the
// moved file to diff against: the classifier has no evidence either way, so
// the tenant lands in effect=unknown (not cosmetic, which claims "nothing
// changed"), counts in neither the noop nor the shadowed counter, and the
// reason is written to the manager's logger.
func TestBlastRadius_UndeterminedEffectIsUnknownAndLogged(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeBlastRadiusFixture(t, dir)

	var buf syncBuffer
	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	m.SetLogger(log.New(&buf, "", 0))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	// The prior parse is missing (as after an earlier parse failure).
	m.mu.Lock()
	m.hierarchy.parsedDefaults = map[string]map[string]any{}
	m.mu.Unlock()

	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), `
# comment-only edit
defaults:
  mysql_connections: 80
  redis_connections: 50
  kafka_lag: 1000
`)
	reloadOnce(t, m)

	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "unknown"); c != 1 || sum != 2 {
		t.Errorf("unknown: want count=1 sum=2, got count=%d sum=%v", c, sum)
	}
	if c, _ := blastRadiusSample(t, fresh, "defaults", "global", "cosmetic"); c != 0 {
		t.Errorf("an undetermined effect was reported as cosmetic (%d observations)", c)
	}
	if got := testutil.ToFloat64(fresh.DefaultsNoop); got != 0 {
		t.Errorf("defaults noop counter = %v, want 0 for an undetermined effect", got)
	}
	if !strings.Contains(buf.String(), "effect not determined") {
		t.Errorf("manager log does not say why the effect is unknown: %q", buf.String())
	}
}
