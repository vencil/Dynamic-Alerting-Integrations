//config:layer value

package config

import (
	"fmt"
	"strconv"
	"strings"

	"github.com/prometheus/common/model"
)

// recipeKind is what the exporter does with one custom-alert recipe beyond
// what recipe_contract.json says about it: how its identity fields are
// validated and enter the shape slug and hash, which instance semantics its
// rules can implement, how its rows are resolved, and which rules it
// compiles to. recipeKinds holds one per recipe of the contract (the
// contract load refuses a recipe without one; TestRecipeKindsMatchContract
// pins the reverse), so a recipe's semantics are in one place, and a recipe
// the exporter does not know is an error everywhere, never an empty rule.
//
// Most kinds embed valueCrossing (a core comparing custom:metric:{id} with
// the threshold) and thresholdTail (rows from `threshold: value[:severity]`)
// and override only what they do differently.
type recipeKind interface {
	// shape validates spec's recipe-specific identity fields and sets them
	// on sh. recipeShape has set Recipe, Metric, Op and Items, and checked
	// the op; it sets For, GroupBy and the hash after.
	shape(spec CustomAlertSpec, sh *customAlertShape) error
	// identity is the recipe's identity fields after the op slot, in slug
	// order; each also names its slot of the canonical hash
	// (shapeHashSuffix).
	identity() []shapeField
	// comparesValue is false for a presence check: it has no op in its
	// shape, slug ("absent" in its place), hash or rules.
	comparesValue() bool
	// instances is the instance semantics the compiled rule can implement,
	// per mode (recipe_contract.json `instances` declares one of them):
	// a metric side that is one aggregation of per-instance series takes
	// either; a ratio of sums, a quantile over the summed histogram or a
	// presence count takes tenant_total only.
	instances() map[string][]string

	// resolve validates spec and builds its user_threshold rows.
	resolve(tenant string, spec CustomAlertSpec) ([]ResolvedThreshold, error)
	// switchedOn is a switched-off spec with a value in place of the
	// switched-off one (disabledProbe).
	switchedOn(spec CustomAlertSpec) (CustomAlertSpec, error)
	// objectiveText is the objective a served spec's user_slo_objective
	// gauge echoes; false for a recipe without one.
	objectiveText(spec CustomAlertSpec) (string, bool)

	// metricSideOnEveryOp: the compiler emits the metric side for every op,
	// `==` included; the other recipes skip it for `==` (eqCoreRecord
	// compares the raw series instead).
	metricSideOnEveryOp() bool
	// metricSide is the records the core reads besides the threshold
	// (custom:metric:{id} and what it is built from); nil for none. The
	// compiler keeps each to the tenants that declared the shape
	// (declaredOnly), so a kind returns them unfiltered.
	metricSide(id string, sh customAlertShape, sel string) ([]sideRecord, error)
	// core is the per-severity core record.
	core(id string, sh customAlertShape, sev, sel string) (orderedMap, error)
	// coreDeclaration is the declaration every core of the recipe carries
	// in the pack (CustomAlertPack.Declarations); "" for none.
	coreDeclaration() string
	// alertText is the alert description after "<recipe> on <metric><sel>: ",
	// in English and Chinese.
	alertText(sh customAlertShape) (en, zh string)
	// alertLabels are appended to every alert's standard labels.
	alertLabels() []orderedKV
}

// recipeKinds is the exporter's recipe per contract recipe name.
var recipeKinds = map[string]recipeKind{
	"threshold":     thresholdKind{},
	"rate":          rateKind{},
	"ratio":         ratioKind{},
	"absence":       absenceKind{},
	"p99_latency":   p99LatencyKind{},
	"forecast":      forecastKind{},
	"slo_burn_rate": sloBurnRateKind{},
	"gauge_ratio":   gaugeRatioKind{},
	"change":        changeKind{},
}

// hashSlot is a recipe-specific slot of the canonical hash form
// (shapeHashSuffix).
type hashSlot int

const (
	noHashSlot hashSlot = iota
	hashWindow
	hashQuantile
	hashHorizon
	hashDen
	hashSlots
)

// shapeField is one recipe-specific identity field of a shape: its slug part
// (prefix + value) and its slot in the canonical hash.
type shapeField struct {
	prefix string
	value  func(customAlertShape) string
	// optional: the slug carries it only when its value is not empty.
	optional bool
	hash     hashSlot
}

var (
	windowField    = shapeField{prefix: "w", value: func(sh customAlertShape) string { return sh.Window }, hash: hashWindow}
	quantileField  = shapeField{prefix: "q", value: func(sh customAlertShape) string { return sh.Quantile }, hash: hashQuantile}
	horizonField   = shapeField{prefix: "h", value: func(sh customAlertShape) string { return sh.Horizon }, hash: hashHorizon}
	denField       = shapeField{prefix: "den_", value: func(sh customAlertShape) string { return sh.Denominator }, hash: hashDen}
	capacityField  = shapeField{prefix: "den_", value: func(sh customAlertShape) string { return sh.Capacity }, optional: true, hash: hashDen}
	minEventsField = shapeField{prefix: "minev", value: func(sh customAlertShape) string { return strconv.Itoa(sh.MinEvents) }}
	// reduceField: only a non-instant reduce is in the slug (the instant
	// one is "" in the shape), so every recipe_id minted before reduce
	// existed stays byte-identical. No hash slot: the value is enum-bounded
	// and visible in the slug whenever it is set (shapeHashSuffix).
	reduceField = shapeField{prefix: "reduce_", value: func(sh customAlertShape) string { return sh.Reduce }, optional: true}
	// instancesSlugField: always in the slug, its default materialised, so
	// the two instance semantics of one metric pair are two recipe_ids and a
	// later change of the default cannot re-slug a rule. No hash slot: the
	// value is enum-bounded and visible in the slug (shapeHashSuffix).
	instancesSlugField = shapeField{prefix: "inst_", value: func(sh customAlertShape) string { return sh.Instances }}
	// measureField: change's measure, always in the slug (its default
	// materialised) with no prefix — the value is the word. No hash slot:
	// enum-bounded and visible in the slug.
	measureField = shapeField{value: func(sh customAlertShape) string { return sh.Measure }}
	// minBaseField: change's min_base, in the slug only when set (its `.`
	// sanitised to `_`; the spelling has no other `_`, so the slug stays
	// one-to-one). No hash slot: charset-bounded and visible in the slug.
	minBaseField = shapeField{prefix: "minb", value: func(sh customAlertShape) string { return sh.MinBase }, optional: true}
)

// reduceInstant is the reduce that reads the instant value (the contract
// default, what a threshold compiled to before reduce existed);
// reduceOverTime are the others, each read as <reduce>_over_time over the
// window. The contract load refuses a reduce outside the two.
const reduceInstant = "last"

var reduceOverTime = map[string]bool{"avg": true, "max": true, "min": true}

const reduceOverTimeNames = "avg/max/min"

// thresholdTail: rows from the `threshold: value[:severity]` tail, one per
// declaration.
type thresholdTail struct{}

func (thresholdTail) resolve(tenant string, spec CustomAlertSpec) ([]ResolvedThreshold, error) {
	return resolveThresholdRows(tenant, spec, nil)
}

// switchedOn: the threshold's value half (its severity kept) — a value
// every recipe accepts (inside the forecast ratio band); it enters no
// recipe_id.
func (thresholdTail) switchedOn(spec CustomAlertSpec) (CustomAlertSpec, error) {
	_, severity, err := parseCustomAlertThreshold(spec.Threshold)
	if err != nil {
		return spec, err
	}
	spec.Threshold = strconv.FormatFloat(forecastCurrentBand/2, 'f', -1, 64) + ":" + severity
	return spec, nil
}

func (thresholdTail) objectiveText(CustomAlertSpec) (string, bool) { return "", false }

// valueCrossing: a recipe whose core compares custom:metric:{id} with the
// threshold (valueCoreRecord).
type valueCrossing struct{}

func (valueCrossing) comparesValue() bool       { return true }
func (valueCrossing) metricSideOnEveryOp() bool { return false }
func (valueCrossing) coreDeclaration() string   { return "" }
func (valueCrossing) alertLabels() []orderedKV  { return nil }

func (valueCrossing) core(id string, sh customAlertShape, sev, sel string) (orderedMap, error) {
	return valueCoreRecord(id, sh, sev, sel), nil
}

func (valueCrossing) alertText(sh customAlertShape) (en, zh string) {
	if sh.Op == "==" {
		return `value {{ $value | printf "%.0f" }} matched the configured code`,
			`值 {{ $value | printf "%.0f" }} 等於設定代碼`
	}
	return `value {{ $value | printf "%.2f" }} crossed the configured threshold`,
		`值 {{ $value | printf "%.2f" }} 已越過設定閾值`
}

// oneMetricRecord: the metric side is the one custom:metric:{id} record
// metricRecord builds from the kind's metricExpr.
type oneMetricRecord struct{}

func (oneMetricRecord) metricSide(id string, sh customAlertShape, sel string) ([]sideRecord, error) {
	return []sideRecord{metricRecord(id, sh, sel)}, nil
}

// metricExprRecipe is a kind whose metric side is one custom:metric:{id}
// record: metricExpr is its expression, every series with a version
// (perVersion where it groups by version, else normVersion); g the by()
// suffix (gbSuffix).
type metricExprRecipe interface {
	metricExpr(sh customAlertShape, sel, g string) string
}

// windowed: the recipe's one identity field is its window.
type windowed struct{}

func (windowed) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	sh.Window = spec.Window
	return nil
}

func (windowed) identity() []shapeField { return []shapeField{windowField} }

// eitherInstance: the metric side is one aggregation of per-instance
// series, so it takes either semantics.
type eitherInstance struct{}

func (eitherInstance) instances() map[string][]string {
	return map[string][]string{"default": {instancePerInstanceAny, instanceTenantTotal}}
}

// tenantTotalOnly: the metric side cannot be judged per instance.
type tenantTotalOnly struct{}

func (tenantTotalOnly) instances() map[string][]string {
	return map[string][]string{"default": {instanceTenantTotal}}
}

type thresholdKind struct {
	eitherInstance
	thresholdTail
	valueCrossing
	oneMetricRecord
}

// shape: the window, and the reduce with the instant one written as "" —
// an authored `reduce: last` is the same rule as none, so it must not fork
// a second recipe_id. `==` takes the instant read only: it compares each raw
// series with the code (eqCoreRecord), and an average compared for equality
// is float-fragile.
func (thresholdKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	sh.Window = spec.Window
	r := spec.Reduce
	if r == "" || r == reduceInstant {
		return nil
	}
	if !customAlertReduceValid[r] {
		return fmt.Errorf("reduce %q must be one of %s", r, oneOf(contract.Reduce.Enum))
	}
	if sh.Op == "==" {
		return fmt.Errorf("reduce %q is not supported for op \"==\": an exact code match compares the raw value "+
			"(reduce %s); a value reduced over the window compared for equality is float-fragile", r, reduceInstant)
	}
	sh.Reduce = r
	return nil
}

func (thresholdKind) identity() []shapeField { return []shapeField{windowField, reduceField} }

// metricExpr: each series is read instantly, or reduced over the window
// (reduce avg/max/min), before the instance aggregation.
func (thresholdKind) metricExpr(sh customAlertShape, sel, g string) string {
	read := gauge(sh.Metric)
	if sh.Reduce != "" {
		read = overRange(sh.Reduce+"_over_time", sh.Metric, sh.Window)
	}
	return perVersion(sel, func(sel string) string {
		return instanceAgg(sh) + " by(tenant, version" + g + ") (" + tenantRead(sh.Metric, sel, read) + ")"
	})
}

type rateKind struct {
	windowed
	eitherInstance
	thresholdTail
	valueCrossing
	oneMetricRecord
}

func (rateKind) metricExpr(sh customAlertShape, sel, g string) string {
	return perVersion(sel, func(sel string) string {
		return instanceAgg(sh) + " by(tenant, version" + g + ") (" + tenantRead(sh.Metric, sel, overRange("rate", sh.Metric, sh.Window)) + ")"
	})
}

type ratioKind struct {
	tenantTotalOnly
	thresholdTail
	valueCrossing
	oneMetricRecord
}

func (ratioKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	sh.Window = spec.Window
	if err := validateCustomAlertMetric(spec.DenominatorMetric, "denominator_metric"); err != nil {
		return err
	}
	sh.Denominator = spec.DenominatorMetric
	return nil
}

func (ratioKind) identity() []shapeField { return []shapeField{windowField, denField} }

func (ratioKind) metricExpr(sh customAlertShape, sel, g string) string {
	return normVersion(sumRatio(tenantRead(sh.Metric, sel, overRange("rate", sh.Metric, sh.Window)),
		tenantRead(sh.Denominator, sel, overRange("rate", sh.Denominator, sh.Window)), g))
}

type p99LatencyKind struct {
	tenantTotalOnly
	thresholdTail
	valueCrossing
	oneMetricRecord
}

func (p99LatencyKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	sh.Window = spec.Window
	q := string(spec.Quantile)
	if q == "" {
		q = contract.Quantile.Default
	}
	if err := validateQuantile(q); err != nil {
		return err
	}
	sh.Quantile = q
	return nil
}

func (p99LatencyKind) identity() []shapeField { return []shapeField{windowField, quantileField} }

func (p99LatencyKind) metricExpr(sh customAlertShape, sel, g string) string {
	return perVersion(sel, func(sel string) string {
		return "histogram_quantile(" + sh.Quantile + ",\n" +
			"  sum by(le, tenant, version" + g + ") (" + tenantRead(sh.Metric, sel, overRange("rate", sh.Metric+"_bucket", sh.Window)) + "))"
	})
}

// absencePresent prefixes the record of an absence shape's metric side: one row
// per tenant and cluster with a sample in the window.
const absencePresent = "custom:present:"

// absenceKind: a presence check. The op is in neither its shape, slug, hash
// nor rules — or two entries on one recipe_id, one with a stray `op:`, would
// be refused as a collision (CompileCustomAlertPack compares shapes whole).
type absenceKind struct {
	windowed
	tenantTotalOnly
	thresholdTail
}

func (absenceKind) comparesValue() bool       { return false }
func (absenceKind) metricSideOnEveryOp() bool { return false }
func (absenceKind) alertLabels() []orderedKV  { return nil }

// metricSide: which of the tenant's clusters have a sample. A record of its
// own, so that a split pack (rule-pack-split) can compute it on every edge and
// judge the tenant once on central: judged on an edge, a cluster the tenant
// does not run in would read as "gone".
// everyTenant: the core subtracts this record, so a tenant it lacks reads as
// absent. Kept to the declaring tenants, it would vanish where user_threshold
// does not arrive, and the alert would fire for every healthy tenant.
func (absenceKind) metricSide(id string, sh customAlertShape, sel string) ([]sideRecord, error) {
	return []sideRecord{{
		name: absencePresent + id,
		expr: "count by(tenant, " + clusterLabel + ") (" +
			tenantRead(sh.Metric, sel, overRange("count_over_time", sh.Metric, sh.Window)) + " > 0)",
		everyTenant: true,
	}}, nil
}

func (absenceKind) core(id string, sh customAlertShape, sev, sel string) (orderedMap, error) {
	thr := `custom:threshold:` + id + `{severity="` + sev + `"}`
	// Tenant-wide on purpose (absenceTenantWide): count by(tenant), not
	// by(tenant, da_cluster), so a sample in any of the clusters counts.
	core := "(\n" +
		"  " + thr + "\n" +
		"  unless on(tenant)\n" +
		"  count by(tenant) (" + absencePresent + id + ")\n" +
		")"
	return record(coreName(id, sev), core+"\n"+maintenanceTail), nil
}

func (absenceKind) coreDeclaration() string { return absenceTenantWide }

// alertText: the core's value is the threshold row itself (a presence flag
// the alert does not compare), so the text names the missing data, not a
// value.
func (absenceKind) alertText(sh customAlertShape) (en, zh string) {
	return "no sample in the last " + sh.Window, "最近 " + sh.Window + " 內沒有樣本"
}

// forecastKind (ADR-105 §Forecast Recipe): the lookback derives from
// `horizon` (forecastLookbackSeconds), so the tenant supplies `horizon`
// (enum), not a window; capacity_metric present → ratio mode.
type forecastKind struct {
	thresholdTail
	valueCrossing
}

func (forecastKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	h := spec.Horizon // required by the contract (checkRecipeFields)
	if !customAlertHorizonValid[h] {
		return fmt.Errorf("horizon %q must be one of %s", h, oneOf(contract.Horizon.Enum))
	}
	sh.Horizon = h
	if spec.CapacityMetric != "" {
		if err := validateCustomAlertMetric(spec.CapacityMetric, "capacity_metric"); err != nil {
			return err
		}
		sh.Capacity = spec.CapacityMetric
	}
	return nil
}

func (forecastKind) identity() []shapeField { return []shapeField{horizonField, capacityField} }

// instances: raw mode predicts each instance or the tenant's sum; ratio
// mode predicts the tenant's headroom ratio, a ratio of sums.
func (forecastKind) instances() map[string][]string {
	return map[string][]string{
		"default":         {instancePerInstanceAny, instanceTenantTotal},
		"capacity_metric": {instanceTenantTotal},
	}
}

// resolve: in ratio mode the threshold is a headroom-fraction floor
// (avail/capacity), so it must be in (0, forecastCurrentBand) — a floor >= 1
// would fire permanently; a floor >= the current-state band is silently
// neutered by the band gate (forecastRecords).
func (forecastKind) resolve(tenant string, spec CustomAlertSpec) ([]ResolvedThreshold, error) {
	return resolveThresholdRows(tenant, spec, func(value float64) error {
		if lo := contract.Forecast.RatioFloorExclusiveMinimum; spec.CapacityMetric != "" && (value <= lo || value >= forecastCurrentBand) {
			return fmt.Errorf("forecast ratio-mode threshold %v must be in (%v,%v): a floor >= the current-state band is neutered by the band gate", value, lo, forecastCurrentBand)
		}
		return nil
	})
}

// metricSideOnEveryOp: forecastRecords is the metric side whatever the op.
func (forecastKind) metricSideOnEveryOp() bool { return true }

func (forecastKind) metricSide(id string, sh customAlertShape, sel string) ([]sideRecord, error) {
	return forecastRecords(id, sh, sel)
}

// sloBurnRateKind (ADR-105 §11): the burn windows (1h/5m fast, 6h/30m slow) are
// fixed recipe semantics — no window (a stray authored `window` is ignored,
// like forecast). `objective` replaces `threshold`, and the severity fans out
// per burn tier.
type sloBurnRateKind struct {
	tenantTotalOnly
	valueCrossing
}

// shape: objective and slo_period are validated here (ADR-108: tenant input
// is validated before it reaches the served thresholds or the rules) but
// never enter the slug.
func (sloBurnRateKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	if err := validateSloObjective(spec.Objective); err != nil {
		return err
	}
	if _, err := sloPeriod(spec); err != nil {
		return err
	}
	if err := validateCustomAlertMetric(spec.DenominatorMetric, "denominator_metric"); err != nil {
		return err
	}
	sh.Denominator = spec.DenominatorMetric
	// min_events IS a shape component (the compiler writes the literal into
	// the rule text): default materialised into the slug as minev{N}.
	var err error
	sh.MinEvents, err = sloMinEvents(spec)
	return err
}

// identity: no window slot; min_events needs no hash slot (charset-bounded
// and always visible in the slug as minev{N}).
func (sloBurnRateKind) identity() []shapeField { return []shapeField{denField, minEventsField} }

func (sloBurnRateKind) resolve(tenant string, spec CustomAlertSpec) ([]ResolvedThreshold, error) {
	return resolveSloBurnRate(tenant, spec)
}

func (sloBurnRateKind) switchedOn(spec CustomAlertSpec) (CustomAlertSpec, error) {
	spec.Objective = taggedScalar{value: "99", tag: spec.Objective.tag}
	return spec, nil
}

func (sloBurnRateKind) objectiveText(spec CustomAlertSpec) (string, bool) {
	return spec.Objective.value, true
}

func (sloBurnRateKind) metricSide(id string, sh customAlertShape, sel string) ([]sideRecord, error) {
	return sloBurnRecords(id, sh, sel), nil
}

func (sloBurnRateKind) core(id string, sh customAlertShape, sev, _ string) (orderedMap, error) {
	return sloCoreRecord(id, sev, sh.MinEvents)
}

// alertLabels: metric_group (so Severity Dedup's inhibit matches fast+slow
// firing together) and slo_burn (the storm fan-out discriminator, ADR-105 §11
// infrastructure-wide outages).
func (sloBurnRateKind) alertLabels() []orderedKV {
	return []orderedKV{{"metric_group", "slo_{{ $labels.name }}"}, {"slo_burn", "true"}}
}

// gaugeRatioKind: the current value of one gauge over another (used bytes
// over capacity, active connections over the pool size), compared with a
// fraction. Unlike ratio it reads the gauges as they are — no window, no
// rate — and the tenant picks the instance semantics (`instances`):
//
//	per_instance_any: max|min by(tenant, version[, …]) (NUM / (DEN > 0))
//	tenant_total:     sum by(tenant[, …]) (NUM) / (sum by(tenant[, …]) (DEN) > 0)
//
// per_instance_any divides series one-to-one on all their labels, so it
// pairs only two gauges whose series carry the same labels (one exporter's
// pair); tenant_total pairs the tenant's sums, whatever the instances.
type gaugeRatioKind struct {
	thresholdTail
	valueCrossing
	oneMetricRecord
}

func (gaugeRatioKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	if err := validateCustomAlertMetric(spec.DenominatorMetric, "denominator_metric"); err != nil {
		return err
	}
	for _, m := range []struct{ field, name string }{{"metric", spec.Metric}, {"denominator_metric", spec.DenominatorMetric}} {
		if err := refuseCounter(spec.Recipe, m.field, m.name, "gauge_ratio divides two gauges' current values",
			"the ratio recipe, which divides rate() over a window"); err != nil {
			return err
		}
	}
	sh.Denominator = spec.DenominatorMetric
	return chosenInstances(spec, sh)
}

// refuseCounter refuses a metric whose name ends in one of the recipe's
// contract refused_metric_suffixes (a counter, a histogram bucket, a
// counter's creation time: a value that only grows): a recipe that reads a
// gauge's value (what) gets nothing meaningful from a cumulative one, so its
// ratio or change measures how long the process has run; use names the
// recipe that reads it as a rate.
func refuseCounter(recipe, field, metric, what, use string) error {
	r, _ := contractRecipe(recipe)
	for _, suffix := range r.RefusedMetricSuffixes {
		if strings.HasSuffix(metric, suffix) {
			return fmt.Errorf("%s %q ends in %q, a counter or histogram series: %s, and a cumulative "+
				"value only grows; use %s", field, metric, suffix, what, use)
		}
	}
	return nil
}

// chosenInstances sets sh.Instances to the authored instance semantic or the
// recipe's default, materialised (instancesSlugField).
func chosenInstances(spec CustomAlertSpec, sh *customAlertShape) error {
	r, _ := contractRecipe(spec.Recipe)
	inst := spec.Instances
	if inst == "" {
		inst = r.Instances["default"]
	}
	if !customAlertInstancesValid[inst] {
		return fmt.Errorf("instances %q must be one of %s", inst, oneOf(contract.Instances.Enum))
	}
	sh.Instances = inst
	return nil
}

// identity: the denominator (its hash slot is den) and the instance
// semantic (no hash slot, always in the slug).
func (gaugeRatioKind) identity() []shapeField { return []shapeField{denField, instancesSlugField} }

// instances: the metric side is either an aggregation of per-instance ratios
// or a ratio of the tenant's sums, so every mode can take either; the
// contract says which the default is and which the field switches to.
func (gaugeRatioKind) instances() map[string][]string {
	both := []string{instancePerInstanceAny, instanceTenantTotal}
	return map[string][]string{"default": both, instancesField: both}
}

// resolve: the threshold is a fraction above 0 (a ratio of two
// non-negative gauges is never below it, so a threshold of 0 or less with `>`
// fires on every pair and with `<` never). It is not capped at 1: a working
// set can exceed its request.
func (gaugeRatioKind) resolve(tenant string, spec CustomAlertSpec) ([]ResolvedThreshold, error) {
	return resolveThresholdRows(tenant, spec, func(value float64) error {
		if value <= 0 {
			return fmt.Errorf("gauge_ratio threshold %v must be above 0 (a fraction, e.g. 0.9)", value)
		}
		return nil
	})
}

func (gaugeRatioKind) metricExpr(sh customAlertShape, sel, g string) string {
	num := func(sel string) string { return tenantRead(sh.Metric, sel, gauge(sh.Metric)) }
	den := func(sel string) string { return tenantRead(sh.Denominator, sel, gauge(sh.Denominator)) }
	if instanceSemantics(sh) == instanceTenantTotal {
		return normVersion(sumRatio(num(sel), den(sel), g))
	}
	return perVersion(sel, func(sel string) string {
		return instanceAgg(sh) + " by(tenant, version" + g + ") (\n" +
			"  " + num(sel) + "\n" +
			"  /\n" +
			"  (" + den(sel) + " > 0)\n" +
			")"
	})
}

// The measures of the change recipe (contract.Measure).
const (
	// changeDelta: the value now minus the value window ago.
	changeDelta = "delta"
	// changePercent: (now - then) / then, a fraction of the value window ago.
	changePercent = "percent"
)

// changeOnlyFields are the change recipe's own choices: checkRecipeFields
// refuses them on a recipe that does not list them as params.
var changeOnlyFields = []string{"measure", "min_base"}

// changeKind: how far a gauge moved over a window — its value now set against
// its value `window` ago (PromQL `offset`), compared with a signed threshold
// (the sign and the op say the direction). The tenant picks the measure and
// the instance semantics:
//
//	tenant_total, delta:       sum(M) - sum(M offset W)
//	tenant_total, percent:     sum(M) / (sum(M offset W) > 0) - 1
//	per_instance_any, delta:   max|min by(tenant, version, …) (M - M offset W)
//	per_instance_any, percent: max|min by(tenant, version, …) (M / (M offset W > 0) - 1)
//
// (sum is by(tenant[, …]); with min_base the guard is `>= min_base`.)
// tenant_total, the default, sets the tenant's sums against each other, so a
// renamed pod changes nothing but a scale-up or -down moves the sum;
// per_instance_any sets each series against its own past, so scaling moves
// nothing but a series that had no value window ago is not judged until it
// has. Either way a metric with no sample window ago yields nothing, and so
// does a value window ago of 0 or less in percent (never ±Inf or NaN).
type changeKind struct {
	thresholdTail
	valueCrossing
	oneMetricRecord
}

func (changeKind) shape(spec CustomAlertSpec, sh *customAlertShape) error {
	if err := refuseCounter(spec.Recipe, "metric", spec.Metric, "change compares a gauge's value now with its value window ago",
		"the rate recipe, which reads the per-second increase over a window"); err != nil {
		return err
	}
	r, _ := contractRecipe(spec.Recipe)
	if !contains(r.WindowEnum, spec.Window) {
		return fmt.Errorf("window %q must be one of %s (change reads the value window ago)", spec.Window, oneOf(r.WindowEnum))
	}
	sh.Window = spec.Window
	// `for` holds the change for a while before it fires; a `for` as long as
	// the window would hold it past the point the value window ago is itself
	// after the change, which is no longer a change. An out-of-enum `for` is
	// refused where every recipe refuses it (resolveThresholdRows).
	forVal := spec.For
	if forVal == "" {
		forVal = contract.For.Default
	}
	w, _ := model.ParseDuration(spec.Window)
	if f, err := model.ParseDuration(forVal); err == nil && f >= w {
		return fmt.Errorf("for %q must be shorter than window %q: change compares now with window ago, "+
			"and holding it for the whole window compares a value with one already past the change", forVal, spec.Window)
	}
	m := spec.Measure
	if m == "" {
		m = contract.Measure.Default
	}
	if !customAlertMeasureValid[m] {
		return fmt.Errorf("measure %q must be one of %s", m, oneOf(contract.Measure.Enum))
	}
	sh.Measure = m
	if b := string(spec.MinBase); b != "" {
		if m != changePercent {
			return fmt.Errorf("min_base applies to measure %q only (a floor on the value window ago, "+
				"under which a percentage is not judged); measure %q takes none", changePercent, m)
		}
		if !customAlertMinBaseRe.MatchString(b) {
			return fmt.Errorf("min_base %q must be a decimal number above 0 with no leading or trailing zero "+
				"and no exponent (e.g. \"100\", \"0.5\"); %s", b, contract.Patterns.MinBase)
		}
		sh.MinBase = b
	}
	return chosenInstances(spec, sh)
}

// resolve: a percent is (now − then) ÷ then, and a gauge that is not negative
// falls at most to 0, so the change is never below −1. A threshold under −1
// never fires with `<`/`<=` and always fires with `>`/`>=`; −1 itself never
// fires with `<` and always with `>=`. Each is refused: it reads as an alert
// and judges nothing.
func (changeKind) resolve(tenant string, spec CustomAlertSpec) ([]ResolvedThreshold, error) {
	m := spec.Measure
	if m == "" {
		m = contract.Measure.Default
	}
	if m != changePercent {
		return resolveThresholdRows(tenant, spec, nil)
	}
	op := spec.Op
	if op == "" {
		op = contract.Op.Default
	}
	return resolveThresholdRows(tenant, spec, func(value float64) error {
		if value < -1 || (value == -1 && (op == "<" || op == ">=")) {
			return fmt.Errorf("change percent threshold %v with op %q can never be crossed: a gauge falls at most "+
				"to 0, a change of -1 (100%%); write a fraction above -1, or -1 with <= for \"fell to 0\"", value, op)
		}
		return nil
	})
}

// identity: the window (its hash slot), then the measure, min_base and the
// instance semantic (no hash slot, each visible in the slug).
func (changeKind) identity() []shapeField {
	return []shapeField{windowField, measureField, minBaseField, instancesSlugField}
}

// instances: either semantic in every mode; the contract says which the
// default is (tenant_total) and which the field switches to.
func (changeKind) instances() map[string][]string {
	both := []string{instancePerInstanceAny, instanceTenantTotal}
	return map[string][]string{"default": both, instancesField: both}
}

// changeBaseGuard keeps a value window ago the percent measure divides by:
// above 0, or at least min_base.
func changeBaseGuard(sh customAlertShape) string {
	if sh.MinBase != "" {
		return " >= " + sh.MinBase
	}
	return " > 0"
}

// offsetGauge reads metric's value window ago. The offset goes on each
// selector, so it composes with tenantRead's two reads of a namespace-keyed
// metric.
func offsetGauge(metric, window string) func(string) string {
	return func(sel string) string { return metric + sel + " offset " + window }
}

func (changeKind) metricExpr(sh customAlertShape, sel, g string) string {
	readNow := func(sel string) string { return tenantRead(sh.Metric, sel, gauge(sh.Metric)) }
	readThen := func(sel string) string { return tenantRead(sh.Metric, sel, offsetGauge(sh.Metric, sh.Window)) }
	if instanceSemantics(sh) == instanceTenantTotal {
		// Not by version: the sums of an upgraded tenant still meet across
		// the window (by version, the old version's sum would meet nothing).
		sumNow := "sum by(tenant" + g + ") (" + readNow(sel) + ")"
		sumThen := "sum by(tenant" + g + ") (" + readThen(sel) + ")"
		if sh.Measure == changePercent {
			return normVersion(sumNow + "\n  /\n(" + sumThen + changeBaseGuard(sh) + ")\n  - 1")
		}
		return normVersion(sumNow + "\n  -\n" + sumThen)
	}
	return perVersion(sel, func(sel string) string {
		now, then := readNow(sel), readThen(sel)
		inner := "  " + now + "\n  -\n  " + then
		if sh.Measure == changePercent {
			inner = "  " + now + "\n  /\n  (" + then + changeBaseGuard(sh) + ")\n  - 1"
		}
		return instanceAgg(sh) + " by(tenant, version" + g + ") (\n" + inner + "\n)"
	})
}

// alertText: the value is the change itself (in the metric's unit, or a
// fraction of the value window ago).
func (changeKind) alertText(sh customAlertShape) (en, zh string) {
	if sh.Measure == changePercent {
		return `changed by {{ $value | printf "%.2f" }} (a fraction of its value ` + sh.Window + ` ago), crossing the configured threshold`,
			`與 ` + sh.Window + ` 前相比變化了 {{ $value | printf "%.2f" }}（相對於當時值的比例），已越過設定閾值`
	}
	return `changed by {{ $value | printf "%.2f" }} over the last ` + sh.Window + `, crossing the configured threshold`,
		`與 ` + sh.Window + ` 前相比變化了 {{ $value | printf "%.2f" }}，已越過設定閾值`
}

// kindOf is the recipe's kind, or the error every path gives an unknown
// recipe.
func kindOf(recipe string) (recipeKind, error) {
	k, ok := recipeKinds[recipe]
	if !ok {
		return nil, errUnknownRecipe(recipe)
	}
	return k, nil
}

// mustKindOf is kindOf for a shape that has been validated: an unknown
// recipe there is an internal inconsistency.
func mustKindOf(recipe string) recipeKind {
	k, err := kindOf(recipe)
	if err != nil {
		panic("config: " + err.Error())
	}
	return k
}
