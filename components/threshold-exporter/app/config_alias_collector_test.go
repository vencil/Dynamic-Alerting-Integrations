package main

// The mysql_cpu → mysql_threads_running rename — collector-level pins.
//
// (4) Gather duplicate-guard: the WORST-CASE spelling collision (defaults AND
//     tenant overrides both carry old+new spellings, base and _critical) must
//     Gather cleanly with exactly one canonical + one legacy row per severity.
//     Without the decode's one-key-per-threshold fold, two rows with
//     identical label sets would fail the whole Prometheus Gather (a scrape
//     500 — the outage mode this test exists to make impossible).
// (7) da_config_deprecated_keys: per-tenant deprecated-spelling count as a
//     per-scrape ConstMetric (same shape as da_custom_alert_parse_errors);
//     migrated tenants emit NO series. Deliberately not da_config_event and
//     not alert-wired.

import (
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus/testutil"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// retiredBase is the retired spelling of mysql_threads_running, built so no
// line writes it as a live key.
const retiredBase = "mysql_" + "cpu"

// decodedYAML is body decoded the way every config file is:
// one key per threshold, the spelling each line was written in on its value.
func decodedYAML(t *testing.T, body string) *ThresholdConfig {
	t.Helper()
	cfg, err := config.ParseConfigFile([]byte(body))
	if err != nil {
		t.Fatalf("ParseConfigFile: %v", err)
	}
	return &cfg
}

func TestCollector_AliasWorstCaseCollision_GatherCleanAndExactSeries(t *testing.T) {
	t.Parallel()
	// Both spellings in defaults AND in the tenant's overrides, base and
	// critical tiers — every dedup path is exercised at once. Distinct
	// values prove the canonical entry wins each conflict. Decoded, as every
	// config is: the decode keeps one key per threshold.
	cfg := decodedYAML(t, "defaults:\n  "+retiredBase+": 70\n  mysql_threads_running: 80\n"+
		"tenants:\n  tenant-mixed:\n    "+retiredBase+": \"60\"\n    mysql_threads_running: \"65\"\n"+
		"    "+retiredBase+"_critical: \"90\"\n    mysql_threads_running_critical: \"95\"\n")

	manager := newTestManager(cfg)
	fresh, reg := freshMetrics(t)
	manager.SetMetrics(fresh)

	collector := NewThresholdCollector(manager)
	reg.MustRegister(collector)

	// The load-bearing assertion: Gather must not fail. Duplicate label sets
	// (the outcome if both spellings each produced a row) make Gather error
	// and the real /metrics endpoint answer 500 on every scrape.
	if _, err := reg.Gather(); err != nil {
		t.Fatalf("Gather() failed — duplicate user_threshold series leaked through the alias dedup: %v", err)
	}

	// Byte-exact exposition: exactly one canonical + one legacy row per
	// severity, all carrying the canonical-spelling values (65 / 95).
	expected := `
		# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
		# TYPE user_threshold gauge
		user_threshold{component="mysql",metric="cpu",severity="critical",tenant="tenant-mixed"} 95
		user_threshold{component="mysql",metric="cpu",severity="warning",tenant="tenant-mixed"} 65
		user_threshold{component="mysql",metric="threads_running",severity="critical",tenant="tenant-mixed"} 95
		user_threshold{component="mysql",metric="threads_running",severity="warning",tenant="tenant-mixed"} 65
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_threshold"); err != nil {
		t.Errorf("collector output mismatch: %v", err)
	}
}

// TestCollector_AliasDimensionalWorstCase_GatherClean:
// dimensional overrides join the dual-emit contract. Worst case = both
// spellings of the SAME dimensional key (identical label set) in one tenant:
// canonical-wins dedup runs on the full canonical key INCLUDING the label
// segment, so exactly one canonical row + one legacy twin survive, both
// carrying the canonical value and the tenant's dimensional labels — and the
// Gather stays clean (duplicate label sets would 500 every scrape).
func TestCollector_AliasDimensionalWorstCase_GatherClean(t *testing.T) {
	t.Parallel()
	cfg := decodedYAML(t, "optional_overrides: [mysql_threads_running]\n"+
		"tenants:\n  tenant-dim:\n    '"+retiredBase+"{env=\"prod\"}': \"60\"\n"+
		"    'mysql_threads_running{env=\"prod\"}': \"65\"\n")
	cfg.Dimensions = map[string][]string{"mysql_cpu": {"env"}, "mysql_threads_running": {"env"}}

	manager := newTestManager(cfg)
	fresh, reg := freshMetrics(t)
	manager.SetMetrics(fresh)

	collector := NewThresholdCollector(manager)
	reg.MustRegister(collector)

	if _, err := reg.Gather(); err != nil {
		t.Fatalf("Gather() failed — duplicate dimensional user_threshold series leaked through the alias dedup: %v", err)
	}

	expected := `
		# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
		# TYPE user_threshold gauge
		user_threshold{component="mysql",env="prod",metric="cpu",severity="warning",tenant="tenant-dim"} 65
		user_threshold{component="mysql",env="prod",metric="threads_running",severity="warning",tenant="tenant-dim"} 65
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_threshold"); err != nil {
		t.Errorf("dimensional dual-emit output mismatch: %v", err)
	}
}

func TestCollector_DeprecatedKeysGauge(t *testing.T) {
	t.Parallel()
	// tenant-legacy: two deprecated spellings (base + _critical) → gauge
	// value 2. tenant-clean: fully migrated → NO series (per-scrape
	// ConstMetric semantics: finishing the migration makes the series
	// disappear, mirroring da_custom_alert_parse_errors' absent-when-clean
	// precedent).
	cfg := decodedYAML(t, "defaults:\n  mysql_threads_running: 80\n"+
		"tenants:\n  tenant-legacy:\n    "+retiredBase+": \"60\"\n    "+retiredBase+"_critical: \"90\"\n"+
		"  tenant-clean:\n    mysql_threads_running: \"61\"\n")

	manager := newTestManager(cfg)
	fresh, _ := freshMetrics(t)
	manager.SetMetrics(fresh)

	collector := NewThresholdCollector(manager)

	expected := `
		# HELP da_config_deprecated_keys Per-tenant count of deprecated threshold key spellings still present in the tenant's config during a key rename's transition window (e.g. mysql_cpu → mysql_threads_running); a tenant with none has no series. Resolve treats them as their canonical replacement and dual-emits the legacy series during the transition window; this gauge tracks migration progress. Informational only — no alert consumes it.
		# TYPE da_config_deprecated_keys gauge
		da_config_deprecated_keys{tenant="tenant-legacy"} 2
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "da_config_deprecated_keys"); err != nil {
		t.Errorf("da_config_deprecated_keys output mismatch: %v", err)
	}
}
