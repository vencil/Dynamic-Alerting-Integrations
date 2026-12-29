// Package scrape is the exporter's /metrics: the collector that turns the
// served config into series, the config metrics registered beside it, and the
// registry wiring. It lives outside package main so `da-guard
// served-values` can gather the very same registry the exporter serves,
// instead of re-deriving which series /metrics would accept.
package scrape

import (
	"log"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/vencil/threshold-exporter/internal/thresholdmetric"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// Source is what the collector reads on each scrape: the committed config,
// its source metadata, and the clock the scrape resolves at. The exporter's
// ConfigManager is one — its clock is the one /metrics, /config and the
// values-not-served audit read, so a test that sets it pins every
// family of a scrape; da-guard served-values' source returns its --at.
type Source interface {
	GetConfig() *config.ThresholdConfig
	GetConfigInfo() config.ConfigInfo
	// Now is the scrape instant, read once per Collect.
	Now() time.Time
}

// Collector implements prometheus.Collector.
// On each scrape, it resolves the current config and exposes:
//   - user_threshold gauge metrics (Scenario A: numeric thresholds, optionally dimensional)
//   - user_state_filter gauge metrics (Scenario C: state matching flags)
//
// Uses "unchecked collector" mode (empty Describe) to support dynamic label
// sets. This is the standard Prometheus Go client pattern when
// the label set varies per metric (e.g., custom dimensional labels from config).
type Collector struct {
	src Source

	// Set only by a reader outside the exporter (served-values); nil on the
	// exporter, which resolves with Resolve and logs a dropped
	// user_threshold row.
	resolve func(cfg *config.ThresholdConfig, now time.Time) ([]config.ResolvedThreshold, config.ResolveStats)
	report  func(i int, m prometheus.Metric, err error)
	observe func(Reserved)
	// logf is where the reserved-key resolvers and the collector's own
	// WARN lines go: log.Printf on the exporter; discarded under
	// Hooks.Quiet.
	logf func(format string, args ...any)
	// customAlerts is the collector's `_custom_alerts` memo, kept from one
	// scrape to the next: a tenant's value is walked again only when its
	// text moved (config.CustomAlertMemo).
	customAlerts *config.CustomAlertMemo
}

// Reserved is what one scrape resolved for the reserved keys the collector
// serves: the very slices its series were built from.
type Reserved struct {
	Metadata      []config.ResolvedMetadata
	SeverityDedup []config.ResolvedSeverityDedup
	Ops           config.OperationalStates
	// ThresholdExpiries is the time-boxed threshold reading
	// da_config_event{event="threshold_expired"} is emitted from.
	ThresholdExpiries []config.ResolvedThresholdExpiry
	// MaintenanceExpiries is the structured _state_maintenance reading
	// da_config_event{event="maintenance_expired"} is emitted from.
	MaintenanceExpiries []config.ResolvedMaintenanceExpiry
	// Unset is the unconfigured-threshold reading user_threshold_unset is
	// emitted from (#1200 D-A A3): da-guard counts a disable that ends a
	// notice as one that switches something off.
	Unset []config.UnsetThreshold
}

// NewCollector is the exporter's collector over src.
func NewCollector(src Source) *Collector {
	return &Collector{src: src, logf: log.Printf, customAlerts: config.NewCustomAlertMemo()}
}

// Hooks are the seams a reader outside the exporter sets. All nil is the
// exporter's collector.
type Hooks struct {
	// Resolve replaces cfg.Resolve; it must return the same rows
	// and stats (da-guard uses Resolve (Keys) to keep each row's key).
	Resolve func(cfg *config.ThresholdConfig, now time.Time) ([]config.ResolvedThreshold, config.ResolveStats)
	// Report is thresholdmetric.Emit's report for the user_threshold rows.
	Report func(i int, m prometheus.Metric, err error)
	// Observe receives, once per scrape, the reserved-key readings the scrape
	// emitted from. A reader that needs them takes these instead of calling
	// the resolvers again, which would log each resolver WARN a second
	// time.
	Observe func(Reserved)
	// Quiet discards the WARN lines of the reserved-key resolvers (silent
	// modes, state filters, expiries, severity dedup, metadata) and of the
	// collector itself, instead of writing them to the process log. A
	// reader that resolves a tree only to judge it (`da-guard write`'s key
	// verdict) sets it, so the call's stderr carries no line the
	// call did not carry before. Per collector, never a process-global
	// switch: another goroutine's scrape keeps logging.
	Quiet bool
}

// NewCollectorWithHooks is NewCollector with the Hooks set.
func NewCollectorWithHooks(src Source, h Hooks) *Collector {
	c := &Collector{src: src, resolve: h.Resolve, report: h.Report, observe: h.Observe, logf: log.Printf,
		customAlerts: config.NewCustomAlertMemo()}
	if h.Quiet {
		c.logf = func(string, ...any) {}
	}
	return c
}

// Describe sends no descriptors — opts into unchecked collector mode.
// This allows Collect() to produce metrics with dynamic label sets
// (needed for dimensional metrics like {queue="tasks"}).
func (c *Collector) Describe(ch chan<- *prometheus.Desc) {
	// Empty: unchecked collector mode for dynamic labels
}

// Collect implements prometheus.Collector.
// Called on every /metrics scrape — resolves config in real-time.
func (c *Collector) Collect(ch chan<- prometheus.Metric) {
	cfg := c.src.GetConfig()
	if cfg == nil {
		return
	}

	// Scenario A: numeric thresholds (with optional dimensional labels).
	// Resolve returns the same resolved-thresholds slice as
	// ResolveAt, plus per-tenant cap-hit magnitudes that
	// collectTenantMetricsOverLimit emits as da_tenant_metrics_over_limit.
	// One timestamp for the whole scrape so threshold values and expiry events
	// resolve consistently — a separate clock read per resolver could straddle
	// an `expires:` boundary and emit a one-scrape value/event mismatch
	// (CodeRabbit). The source's clock, not the wall clock.
	now := c.src.Now()
	var resolved []config.ResolvedThreshold
	var stats config.ResolveStats
	if c.resolve != nil {
		resolved, stats = c.resolve(cfg, now)
	} else {
		res, _ := cfg.Resolve(now, config.ResolveOptions{CustomAlerts: c.customAlerts}) // err: Keys only
		resolved, stats = res.Rows, res.Stats
	}

	// Each metric family is emitted by a focused collector method; order is
	// irrelevant (Prometheus sorts on Gather) but kept stable for diff clarity.
	c.collectThresholds(ch, resolved)
	c.collectTenantMetricsOverLimit(ch, stats.PerTenantOverLimit)
	c.collectCustomAlertErrors(ch, stats.PerTenantCustomAlertErrors)
	c.collectDeprecatedKeys(ch, stats.PerTenantDeprecatedKeys)
	c.collectSloObjectives(ch, stats.SloObjectives)
	// Silent mode + state filters come from ONE reading shared with tenant-api
	// (config.OperationalStatesAt), resolved at the scrape's `now`.
	ops := cfg.OperationalStatesAtLogf(now, c.logf)
	c.collectStateFilters(ch, ops.StateFilters)
	c.collectSilentModes(ch, ops)
	maintenance := c.collectMaintenanceExpiries(ch, cfg, now)
	expiries := cfg.ResolveThresholdExpiriesAtLogf(now, c.logf)
	c.collectThresholdExpiries(ch, expiries)
	dedup := cfg.ResolveSeverityDedupLogf(c.logf)
	c.collectSeverityDedup(ch, dedup)
	c.collectConfigInfo(ch)

	// ResolveMetadata is a pure per-scrape snapshot (walks + yaml.Unmarshals
	// every tenant's _metadata once).
	metadata := cfg.ResolveMetadataLogf(c.logf)
	c.collectMetadata(ch, metadata)
	c.collectTenantExpectedExporter(ch, cfg.ResolveExpectedExporters())
	c.collectPartitionOwners(ch, cfg.ResolvePartitionOwners())
	c.collectTenantNamespaces(ch, cfg.ResolveTenantNamespaces())
	c.collectExpectedClusters(ch, cfg.DeclaredClusters())
	unset := cfg.UnsetThresholdsAt(now, config.UnsetThresholdsSubscribed(ops.StateFilters))
	c.collectUnsetThresholds(ch, unset)

	if c.observe != nil {
		c.observe(Reserved{Metadata: metadata, SeverityDedup: dedup, Ops: ops, ThresholdExpiries: expiries,
			MaintenanceExpiries: maintenance, Unset: unset})
	}
}

// partitionOwnerDesc describes da_partition_owner (ADR-110).
//
// One series per `_partition_owners` entry the exporter serves:
//
//	da_partition_owner{tenant=<owner>, db_name, tablespace, partition_tenant} 1
//
// The right-hand side of the partition join the Oracle and DB2 tablespace
// rules are generated with (scripts/tools/_lib_partition_owner.py): a raw
// series whose (tenant, db_name, <label>) match a row is moved to
// partition_tenant. Prometheus also writes the scrape target's own
// `instance` on this series (the exporter replica), which the rules
// aggregate away; `db_name` is the database's name, the same label the
// database's exporters serve. Every
// partition label (config.PartitionLabels) is a label of the family; an
// entry sets the one it names and leaves the others empty, which Prometheus
// stores as absent — so the family keeps one label set as labels are added.
func partitionOwnerDesc() *prometheus.Desc {
	labels := append([]string{"tenant", "db_name"}, config.PartitionLabels()...)
	labels = append(labels, "partition_tenant")
	return prometheus.NewDesc("da_partition_owner",
		"Partition handover (always 1) for each _partition_owners entry: the series of the owner (tenant) "+
			"in database db_name with that partition label value belong to partition_tenant (ADR-110).",
		labels, nil)
}

// collectPartitionOwners emits da_partition_owner for owners
// (config.ResolvePartitionOwners: an owner whose value is not read serves
// none of it).
func (c *Collector) collectPartitionOwners(ch chan<- prometheus.Metric, owners []config.PartitionOwners) {
	desc := partitionOwnerDesc()
	plabels := config.PartitionLabels()
	for _, o := range owners {
		for _, e := range o.Entries {
			values := []string{o.Owner, e.DBName}
			for _, l := range plabels {
				v := ""
				if l == e.Label {
					v = e.Value
				}
				values = append(values, v)
			}
			values = append(values, e.Tenant)
			m, err := prometheus.NewConstMetric(desc, prometheus.GaugeValue, 1.0, values...)
			if err != nil {
				c.logf("WARN: failed to create da_partition_owner metric for tenant=%s: %v", o.Owner, err)
				continue
			}
			ch <- m
		}
	}
}

// tenantNamespaceDesc describes da_tenant_namespace (ADR-402).
//
// The label is `tenant_namespace`, not `namespace`: Prometheus writes the
// scrape target's own `namespace` on every series of this exporter, and a
// colliding one would be stored as `exported_namespace`.
var tenantNamespaceDesc = prometheus.NewDesc("da_tenant_namespace",
	"A Kubernetes namespace of the tenant (always 1), one series per namespace: the ones namespace_tenants in the "+
		"root _defaults.yaml gives it, or the namespace named like the tenant id when no entry names the tenant or that namespace (ADR-402).",
	[]string{"tenant", "tenant_namespace"}, nil)

// collectTenantNamespaces emits da_tenant_namespace.
func (c *Collector) collectTenantNamespaces(ch chan<- prometheus.Metric, rows []config.TenantNamespace) {
	for _, r := range rows {
		m, err := prometheus.NewConstMetric(tenantNamespaceDesc, prometheus.GaugeValue, 1.0, r.Tenant, r.Namespace)
		if err != nil {
			c.logf("WARN: failed to create da_tenant_namespace metric for tenant=%s: %v", r.Tenant, err)
			continue
		}
		ch <- m
	}
}

// expectedClusterDesc describes da_expected_cluster (ADR-401).
//
// The label is `expected_cluster`, not `da_cluster`: that one is the external
// label of the Prometheus scraping this exporter, so a scrape writing it here
// would keep the central's own (as tenant_expected_exporter).
var expectedClusterDesc = prometheus.NewDesc("da_expected_cluster",
	"A cluster whose tenant exporters must reach the central Prometheus (always 1), one series per cluster id listed under "+
		"clusters in the root _defaults.yaml; no series when it lists none (ADR-401).",
	[]string{"expected_cluster"}, nil)

// collectExpectedClusters emits da_expected_cluster.
func (c *Collector) collectExpectedClusters(ch chan<- prometheus.Metric, ids []string) {
	for _, id := range ids {
		m, err := prometheus.NewConstMetric(expectedClusterDesc, prometheus.GaugeValue, 1.0, id)
		if err != nil {
			c.logf("WARN: failed to create da_expected_cluster metric for expected_cluster=%s: %v", id, err)
			continue
		}
		ch <- m
	}
}

// tenantMetricsOverLimitDesc describes da_tenant_metrics_over_limit.
// Name and label are the exposition contract and stay as they were when
// this was a GaugeVec.
var tenantMetricsOverLimitDesc = prometheus.NewDesc(
	"da_tenant_metrics_over_limit",
	"State-coded magnitude of per-tenant cardinality cap-hit: max(0, count - max_metrics_per_tenant), where count is the user_threshold series the tenant's config produces; the series past the cap are not served. 0 means the tenant fits under the cap. Recomputed on every scrape, so a tenant removed from the config has no series from the next scrape. NOT a counter — a tenant stuck 100-over-limit reports 100 for as long as the truncation persists (does not inflate with scrape frequency). Alert: > 0 per-tenant (TenantMetricsOverLimit, warning); count without (tenant)(... > 0) > 50 as a defaults-storm sentinel (DefaultsTruncationStorm, critical).",
	[]string{"tenant"},
	nil,
)

// collectTenantMetricsOverLimit emits da_tenant_metrics_over_limit
// as const metrics built from this scrape's ResolveStats: one series per
// tenant, 0 for a compliant tenant (so a tenant that just dropped back
// below the cap reads 0 rather than keeping its old value). A tenant
// deleted from config is not in perTenant, so its series is gone from the
// next scrape with no eviction step.
//
// ⛔ Do not turn this back into a registered GaugeVec that Collect
// Reset()s and Set()s. Registry.Gather collects every registered Collector
// on its own goroutine, so the GaugeVec's own Collect is not ordered after
// the Reset+Set, and registration order does not change that: a scrape
// read the family missing, or with only some tenants (seen while dumping
// /metrics for #2266). Two overlapping scrapes also shared that one
// GaugeVec. A const metric is built from the stats of the Collect that
// sends it, so neither can happen.
func (c *Collector) collectTenantMetricsOverLimit(ch chan<- prometheus.Metric, perTenant map[string]int) {
	for tenant, magnitude := range perTenant {
		if m, err := prometheus.NewConstMetric(tenantMetricsOverLimitDesc, prometheus.GaugeValue,
			float64(magnitude), tenant); err == nil {
			ch <- m
		}
	}
}

// collectThresholds emits the user_threshold gauge for every resolved
// threshold (Scenario A numeric, optionally dimensional) with
// internal/thresholdmetric; c.report (nil on the exporter) is told what
// became of each row.
func (c *Collector) collectThresholds(ch chan<- prometheus.Metric, resolved []config.ResolvedThreshold) {
	thresholdmetric.Emit(ch, resolved, c.report)
}

// collectCustomAlertErrors emits da_custom_alert_parse_errors (#741,
// fail-loud) per tenant. ConstMetric per scrape so a fixed tenant stops
// emitting rather than leaving a stale GaugeVec series.
func (c *Collector) collectCustomAlertErrors(ch chan<- prometheus.Metric, caErrors map[string]int) {
	caErrDesc := prometheus.NewDesc(
		"da_custom_alert_parse_errors",
		"Per-tenant count of malformed _custom_alerts entries dropped at resolve time (ADR-105): a series for every tenant whose _custom_alerts serves at least one alert or drops at least one entry. 0 = all parsed+validated. Fail-loud: a silently-skipped custom alert surfaces here. The tenant-api write check and da-guard's custom_alert_rejected finding refuse these first; this is the defense-in-depth last line for a direct-push bypass.",
		[]string{"tenant"},
		nil,
	)
	for tenant, n := range caErrors {
		m, err := prometheus.NewConstMetric(caErrDesc, prometheus.GaugeValue, float64(n), tenant)
		if err != nil {
			c.logf("WARN: failed to create da_custom_alert_parse_errors metric for tenant=%s: %v", tenant, err)
			continue
		}
		ch <- m
	}
}

// collectDeprecatedKeys emits da_config_deprecated_keys: the number
// of deprecated (aliased) key spellings still present in each tenant's own
// config during a rename transition window (e.g. mysql_cpu →
// mysql_threads_running). ConstMetric per scrape (same shape as
// collectCustomAlertErrors) so a migrated tenant's series simply stops
// emitting; tenants with zero deprecated keys never appear.
//
// Deliberately its own metric and NOT a da_config_event series: the
// TenantConfigEvent rule fires unconditionally on `da_config_event == 1`
// (for: 0s) with expiry-flavored notification copy — riding that metric
// would page tenants with a bogus "expired and auto-disabled" story for a
// key that still works. This gauge is migration-progress observability only
// and has NO alert wired to it.
func (c *Collector) collectDeprecatedKeys(ch chan<- prometheus.Metric, deprecated map[string]int) {
	depDesc := prometheus.NewDesc(
		"da_config_deprecated_keys",
		"Per-tenant count of deprecated threshold key spellings still present in the tenant's config during a key rename's transition window (e.g. mysql_cpu → mysql_threads_running); a tenant with none has no series. Resolve treats them as their canonical replacement and dual-emits the legacy series during the transition window; this gauge tracks migration progress. Informational only — no alert consumes it.",
		[]string{"tenant"},
		nil,
	)
	for tenant, n := range deprecated {
		m, err := prometheus.NewConstMetric(depDesc, prometheus.GaugeValue, float64(n), tenant)
		if err != nil {
			c.logf("WARN: failed to create da_config_deprecated_keys metric for tenant=%s: %v", tenant, err)
			continue
		}
		ch <- m
	}
}

// collectSloObjectives emits user_slo_objective (ADR-105 §11): the raw SLO target
// percentage a tenant declared on each slo_burn_rate custom alert. The derived
// per-severity burn thresholds ride user_threshold{component="custom"}; this
// gauge echoes the tenant's INPUT so dashboards/rules can display or join the
// objective without reverse-engineering it from the multipliers. ConstMetric per
// scrape (like the user_* family) so a removed/disabled declaration simply stops
// emitting — objective:"disable" produces no series by construction.
func (c *Collector) collectSloObjectives(ch chan<- prometheus.Metric, objectives []config.ResolvedSloObjective) {
	sloDesc := prometheus.NewDesc(
		"user_slo_objective",
		"Tenant-declared SLO objective percentage for a slo_burn_rate custom alert (ADR-105 §11). One series per active declaration; objective:\"disable\" emits none.",
		[]string{"tenant", "recipe_id"},
		nil,
	)
	for _, o := range objectives {
		m, err := prometheus.NewConstMetric(sloDesc, prometheus.GaugeValue, o.Objective, o.Tenant, o.RecipeID)
		if err != nil {
			c.logf("WARN: failed to create user_slo_objective metric for tenant=%s recipe_id=%s: %v", o.Tenant, o.RecipeID, err)
			continue
		}
		ch <- m
	}
}

// collectStateFilters emits user_state_filter flags (Scenario C).
func (c *Collector) collectStateFilters(ch chan<- prometheus.Metric, stateFilters []config.ResolvedStateFilter) {
	stateDesc := prometheus.NewDesc(
		"user_state_filter",
		"Always 1 while a state filter (alerts on a state such as CrashLoopBackOff rather than on a number) is on for the tenant; no series while it is off.",
		[]string{"tenant", "filter", "severity"},
		nil,
	)
	for _, sf := range stateFilters {
		m, err := prometheus.NewConstMetric(stateDesc, prometheus.GaugeValue, 1.0, sf.Tenant, sf.FilterName, sf.Severity)
		if err != nil {
			c.logf("WARN: failed to create user_state_filter metric for tenant=%s filter=%s: %v", sf.Tenant, sf.FilterName, err)
			continue
		}
		ch <- m
	}
}

// configEventDesc is the shared descriptor for da_config_event: an ephemeral
// gauge emitted when a timed config (silent / maintenance / threshold expiry)
// has expired. Used by the TenantConfigEvent alert rule (for: 0s) to notify
// operators. The metric is emitted as long as the expired config YAML remains —
// once the tenant removes or updates the config, this metric disappears (stale
// marker). Shared by the three collect* expiry sites via emitConfigEvent.
//
// ⛔ Every series in this family must carry a distinct label set: two series
// with equal labels do not degrade one event, they fail the whole Gather and
// /metrics answers 500 for every tenant. Uniqueness is therefore held
// by the labels themselves, never by the free-text reason:
//   - silence_expired     — one per (tenant, target_severity); `target: all`
//     expands to warning + critical, which share the tenant's reason.
//   - maintenance_expired — one per tenant (a single _state_maintenance key).
//   - threshold_expired   — one per (tenant, metric key): the metric_key
//     label, not the reason text, which two keys can share.
//
// target_severity and metric_key are part of ONE label schema for all three
// events, not per-event extras: the events that do not have one set it to
// "", and in the Prometheus data model an empty label value is the same as
// the label being absent, so `by (target_severity)` / `{metric_key=""}`
// behave uniformly.
var configEventDesc = prometheus.NewDesc(
	"da_config_event",
	"Config lifecycle event (1=event active). Emitted when timed config expires. Labels identify tenant, event type and reason; target_severity is set for silence_expired and metric_key for threshold_expired, each empty for the other events.",
	[]string{"tenant", "event", "reason", "target_severity", "metric_key"},
	nil,
)

// emitConfigEvent sends one da_config_event series (value 1) for an expired
// timed config. Consolidates the three collect* expiry sites that emit the same
// {tenant,event,reason,target_severity,metric_key} shape; a NewConstMetric
// failure is logged and skipped (never fatal to the scrape). targetSeverity is
// "" for events that are not scoped to a severity, metricKey "" for events
// that are not about one threshold.
func emitConfigEvent(ch chan<- prometheus.Metric, tenant, event, reason, targetSeverity, metricKey string) {
	m, err := prometheus.NewConstMetric(configEventDesc, prometheus.GaugeValue, 1.0, tenant, event, reason, targetSeverity, metricKey)
	if err != nil {
		log.Printf("WARN: failed to create da_config_event metric for tenant=%s: %v", tenant, err)
		return
	}
	ch <- m
}

// collectSilentModes emits user_silent_mode for active silences; expired
// silences emit da_config_event instead so Alertmanager inhibit
// stops and notifications resume. The active/expired split is
// OperationalStatesAt's, not this method's.
func (c *Collector) collectSilentModes(ch chan<- prometheus.Metric, ops config.OperationalStates) {
	silentDesc := prometheus.NewDesc(
		"user_silent_mode",
		"Always 1 while the tenant's silent mode is active, one series per silenced target_severity. The alerts still fire and are recorded; only their notifications are suppressed, by Alertmanager inhibit rules.",
		[]string{"tenant", "target_severity"},
		nil,
	)
	for _, sm := range ops.ExpiredSilences {
		// Expired: emit config event instead of sentinel metric
		reason := sm.Reason
		if reason == "" {
			reason = "silent_mode expired for " + sm.TargetSeverity
		}
		emitConfigEvent(ch, sm.Tenant, "silence_expired", reason, sm.TargetSeverity, "")
	}
	for _, sm := range ops.Silences {
		m, err := prometheus.NewConstMetric(silentDesc, prometheus.GaugeValue, 1.0, sm.Tenant, sm.TargetSeverity)
		if err != nil {
			c.logf("WARN: failed to create user_silent_mode metric for tenant=%s: %v", sm.Tenant, err)
			continue
		}
		ch <- m
	}
}

// collectMaintenanceExpiries emits da_config_event when a maintenance window
// has auto-deactivated. Active windows need no event (their state
// filter simply keeps emitting).
//
// It resolves at the scrape's `now`, like every other family (#3368: it used
// to re-read the wall clock on the exporter).
//
// Collect has already resolved the state filters (OperationalStatesAt), which
// log the _state_maintenance parse WARNs when the maintenance filter is
// declared, so this reading must not log them a second time.
//
// It returns the reading it emitted from, for Hooks.Observe.
func (c *Collector) collectMaintenanceExpiries(ch chan<- prometheus.Metric, cfg *config.ThresholdConfig, now time.Time) []config.ResolvedMaintenanceExpiry {
	expiries := cfg.ResolveMaintenanceExpiriesAfterStateFiltersAtLogf(now, c.logf)
	for _, me := range expiries {
		if !me.Expired {
			continue // Still active, no event needed
		}
		reason := me.Reason
		if reason == "" {
			reason = "maintenance_mode expired"
		}
		emitConfigEvent(ch, me.Tenant, "maintenance_expired", reason, "", "")
	}
	return expiries
}

// collectThresholdExpiries emits da_config_event when a time-boxed threshold
// override has lapsed (PREVENT #656). The threshold VALUE itself already
// fail-safed back to the platform default in resolveBaseRows; this event lets a
// cleanup PR remove the stale conf.d YAML and gives operators visibility. The
// metric_key label keeps each (tenant, metric) event a distinct series
// (configEventDesc).
func (c *Collector) collectThresholdExpiries(ch chan<- prometheus.Metric, expiries []config.ResolvedThresholdExpiry) {
	for _, te := range expiries {
		if !te.Expired {
			continue // not yet past its TTL — the override is still active
		}
		reason := "threshold " + te.MetricKey + " expired"
		if te.Reason != "" {
			reason = te.MetricKey + ": " + te.Reason
		}
		emitConfigEvent(ch, te.Tenant, "threshold_expired", reason, "", te.MetricKey)
	}
}

// collectSeverityDedup emits user_severity_dedup flags.
func (c *Collector) collectSeverityDedup(ch chan<- prometheus.Metric, dedup []config.ResolvedSeverityDedup) {
	dedupDesc := prometheus.NewDesc(
		"user_severity_dedup",
		"Always 1 for a tenant with severity dedup on: while a critical alert fires, the warning notifications of the same metric_group are suppressed. A tenant that disables it has no series. The generated Alertmanager inhibit rules do the suppressing and do not read this series.",
		[]string{"tenant", "mode"},
		nil,
	)
	for _, sd := range dedup {
		m, err := prometheus.NewConstMetric(dedupDesc, prometheus.GaugeValue, 1.0, sd.Tenant, sd.Mode)
		if err != nil {
			c.logf("WARN: failed to create user_severity_dedup metric for tenant=%s: %v", sd.Tenant, err)
			continue
		}
		ch <- m
	}
}

// collectConfigInfo emits threshold_exporter_config_info: config
// source + git revision for GitOps drift observability.
func (c *Collector) collectConfigInfo(ch chan<- prometheus.Metric) {
	configInfoDesc := prometheus.NewDesc(
		"threshold_exporter_config_info",
		"Where the configuration comes from. Info metric, always 1. config_source is git-sync (a .git-revision file lies beside the config, and git_commit is its content), operator (OPERATOR_CRD_SOURCE is set) or configmap; git_commit is empty for the last two.",
		[]string{"config_source", "git_commit"},
		nil,
	)
	info := c.src.GetConfigInfo()
	if m, err := prometheus.NewConstMetric(configInfoDesc, prometheus.GaugeValue, 1.0,
		info.ConfigSource, info.GitCommit); err == nil {
		ch <- m
	}
}

// collectMetadata emits tenant_metadata_info: unconditional per-tenant
// runbook_url/owner/tier labels, which rule-pack alert annotations query
// (never joined into alert labels).
func (c *Collector) collectMetadata(ch chan<- prometheus.Metric, metadata []config.ResolvedMetadata) {
	metadataDesc := prometheus.NewDesc(
		"tenant_metadata_info",
		"The tenant's _metadata as labels. Info metric, always 1; alert annotations query it for the runbook, the owner and the tier.",
		[]string{"tenant", "runbook_url", "owner", "tier"},
		nil,
	)
	for _, md := range metadata {
		m, err := prometheus.NewConstMetric(metadataDesc, prometheus.GaugeValue, 1.0,
			md.Tenant, md.RunbookURL, md.Owner, md.Tier)
		if err != nil {
			c.logf("WARN: failed to create tenant_metadata_info metric for tenant=%s: %v", md.Tenant, err)
			continue
		}
		ch <- m
	}
}

// collectUnsetThresholds emits user_threshold_unset{tenant, pack, key}=1
// for every operator-supplied threshold key that serves a subscribed tenant
// no threshold (#1200 D-A A3, #1175; the judgement and the subscription are
// config.UnsetThresholdsAt). Each rule pack joins its own keys with the
// presence of its exporter for the tenant and raises
// <Pack>ThresholdNotConfigured (info, e.g. RedisThresholdNotConfigured): the
// alert on that key has no threshold and stays silent. The tenant arms it:
// the built-in layer values every such key off, so a tenant value is read.
//
// Not counted against max_metrics_per_tenant (that cap is on user_threshold
// rows): at most one series per generated key per subscribed tenant.
func (c *Collector) collectUnsetThresholds(ch chan<- prometheus.Metric, unset []config.UnsetThreshold) {
	if len(unset) == 0 {
		return
	}
	desc := prometheus.NewDesc(
		"user_threshold_unset",
		"Always 1: a threshold key the platform ships no value for that serves this tenant no threshold and that it "+
			"does not disable; only tenants whose state filter unset_thresholds is on (off by default; `_state_unset_thresholds: enable` turns it on). The alert reading it stays "+
			"silent until the tenant writes a threshold or disable. Each rule pack raises <Pack>ThresholdNotConfigured (info, "+
			"e.g. RedisThresholdNotConfigured) for its keys while its exporter reports for the tenant.",
		[]string{"tenant", "pack", "key"},
		nil,
	)
	for _, u := range unset {
		m, err := prometheus.NewConstMetric(desc, prometheus.GaugeValue, 1.0, u.Tenant, u.Pack, u.Key)
		if err != nil {
			c.logf("WARN: failed to create user_threshold_unset metric for tenant=%s key=%s: %v", u.Tenant, u.Key, err)
			continue
		}
		ch <- m
	}
}

// collectTenantExpectedExporter emits tenant_expected_exporter=1 for every
// entry a tenant DECLARES in `_expected_exporters` — one
// series per entry:
//
//	tenant_expected_exporter{tenant, pack}                    a kind alone
//	tenant_expected_exporter{tenant, pack, expected_cluster}  `kind@cluster`
//
// This is the LEFT-hand input to the per-tenant liveness anti-join
// (TenantExporterAbsent in rule-pack-liveness.yaml):
//
//	tenant_expected_exporter unless on(tenant, pack) (<presence of each kind>)
//
// so each declared (tenant, pack) for which no live exporter of that kind
// reports is flagged — a tenant with a dead mariadb exporter and a healthy
// redis exporter fires for mariadb, where the pre-#3771 `on(tenant)`
// join let the redis target mask it. The label is `pack`, the one
// user_threshold_unset{tenant, pack, key} carries: a kind IS a rule pack
// (the ones with a presence metric, config.ExpectedExporterKinds).
//
// `kind@cluster` (ADR-401 §Contract item 6): the row names the cluster the kind
// must report from, and the rule matches it against the presence series'
// `da_cluster`, so one cluster reporting no longer hides another that went
// quiet. The label is `expected_cluster`, NOT `da_cluster`, and a row for a
// kind alone carries no such label at all: a Prometheus stamps its external
// label `da_cluster` on every series that leaves it, so a bare row federated
// from an edge arrives carrying one — were the declared cluster written in
// that label, such a row would read as a per-cluster declaration nobody
// made.
//
// Opt-in contract — LOAD-BEARING, not cosmetic: expected
// (config.ResolveExpectedExporters) holds only the tenants that declare at
// least one entry the exporter reads. A series for a tenant that declared
// nothing would put a left-hand series into the anti-join for a tenant that
// has no matching exporter at all → a permanent false-positive critical. So
// liveness coverage is OPT-IN via declaring; a tenant that scrapes exporters
// without declaring is surfaced by TenantExporterUndeclared instead. A value
// the exporter does not read (an unknown kind, a repeat, a kind written both
// with and without a cluster, not a list) declares NOTHING — it is the key
// verdict's error, never a half-served expectation — and a read value names
// each entry once, so no series is emitted twice.
//
// Deliberately a SEPARATE metric — the kind is NOT a label of
// tenant_metadata_info: that is a load-bearing 1-series-per-tenant info
// metric every rule-pack alert's metadata annotations query (it was
// joined into alerts before), so widening its label set is forbidden.
func (c *Collector) collectTenantExpectedExporter(ch chan<- prometheus.Metric, expected []config.ExpectedExporters) {
	// One family, two label sets (the collector is unchecked, Describe sends
	// nothing): the HELP is the same text in both, as a family's must be.
	const help = "Liveness expectation (always 1) for each entry a tenant declares in _expected_exporters: " +
		"{tenant, pack} for an exporter kind written alone (an exporter of that kind answering in any cluster is enough), " +
		"{tenant, pack, expected_cluster} for kind@cluster (one must answer in that cluster). " +
		"LHS of the TenantExporterAbsent anti-join: it fires for each declared (tenant, pack) no live exporter of that kind reports for. " +
		"One series per entry; a tenant that declares nothing has none."
	// The label set is the entry's: built here, so the reference page's
	// generator (reference_doc_test.go) reads the family as one whose labels
	// are decided at scrape time and points at this HELP.
	desc := func(labels []string) *prometheus.Desc {
		return prometheus.NewDesc("tenant_expected_exporter", help, labels, nil)
	}
	anyClusterDesc := desc([]string{"tenant", "pack"})
	perClusterDesc := desc([]string{"tenant", "pack", "expected_cluster"})
	for _, e := range expected {
		// Opt-in: only declared kinds are expected to have a live exporter.
		for _, entry := range e.Entries {
			desc, values := anyClusterDesc, []string{e.Tenant, entry.Kind}
			if entry.Cluster != "" {
				desc, values = perClusterDesc, append(values, entry.Cluster)
			}
			m, err := prometheus.NewConstMetric(desc, prometheus.GaugeValue, 1.0, values...)
			if err != nil {
				c.logf("WARN: failed to create tenant_expected_exporter metric for tenant=%s pack=%s: %v", e.Tenant, entry.Kind, err)
				continue
			}
			ch <- m
		}
	}
}
