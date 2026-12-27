package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/testutil"
)

// ============================================================
// Describe — unchecked collector mode (empty)
// ============================================================

func TestCollector_Describe_Empty(t *testing.T) {
	t.Parallel()
	manager := newTestManager(&ThresholdConfig{})
	collector := NewThresholdCollector(manager)

	ch := make(chan *prometheus.Desc, 10)
	collector.Describe(ch)
	close(ch)

	count := 0
	for range ch {
		count++
	}
	if count != 0 {
		t.Errorf("Describe should send 0 descriptors (unchecked mode), got %d", count)
	}
}

// ============================================================
// Collect — nil config (early return)
// ============================================================

func TestCollector_Collect_NilConfig(t *testing.T) {
	t.Parallel()
	manager := newTestManager(nil)
	collector := NewThresholdCollector(manager)

	count := testutil.CollectAndCount(collector)
	if count != 0 {
		t.Errorf("expected 0 metrics for nil config, got %d", count)
	}
}

// ============================================================
// Collect — custom labels path (exact labels)
// ============================================================

func TestCollector_Collect_CustomLabels(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions:        map[string][]string{"mysql_connections": {"env"}},
		Defaults:          map[string]float64{},
		OptionalOverrides: []string{"mysql_connections"},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				`mysql_connections{env="prod"}`: SV("100"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
		# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
		# TYPE user_threshold gauge
		user_threshold{component="mysql",env="prod",metric="connections",severity="warning",tenant="db-a"} 100
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_threshold"); err != nil {
		t.Errorf("custom labels mismatch: %v", err)
	}
}

// ============================================================
// Collect — maintenance expiry emits da_config_event
// ============================================================

func TestCollector_Collect_MaintenanceExpiry(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_state_maintenance": SVYAML(`expires: "2020-01-01T00:00:00Z"`),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Should emit da_config_event for expired maintenance
	eventCount := testutil.CollectAndCount(collector, "da_config_event")
	// Whether events are emitted depends on ResolveMaintenanceExpiriesAfterStateFiltersAtLogf
	_ = eventCount // Just verify no panic
}

// Collect — expired threshold override emits da_config_event.
// The metric key is encoded into the reason so each (tenant, metric) event is a
// distinct series; the threshold VALUE itself fail-safes to the default
// (user_threshold, not compared here).
func TestCollector_Collect_ThresholdExpiry_EmitsEvent(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {"mysql_connections": {Default: "2000", Expiry: &ExpiryMeta{Expires: "2020-01-01T00:00:00Z", Reason: "incident #1234"}}},
		},
	}
	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
# HELP da_config_event Config lifecycle event (1=event active). Emitted when timed config expires. Labels identify tenant, event type and reason; target_severity is set for silence_expired and metric_key for threshold_expired, each empty for the other events.
# TYPE da_config_event gauge
da_config_event{event="threshold_expired",metric_key="mysql_connections",reason="mysql_connections: incident #1234",target_severity="",tenant="db-a"} 1
`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "da_config_event"); err != nil {
		t.Errorf("da_config_event mismatch: %v", err)
	}

	// And the VALUE fail-safes to the platform default (80), NOT the expired
	// override (2000) — proven at the collector level, not just resolve.
	expectedThreshold := `
# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
# TYPE user_threshold gauge
user_threshold{component="mysql",metric="connections",severity="warning",tenant="db-a"} 80
`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expectedThreshold), "user_threshold"); err != nil {
		t.Errorf("expired threshold must fail-safe to default 80: %v", err)
	}
}

// ============================================================
// MetricsHandler — returns valid HTTP handler
// ============================================================

func TestCollector_MetricsHandler(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)
	handler := collector.MetricsHandler()

	req := httptest.NewRequest("GET", "/metrics", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Errorf("expected 200, got %d", rec.Code)
	}

	body := rec.Body.String()
	if !strings.Contains(body, "user_threshold") {
		t.Errorf("expected user_threshold metric in output, got:\n%s", body[:min(len(body), 500)])
	}
	// A series line, not any "go_" substring: help texts elsewhere mention
	// go_memstats_* and would satisfy a plain Contains.
	if !regexp.MustCompile(`(?m)^go_goroutines `).MatchString(body) {
		t.Errorf("expected the Go collector's go_goroutines series in output")
	}
}

func TestCollector_MetricsHandler_EmptyConfig(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants:  map[string]map[string]ScheduledValue{},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)
	handler := collector.MetricsHandler()

	req := httptest.NewRequest("GET", "/metrics", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Errorf("expected 200, got %d", rec.Code)
	}
}

// ============================================================
// Collect — multiple tenants, severity dedup combinations
// ============================================================

func TestCollector_MultiTenant_SeverityDedup(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_severity_dedup": SV("disable"),
			},
			"db-b": {},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// db-a: disabled, db-b: enabled (default)
	count := testutil.CollectAndCount(collector, "user_severity_dedup")
	if count != 1 {
		t.Errorf("expected 1 dedup metric (only db-b enabled), got %d", count)
	}
}

// ============================================================
// Collect — state filter + silent mode + dedup + metadata combination
// ============================================================

func TestCollector_FullConfig(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{
			"mysql_connections":  80,
			"mysql_slow_queries": 100,
		},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"mysql_connections": SV("90"),
				"_silent_mode":      SV("critical"),
				"_severity_dedup":   SV("enable"),
				"_metadata":         SVYAML("owner: dba-team\ntier: gold"),
			},
			"db-b": {
				"mysql_connections": SV("70"),
				"_severity_dedup":   SV("disable"),
			},
		},
		StateFilters: map[string]StateFilter{
			"container_crashloop": {
				Reasons:  []string{"CrashLoopBackOff"},
				Severity: "critical",
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Collect all metrics — should not panic
	metrics := testutil.CollectAndCount(collector)
	if metrics == 0 {
		t.Error("expected at least some metrics from full config")
	}

	// Verify each metric family exists
	thresholdCount := testutil.CollectAndCount(collector, "user_threshold")
	if thresholdCount < 3 {
		t.Errorf("expected >=3 threshold metrics, got %d", thresholdCount)
	}

	silentCount := testutil.CollectAndCount(collector, "user_silent_mode")
	if silentCount != 1 {
		t.Errorf("expected 1 silent mode metric, got %d", silentCount)
	}

	dedupCount := testutil.CollectAndCount(collector, "user_severity_dedup")
	if dedupCount != 1 {
		t.Errorf("expected 1 dedup metric (only db-a enabled), got %d", dedupCount)
	}

	stateCount := testutil.CollectAndCount(collector, "user_state_filter")
	if stateCount < 1 {
		t.Errorf("expected >=1 state filter metric, got %d", stateCount)
	}

	metadataCount := testutil.CollectAndCount(collector, "tenant_metadata_info")
	if metadataCount != 2 {
		t.Errorf("expected 2 metadata info metrics (one per tenant), got %d", metadataCount)
	}

	configInfoCount := testutil.CollectAndCount(collector, "threshold_exporter_config_info")
	if configInfoCount != 1 {
		t.Errorf("expected 1 config info metric, got %d", configInfoCount)
	}
}

// ============================================================
// Collect ��� multiple regex + exact labels sorted output
// ============================================================

func TestCollector_MultipleRegexLabels(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions:        map[string][]string{"oracle_ts": {"dc_re", "env_re"}},
		Defaults:          map[string]float64{},
		OptionalOverrides: []string{"oracle_ts"},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				`oracle_ts{dc=~"us.*", env=~"prod.*"}`: SV("200"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	count := testutil.CollectAndCount(collector, "user_threshold")
	if count != 1 {
		t.Errorf("expected 1 metric, got %d", count)
	}
}

// ============================================================
// Collect — expired silent mode emits da_config_event
// ============================================================

func TestCollector_Collect_ExpiredSilentMode(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVYAML("target: warning\nexpires: \"2020-01-01T00:00:00Z\"\n"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Expired silent mode should emit da_config_event, NOT user_silent_mode
	silentCount := testutil.CollectAndCount(collector, "user_silent_mode")
	if silentCount != 0 {
		t.Errorf("expected 0 user_silent_mode for expired entry, got %d", silentCount)
	}

	eventCount := testutil.CollectAndCount(collector, "da_config_event")
	if eventCount < 1 {
		t.Errorf("expected >=1 da_config_event for expired silent mode, got %d", eventCount)
	}
}

// ============================================================
// Collect — active silent mode with reason
// ============================================================

func TestCollector_Collect_ActiveSilentModeStructured(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVYAML("target: critical\nreason: Planned DB migration\nexpires: \"2099-12-31T00:00:00Z\"\n"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Active (not expired) should emit user_silent_mode
	silentCount := testutil.CollectAndCount(collector, "user_silent_mode")
	if silentCount != 1 {
		t.Errorf("expected 1 user_silent_mode for active entry, got %d", silentCount)
	}

	// No config event for active mode
	eventCount := testutil.CollectAndCount(collector, "da_config_event")
	if eventCount != 0 {
		t.Errorf("expected 0 da_config_event for active silent mode, got %d", eventCount)
	}
}

// ============================================================
// Collect — expired maintenance mode emits da_config_event
// ============================================================

func TestCollector_Collect_ExpiredMaintenance(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_state_maintenance": SVYAML("target: enable\nexpires: \"2020-01-01T00:00:00Z\"\n"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	eventCount := testutil.CollectAndCount(collector, "da_config_event")
	if eventCount < 1 {
		t.Errorf("expected >=1 da_config_event for expired maintenance, got %d", eventCount)
	}
}

// ============================================================
// Collect — severity dedup enabled vs disabled
// ============================================================

func TestCollector_Collect_SeverityDedupEnabled(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_severity_dedup": SV("enable"),
			},
			"db-b": {
				"_severity_dedup": SV("enable"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	count := testutil.CollectAndCount(collector, "user_severity_dedup")
	if count != 2 {
		t.Errorf("expected 2 dedup metrics (both enabled), got %d", count)
	}
}

// ============================================================
// Collect — config info metric always present
// ============================================================

func TestCollector_Collect_ConfigInfo(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants:  map[string]map[string]ScheduledValue{},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	count := testutil.CollectAndCount(collector, "threshold_exporter_config_info")
	if count != 1 {
		t.Errorf("expected 1 config info metric, got %d", count)
	}
}

// ============================================================
// Collect emits da_tenant_metrics_over_limit
// ============================================================
//
// The gauge is a per-scrape ConstMetric built from Resolve
// (no longer a registered GaugeVec — see collectTenantMetricsOverLimit in
// internal/scrape), so these read it straight off the collector: over-limit
// tenants report their magnitude, compliant tenants report 0 (not
// absent), and a tenant deleted from config is gone on the next scrape.
// Completeness across repeated / concurrent gathers is covered in
// collector_over_limit_gather_test.go.

// overLimitSeries collects c once and returns da_tenant_metrics_over_limit
// by tenant.
func overLimitSeries(t *testing.T, c prometheus.Collector) map[string]float64 {
	t.Helper()
	reg := prometheus.NewRegistry()
	reg.MustRegister(c)
	mfs, err := reg.Gather()
	if err != nil {
		t.Fatalf("Gather: %v", err)
	}
	got := map[string]float64{}
	for _, mf := range mfs {
		if mf.GetName() != "da_tenant_metrics_over_limit" {
			continue
		}
		for _, m := range mf.GetMetric() {
			for _, lp := range m.GetLabel() {
				if lp.GetName() == "tenant" {
					got[lp.GetValue()] = m.GetGauge().GetValue()
				}
			}
		}
	}
	return got
}

func TestCollector_Collect_PublishesOverLimitGauge(t *testing.T) {
	t.Parallel()
	defs := make(map[string]float64, 600)
	for i := 0; i < 600; i++ {
		defs[fmt.Sprintf("metric_%d", i)] = float64(i)
	}

	cfg := &ThresholdConfig{
		Defaults: defs,
		Tenants: map[string]map[string]ScheduledValue{
			"tenant-over":      {}, // over by 100
			"tenant-compliant": disableAllForCollectorTest(defs),
		},
		MaxMetricsPerTenant: 500,
	}
	collector := NewThresholdCollector(newTestManager(cfg))
	got := overLimitSeries(t, collector)

	if v, ok := got["tenant-over"]; !ok || v != 100 {
		t.Errorf("over-limit tenant gauge = %v (present=%v), want 100 (count=600, limit=500)", v, ok)
	}
	if v, ok := got["tenant-compliant"]; !ok || v != 0 {
		t.Errorf("compliant tenant gauge = %v (present=%v), want 0 (state-coded contract — compliant tenants must report 0, not be omitted)", v, ok)
	}
}

func TestCollector_Collect_OverLimitGaugeEvictsVanishedTenant(t *testing.T) {
	t.Parallel()
	defs := make(map[string]float64, 600)
	for i := 0; i < 600; i++ {
		defs[fmt.Sprintf("metric_%d", i)] = float64(i)
	}

	cfg := &ThresholdConfig{
		Defaults: defs,
		Tenants: map[string]map[string]ScheduledValue{
			"to-be-deleted": {},
		},
		MaxMetricsPerTenant: 500,
	}
	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// First scrape — tenant exists, gauge populated.
	if got := overLimitSeries(t, collector); got["to-be-deleted"] != 100 {
		t.Fatalf("first scrape over-limit = %v, want to-be-deleted=100", got)
	}

	// Tenant disappears from config — simulate a deletion between scrapes.
	manager.config.Tenants = map[string]map[string]ScheduledValue{
		"another-tenant": {},
	}

	// Second scrape — only the surviving tenant may remain.
	got := overLimitSeries(t, collector)
	if _, stale := got["to-be-deleted"]; stale || len(got) != 1 {
		t.Errorf("series after deletion = %v, want only another-tenant (a deleted tenant must be gone on the next scrape)", got)
	}
}

// ============================================================
// B3: Collector Prometheus Metric Integration Test
// ============================================================

func TestCollector_RegexLabelOutput(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions:        map[string][]string{"oracle_tablespace": {"tablespace_re"}},
		Defaults:          map[string]float64{},
		OptionalOverrides: []string{"oracle_tablespace"},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				`oracle_tablespace{tablespace=~"SYS.*"}`: SV("95"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Verify the _re suffix label is present in output
	expected := `
		# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
		# TYPE user_threshold gauge
		user_threshold{component="oracle",metric="tablespace",severity="warning",tablespace_re="SYS.*",tenant="db-a"} 95
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_threshold"); err != nil {
		t.Errorf("collector output mismatch: %v", err)
	}
}

func TestCollector_MixedExactAndRegexLabels(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions:        map[string][]string{"oracle_ts": {"env", "tablespace_re"}},
		Defaults:          map[string]float64{},
		OptionalOverrides: []string{"oracle_ts"},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				`oracle_ts{env='prod', tablespace=~"TEMP.*"}`: SV("200"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Should have both exact label (env) and regex label (tablespace_re)
	count := testutil.CollectAndCount(collector, "user_threshold")
	if count != 1 {
		t.Errorf("expected 1 metric, got %d", count)
	}

	// Verify specific label values via full comparison
	expected := `
		# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
		# TYPE user_threshold gauge
		user_threshold{component="oracle",env="prod",metric="ts",severity="warning",tablespace_re="TEMP.*",tenant="db-a"} 200
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_threshold"); err != nil {
		t.Errorf("collector output mismatch: %v", err)
	}
}

// ============================================================
// Silent Mode Collector Tests
// ============================================================

func TestCollector_SilentMode_Warning(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions: map[string][]string{"user_silent_mode": {"target_severity"}},
		Defaults:   map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVYAML("warning"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
		# HELP user_silent_mode Always 1 while the tenant's silent mode is active, one series per silenced target_severity. The alerts still fire and are recorded; only their notifications are suppressed, by Alertmanager inhibit rules.
		# TYPE user_silent_mode gauge
		user_silent_mode{target_severity="warning",tenant="db-a"} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_silent_mode"); err != nil {
		t.Errorf("silent mode (warning) output mismatch: %v", err)
	}
}

func TestCollector_SilentMode_All(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVYAML("all"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// "all" expands to warning + critical — expect 2 metrics
	count := testutil.CollectAndCount(collector, "user_silent_mode")
	if count != 2 {
		t.Errorf("expected 2 metrics for 'all' mode, got %d", count)
	}
}

func TestCollector_SilentMode_Disable(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVYAML("disable"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// "disable" should produce no user_silent_mode metrics
	count := testutil.CollectAndCount(collector, "user_silent_mode")
	if count != 0 {
		t.Errorf("expected 0 metrics for 'disable' mode, got %d", count)
	}
}

func TestCollector_SilentMode_NoLeakToThreshold(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVYAML("warning"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// _silent_mode should NOT appear as a user_threshold metric;
	// only the default mysql_connections should appear
	expected := `
		# HELP user_threshold A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.
		# TYPE user_threshold gauge
		user_threshold{component="mysql",metric="connections",severity="warning",tenant="db-a"} 80
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_threshold"); err != nil {
		t.Errorf("silent mode leaked into threshold metrics: %v", err)
	}
}

func TestCollector_SeverityDedup(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions: map[string][]string{"user_severity_dedup": {"mode"}},
		Defaults:   map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	// Default: severity dedup is enabled
	expected := `
		# HELP user_severity_dedup Always 1 for a tenant with severity dedup on: while a critical alert fires, the warning notifications of the same metric_group are suppressed. A tenant that disables it has no series. The generated Alertmanager inhibit rules do the suppressing and do not read this series.
		# TYPE user_severity_dedup gauge
		user_severity_dedup{mode="enable",tenant="db-a"} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_severity_dedup"); err != nil {
		t.Errorf("severity dedup output mismatch: %v", err)
	}
}

func TestCollector_TenantMetadataInfo(t *testing.T) {
	t.Parallel()
	// _metadata stores a re-serialized YAML string for the whole metadata map
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_metadata": SVYAML("owner: dba-team\nrunbook_url: https://wiki.example.com/db-a\ntier: gold"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
		# HELP tenant_metadata_info The tenant's _metadata as labels. Info metric, always 1; alert annotations query it for the runbook, the owner and the tier.
		# TYPE tenant_metadata_info gauge
		tenant_metadata_info{owner="dba-team",runbook_url="https://wiki.example.com/db-a",tenant="db-a",tier="gold"} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "tenant_metadata_info"); err != nil {
		t.Errorf("tenant metadata info output mismatch: %v", err)
	}
}

func TestCollector_TenantMetadataInfo_NoMetadata(t *testing.T) {
	t.Parallel()
	// Tenant without _metadata should still emit info metric with empty labels
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
		# HELP tenant_metadata_info The tenant's _metadata as labels. Info metric, always 1; alert annotations query it for the runbook, the owner and the tier.
		# TYPE tenant_metadata_info gauge
		tenant_metadata_info{owner="",runbook_url="",tenant="db-a",tier=""} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "tenant_metadata_info"); err != nil {
		t.Errorf("tenant metadata info (no metadata) output mismatch: %v", err)
	}
}

func TestCollector_TenantExpectedExporter(t *testing.T) {
	t.Parallel()
	// Emit tenant_expected_exporter=1 ONLY for the entries a
	// tenant declares in `_expected_exporters`. t-a declares mariadb
	// (emits); t-b declares two kinds, one of them nginx — a kind that is no
	// database (one series each); t-c has `_metadata` but declares nothing
	// (must NOT emit — the opt-in guard); t-d writes no key at all (must NOT
	// emit); t-e writes an empty list (declares nothing).
	//
	// A value the exporter does not read serves NOTHING, not the entries it
	// could have read: t-f names an unknown kind beside a known one, t-g
	// repeats a kind (two identical series would fail the scrape), t-h is a
	// scalar, t-j writes one kind both with and without a cluster, t-k names
	// a cluster that is no cluster id.
	//
	// Per cluster (`kind@cluster`): t-i's row carries the cluster in
	// `expected_cluster`, one row per entry, beside a kind written alone
	// whose row has NO such label (not an empty one).
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"t-a": {"_expected_exporters": SVYAML("[mariadb]"), "_metadata": SVYAML("owner: dba-team")},
			"t-b": {"_expected_exporters": SVYAML("[postgresql, nginx]")},
			"t-c": {"_metadata": SVYAML("owner: misc-team\ntier: bronze")},
			"t-d": {},
			"t-e": {"_expected_exporters": SVYAML("[]")},
			"t-f": {"_expected_exporters": SVYAML("[redis, MySQL]")},
			"t-g": {"_expected_exporters": SVYAML("[redis, redis]")},
			"t-h": {"_expected_exporters": SV("redis")},
			"t-i": {"_expected_exporters": SVYAML("[redis@edge-1, redis@edge-2, kafka]")},
			"t-j": {"_expected_exporters": SVYAML("[redis@edge-1, redis]")},
			"t-k": {"_expected_exporters": SVYAML("[redis@edge 1]")},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
		# HELP tenant_expected_exporter Liveness expectation (always 1) for each entry a tenant declares in _expected_exporters: {tenant, pack} for an exporter kind written alone (an exporter of that kind answering in any cluster is enough), {tenant, pack, expected_cluster} for kind@cluster (one must answer in that cluster). LHS of the TenantExporterAbsent anti-join: it fires for each declared (tenant, pack) no live exporter of that kind reports for. One series per entry; a tenant that declares nothing has none.
		# TYPE tenant_expected_exporter gauge
		tenant_expected_exporter{expected_cluster="edge-1",pack="redis",tenant="t-i"} 1
		tenant_expected_exporter{expected_cluster="edge-2",pack="redis",tenant="t-i"} 1
		tenant_expected_exporter{pack="kafka",tenant="t-i"} 1
		tenant_expected_exporter{pack="mariadb",tenant="t-a"} 1
		tenant_expected_exporter{pack="nginx",tenant="t-b"} 1
		tenant_expected_exporter{pack="postgresql",tenant="t-b"} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "tenant_expected_exporter"); err != nil {
		t.Errorf("tenant_expected_exporter output mismatch: %v", err)
	}
}

// `_metadata.db_type` is removed with no alias — a tree that still
// writes it gets no tenant_expected_exporter series from it.
func TestCollector_RemovedMetadataDBTypeDeclaresNothing(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"t-a": {"_metadata": SVYAML("db_type: mariadb\nowner: dba-team")},
			"t-b": {"_metadata": SVYAML("db_type: [mariadb, redis]")},
		},
	}
	collector := NewThresholdCollector(newTestManager(cfg))
	if n := testutil.CollectAndCount(collector, "tenant_expected_exporter"); n != 0 {
		t.Errorf("tenant_expected_exporter: %d series from the removed _metadata.db_type, want 0", n)
	}
}

// A plain scalar silent-mode value (no structured YAML, no expires) resolves as
// active. TestCollector_SilentMode_Warning already pins the user_silent_mode
// series for this input, but it filters CollectAndCompare to that family and so
// asserts nothing about da_config_event. This case complements it by pinning the
// da_config_event==0 half of the invariant on the scalar path — the scalar
// analogue of TestCollector_Collect_ActiveSilentModeStructured (structured input)
// and the counterpart to TestCollector_Collect_ExpiredSilentMode (expired→event).
func TestCollector_SilentMode_PlainScalar_NoConfigEvent(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {
				"_silent_mode": SVScheduled("warning"),
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	count := testutil.CollectAndCount(collector, "user_silent_mode")
	if count != 1 {
		t.Errorf("expected 1 user_silent_mode metric, got %d", count)
	}
	// No config event for a non-expired (active) silent mode.
	eventCount := testutil.CollectAndCount(collector, "da_config_event")
	if eventCount != 0 {
		t.Errorf("expected 0 da_config_event metrics for non-expired, got %d", eventCount)
	}
}

func TestCollector_StateFilter(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions: map[string][]string{"user_state_filter": {"filter"}},
		Defaults:   map[string]float64{},
		Tenants: map[string]map[string]ScheduledValue{
			"db-a": {},
		},
		StateFilters: map[string]StateFilter{
			"container_crashloop": {
				Reasons:  []string{"CrashLoopBackOff"},
				Severity: "critical",
			},
		},
	}

	manager := newTestManager(cfg)
	collector := NewThresholdCollector(manager)

	expected := `
		# HELP user_state_filter Always 1 while a state filter (alerts on a state such as CrashLoopBackOff rather than on a number) is on for the tenant; no series while it is off.
		# TYPE user_state_filter gauge
		user_state_filter{filter="container_crashloop",severity="critical",tenant="db-a"} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "user_state_filter"); err != nil {
		t.Errorf("state filter output mismatch: %v", err)
	}
}

// ============================================================
// Config Info Metric Collector Test
// ============================================================

func TestCollector_ConfigInfo_Configmap(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions: map[string][]string{"threshold_exporter_config_info": {"config_source", "git_commit"}},
		Defaults:   map[string]float64{},
		Tenants:    map[string]map[string]ScheduledValue{},
	}

	manager := newTestManager(cfg)
	// Manually set ConfigInfo to configmap (default)
	manager.configSource = "configmap"
	manager.gitCommit = ""

	collector := NewThresholdCollector(manager)

	expected := `
		# HELP threshold_exporter_config_info Where the configuration comes from. Info metric, always 1. config_source is git-sync (a .git-revision file lies beside the config, and git_commit is its content), operator (OPERATOR_CRD_SOURCE is set) or configmap; git_commit is empty for the last two.
		# TYPE threshold_exporter_config_info gauge
		threshold_exporter_config_info{config_source="configmap",git_commit=""} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "threshold_exporter_config_info"); err != nil {
		t.Errorf("config info (configmap) output mismatch: %v", err)
	}
}

func TestCollector_ConfigInfo_GitSync(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions: map[string][]string{"threshold_exporter_config_info": {"config_source", "git_commit"}},
		Defaults:   map[string]float64{},
		Tenants:    map[string]map[string]ScheduledValue{},
	}

	manager := newTestManager(cfg)
	// Manually set ConfigInfo to git-sync with commit
	manager.configSource = "git-sync"
	manager.gitCommit = "abc123def456"

	collector := NewThresholdCollector(manager)

	expected := `
		# HELP threshold_exporter_config_info Where the configuration comes from. Info metric, always 1. config_source is git-sync (a .git-revision file lies beside the config, and git_commit is its content), operator (OPERATOR_CRD_SOURCE is set) or configmap; git_commit is empty for the last two.
		# TYPE threshold_exporter_config_info gauge
		threshold_exporter_config_info{config_source="git-sync",git_commit="abc123def456"} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "threshold_exporter_config_info"); err != nil {
		t.Errorf("config info (git-sync) output mismatch: %v", err)
	}
}

func TestCollector_ConfigInfo_Operator(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Dimensions: map[string][]string{"threshold_exporter_config_info": {"config_source", "git_commit"}},
		Defaults:   map[string]float64{},
		Tenants:    map[string]map[string]ScheduledValue{},
	}

	manager := newTestManager(cfg)
	// Manually set ConfigInfo to operator mode
	manager.configSource = "operator"
	manager.gitCommit = ""

	collector := NewThresholdCollector(manager)

	expected := `
		# HELP threshold_exporter_config_info Where the configuration comes from. Info metric, always 1. config_source is git-sync (a .git-revision file lies beside the config, and git_commit is its content), operator (OPERATOR_CRD_SOURCE is set) or configmap; git_commit is empty for the last two.
		# TYPE threshold_exporter_config_info gauge
		threshold_exporter_config_info{config_source="operator",git_commit=""} 1
	`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "threshold_exporter_config_info"); err != nil {
		t.Errorf("config info (operator) output mismatch: %v", err)
	}
}

func disableAllForCollectorTest(defaults map[string]float64) map[string]ScheduledValue {
	out := make(map[string]ScheduledValue, len(defaults))
	for k := range defaults {
		out[k] = SV("disable")
	}
	return out
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}

// A structured `_silent_mode: {target: all, reason: ...}` that has
// expired expands to a warning and a critical entry sharing ONE reason. When the
// event labels were {tenant,event,reason} those two series were identical, the
// registry refused the Gather and /metrics answered 500 for every tenant. The
// assertion is on the served HTTP status — a series count cannot tell a
// deduplicated pair from a duplicate that Gather rejects later.
func TestCollector_ConfigEvent_ExpiredSilenceAllWithReason_ServesMetrics(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 80},
		Tenants: map[string]map[string]ScheduledValue{
			"tenant-x": {"_silent_mode": SVYAML(`{target: all, expires: "2020-01-01T00:00:00Z", reason: "DB maintenance"}`)},
			"tenant-y": {"_state_maintenance": SVYAML("target: enable\nexpires: \"2020-01-01T00:00:00Z\"\nreason: window\n")},
			"tenant-z": {"mysql_connections": {Default: "2000", Expiry: &ExpiryMeta{Expires: "2020-01-01T00:00:00Z", Reason: "incident"}}},
		},
	}
	collector := NewThresholdCollector(newTestManager(cfg))

	rec := httptest.NewRecorder()
	collector.MetricsHandler().ServeHTTP(rec, httptest.NewRequest("GET", "/metrics", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("/metrics status = %d, want 200; body: %.300s", rec.Code, rec.Body.String())
	}

	expected := `
# HELP da_config_event Config lifecycle event (1=event active). Emitted when timed config expires. Labels identify tenant, event type and reason; target_severity is set for silence_expired and metric_key for threshold_expired, each empty for the other events.
# TYPE da_config_event gauge
da_config_event{event="maintenance_expired",metric_key="",reason="window",target_severity="",tenant="tenant-y"} 1
da_config_event{event="silence_expired",metric_key="",reason="DB maintenance",target_severity="critical",tenant="tenant-x"} 1
da_config_event{event="silence_expired",metric_key="",reason="DB maintenance",target_severity="warning",tenant="tenant-x"} 1
da_config_event{event="threshold_expired",metric_key="mysql_connections",reason="mysql_connections: incident",target_severity="",tenant="tenant-z"} 1
`
	if err := testutil.CollectAndCompare(collector, strings.NewReader(expected), "da_config_event"); err != nil {
		t.Errorf("da_config_event mismatch: %v", err)
	}
}
