//config:layer value

package config

// custom_alert_compile.go — the custom-alert rule compiler (ADR-105 §3,
// #741; ADR-105 §11 slo_burn_rate; #3229 step 2).
//
// It compiles the entries the exporter judged (CustomAlertEntries) into ONE
// vectorised rule set per shape (recipe_id), structured like the version-aware
// pilot rule pack:
//
//	recording  custom:threshold:{id}   normalise the threshold side (version→default)
//	recording  custom:metric:{id}      the recipe's metric side (not for absence / ==)
//	recording  custom:present:{id}     absence: the clusters with a sample in the window
//	recording  custom:{id}:{sev}:core  per-severity on(tenant) threshold join + maint suppress
//	alert      Custom_{id}             metadata annotations, bilingual, {{ $labels.name }} title
//
// Invariants:
//   - vectorised on(tenant) — no per-tenant fan-out (O(M))
//   - per cluster (ADR-401 "one tenant in several clusters"): every metric-side
//     aggregation keeps `da_cluster` (clusterLabel) and every pairing of two
//     metric-side operands matches on it, so two clusters of one tenant are
//     neither merged nor paired with each other. Thresholds and maintenance
//     are one per tenant and stay joined on(tenant) group_left.
//     Series without the label (a single Prometheus) group exactly as before.
//     The one exception is absence, which is tenant-wide and says so
//     (absenceTenantWide).
//   - the threshold join is a plain on(tenant) against the version="default"
//     row (thresholdRow): a custom threshold never carries a version (none is
//     set at resolve time and `version` is a reserved label), so every
//     metric-side version, absent or not, falls back to that one row
//   - aggregation uses an explicit by(tenant[,version], da_cluster) keep-list (never bare sum())
//   - `name` rides group_left(name, mode) so on-call sees the tenant's title
//   - the alertname is the static shape slug; humans read the `name` label
//   - ratio and gauge_ratio guard division by zero with `(denominator > 0)` → empty vector, no +Inf
//   - absence self-scopes off custom:threshold:{id} (only declaring tenants have it)
//   - every metric-side record keeps only the tenants that declared the shape
//     (declaredOnly), so the recorded series grow with the declarations, not
//     with every tenant that happens to emit the metric; custom:present is the
//     exception (absenceKind.metricSide says why)
//
// Which entries exist, whether each is served, its recipe_id and severities
// are the exporter's (CustomAlertEntries); this file only emits rule text.

import (
	"bytes"
	"encoding/json"
	"fmt"
	"reflect"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// forecastMinSamples is the forecast cold-start data-sufficiency gate: a fresh
// base series with too few samples in the lookback yields wild slopes, so
// predict_linear is gated until at least this many exist (ADR-105 §Forecast).
const forecastMinSamples = 3

// CustomAlertSemantics is the meaning level of the rules this compiler emits
// for a recipe_id. A recipe_id names a shape, not the rules compiled from it:
// when a compiler change makes the same recipe_id fire on different series
// or at different times, a pack compiled by an older da-tools keeps
// the old meaning with nothing in it to say so. The pack's header records
// this level (compile_custom_alerts.py), and a pack below it is named stale
// by `compile_custom_alerts.py --check`.
//
// Bump it with such a change, and record the new level's fingerprint in
// customAlertSemanticsFingerprints (custom_alert_semantics_test.go), which
// turns red on any change to the compiled rules until that is decided.
//
// Level 2: `<` / `<=` thresholds aggregate a group's instances with
// `min` and raw-mode forecasts predict each instance before aggregating, so
// the same recipe_id now fires when any one instance crosses the line, where
// level 1 aggregated with `max` whatever the op (all instances had to be
// below for `<` / `<=`).
//
// Level 3: every compiled alert carries `alert_source: tenant`. The
// same recipe_id fires on the same series at the same times, but its alerts
// are a different set of labels — a new Alertmanager identity, and the one
// an `alert_source="tenant"` matcher selects. A level-2 pack's alerts are
// missed by that matcher, so a pack below this level is named stale.
//
// Level 4: the metric side records only the tenants that declare the shape
// (declaredOnly). A declared tenant's threshold, rate, ratio and slo_burn_rate
// alerts fire as before, but a forecast reads a base that holds only what was
// recorded while the tenant declared it: a tenant newly declaring a forecast
// shape another tenant already uses starts with no base history and waits on
// the cold-start gate, where at level 3 the base already held its samples.
//
// Level 5: custom_recipe_info records the severity of each compiled rule. The
// alerts fire as before, but the platform pack's CustomAlertRulesNotLoaded
// matches on that severity: a level-4 pack reads as not loaded, every shape of
// it, so a pack below this level is named stale.
//
// Level 6: a tenant's rows with and without a version are merged by an
// aggregation (byVersion). At level 5, one tenant serving a metric both without a
// version and with version="default" made Prometheus fail that shape's rule for
// every tenant, so a pack below this level is named stale. Any other series
// fires as before.
//
// Level 7: a namespace-keyed metric's tenant is the one conf.d declares for
// the namespace (tenantNamespaceRecord). At level 6 it was the namespace's
// name, so a tenant with another id than its namespace got no alert, and a
// tenant named like another tenant's namespace got that tenant's.
const CustomAlertSemantics = 7

// orderedMap is a JSON object that keeps its key order, so the rule pack
// compile_custom_alerts.py serialises from it is byte-stable (record/alert, expr, for,
// labels, annotations — the order the pack has always had).
type orderedMap []orderedKV

type orderedKV struct {
	Key   string
	Value any
}

// MarshalJSON writes the object in insertion order, without HTML escaping
// (`>` stays `>` in an expr).
func (m orderedMap) MarshalJSON() ([]byte, error) {
	var buf bytes.Buffer
	buf.WriteByte('{')
	for i, kv := range m {
		if i > 0 {
			buf.WriteByte(',')
		}
		k, err := marshalNoEscape(kv.Key)
		if err != nil {
			return nil, err
		}
		v, err := marshalNoEscape(kv.Value)
		if err != nil {
			return nil, err
		}
		buf.Write(k)
		buf.WriteByte(':')
		buf.Write(v)
	}
	buf.WriteByte('}')
	return buf.Bytes(), nil
}

func marshalNoEscape(v any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimRight(buf.Bytes(), "\n"), nil
}

// get returns the value at key (nil when absent).
func (m orderedMap) get(key string) any {
	for _, kv := range m {
		if kv.Key == key {
			return kv.Value
		}
	}
	return nil
}

// TenantCustomAlerts is one tenant's entries, as CustomAlertEntries returns them.
type TenantCustomAlerts struct {
	Tenant  string
	Entries []CustomAlertEntry
}

// CustomAlertPack is the compiled rule pack: Groups in pack order, and the
// shape count. Groups marshals to the pack's `groups:` list. Declarations is
// {recorded name: comment text} — the comment the serialiser writes directly
// above that rule (a rule file has no field for it): today only the
// `da_cluster: tenant-wide …` declaration of an absence core
// (absenceTenantWide), read by scripts/tools/lint/check_cluster_identity.py.
type CustomAlertPack struct {
	Groups       []orderedMap
	Shapes       int
	Declarations map[string]string
}

// compiledStatuses: the entries a rule is compiled for — served, and switched
// off (a rule ready for when the tenant switches it back on).
var compiledStatuses = map[string]bool{CustomAlertServed: true, CustomAlertDisabled: true}

// CompileCustomAlertPack compiles the entries the exporter serves or has
// switched off into one rule set per recipe_id, sorted by recipe_id. A
// recipe_id two unequal shapes share (a residual hash collision) is an error:
// one rule would carry one shape's selectors for both.
func CompileCustomAlertPack(tenants []TenantCustomAlerts) (CustomAlertPack, error) {
	shapes := map[string]customAlertShape{}
	severities := map[string]map[string]bool{}
	for _, t := range tenants {
		for _, e := range t.Entries {
			if !compiledStatuses[e.Status] {
				continue
			}
			sh, err := recipeShape(e.Spec)
			if err != nil {
				// The exporter served or accepted it, so its shape validated
				// there; failing here is an internal inconsistency.
				return CustomAlertPack{}, fmt.Errorf("tenant=%s: _custom_alerts[%d] (%q): %w",
					t.Tenant, e.Index, e.Spec.Name, err)
			}
			if prev, ok := shapes[e.RecipeID]; ok && !reflect.DeepEqual(prev, sh) {
				return CustomAlertPack{}, fmt.Errorf("tenant=%s: _custom_alerts[%d] (%q): recipe_id %q "+
					"collides between two distinct shapes (residual hash collision — please report)",
					t.Tenant, e.Index, e.Spec.Name, e.RecipeID)
			}
			shapes[e.RecipeID] = sh
			if severities[e.RecipeID] == nil {
				severities[e.RecipeID] = map[string]bool{}
			}
			for _, s := range e.Severities {
				severities[e.RecipeID][s] = true
			}
		}
	}
	ids := make([]string, 0, len(shapes))
	for id := range shapes {
		ids = append(ids, id)
	}
	sort.Strings(ids)

	var recording, alerts, info []any
	declarations := map[string]string{}
	for _, id := range ids {
		sevs := make([]string, 0, len(severities[id]))
		for s := range severities[id] {
			sevs = append(sevs, s)
		}
		sort.Strings(sevs)
		rec, alr := emitShape(id, shapes[id], sevs)
		if d := mustKindOf(shapes[id].Recipe).coreDeclaration(); d != "" {
			for _, sev := range sevs {
				declarations[coreName(id, sev)] = d
			}
		}
		recording = append(recording, rec...)
		alerts = append(alerts, alr...)
		// ADR-105 §8: a static info series per shape and severity a rule was
		// compiled for. CustomAlertRulesNotLoaded (rule-pack-platform.yaml)
		// matches it against the exporter's user_threshold on (recipe_id,
		// severity): a shape's rules are emitted per severity, so a severity
		// added to a compiled shape has no rule until the pack is recompiled.
		// SRE also joins it to recipe usage for a retirement's progress.
		for _, sev := range sevs {
			info = append(info, orderedMap{
				{"record", "custom_recipe_info"},
				{"expr", "vector(1)"},
				{"labels", orderedMap{
					{"recipe_id", id},
					{"severity", sev},
					{"recipe", shapes[id].Recipe},
					{"status", RecipeStatus(shapes[id].Recipe)},
				}},
			})
		}
	}

	var groups []orderedMap
	if readsTenantNamespaces(recording) {
		// First in the group: Prometheus evaluates a group's rules in order,
		// so the reads below join this evaluation's set.
		recording = append([]any{record(tenantNamespaceRecord, tenantNamespaceExpr)}, recording...)
	}
	if len(recording) > 0 {
		groups = append(groups, orderedMap{{"name", "custom-alerts-normalization"}, {"interval", "15s"}, {"rules", recording}})
	}
	if len(info) > 0 {
		// Static metadata on a slow interval, out of the 15s normalize cadence.
		groups = append(groups, orderedMap{{"name", "custom-alerts-info"}, {"interval", "1m"}, {"rules", info}})
	}
	if len(alerts) > 0 {
		// The single global silent sentinel, ahead of the shape alerts.
		groups = append(groups, orderedMap{{"name", "custom-alerts"}, {"rules", append([]any{silentSentinel()}, alerts...)}})
	}
	if err := assertTemplateSafe(groups); err != nil {
		return CustomAlertPack{}, err
	}
	return CustomAlertPack{Groups: groups, Shapes: len(ids), Declarations: declarations}, nil
}

// silentSentinel is the SINGLE global (tenant-agnostic) silent-mode sentinel
// (#741): it fires once per (tenant, name) whose recipe declares
// mode=silent, straight from the exporter's user_threshold series, so it is
// injected once regardless of shape count. Alertmanager uses it as an inhibit
// SOURCE (equal:[tenant,name]) to suppress that recipe's notification while
// Prometheus keeps evaluating it (ADR-103 sentinel+inhibit). It carries the
// static component="sentinel" routing discriminator so the platform's
// sentinel-sinkhole route swallows it instead of notifying humans.
func silentSentinel() orderedMap {
	return orderedMap{
		{"alert", "CustomRecipeSilent"},
		{"expr", `max by(tenant, name) (user_threshold{component="custom", mode="silent"})`},
		{"labels", orderedMap{
			{"severity", "none"},
			{"maintenance", maintenancePage},
			{"alert_source", alertSourceTenant},
			{"component", "sentinel"},
			{"tenant", "{{ $labels.tenant }}"},
			{"name", "{{ $labels.name }}"},
		}},
		{"annotations", orderedMap{
			{"summary", "Custom recipe [{{ $labels.name }}] is silent for {{ $labels.tenant }}"},
			{"summary_zh", "{{ $labels.tenant }} 的自訂告警 [{{ $labels.name }}] 處於靜默模式"},
			{"description", "The recipe is still evaluated and visible as an ALERTS " +
				"series (dashboard-only); its notifications are suppressed " +
				"via inhibit, not deleted."},
			{"description_zh", "此自訂告警仍會評估並可於監控面板（ALERTS series）查看，" +
				"通知經 inhibit 抑制而非刪除。"},
			// Every alert that declares a tenant label and is
			// not a platform alert shows its tenant's metadata, the sentinel
			// too; generate_rulepack_derived.py checks it.
			{"runbook_url", metadataAnnotation("runbook_url")},
			{"owner", metadataAnnotation("owner")},
			{"tier", metadataAnnotation("tier")},
		}},
	}
}

// allowedTemplateAction: the platform-authored template actions the compiler
// itself writes into labels/annotations — `{{ $value | printf "%.Nf" }}` and
// `{{ $labels.X }}`, plus the exact metadata templates (metadataAnnotation,
// stripped first in assertTemplateSafe). Anything else means tenant data
// became Go-template code.
var allowedTemplateAction = regexp.MustCompile(
	`\{\{\s*(?:\$value\s*\|\s*printf\s+"%\.[0-9]+f"|\$labels\.[a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}`)

// assertTemplateSafe is the emit-time invariant (template-injection defence in
// depth): no generated label/annotation carries a template action or backtick
// beyond the platform allowlist, whichever field would have carried it. selectorItems
// rejects the known selector-value vector; this catches any future field.
func assertTemplateSafe(groups []orderedMap) error {
	for _, g := range groups {
		rules, _ := g.get("rules").([]any)
		for _, r := range rules {
			rule := r.(orderedMap)
			for _, section := range []string{"labels", "annotations"} {
				fields, _ := rule.get(section).(orderedMap)
				for _, kv := range fields {
					val := fmt.Sprint(kv.Value)
					residual := val
					for _, l := range metadataLabels {
						residual = strings.ReplaceAll(residual, metadataAnnotation(l), "")
					}
					residual = allowedTemplateAction.ReplaceAllString(residual, "")
					if strings.Contains(residual, "{{") || strings.Contains(residual, "}}") || strings.Contains(residual, "`") {
						ident := rule.get("alert")
						if ident == nil {
							ident = rule.get("record")
						}
						return fmt.Errorf("emit-time invariant violation: %q in %q contains a "+
							"non-platform Go-template action or backtick — tenant-controlled data "+
							"must never become template code (template injection). Value: %q", kv.Key, ident, val)
					}
				}
			}
		}
	}
	return nil
}

// normVersion normalises an empty/absent version → "default" (the
// version-aware idiom), for an expression whose series cannot differ in
// version alone: one that aggregates version away, or reads the
// threshold-exporter. Any other goes through byVersion.
func normVersion(expr string) string {
	return `label_replace(` + expr + `, "version", "default", "version", "^$")`
}

// servedVersion holds, inside byVersion only, the version a row came with. A
// `__` name is Prometheus' own, so no group_by dimension takes it, and the
// aggregation around it drops it again.
const servedVersion = "__version"

// byVersion is `agg by(labels) (inner)` with an absent version read as
// "default"; labels holds version. A tenant's exporter may serve one series
// without a version and one with version="default": normVersion over both
// yields two equal label sets, and Prometheus then fails the rule for EVERY
// tenant. So the rows are aggregated as served, told apart by servedVersion
// while the absent version is filled in, and aggregated once more: agg is
// max, min or sum, so neither side is lost.
func byVersion(agg, labels, inner string) string {
	by := agg + " by(" + labels + ") ("
	return by + "\n" + normVersion(`label_replace(`+by+inner+`), "`+servedVersion+`", "$1", "version", "(.*)")`) + "\n)"
}

// clusterLabel is the platform's cluster identity (ADR-401 "one tenant in
// several clusters"): the external label of the Prometheus a series came
// through, present only where two clusters' series meet.
const clusterLabel = "da_cluster"

// gbSuffix is ", da_cluster, l1, l2": the cluster identity and the bounded
// group_by dimensions, appended inside a by() label list so the metric-side
// aggregation is per cluster and keeps each dimension (per-PVC disk fill: fire
// if ANY PVC crosses; ADR-105 §10). The threshold record and the
// on()/group_left join keys are unchanged: the thresholds are one per tenant,
// and the cluster and the extra dimensions ride the many side of the join to
// the alert label.
func gbSuffix(gb []string) string {
	var b strings.Builder
	b.WriteString(", " + clusterLabel)
	for _, g := range gb {
		b.WriteString(", " + g)
	}
	return b.String()
}

// absenceTenantWide is the declaration an absence core carries in the pack
// (CustomAlertPack.Declarations): "the metric is missing" is asked of all the
// tenant's clusters together — a tenant declares no clusters to expect it in,
// so present in at least one cluster counts as present (ADR-401 §Contract item 6).
// The text is the form scripts/tools/lint/check_cluster_identity.py reads
// (`# da_cluster: tenant-wide <kind> (<labels>) — <why>`), naming the one
// grouping of the core that drops the cluster.
const absenceTenantWide = "da_cluster: tenant-wide by-drops-cluster (tenant) — " +
	"an absence recipe declares no clusters to expect the metric in, so present in " +
	"at least one of the tenant's clusters counts as present (ADR-401 §Contract item 6)"

// coreName is the per-severity core record of a shape.
func coreName(id, sev string) string {
	return "custom:" + id + ":" + sev + ":core"
}

// escapeSelectorValue escapes a selector value for a PromQL double-quoted
// string: backslash first, then the double quote, then newlines, so a value
// can never break out of the literal.
func escapeSelectorValue(v string) string {
	v = strings.ReplaceAll(v, `\`, `\\`)
	v = strings.ReplaceAll(v, `"`, `\"`)
	return strings.ReplaceAll(v, "\n", `\n`)
}

// selector is the `{k="v", k2=~"v2"}` PromQL selector ("" without selectors).
func (sh customAlertShape) selector() string {
	if len(sh.Items) == 0 {
		return ""
	}
	parts := make([]string, len(sh.Items))
	for i, it := range sh.Items {
		parts[i] = it.key + it.op + `"` + escapeSelectorValue(it.value) + `"`
	}
	return "{" + strings.Join(parts, ", ") + "}"
}

// namespaceKeyed reports whether metric is one the platform scrapes itself
// (namespaceKeyedPrefixes, generated from the threshold registry):
// cAdvisor, the kubelet's volume stats, kube-state-metrics. No scrape writes
// `tenant` on their series; they name the tenant only as `namespace`.
func namespaceKeyed(metric string) bool {
	for _, p := range namespaceKeyedPrefixes {
		if strings.HasPrefix(metric, p) {
			return true
		}
	}
	return false
}

// withMatcher is sel with one more matcher.
func withMatcher(sel, m string) string {
	if sel == "" {
		return "{" + m + "}"
	}
	return sel[:len(sel)-1] + ", " + m + "}"
}

// tenantRead is read(sel), the expression a recipe reads metric with, so that
// its series carry `tenant`. For a namespace-keyed metric the series
// without a `tenant` take their namespace's from tenantNamespaceRecord
// (ADR-402), and those that carry one keep it. A namespace the set does not
// hold is no tenant's: its series are dropped.
// The derived side is the left operand of `or`, so it wins where both sides
// yield the same labels: a series written with `tenant` until a scrape stopped
// writing it is stale from then on, and the series without it is the live one.
func tenantRead(metric, sel string, read func(sel string) string) string {
	if !namespaceKeyed(metric) {
		return read(sel)
	}
	return "(" + read(withMatcher(sel, `tenant=""`)) +
		" * on(namespace) group_left(tenant) " + tenantNamespaceRecord +
		" or " + read(withMatcher(sel, `tenant!=""`)) + ")"
}

// tenantNamespaceRecord is the pack's own (tenant, namespace) set, one row of
// value 1 per namespace. The kubernetes rule pack records the same set as
// `tenant:namespace_declared:info`; this pack does not read that one, because
// it is loaded without the kubernetes pack too. The names differ so that
// loading both writes no series twice.
const tenantNamespaceRecord = "custom:tenant_namespace:info"

// tenantNamespaceExpr is the kubernetes pack's expression, which documents
// each part of it (TestTenantNamespaceSetIsTheKubernetesPacks keeps the two
// equal).
const tenantNamespaceExpr = `topk by(namespace) (1,
  max by(tenant, namespace) (
    label_replace(
      da_tenant_namespace{tenant_namespace!=""}
      or on() last_over_time(da_tenant_namespace{tenant_namespace!=""}[5m]),
      "namespace", "$1", "tenant_namespace", "(.+)"
    )
    or on()
    label_replace(
      max by(tenant) (last_over_time(tenant_metadata_info[5m])),
      "namespace", "$1", "tenant", "(.+)"
    )
  )
)
`

// readsTenantNamespaces reports whether a rule of rules joins
// tenantNamespaceRecord.
func readsTenantNamespaces(rules []any) bool {
	for _, r := range rules {
		if expr, _ := r.(orderedMap).get("expr").(string); strings.Contains(expr, tenantNamespaceRecord) {
			return true
		}
	}
	return false
}

// gauge and overRange are the two reads a recipe makes of a metric.
func gauge(metric string) func(string) string {
	return func(sel string) string { return metric + sel }
}

func overRange(fn, metric, window string) func(string) string {
	return func(sel string) string { return fn + "(" + metric + sel + "[" + window + "])" }
}

// sumRatio is the tenant's ratio of sums, per group (g is gbSuffix): the
// numerator read num summed over the tenant's instances, over the denominator
// read den summed the same way. The `> 0` guard makes a zero (or negative)
// denominator an empty result, never +Inf or NaN. The two sides are matched
// on their by() labels, so their instances need not pair up. ratio and
// slo_burn_rate divide rates with it, forecast's ratio mode and gauge_ratio's
// tenant_total mode gauges.
func sumRatio(num, den, g string) string {
	return "sum by(tenant" + g + ") (" + num + ")\n" +
		"  /\n" +
		"(sum by(tenant" + g + ") (" + den + ") > 0)"
}

var singleUnitDuration = regexp.MustCompile(`^(\d+)(h|m|s)$`)

// durationSeconds converts a single-unit duration (`4h`, `30m`, `10s`) — the
// forecast horizon enum — to integer seconds.
func durationSeconds(d string) (int, error) {
	m := singleUnitDuration.FindStringSubmatch(d)
	if m == nil {
		return 0, fmt.Errorf("cannot convert duration %q to integer seconds", d)
	}
	n, err := strconv.Atoi(m[1])
	if err != nil {
		return 0, err
	}
	return n * map[string]int{"h": 3600, "m": 60, "s": 1}[m[2]], nil
}

// forecastLookbackSeconds is the lookback of a forecast with horizon hs
// seconds: max(lookback_factor·horizon, lookback_floor) from the recipe
// contract (whose load parses the floor). gen_recipe_contract.py writes the
// largest one, over the horizon enum, as the compiled pack's
// max_range_duration.
func forecastLookbackSeconds(hs int) int {
	floor, _ := durationSeconds(contract.Forecast.LookbackFloor)
	return max(contract.Forecast.LookbackFactor*hs, floor)
}

func record(name, expr string) orderedMap {
	return orderedMap{{"record", name}, {"expr", expr}}
}

// thresholdJoinKey is the key custom:threshold:{id} holds one row per: the
// exporter serves ONE row per (tenant, recipe_id, severity) (customSeriesID),
// so this key picks at most one series of a consistent exporter. version is
// always "default" here (normVersion), which is why the core rules join the
// record on(tenant) alone (thresholdRow).
const thresholdJoinKey = "tenant, version, severity"

// thresholdRow is the per-(tenant, severity) threshold every core rule joins
// on(tenant) group_left. The version="default" matcher selects the one row a
// custom threshold has (no version is ever set for one); it also keeps the
// right-hand side one row per tenant should a versioned row ever appear, so
// the join cannot turn into a many-to-many failure for the whole shape.
func thresholdRow(id, sev string) string {
	return `custom:threshold:` + id + `{version="default", severity="` + sev + `"}`
}

// thresholdRecord is the per-tenant threshold the core rules join with
// group_left(name, mode). `max by(…, name, mode)` collapses replicas serving
// the same row. A join key is emitted ONLY while every replica agrees on its
// (name, mode): `and on(key) (count by(key) (…) == 1)` drops the key while
// the replicas briefly serve two rows during a config reload — a
// tenant changing one custom alert's mode or name. Without the guard that
// tenant has two series on the joined side and the shape's rule fails
// ("many-to-many matching not allowed") for EVERY tenant, the #3112 failure
// reached through the replicas. No tie-break (topk) on purpose: name and mode
// are the alert's identity, and a tie-break picks differently per evaluation
// on VictoriaMetrics; dropping the key behaves the same on both engines — that
// one alert of that one tenant pauses for the reload window, nothing else
// changes.
func thresholdRecord(id, metric string) orderedMap {
	rows := `max by(` + thresholdJoinKey + `, name, mode) (` + declaredRows(id, metric) + `)`
	inner := rows + ` and on(` + thresholdJoinKey + `) (count by(` + thresholdJoinKey + `) (` + rows + `) == 1)`
	return record("custom:threshold:"+id, normVersion(inner))
}

// declaredRows selects the user_threshold rows the exporter serves for shape
// id: one per (tenant, severity) that declared it, served or silent. A
// switched-off declaration (`threshold: disable`) serves none.
func declaredRows(id, metric string) string {
	return `user_threshold{component="custom", metric="` + metric + `", recipe_id="` + id + `"}`
}

// sideRecord is one metric-side record as a kind builds it (recipeKind.metricSide):
// its name and expression, unfiltered, and history — the range another record
// of the shape reads it over ("" when it is only read at the evaluation
// instant), so declaredOnly keeps it recorded through that range.
//
// everyTenant: recorded for every tenant that has the metric, not only the
// declaring ones (absence says why).
type sideRecord struct {
	name, expr, history string
	everyTenant         bool
}

// declaredOnly is expr kept to the tenants that declared shape id. The core
// joins the metric side on(tenant) with custom:threshold:{id}, which only a
// declaring tenant has a row of, so a metric-side series of any other tenant
// is recorded and never read; filtering here makes the recorded series grow
// with the declarations instead of with every tenant emitting the metric.
//
// The set is the raw user_threshold rows (declaredRows), not
// custom:threshold:{id}: the replica-disagreement guard of thresholdRecord
// may drop a key for a reload window, and the core is dropped then anyway,
// but a history the forecast reads over its lookback would get a hole. The
// match is on(tenant) alone: the rows are one per tenant (no `da_cluster`),
// the metric side is one per (tenant, da_cluster), and `and` keeps the left
// side's labels, so every cluster of a declaring tenant stays as it was.
//
// For a record read only at the instant, the core holds exactly when it held
// unfiltered: it needs the tenant's threshold row now, and with a row the
// filter keeps the series. A record read over a range (history) keeps the
// tenants seen declaring within the last `history`, so a gap in the rows
// shorter than that — an exporter restart, a declaration switched off and
// back on — leaves the history unbroken. The forecast base passes the
// contract's lookback floor, not its lookback: the set is the raw
// user_threshold rows, scraped far more often than the base is recorded, and
// reading them over a lookback of up to two days at every evaluation would
// cost more than the predict_linear it guards. The base goes on being
// recorded for up to the floor after the last row, then stops for the rest
// of the gap. Prometheus does not drop the samples recorded before it: on
// return, those still inside the lookback count toward the cold-start gate
// and predict_linear fits across the hole, so the alert can resume at once
// on fewer points. The gate holds it quiet only while the lookback holds no
// more than forecastMinSamples of them: a newly declared shape, or a gap
// that outlasted the floor and the lookback together.
func declaredOnly(expr, id, metric, history string) string {
	set := declaredRows(id, metric)
	if history != "" {
		set = "count_over_time(" + set + "[" + history + "])"
	}
	// expr is kept verbatim (not re-indented): the record reads as the
	// unfiltered expression and the one filter after it.
	return "(\n" + expr + "\n)\nand on(tenant)\n  " + set
}

// instanceAgg is the aggregation over a group's instances that realises the
// shape's declared instance semantics (recipe_contract.json
// `instances`). per_instance_any: under one threshold, `max > t` holds iff
// some instance is > t and `min < t` iff some instance is < t, so `>`/`>=`
// take max and `<`/`<=` take min (`==` never gets here: eqCoreRecord compares
// each raw series first). tenant_total: the tenant's sum. Only the recipe
// modes whose metric side is one aggregation of per-instance series call it;
// the contract load refuses per_instance_any for the others
// (recipeKind.instances).
func instanceAgg(sh customAlertShape) string {
	switch sem := instanceSemantics(sh); sem {
	case instancePerInstanceAny:
		switch sh.Op {
		case ">", ">=":
			return "max"
		case "<", "<=":
			return "min"
		}
		panic(fmt.Sprintf("instanceAgg: %s op %q has no per-instance aggregation", sh.Recipe, sh.Op))
	case instanceTenantTotal:
		return "sum"
	default:
		panic(fmt.Sprintf("instanceAgg: %s declares unknown instance semantics %q", sh.Recipe, sem))
	}
}

// metricRecord is the one custom:metric:{id} record of a kind whose metric
// side it is (metricExprRecipe). A recipe without one fails loudly (as
// instanceAgg does), never as an empty expression Prometheus refuses.
func metricRecord(id string, sh customAlertShape, sel string) sideRecord {
	k, ok := recipeKinds[sh.Recipe].(metricExprRecipe)
	if !ok {
		panic(fmt.Sprintf("metricRecord: recipe %q has no metric side", sh.Recipe))
	}
	return sideRecord{name: "custom:metric:" + id, expr: k.metricExpr(sh, sel, gbSuffix(sh.GroupBy))}
}

// forecastInstanceBase prefixes the per-instance base record of a raw-mode
// per_instance_any forecast (forecastRecords).
const forecastInstanceBase = "custom:fcinst:"

// forecastRecords (ADR-105 §Forecast Recipe): a base record and
// custom:metric:{id}, predict_linear over the base plus a cold-start gate.
// The lookback is forecastLookbackSeconds, platform-derived (not
// tenant-settable), and every duration is integer seconds so `[lookback]` is
// never a bad duration.
//
// Ratio mode (tenant_total): custom:fcbase:{id} is the tenant's
// avail/capacity headroom, and the prediction is of that one series.
//
// Raw mode, per_instance_any: custom:fcinst:{id} is every instance's
// own series (no aggregation), each instance is predicted and cold-start
// gated on its own, and only then are the predictions aggregated (max for
// `>`/`>=`, min for `<`/`<=`: instanceAgg). Aggregating first and predicting
// the aggregate is not "any instance": min/max picks the instance whose
// CURRENT value is extreme, so a steady instance masks a falling (rising) one
// that is not yet the extreme, and a change of argmin/argmax puts a kink in
// the aggregate that predict_linear reads as a slope. The record has its own
// name, not custom:fcbase:{id}, so the history of the aggregate the previous
// compilers recorded under that name never shares a lookback window with the
// per-instance series: a recompiled pack starts from an empty history and the
// cold-start gate holds it until each instance has its own samples.
//
// Raw mode, tenant_total: custom:fcbase:{id} is the tenant's sum, predicted.
func forecastRecords(id string, sh customAlertShape, sel string) ([]sideRecord, error) {
	hs, err := durationSeconds(sh.Horizon)
	if err != nil {
		return nil, err
	}
	h, l := strconv.Itoa(hs), strconv.Itoa(forecastLookbackSeconds(hs))
	g := gbSuffix(sh.GroupBy)
	base := "custom:fcbase:" + id
	var baseInner, metric string
	if sh.Capacity != "" {
		// ratio mode: a headroom ratio (avail/capacity); >0 guard → no +Inf.
		baseInner = sumRatio(tenantRead(sh.Metric, sel, gauge(sh.Metric)), tenantRead(sh.Capacity, sel, gauge(sh.Capacity)), g)
		// clamp_min(…, 0): a negative headroom is meaningless and firing is
		// unchanged. `base < band`: "predicted low AND currently low" kills the
		// transient write-burst false positive; the tenant threshold is
		// bounded below the band at load so the band cannot neuter it.
		metric = normVersion("clamp_min(predict_linear(" + base + "[" + l + "s], " + h + "), 0)\n" +
			"  and\n" +
			base + " < " + strconv.FormatFloat(contract.Forecast.CurrentBand, 'f', -1, 64) + "\n" +
			"  and\n" +
			"count_over_time(" + base + "[" + l + "s]) > " + strconv.Itoa(forecastMinSamples))
	} else if instanceSemantics(sh) == instancePerInstanceAny {
		// raw mode: an arbitrary gauge — no [0,1] clamp, no band (TRK-327).
		// Predict each instance, then aggregate.
		base = forecastInstanceBase + id
		baseInner = tenantRead(sh.Metric, sel, gauge(sh.Metric))
		metric = byVersion(instanceAgg(sh), "tenant, version"+g, "\n"+
			"  predict_linear("+base+"["+l+"s], "+h+")\n"+
			"    and\n"+
			"  count_over_time("+base+"["+l+"s]) > "+strconv.Itoa(forecastMinSamples)+"\n")
	} else {
		baseInner = instanceAgg(sh) + " by(tenant, version" + g + ") (" + tenantRead(sh.Metric, sel, gauge(sh.Metric)) + ")"
		// The base keeps the version as served (filling it in there would
		// restart its history), so the predictions are what is merged.
		metric = byVersion(instanceAgg(sh), "tenant, version"+g, "\n"+
			"  predict_linear("+base+"["+l+"s], "+h+")\n"+
			"    and\n"+
			"  count_over_time("+base+"["+l+"s]) > "+strconv.Itoa(forecastMinSamples)+"\n")
	}
	return []sideRecord{
		{name: base, expr: baseInner, history: contract.Forecast.LookbackFloor},
		{name: "custom:metric:" + id, expr: metric},
	}, nil
}

// sloTier is the contract's (long window, short window, bad-event factor) for
// a severity (ADR-105 §11).
func sloTier(sev string) (long, short string, factor int, err error) {
	for _, t := range contract.SloBurnRate.Tiers {
		if t.Severity == sev {
			return t.Long, t.Short, t.MinEventsFactor, nil
		}
	}
	return "", "", 0, fmt.Errorf("slo_burn_rate has no tier for severity %q", sev)
}

// sloBurnRecords (ADR-105 §11): the SLI error ratio per burn window and the
// absolute bad-event count per short window, each per cluster (numerator and
// denominator alike, so a ratio is one cluster's own). No maintenance `unless`
// — measurement is never suppressed (guardrail #4), only the core is.
func sloBurnRecords(id string, sh customAlertShape, sel string) []sideRecord {
	var out []sideRecord
	g := gbSuffix(sh.GroupBy) // slo takes no group_by: the cluster alone
	var long, short []string
	for _, t := range contract.SloBurnRate.Tiers {
		long = append(long, t.Long)
		short = append(short, t.Short)
	}
	// Ratio windows per tier (long, short) in tier order; bad counts per short.
	var ratioWins []string
	for i := range contract.SloBurnRate.Tiers {
		ratioWins = append(ratioWins, long[i], short[i])
	}
	for _, w := range ratioWins {
		inner := sumRatio(tenantRead(sh.Metric, sel, overRange("rate", sh.Metric, w)),
			tenantRead(sh.Denominator, sel, overRange("rate", sh.Denominator, w)), g)
		out = append(out, sideRecord{name: "custom:metric:" + id + ":" + w, expr: normVersion(inner)})
	}
	for _, w := range short {
		out = append(out, sideRecord{name: "custom:bad:" + id + ":" + w,
			expr: normVersion("sum by(tenant" + g + ") (" + tenantRead(sh.Metric, sel, overRange("increase", sh.Metric, w)) + ")")})
	}
	return out
}

const maintenanceTail = "unless on(tenant)\n(user_state_filter{filter=\"maintenance\"} == 1)"

// The `maintenance` label every tenant alert carries: `mute` when the
// rule holds maintenanceTail (here: every compiled alert, through its :core
// record), `page` when it does not. A recurring window switches the
// same user_state_filter on, so it mutes exactly what a one-shot
// _state_maintenance does. scripts/tools/dx/generate_rulepack_derived.py
// checks the pairing for this pack and writes it for the hand-written ones.
const (
	maintenanceMute = "mute"
	maintenancePage = "page"
)

// alertSourceTenant is the routing discriminator every tenant alert carries:
// the platform pack's alerts carry `alert_source: platform`, every
// tenant pack's `alert_source: tenant`, so an operator selects either side
// with a positive matcher. generate_rulepack_derived.py writes it for the
// hand-written packs and checks it for this one.
const alertSourceTenant = "tenant"

// metadataQuery is the one query an annotation reads a tenant's metadata
// (runbook_url, owner, tier) with. Metadata is not joined into the alert any
// more: a join made it part of the alert's identity, and the
// threshold-exporter replicas briefly serve different metadata during a config
// reload, so the identity flipped and `for:` restarted. `topk(1, …)`: any one
// replica's copy is fine for display. Pinned to METADATA_QUERY in
// scripts/tools/lint/check_metadata_annotations.py by
// tests/lint/test_check_metadata_annotations.py — change both together.
const metadataQuery = "topk(1, tenant_metadata_info{tenant=%q})"

// metadataAnnotation is the canonical annotation template showing one
// metadata label of the alert's tenant ("" when the tenant has no metadata).
func metadataAnnotation(label string) string {
	return "{{ with query (printf `" + metadataQuery + "` $labels.tenant) }}" +
		"{{ with index . 0 }}{{ .Labels." + label + " }}{{ end }}{{ end }}"
}

// sloCoreRecord (ADR-105 §11): the multi-window AND — long and short ratio
// above the exporter-resolved threshold, and the bad-event floor (min_events ×
// the tier factor, a compile-time literal). Only the long-window gate carries
// group_left(name, mode); `and on(tenant, da_cluster)` keeps left-hand labels
// and pairs the three operands within ONE cluster — on(tenant) alone would let
// one cluster's long window fire with another cluster's short window.
func sloCoreRecord(id, sev string, minEvents int) (orderedMap, error) {
	long, short, factor, err := sloTier(sev)
	if err != nil {
		return nil, err
	}
	thr := thresholdRow(id, sev)
	gate := func(win string, carry bool) string {
		// Both gates are many-to-one: a tenant's clusters are several series
		// against its one threshold row, so the short gate needs group_left
		// too (bare: it carries no label over) — without it Prometheus
		// refuses the match as soon as a second cluster reports.
		gl := " group_left"
		if carry {
			gl = " group_left(name, mode)"
		}
		return "(\n" +
			"  custom:metric:" + id + ":" + win + "\n" +
			"  > on(tenant)" + gl + "\n" +
			"    " + thr + "\n" +
			")"
	}
	pair := "and on(tenant, " + clusterLabel + ")\n"
	expr := gate(long, true) + "\n" +
		pair +
		gate(short, false) + "\n" +
		pair +
		"(custom:bad:" + id + ":" + short + " > " + strconv.Itoa(minEvents*factor) + ")\n" +
		maintenanceTail
	return record(coreName(id, sev), expr), nil
}

// eqCoreRecord is the `==` any-match core (#810 + #819): equality has no
// meaningful aggregate (max masks a matching replica), so the RAW per-series
// metric is compared to the per-tenant threshold FIRST, then existence is
// aggregated — per cluster, so the alert says which cluster matched. The raw
// metric is inlined (no per-pod recording rule).
func eqCoreRecord(id, sev, metric, sel string) orderedMap {
	core := "(\n" + byVersion("max", "tenant, version, "+clusterLabel+", name, mode", "\n"+
		"    "+tenantRead(metric, sel, gauge(metric))+"\n"+
		"    == on(tenant) group_left(name, mode)\n"+
		"      "+thresholdRow(id, sev)+"\n  ") + "\n)"
	return record(coreName(id, sev), core+"\n"+maintenanceTail)
}

// valueCoreRecord is the core of a recipe that compares custom:metric:{id}
// with the threshold (valueCrossing); `==` compares the raw series
// (eqCoreRecord).
func valueCoreRecord(id string, sh customAlertShape, sev, sel string) orderedMap {
	if sh.Op == "==" {
		return eqCoreRecord(id, sev, sh.Metric, sel)
	}
	core := "(\n" +
		"  custom:metric:" + id + "\n" +
		"  " + sh.Op + " on(tenant) group_left(name, mode)\n" +
		"    " + thresholdRow(id, sev) + "\n" +
		")"
	return record(coreName(id, sev), core+"\n"+maintenanceTail)
}

// metadataLabels are the tenant_metadata_info labels an alert shows as
// annotations (never as labels).
var metadataLabels = []string{"runbook_url", "owner", "tier"}

func alertRule(id string, sh customAlertShape, k recipeKind, sev, sel string) orderedMap {
	expr := "custom:" + id + ":" + sev + ":core"
	sevEn, sevZh := "", ""
	if sev == "critical" {
		sevEn, sevZh = "CRITICAL ", "達臨界 "
	}
	descEn, descZh := k.alertText(sh)
	labels := orderedMap{
		{"severity", sev},
		{"maintenance", maintenanceMute},
		{"alert_source", alertSourceTenant},
		{"tenant", "{{ $labels.tenant }}"},
		{"recipe", sh.Recipe},
		{"component", "custom"},
		{"mode", "{{ $labels.mode }}"},
	}
	return orderedMap{
		{"alert", "Custom_" + id},
		{"expr", expr},
		{"for", sh.For},
		{"labels", append(labels, k.alertLabels()...)},
		{"annotations", orderedMap{
			{"summary", sevEn + "Custom alert [{{ $labels.name }}] for {{ $labels.tenant }}"},
			{"summary_zh", "{{ $labels.tenant }} 的自訂告警 [{{ $labels.name }}] " + sevZh + "觸發"},
			{"description", sh.Recipe + " on " + sh.Metric + sel + ": " + descEn},
			{"description_zh", sh.Metric + sel + " 的 " + sh.Recipe + ": " + descZh},
			{"runbook_url", metadataAnnotation("runbook_url")},
			{"owner", metadataAnnotation("owner")},
			{"tier", metadataAnnotation("tier")},
		}},
	}
}

// emitShape emits (recording rules, alert rules) for one shape: the
// threshold record, the recipe's metric side kept to the declaring tenants
// (declaredOnly; skipped for `==` unless the recipe builds it for every op), a
// core per severity, an alert per severity.
func emitShape(id string, sh customAlertShape, sevs []string) ([]any, []any) {
	k := mustKindOf(sh.Recipe)
	sel := sh.selector()
	recording := []any{thresholdRecord(id, sh.Metric)}
	if sh.Op != "==" || k.metricSideOnEveryOp() {
		ms, err := k.metricSide(id, sh, sel)
		if err != nil {
			panic(err) // forecast: the horizon enum is single-unit; a contract bug
		}
		for _, r := range ms {
			expr := r.expr
			if !r.everyTenant {
				expr = declaredOnly(expr, id, sh.Metric, r.history)
			}
			recording = append(recording, record(r.name, expr))
		}
	}
	for _, sev := range sevs {
		core, err := k.core(id, sh, sev, sel)
		if err != nil {
			panic(err) // slo: a served severity the contract has no tier for
		}
		recording = append(recording, core)
	}
	var alerts []any
	for _, sev := range sevs {
		alerts = append(alerts, alertRule(id, sh, k, sev, sel))
	}
	return recording, alerts
}
