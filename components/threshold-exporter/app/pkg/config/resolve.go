package config

import (
	"fmt"
	"log"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/vencil/threshold-exporter/pkg/receiverspec"
)

// --- ADR-024 Version-Aware Threshold: dimensional `version` label guard ---
//
// versionLabelPattern is the baseline charset for a `version` dimensional
// label value. It is INTENTIONALLY pilot-calibratable: real
// app.kubernetes.io/version strings observed in the pilot may
// carry uppercase letters or long Git SHAs, in which case this is widened
// after observation. Kept lowercase-anchored for now to stay conservative.
const versionLabelPattern = `^[a-z0-9][a-z0-9._-]*$`

var versionLabelRe = regexp.MustCompile(versionLabelPattern)

// ResolveStats carries side-channel observability data for Resolve
// (issue #652). The runtime per-tenant cardinality cap at resolve.go silently
// truncates the result slice when a tenant exceeds max_metrics_per_tenant;
// PerTenantOverLimit surfaces the truncation magnitude (count - limit) so
// the collector can publish `da_tenant_metrics_over_limit{tenant}` for
// alerting on the silent-failure path.
//
// Every tenant present in the post-Resolve view appears as a key — value
// is 0 for compliant tenants (state-coded gauge semantics, see #652 design).
// A tenant that has been deleted from config simply will not appear; the
// collector must Reset() the GaugeVec before applying these values so
// removed tenants' previous gauge entries are evicted.
type ResolveStats struct {
	PerTenantOverLimit map[string]int
	// #741 S3a: per-tenant count of malformed _custom_alerts entries
	// (dropped). Drives the da_custom_alert_parse_errors gauge.
	PerTenantCustomAlertErrors map[string]int
	// #1231: per-tenant count of deprecated (aliased) key spellings still
	// present in the tenant's own config (e.g. mysql_cpu after the
	// mysql_threads_running rename). Drives the da_config_deprecated_keys
	// gauge — migration-progress observability only, deliberately NOT wired
	// to any alert. Tenants with zero deprecated keys have no entry (the
	// gauge simply doesn't emit for them, mirroring the ConstMetric
	// per-scrape pattern of da_custom_alert_parse_errors).
	PerTenantDeprecatedKeys map[string]int
	// ADR-031: raw slo_burn_rate objectives (percentage) carried out of resolve
	// time for the user_slo_objective{tenant, recipe_id} gauge. One entry per
	// valid slo declaration; objective:"disable" contributes none (data-plane
	// opt-out, matching its absent user_threshold rows).
	SloObjectives []ResolvedSloObjective
	// #3380: per-tenant count of the user_threshold rows the phases produced
	// (base, critical, dimensional, declared, custom-alert, #1231 legacy
	// twins), BEFORE the max_metrics_per_tenant cut — the count the cut is
	// judged against. Every visited tenant has an entry. da-guard's
	// cardinality check reads it (PeakTenantRowCounts).
	PerTenantRowCount map[string]int
}

// ResolveOptions selects what Resolve returns besides the rows and stats,
// and where its findings go. The zero value is the /metrics resolve.
type ResolveOptions struct {
	// Keys pairs every returned row with the tenant-config key it serves
	// (Resolution.Keyed). `da-guard served-values` (#2115) and tenant-api's
	// exporter rows read it, to report what /metrics serves per tenant key;
	// the collector does not ask for it and pays nothing for it.
	Keys bool
	// Silent discards the resolver's ERROR/WARN lines instead of writing
	// them to the process log (#2397): for a reader that resolves only to
	// judge or display (a repeated reading of the same tree, a GET).
	Silent bool
	// CustomAlerts, when set, resolves each tenant's `_custom_alerts`
	// through the memo (CustomAlertMemo): the same rows, counts and lines,
	// without walking a value whose text the memo has already resolved. A
	// reader resolving one tree again and again (the exporter's collector)
	// keeps one for its lifetime.
	CustomAlerts *CustomAlertMemo
}

// Resolution is Resolve's answer.
type Resolution struct {
	// Rows are the thresholds to expose as Prometheus metrics.
	Rows []ResolvedThreshold
	// Keyed is Rows, in the same order, each paired with the key it serves
	// — with ResolveOptions.Keys only; nil otherwise.
	Keyed []KeyedThreshold
	// Stats are the per-tenant cardinality observations (#652). The
	// collector drives `da_tenant_metrics_over_limit{tenant}` from them
	// (state-coded gauge, one ConstMetric per entry each scrape); compliant
	// tenants appear with value 0 so a tenant that just dropped back below
	// the limit reads 0 instead of vanishing from the family.
	Stats ResolveStats
}

// Resolve applies three-state logic at now. There is no wall-clock variant
// (#3368): the caller's edge reads its clock once and passes it, so a test
// pins the instant and a scrape resolves every family at one instant.
//
//   - custom value → use it (with time-window resolution)
//   - omitted      → use default
//   - "disable"    → skip (no metric exposed)
//
// ⚠️ Those three states describe the DEFAULTS-backed population only, i.e. the
// keys resolveBaseRows walks. A key the platform merely DECLARES
// (OptionalOverrides — key names, no values) has no default to fall back to, so
// there is no State 2 for it: omitted means no value and no row. See
// resolveDeclaredRows.
//
// Multi-tier severity: <metric>_critical — a tenant's, or the root
// `defaults:`' as every tenant's default (#4173) — exposes a separate
// critical-severity threshold for the same metric (resolveCriticalRows).
// The base metric retains severity=warning; the _critical variant gets severity=critical.
// PromQL can then use `unless` to suppress warning when critical fires.
//
// err is non-nil only with opts.Keys, when the resolver failed to name the
// key of a row it returned — never guessed at; the Resolution then holds
// the Stats alone. With opts.Keys the rows are the same rows, after the
// same cardinality cut, as without it (the order across tenants is map
// order in both).
func (c *ThresholdConfig) Resolve(now time.Time, opts ResolveOptions) (Resolution, error) {
	logf := log.Printf
	if opts.Silent {
		logf = nil
	}
	return c.resolveWith(now, opts.Keys, logf, opts.CustomAlerts)
}

// ResolveAt is Resolve(now, ResolveOptions{}).Rows: the rows, with the
// resolver's ERROR/WARN lines written to the process log.
func (c *ThresholdConfig) ResolveAt(now time.Time) []ResolvedThreshold {
	res, _ := c.Resolve(now, ResolveOptions{})
	return res.Rows
}

// resolveWith is Resolve with the log sink given (logf nil is silent) and
// `_custom_alerts` resolved through ca (nil: walked on every call).
func (c *ThresholdConfig) resolveWith(now time.Time, keys bool, logf func(format string, args ...any), ca *CustomAlertMemo) (Resolution, error) {
	if !keys {
		rows, stats := c.resolveRows(now, nil, logf, nil, ca)
		return Resolution{Rows: rows, Stats: stats}, nil
	}
	var keyed []KeyedThreshold
	rows, stats := c.resolveRows(now, &keyed, logf, nil, ca)
	if err := checkKeyed(rows, keyed); err != nil {
		return Resolution{Stats: stats}, err
	}
	return Resolution{Rows: rows, Keyed: keyed, Stats: stats}, nil
}

// rowSink is told, for a threshold row a resolve phase produces, the
// canonical tenant-config key the row serves (#2115) and the metric key the
// row's component / metric labels were parsed from (#2750; "" for a
// custom-alert row), and whether the row is a #1231 legacy twin. nil on the
// public resolve path, so the phases skip the reporting entirely.
type rowSink func(key, metricKey string, legacyTwin bool, row ResolvedThreshold)

// customAlertsKey is the reserved key every custom-alert row serves.
const customAlertsKey = "_custom_alerts"

// resolveAtWithStats is the resolve behind Resolve: with a non-nil keyed it also
// appends to *keyed every returned row paired with the key it serves, in the
// returned order, after the cardinality cut (a truncated row is not there).
// With keyed nil it returns the rows and stats alone.
//
// logf is the resolver's ERROR/WARN sink (#2397): Resolve passes log.Printf
// unless ResolveOptions.Silent, so /metrics writes exactly what it always
// wrote; nil = silent, which is what the tenant-api merge core's
// TenantMerge.Resolve passes — a GET must not write the resolver's lines to
// the process log per request.
// A parameter, not a switch on the config or a package global: a scrape and
// a concurrent GET resolve at the same time and must not see each other's
// choice.
//
// rec, when non-nil, is told every tenant value a phase cannot parse (#2296,
// not_served.go); every scrape passes nil, and the record sites sit inside
// the WARN branches, so a nil rec costs nothing on the healthy path.
func (c *ThresholdConfig) resolveAtWithStats(now time.Time, keyed *[]KeyedThreshold, logf func(format string, args ...any), rec *rejectRecorder) ([]ResolvedThreshold, ResolveStats) {
	return c.resolveRows(now, keyed, logf, rec, nil)
}

// resolveRows is resolveAtWithStats resolving each tenant's `_custom_alerts`
// through ca (nil: walked on every call).
func (c *ThresholdConfig) resolveRows(now time.Time, keyed *[]KeyedThreshold, logf func(format string, args ...any), rec *rejectRecorder, ca *CustomAlertMemo) ([]ResolvedThreshold, ResolveStats) {
	if logf == nil {
		logf = func(string, ...any) {}
	}
	var result []ResolvedThreshold

	// Cardinality limit per tenant: 0 = DefaultMaxMetricsPerTenant, < 0 = no limit
	limit := EffectiveMaxMetricsPerTenant(c.MaxMetricsPerTenant)
	tenantCount := make(map[string]int, len(c.Tenants))
	// #652: per-tenant over-limit magnitudes for the
	// da_tenant_metrics_over_limit gauge. Populated for every visited
	// tenant — compliant tenants get 0 so a tenant that just dropped back
	// below the cap reads 0 on the collector's gauge instead of vanishing.
	perTenantOverLimit := make(map[string]int, len(c.Tenants))
	// #741 S3a: per-tenant malformed _custom_alerts count for the
	// da_custom_alert_parse_errors gauge (fail-loud — a bad declaration is
	// dropped but never silent: the gauge surfaces it for an operational alert).
	perTenantCustomAlertErrors := make(map[string]int, len(c.Tenants))
	// ADR-031: slo_burn_rate objectives for the user_slo_objective gauge.
	var sloObjectives []ResolvedSloObjective
	// #1231: per-tenant deprecated-spelling counts for the
	// da_config_deprecated_keys gauge (only tenants with >=1 entry appear).
	perTenantDeprecatedKeys := make(map[string]int)

	// #1231: no alias canonicalization happens here any more. Both
	// maps reach the resolver keyed canonically: the decode folds a retired spelling into
	// its canonical key (#4253) and the subtree overlay writes canonically
	// (#4413), so one threshold is one key — the guard against emitting two
	// rows with identical label sets, which would 500 the whole Prometheus
	// Gather.
	canonDefaults := c.Defaults // keyed canonically by the decode (#4253)
	warnUnparsedRootDims(canonDefaults, logf)
	// #1189: the declared surface, hoisted for the same reason canonDefaults is
	// — it is per-config, not per-tenant, and this is the per-scrape path.
	canonOptional := canonicalizeOptionalOverrides(c.OptionalOverrides)

	// With keyed, each tenant's rows are also collected as (key, row) PAIRS as
	// the phases produce them; once the segment is final the pairs are what it
	// is made of (see finishKeyedSegment), so a key cannot drift from its row.
	//
	// ⚠️ A pointer made only on the keyed path, not a local slice captured by
	// a closure: a captured variable moves to the heap even when the closure
	// is never built, which cost the public resolve one allocation per call
	// (measured on BenchmarkResolveAt_1000Tenants_Mixed).
	var pairs *segmentPairs
	var collect rowSink
	if keyed != nil {
		pairs = &segmentPairs{}
		collect = pairs.add
	}

	for tenant, overrides := range c.Tenants {
		startIdx := len(result) // track where this tenant's metrics start
		if pairs != nil {
			pairs.pairs = pairs.pairs[:0]
		}

		canonOverrides := overrides // keyed canonically (#4253, #4413)
		deprecatedCount := deprecatedKeys(overrides)
		if deprecatedCount > 0 {
			perTenantDeprecatedKeys[tenant] = deprecatedCount
		}

		// Phase 2A: base thresholds (three-state + inline severity suffix),
		// Phase 2A-crit: <metric>_critical variants, Phase 2B: dimensional
		// {label="v"}/{label=~"re"} overrides. Each phase is a verbatim
		// extraction appended in the original order; intra-segment order is
		// otherwise governed by Go map iteration (non-deterministic, as before)
		// and the cardinality sort below.
		result = append(result, c.resolveBaseRows(tenant, canonDefaults, canonOverrides, now, collect, logf, rec)...)
		result = append(result, c.resolveCriticalRows(tenant, canonDefaults, canonOverrides, now, collect, logf, rec)...)
		result = append(result, c.resolveDimensionalRows(tenant, canonDefaults, canonOverrides, now, collect, logf, rec)...)
		// Phase 2C (#1189): declared-without-value keys — emitted ONLY when the
		// tenant supplied a value. Must stay inside this segment: the
		// cardinality guard below measures result[startIdx:] exactly once, so a
		// row appended after it escapes the cap silently.
		result = append(result, c.resolveDeclaredRows(tenant, canonDefaults, canonOptional, canonOverrides, now, collect, logf, rec)...)
		if rec != nil {
			// #3378: the keys no phase above claimed are values no row phase
			// reads (custom alerts below read `_custom_alerts` only, a `_`
			// key noteUnclaimed leaves out).
			rec.noteUnclaimed(tenant, canonOverrides)
		}

		// #741 S3a: tenant-authored custom alerts → user_threshold{component="custom",
		// recipe_id,name,mode}. Appended into this tenant's segment BEFORE the
		// cardinality guard so they count toward the cap and truncate
		// deterministically alongside regular thresholds (truncationSortKey folds
		// CustomLabels via canonicalLabelKey, so recipe_id/name/mode keep the
		// ordering total + stable). Malformed entries are dropped + counted.
		var caRows []ResolvedThreshold
		var caObjs []ResolvedSloObjective
		var caErrs int
		if ca != nil {
			caRows, caObjs, caErrs = ca.resolve(tenant, overrides, logf)
		} else {
			caRows, caObjs, caErrs = resolveTenantCustomAlertsLogf(tenant, overrides, logf)
		}
		if len(caRows) > 0 || caErrs > 0 {
			result = append(result, caRows...)
			perTenantCustomAlertErrors[tenant] = caErrs
			// Custom-alert rows do not pass through appendWithLegacyTwin; they
			// enter the segment here, so they are reported here.
			if collect != nil {
				for _, r := range caRows {
					collect(customAlertsKey, "", false, r)
				}
			}
		}

		// Cardinality guard: enforce per-tenant metric limit (v1.5.0)
		count := len(result) - startIdx
		tenantCount[tenant] = count
		// #652: record over-limit magnitude (compliant tenants → 0) for
		// the gauge. Recorded BEFORE truncation so the magnitude reflects
		// what the tenant tried to emit, not the (already-truncated)
		// observed slice length. Effective limit (post-MaxMetricsPerTenant
		// fallback to DefaultMaxMetricsPerTenant) is used so the gauge
		// aligns with the actual runtime cap, never the unset-zero literal.
		overflow := 0
		if limit > 0 && count > limit {
			overflow = count - limit
			// Deterministic truncation (ADR-024 §Consequences: series-cap
			// truncation must be stable). The slice order above
			// reflects Go map iteration over Defaults/overrides, which is
			// randomized per process — so without sorting, an over-cap tenant
			// would have a DIFFERENT subset truncated on every scrape, making
			// the surviving alert series flap in and out (Prometheus alert
			// flapping + PagerDuty repeat-fire). Sort this tenant's segment by
			// a stable identity key BEFORE truncating: unversioned / default
			// thresholds are protected (sort first, always kept); explicitly
			// versioned ones are dropped from the lexicographic tail, so the
			// dropped version is the same on every scrape (stable disappearance
			// → fires the over-limit gauge predictably, never flaps).
			seg := result[startIdx:]
			if pairs == nil || !pairs.sortInto(seg) {
				sort.SliceStable(seg, func(i, j int) bool {
					return truncationSortKey(seg[i]) < truncationSortKey(seg[j])
				})
			}
			logf("ERROR: tenant=%s produced %d metrics (limit=%d), truncating to limit", tenant, count, limit)
			result = result[:startIdx+limit]
		}
		perTenantOverLimit[tenant] = overflow
		if keyed != nil {
			*keyed = pairs.finish(*keyed, result[startIdx:])
		}

		// ADR-031: keep the user_slo_objective gauge aligned with the
		// truncated threshold rows. caObjs was collected BEFORE the
		// cardinality cut above, so for an over-cap tenant an slo shape whose
		// user_threshold rows were just truncated away would still publish
		// its objective gauge — a gauge for a rule that can never fire.
		// Filter objectives down to shapes with >=1 SURVIVING custom row
		// (recipe_id match within this tenant's post-truncation segment).
		if len(caObjs) > 0 {
			if overflow > 0 {
				alive := make(map[string]bool)
				for _, rt := range result[startIdx:] {
					if rt.Component == "custom" {
						alive[rt.CustomLabels["recipe_id"]] = true
					}
				}
				kept := caObjs[:0]
				for _, o := range caObjs {
					if alive[o.RecipeID] {
						kept = append(kept, o)
					}
				}
				caObjs = kept
			}
			sloObjectives = append(sloObjectives, caObjs...)
		}
	}

	if ca != nil {
		ca.prune(c.Tenants)
	}
	return result, ResolveStats{
		PerTenantOverLimit:         perTenantOverLimit,
		PerTenantCustomAlertErrors: perTenantCustomAlertErrors,
		PerTenantDeprecatedKeys:    perTenantDeprecatedKeys,
		SloObjectives:              sloObjectives,
		PerTenantRowCount:          tenantCount,
	}
}

// KeyedThreshold is one resolved threshold row paired with the canonical
// tenant-config key it serves (#2115): the whole key (`X_critical`,
// `X{label="v"}`), a #1231 legacy twin under the same key as the row it
// shadows, and every custom-alert row under `_custom_alerts`.
type KeyedThreshold struct {
	Key string
	// MetricKey is the metric key the row's component and metric labels
	// were parsed from, as the resolver held it (#2750): the key itself for
	// a base or declared row, `X` for `X_critical`'s critical row and for a
	// dimensional `X{...}` row, the retired base for a #1231 legacy twin.
	// Empty for a custom-alert row, which no metric key names.
	MetricKey string
	// LegacyTwin is true on a #1231 legacy twin: the row a key derived from
	// an alias target (the target itself, its `_critical`, a dimensional
	// spelling) is served a second time under the retired metric identity.
	LegacyTwin bool
	ResolvedThreshold
}

// checkKeyed is the Keys resolve's guard, and it checks the COUNT only: one
// pair per returned row. The rows themselves are the pairs' rows by
// construction (segmentPairs rewrites the segment from them), so comparing
// them row by row here could never fail; that the keyed rows are the public
// resolve's rows is TestResolveKeys_SameRowsAndStatsAsPublicResolve's
// job.
func checkKeyed(rows []ResolvedThreshold, keyed []KeyedThreshold) error {
	if len(keyed) != len(rows) {
		return fmt.Errorf("the resolver named the key of %d rows but returned %d", len(keyed), len(rows))
	}
	return nil
}

// segmentPairs collects one tenant segment's rows with their keys, in the
// order the phases append them to the segment.
type segmentPairs struct{ pairs []KeyedThreshold }

func (p *segmentPairs) add(key, metricKey string, legacyTwin bool, row ResolvedThreshold) {
	p.pairs = append(p.pairs, KeyedThreshold{Key: key, MetricKey: metricKey, LegacyTwin: legacyTwin, ResolvedThreshold: row})
}

// sortInto is the truncation sort on the keyed path: the pairs are sorted by
// the same stable truncationSortKey order the keyless path sorts seg by, and
// seg is rewritten from them, so each row moves together with its key. false
// (seg untouched) when the pairs do not cover the segment; the keyless sort
// then runs and checkKeyed reports the gap.
func (p *segmentPairs) sortInto(seg []ResolvedThreshold) bool {
	if len(p.pairs) != len(seg) {
		return false
	}
	sort.SliceStable(p.pairs, func(i, j int) bool {
		return truncationSortKey(p.pairs[i].ResolvedThreshold) < truncationSortKey(p.pairs[j].ResolvedThreshold)
	})
	for i := range p.pairs {
		seg[i] = p.pairs[i].ResolvedThreshold
	}
	return true
}

// finish appends the final segment's pairs to out: one per row kept after
// the cut. When the pairs cover the segment the segment IS their rows (for an
// uncut segment it is rewritten from them here), so row and key cannot come
// apart; otherwise the pairs are appended as they are and checkKeyed rejects
// the mismatch.
func (p *segmentPairs) finish(out []KeyedThreshold, seg []ResolvedThreshold) []KeyedThreshold {
	n := len(seg)
	if len(p.pairs) < n {
		return append(out, p.pairs...)
	}
	if len(p.pairs) == n {
		for i := range p.pairs {
			seg[i] = p.pairs[i].ResolvedThreshold
		}
	}
	return append(out, p.pairs[:n]...)
}

// isThresholdExpired reports whether a time-boxed threshold override (PREVENT
// #656) has passed its `expires:` instant. A malformed expires fails OPEN (the
// override is kept; ValidateTenantKeys warns on it). Empty expires = a
// permanent override (never expires). ⚠️ This is NOT the rule silent mode /
// maintenance follow: those fail CLOSED on a malformed expires (#2000 — the
// setting is ignored, so nothing is muted). #2000 left this threshold path
// fail-open on purpose; do not "align" the two without a new owner decision.
func isThresholdExpired(sv ScheduledValue, now time.Time) bool {
	if sv.Expiry == nil || sv.Expiry.Expires == "" {
		return false
	}
	t, err := time.Parse(time.RFC3339, sv.Expiry.Expires)
	if err != nil {
		return false // fail-open; validation surfaces the malformed value
	}
	return now.After(t)
}

// headLive reports whether the tenant's value sv of family base key base
// applies at now — the one expiry rule of a family head (#3046): an
// `expires:` is honoured only for a key the root `defaults:` values
// (resolveBaseRows' fail-safe hook, PREVENT #656: a lapsed value falls back
// to the platform default); every other head — a declared key, a base only
// `dimensions:` names — keeps its value, as resolveDeclaredRows does.
func headLive(base string, defaults map[string]float64, sv ScheduledValue, now time.Time) bool {
	if expiryHonoured(base, defaults) {
		return !isThresholdExpired(sv, now)
	}
	return true
}

// expiryHonoured reports whether a tenant value of key may lapse at its
// `expires:` (PREVENT #656) — the one rule the resolver (headLive), the
// expiry event (ResolveThresholdExpiriesAt) and the write check
// (ValidateTenantKeys) share: the root `defaults:` (canonical) values key,
// and not with the built-in layer's off (BuiltinOffDefault, #4163) — nor,
// for a key of the off table, with a value the root decode refused, which
// seedBuiltinOff keeps in off's place and which reads as off does. A value
// lapsing to either would take the threshold away in silence, so such a key
// keeps its value past `expires:`, as a declared key does.
func expiryHonoured(key string, defaults map[string]float64) bool {
	v, valued := defaults[key]
	if !valued || BuiltinOffDefault(v) {
		return false
	}
	_, refused := RefusedDefault(v)
	return !refused || !BuiltinOff(key)
}

// familyHeadOff reports whether the tenant switches family base off at now
// (#3046): its value applies (headLive) and is a `disable`
// (thresholdRowDisabled; `disable:<severity>` is none, #3141) — or the
// tenant's merged config gives base no value the base phase reads (none
// written, an expired one, one it cannot read) and the root `defaults:`
// writes base as `disable` (RootDisabledDefault, #3832 decision 3), which
// every tenant inherits as it inherits a subtree level's. Its family —
// `<base>_critical` and every dimensional `<base>{…}`, the tenant's own and
// the root `defaults:` ones — is then served no row.
//
// ⛔ THE one reading. resolveBaseRows' and resolveDeclaredRows' State 3 are
// this same pair (headLive, thresholdRowDisabled) on the value they already
// resolved; the sibling phases and da-guard (FamilyView) ask this function —
// nothing else decides whether a family is switched off.
//
// base and both maps are canonical (#1231). The base's invalid-window WARN
// is its own phase's, not repeated here (resolveValue with no logf).
//
// `expires:` is read where c decided it (expiryReadAt, #4263).
func (c *ThresholdConfig) familyHeadOff(base string, defaults map[string]float64, overrides map[string]ScheduledValue, now time.Time) bool {
	return familyHeadOffSplit(base, defaults, overrides, c.expiryReadAt(now), now)
}

// familyHeadOffSplit is familyHeadOff with the expiry read at expiryAt and
// the schedule at valueAt — da-guard's reading of one part of the day,
// which, like the resolver's (AtMinuteOfDay), reads `expires:` at --at.
func familyHeadOffSplit(base string, defaults map[string]float64, overrides map[string]ScheduledValue, expiryAt, valueAt time.Time) bool {
	if sv, ok := overrides[base]; ok && headLive(base, defaults, sv, expiryAt) {
		v := sv.resolveValue(valueAt, nil)
		if off, _ := thresholdRowDisabled(v); off {
			return true
		}
		if _, _, parsed := parseThresholdValue(v); parsed {
			return false
		}
		// A value the base phase cannot read falls back to the root's,
		// as resolveBaseRows does: below.
	}
	// #3832: the root `disable` of a built-in key (RootDisabledDefault)
	// — the head every tenant inherits when its merged config (a subtree
	// level, a profile, its own file) gives the key no live value.
	return RootDisabledDefault(defaults[base])
}

// criticalRowRead is resolveCriticalRows' entry test: key is a
// `<base>_critical` key whose base the root `defaults:` (canonical) values —
// the key the phase reads; any other `_critical` key it drops
// ("has no matching default").
func criticalRowRead(key string, defaults map[string]float64) (base string, ok bool) {
	base, critical := criticalRowBase(key)
	if !critical {
		return "", false
	}
	_, valued := defaults[base]
	return base, valued
}

// dimensionalRowRead is resolveDimensionalRows' entry test, for a tenant
// key and a root `defaults:` one alike: a dimensional key, no `_` key
// (#3045), every label of its selector declared under `dimensions:` for its
// base (dimensionDeclared, ADR-038 §11).
func dimensionalRowRead(key string, dims map[string][]string) bool {
	return strings.Contains(key, "{") && !baseRowsSkipKey(key) && dimensionDeclared(key, dims)
}

// FamilyHeadOffAt is familyHeadOff for tenant's map of c (any #1231
// spelling of key), at now — for da-guard.
func (c *ThresholdConfig) FamilyHeadOffAt(tenant, key string, now time.Time) bool {
	return c.FamilyView(tenant).headOff(key, now, now)
}

// FamilyView is one tenant's maps of c, canonical once (#1231), for asking
// many keys whether they are switched off with their base (#3046).
type FamilyView struct {
	defaults  map[string]float64
	overrides map[string]ScheduledValue
	dims      map[string][]string
	// decided is the build's instant when it decided `expires:`
	// (expiryReadAt, #4263): `expires:` is read there, whatever expiryAt.
	decided time.Time
}

// FamilyView is tenant's FamilyView.
func (c *ThresholdConfig) FamilyView(tenant string) FamilyView {
	return FamilyView{defaults: c.Defaults, overrides: c.Tenants[tenant], dims: c.Dimensions,
		decided: c.expiryReadAt(time.Time{})}
}

func (v FamilyView) headOff(key string, expiryAt, valueAt time.Time) bool {
	canon, _ := CanonicalKeyFor(key)
	if !v.decided.IsZero() {
		expiryAt = v.decided
	}
	return familyHeadOffSplit(canon, v.defaults, v.overrides, expiryAt, valueAt)
}

// SwitchedOffWithBase reports whether key (any #1231 spelling; the
// tenant's or a root `defaults:` one) is one the critical or dimensional
// phase reads — their own entry tests, criticalRowRead and
// dimensionalRowRead — and serves no row for because the tenant switches
// its base off: `expires:` read at expiryAt, the schedule at valueAt.
func (v FamilyView) SwitchedOffWithBase(key string, expiryAt, valueAt time.Time) bool {
	canon, _ := CanonicalKeyFor(key)
	base, ok := criticalRowRead(canon, v.defaults)
	if !ok && dimensionalRowRead(canon, v.dims) {
		base, _, _ = parseKeyWithLabels(canon)
		ok = true
	}
	if !v.decided.IsZero() {
		expiryAt = v.decided
	}
	return ok && familyHeadOffSplit(base, v.defaults, v.overrides, expiryAt, valueAt)
}

// baseRowsSkipKey reports whether resolveBaseRows skips a defaults key
// without producing a row: every `_` key (#3045). The `_` namespace is the
// reserved-key registry's and none of its keys is a threshold — the
// _state_ / _silent_ / _severity_dedup / _routing keys are read by
// ResolveStateFiltersAt / ResolveSilentModesAt / ResolveSeverityDedup /
// ResolveRouting(), the others by other readers or by nothing — so a `_`
// key in a `defaults:` (`_myth: 5`, `_namespaces: 5`) is no threshold row
// either. Named so the #1976 report (undeliverableThresholds) asks the row
// generator itself which keys never become a base row.
func baseRowsSkipKey(metricKey string) bool {
	return strings.HasPrefix(metricKey, "_")
}

// BaseRowsSkipKey is baseRowsSkipKey, for da-guard.
func BaseRowsSkipKey(metricKey string) bool { return baseRowsSkipKey(metricKey) }

// resolveBaseRows resolves a tenant's base thresholds from the given defaults
// view using the three-state contract (custom value / omitted→default /
// disable) plus the inline "value:severity" suffix. Extracted verbatim from
// the Resolve per-tenant loop (Phase 2A) — see that method for the
// full contract.
//
// ⚠️ "omitted→default" is a property of THIS function's input, not of the
// config model: it holds because the loop iterates the defaults map, so every
// key it sees has a platform value by construction. The declared tier
// (resolveDeclaredRows) has no such value and therefore no such state.
//
// #1231: both maps arrive pre-canonicalized (deprecated alias spellings folded
// onto their canonical key), and every append goes through appendWithLegacyTwin
// so alias targets dual-emit a legacy-identity row during the transition
// window. disable still suppresses BOTH rows (no canonical row → no twin).
func (c *ThresholdConfig) resolveBaseRows(tenant string, defaults map[string]float64, overrides map[string]ScheduledValue, now time.Time, sink rowSink, logf func(format string, args ...any), rec *rejectRecorder) []ResolvedThreshold {
	var rows []ResolvedThreshold
	for metricKey, defaultValue := range defaults {
		if baseRowsSkipKey(metricKey) || isDimensionalKey(metricKey) {
			continue // a dimensional default is resolveDimensionalRows' (#2031)
		}
		if _, critical := criticalRowBase(metricKey); critical {
			continue // #4173: a root `<base>_critical` is resolveCriticalRows' default
		}

		// Parse metric key: "mysql_connection_usage_percent" → component="mysql", metric="connection_usage_percent"
		component, metric := parseMetricKey(metricKey)
		severity := "warning" // default severity

		// Check tenant override (skip _state_ overrides).
		// PREVENT #656: a time-boxed override past its expires: instant is treated
		// as absent → falls through to State 2 (platform default). The value still
		// emits (with the default) so this is fail-safe (more protection, never
		// silent) and leaves the cardinality count unchanged; collectThresholdExpiries
		// emits da_config_event so a cleanup PR removes the stale YAML.
		sv, exists := overrides[metricKey]
		if exists && rec != nil {
			// #3378: this phase reads the tenant's value of every key it walks
			// — expired, switched off or unparseable included: each is its
			// verdict below.
			rec.claim(metricKey)
		}
		if exists && headLive(metricKey, defaults, sv, c.expiryReadAt(now)) { // familyHeadOff's rule
			override := sv.resolveValue(now, logf)
			if rec != nil {
				rec.noteInvalidWindows(tenant, metricKey, sv)
			}
			// State 3: disable — familyHeadOff's reading, which also
			// switches the key's family off (#3046). `disable:<severity>`
			// is not one (#3141): it falls through to the unreadable value
			// below.
			off, suffixedOff := thresholdRowDisabled(override)
			if off {
				continue
			}

			// State 1: custom value, with the optional severity suffix
			// "70:critical" (splitThresholdSeverity, #3071).
			if v, sev, ok := parseThresholdValue(override); ok {
				rows = appendWithLegacyTwin(rows, metricKey, ResolvedThreshold{
					Tenant:    tenant,
					Metric:    metric,
					Value:     v,
					Severity:  sev,
					Component: component,
				}, sink, metricKey)
				continue
			}

			// Unknown value — log warning, use default. #2377: the `:severity`
			// suffix belongs to the discarded value, so it is dropped too —
			// "7O:critical" resolves exactly like the bare "7O". #3071: so does
			// a severity no threshold rule selects ("70:high", "70:"). #3140:
			// so does a non-finite number ("NaN", "-Inf"; parseThresholdNumber).
			// With no finite default either (#3140, RefusedRootDefaults)
			// there is nothing to fall back to and the row is dropped.
			hint := suffixedHint(suffixedOff, metricKey)
			if RootDisabledDefault(defaultValue) {
				logf("WARN: unknown value %q for tenant=%s metric=%s, and the root default is disable, skipping%s", override, tenant, metricKey, hint)
				if rec != nil {
					rec.note(tenant, metricKey, NotServedValueUnparsedDropped)
				}
				continue
			}
			if BuiltinOffDefault(defaultValue) {
				logf("WARN: unknown value %q for tenant=%s metric=%s, and the platform ships no value for it, skipping%s", override, tenant, metricKey, hint)
				if rec != nil {
					rec.note(tenant, metricKey, NotServedValueUnparsedDropped)
				}
				continue
			}
			if !finiteThreshold(defaultValue) {
				logf("WARN: unknown value %q for tenant=%s metric=%s, and the root default is not a finite number, skipping%s", override, tenant, metricKey, hint)
				if rec != nil {
					rec.note(tenant, metricKey, NotServedValueUnparsedDropped)
				}
				continue
			}
			logf("WARN: unknown value %q for tenant=%s metric=%s, using default%s", override, tenant, metricKey, hint)
			if rec != nil {
				rec.note(tenant, metricKey, NotServedValueUnparsed)
			}
		}

		// State 2: use default — unless the root writes it as a value the
		// root decode refuses (#3140, #3250: refusedDefault, a NaN): the key
		// is then served like an `optional_overrides:` one, the tenant's own
		// value only, and da-guard reports the root value
		// (root_default_refused). A root `disable` of a built-in key
		// (RootDisabledDefault, #3832) is no finite number either: no row.
		if !finiteThreshold(defaultValue) {
			continue
		}
		rows = appendWithLegacyTwin(rows, metricKey, ResolvedThreshold{
			Tenant:    tenant,
			Metric:    metric,
			Value:     defaultValue,
			Severity:  severity,
			Component: component,
		}, sink, metricKey)
	}
	return rows
}

// resolveDeclaredRows resolves a tenant's overrides for keys the platform
// DECLARED without a value (#1189 / TRK-337 — `optional_overrides`). This is
// the third slot's data plane: the platform recognises the key and asserts
// nothing, so the ONLY way a row exists is that the tenant supplied a value.
//
// ⛔ There is no State 2. resolveBaseRows can fall back to a platform default
// because it iterates the defaults map; a declared key has no default by
// definition, so both of that function's State-2 entry paths (key omitted, and
// unparseable value) collapse to "emit nothing" here. That asymmetry is the
// whole point of the tier and is why `expires:` is not honoured either: expiry
// is a fail-SAFE hook that reverts an override TO the platform default, and
// reverting to nothing would take the threshold away silently — the failure
// PREVENT #656 forbids, and verbatim why resolveCriticalRows and
// resolveDimensionalRows refuse expires too. ValidateTenantKeys blocks
// `expires:` on a declared key at write time; a value that reached disk anyway
// (direct GitOps push) simply keeps applying, which is the fail-safe direction.
//
// ⚠️ Be precise about what that costs, because "the field is then decoration"
// is the natural reading and it overstates it: the refusal is a KeyValidation
// error, and logConfigStats prints every one of those on EVERY config load, so
// a GitOps-pushed expires is loudly rejected once per reload — not silent.
// What it does not get is the alertable channel: ResolveThresholdExpiriesAt
// gates on canonDefaults alone, so da_config_event{event="threshold_expired"}
// never fires for a declared key and no cleanup PR is prompted. That residual
// is real, and it is exactly the one resolveCriticalRows and
// resolveDimensionalRows already carry — consistent, not novel.
//
// ⛔ Ownership, not just membership. Every shape skipped below is ALREADY
// emitted by one of the sibling phases, and a second row with the same label
// set does not degrade one metric — it fails the whole Prometheus Gather and
// takes every family in /metrics down with it (the decode's fold, #4253,
// keeps one key per threshold). Membership alone is NOT a sufficient admission test.
//
// ⚠️ Ownership is checked on the raw key, while the row's identity is the
// POST-parseMetricKey (component, metric) pair, and that mapping is not
// injective: `foo` and `default_foo` both parse to ("default", "foo"). So a
// platform that declared `foo` while `default_foo` sat in defaults would slip
// past the skip below and produce the duplicate this comment warns about. No
// registry key has that shape (none is underscore-free, none is
// `default_`-prefixed) and it needs the platform to author both halves, so
// this is stated as a known limit rather than paid for with a per-key reparse.
func (c *ThresholdConfig) resolveDeclaredRows(tenant string, defaults map[string]float64, declared map[string]struct{}, overrides map[string]ScheduledValue, now time.Time, sink rowSink, logf func(format string, args ...any), rec *rejectRecorder) []ResolvedThreshold {
	if len(declared) == 0 {
		return nil // steady state today: nothing declared, nothing to walk
	}

	var rows []ResolvedThreshold
	// Iterate the DECLARED set, not the tenant's map: it is bounded by the
	// platform surface (25 registry keys today) while a tenant's map is not.
	for metricKey := range declared {
		sv, set := overrides[metricKey]
		if !set {
			continue // declared but unset — the dormant state, correctly silent
		}

		// resolveBaseRows already emits this key for every tenant, and would
		// produce a byte-identical label set. Nothing forbids a key from being
		// in both sets — the validator explicitly accepts that overlap.
		if _, valued := defaults[metricKey]; valued {
			continue
		}
		// resolveDimensionalRows owns dimensional keys: it serves one whose
		// base is declared (dimensionalBaseNamed, ADR-038 §11).
		if strings.Contains(metricKey, "{") {
			continue
		}
		// resolveCriticalRows owns the critical tier. It keys off
		// defaults[base], so for a declared base it drops the row — which is
		// exactly why ValidateTenantKeys refuses that shape. Emitting it here
		// would route around a deliberate refusal.
		if strings.HasSuffix(metricKey, criticalSuffix) {
			continue
		}
		// Reserved shapes. resolveBaseRows only needs four of these because it
		// walks defaults, where the tenant-only ones never appear; walking the
		// declared set can see any of them, since nothing validates the list's
		// CONTENTS yet (aliases.go says so).
		//
		// ⚠️ Every entry in these two SSOT tables starts with "_" today, so the
		// leading-underscore net further down already covers them and mutation
		// testing cannot kill these two checks independently — that is expected,
		// not an untested gap. They are kept because the SSOT is the table, not
		// the naming convention: a reserved key added without the underscore
		// would be caught here and missed by the net.
		if validReservedKeys[metricKey] {
			continue
		}
		reserved := false
		for _, prefix := range validReservedPrefixes {
			if strings.HasPrefix(metricKey, prefix) {
				reserved = true
				break
			}
		}
		if reserved || strings.HasPrefix(metricKey, "_state_") || strings.HasPrefix(metricKey, "_silent_") {
			continue
		}
		// Any other leading underscore is a typo'd reserved key (the shared key
		// verdict reads it as unregistered, ADR-038 §11) — a mistyped reserved
		// name on the platform list (`_silence_mode`). parseMetricKey maps a
		// leading-underscore key to component="default", so without this it would
		// surface as user_threshold{component="default",metric="_silence_mode"}.
		if strings.HasPrefix(metricKey, "_") {
			continue
		}

		override := sv.resolveValue(now, logf)
		if rec != nil {
			// #3378: claimed here, past the skips — a shape skipped above is
			// a sibling phase's to read or to leave unclaimed (a declared
			// `x_critical` whose base `x` has no value: resolveCriticalRows
			// drops it).
			rec.claim(metricKey)
			rec.noteInvalidWindows(tenant, metricKey, sv)
		}
		// State 3: disable — familyHeadOff's reading (a declared key has no
		// expiry: headLive), which also switches its dimensional family off
		// (#3046). For the key itself this is
		// indistinguishable in OUTPUT from "never set" — both emit nothing.
		// It is still honoured so a tenant can express intent, and so a
		// profile/inherited value can be switched off. `disable:<severity>`
		// is no disable (#3141).
		off, suffixedOff := thresholdRowDisabled(override)
		if off {
			continue
		}

		component, metric := parseMetricKey(metricKey)
		v, severity, ok := parseThresholdValue(override)
		if !ok {
			// No default to fall back to — drop it and say so, matching
			// resolveCriticalRows / resolveDimensionalRows rather than
			// resolveBaseRows (which can and does fall back).
			logf("WARN: invalid declared threshold %q for tenant=%s key=%s, skipping%s", override, tenant, metricKey, suffixedHint(suffixedOff, metricKey))
			if rec != nil {
				rec.note(tenant, metricKey, NotServedValueUnparsedDropped)
			}
			continue
		}
		rows = appendWithLegacyTwin(rows, metricKey, ResolvedThreshold{
			Tenant:    tenant,
			Metric:    metric,
			Value:     v,
			Severity:  severity,
			Component: component,
		}, sink, metricKey)
	}
	return rows
}

// criticalRowBase is resolveCriticalRows' entry test: whether an override
// key is one it serves as a critical row, and that row's base metric key
// ("mysql_connection_usage_percent_critical" → "mysql_connection_usage_percent"). The build's
// root-null report (rootNullUndeclared, #2518) asks the same function. A `_`
// key is none (`_myth_critical`, `_routing_x_critical`; baseRowsSkipKey, #3045).
func criticalRowBase(key string) (string, bool) {
	if !strings.HasSuffix(key, "_critical") || baseRowsSkipKey(key) {
		return "", false
	}
	return strings.TrimSuffix(key, "_critical"), true
}

// CriticalRowKey reports whether a root `defaults:` key is a critical default
// resolveCriticalRows serves (#4173): a `<base>_critical` key (criticalRowBase)
// with no label segment — a `<base>{…}_critical` is no tier (#2031, #3556),
// so the root serves no row for it.
func CriticalRowKey(key string) bool {
	_, critical := criticalRowBase(key)
	return critical && !strings.Contains(key, "{")
}

// resolveCriticalRows resolves a tenant's <metric>_critical tier: one
// severity=critical row per `<base>_critical` whose base the root defaults
// value, from the tenant's own value — or, when the tenant gives none, from
// the root `defaults:` `<base>_critical` (#4173): the platform's critical
// value for every tenant, which a tenant's value (its file, a subtree level,
// a profile, a root platform `tenants:` entry) replaces and its `disable`
// switches off. A tenant value the reader refuses falls back to the root's,
// as resolveBaseRows falls back to the root default. Extracted from the
// Resolve per-tenant loop (multi-tier severity scan).
//
// #1231: both maps arrive pre-canonicalized, so an old-spelled
// `mysql_cpu_critical` is already `mysql_threads_running_critical` here and
// its base lookup hits the canonical defaults view; the emit goes through
// appendWithLegacyTwin for the transition-window legacy critical row.
func (c *ThresholdConfig) resolveCriticalRows(tenant string, defaults map[string]float64, overrides map[string]ScheduledValue, now time.Time, sink rowSink, logf func(format string, args ...any), rec *rejectRecorder) []ResolvedThreshold {
	var rows []ResolvedThreshold
	for key, sv := range overrides {
		baseKey, read := criticalRowRead(key, defaults)
		if _, critical := criticalRowBase(key); !critical {
			continue
		}
		if rec != nil {
			// #3378: claimed only when the base lookup below can pass. With
			// no base value the row is dropped ("has no matching default"),
			// and the key is left for noteUnclaimed to record as
			// NotServedUnconsumed. (Since #4173 no other phase reads a
			// `_critical` key: resolveBaseRows skips one the root values.)
			if read {
				rec.claim(key)
			}
		}

		// PREVENT #656 v1: `expires:` is intentionally NOT honored on _critical
		// overrides — most have no platform default to fail-safe back to (reverting
		// would go SILENT, the very thing PREVENT avoids). A root
		// `<base>_critical` is one since #4173, but the reading stays one for
		// every `_critical`: expires here is a no-op; ValidateTenantKeys warns
		// the author. Honored only in resolveBaseRows.
		override := sv.resolveValue(now, logf)
		if rec != nil {
			rec.noteInvalidWindows(tenant, key, sv)
		}
		off, suffixedOff := thresholdRowDisabled(override)
		if off {
			continue
		}

		// Verify that the base metric exists in defaults (otherwise ignore)
		if !read {
			logf("WARN: _critical key %q has no matching default %q, skipping", key, baseKey)
			continue // unclaimed above: NotServedUnconsumed (#3378)
		}

		component, metric := parseMetricKey(baseKey)
		// The whole value is the number (no `:<severity>`: the row is
		// critical), read by the one threshold-number reader (#3140).
		v, ok := parseThresholdNumber(strings.TrimSpace(override))
		if !ok {
			// #4173: the root's critical value, when it gives one, is the
			// fallback, as the root default is the base phase's.
			if rv, has := defaults[key]; has && finiteThreshold(rv) {
				logf("WARN: invalid critical threshold %q for tenant=%s key=%s, using the root default%s", override, tenant, key, suffixedHint(suffixedOff, key))
				if rec != nil {
					rec.note(tenant, key, NotServedValueUnparsed)
				}
				v = rv
			} else {
				logf("WARN: invalid critical threshold %q for tenant=%s key=%s%s", override, tenant, key, suffixedHint(suffixedOff, key))
				if rec != nil {
					rec.note(tenant, key, NotServedValueUnparsedDropped)
				}
				continue
			}
		}
		// #3046: the base switched off switches its critical tier off. Asked
		// after the value is read, so an unreadable value is reported
		// whatever the base does.
		if c.familyHeadOff(baseKey, defaults, overrides, now) {
			if rec != nil {
				rec.note(tenant, key, NotServedBaseDisabled)
			}
			continue
		}
		rows = appendWithLegacyTwin(rows, baseKey, ResolvedThreshold{
			Tenant:    tenant,
			Metric:    metric,
			Value:     v,
			Severity:  "critical",
			Component: component,
		}, sink, key)
	}
	// #4173: the root's critical value, for every `<base>_critical` the
	// tenant gives no value of its own (any #1231 spelling: both maps are
	// canonical). Its base must be valued as for a tenant's key; a root value
	// the decode refused serves nothing (root_default_refused names it).
	for key, rv := range defaults {
		if !CriticalRowKey(key) {
			continue
		}
		baseKey, _ := criticalRowBase(key)
		if _, own := overrides[key]; own {
			continue
		}
		if _, read := criticalRowRead(key, defaults); !read || !finiteThreshold(rv) {
			continue
		}
		if c.familyHeadOff(baseKey, defaults, overrides, now) {
			continue
		}
		component, metric := parseMetricKey(baseKey)
		rows = appendWithLegacyTwin(rows, baseKey, ResolvedThreshold{
			Tenant:    tenant,
			Metric:    metric,
			Value:     rv,
			Severity:  "critical",
			Component: component,
		}, sink, key)
	}
	return rows
}

// resolveDimensionalRows resolves a tenant's dimensional overrides using the
// `metric{label="v"}` / `{label=~"re"}` syntax. A tenant's dimensional key
// does not inherit its base's scalar default (its base must be named, see
// below); a complete root `defaults:` dimensional key is the tenant's default
// for that series (#2031, below). Values use the "value:severity" suffix.
// Extracted verbatim from the Resolve per-tenant loop
// (Phase 2B / Phase 11 B1).
//
// #1231: the overrides map arrives pre-canonicalized (an old-spelled
// dimensional key is already `mysql_threads_running{...}` here, deduped on the
// FULL canonical key including the label segment), and the emit goes through
// appendWithLegacyTwin keyed on the dimensional key's BASE — so a dimensional
// override on an alias target dual-emits its legacy twin with the identical
// label set, closing the transition-window gap the base/_critical shapes
// already covered (review F1: without this, upgrading a plain override to a
// dimensional one made the legacy-identity series vanish mid-window).
//
// #2031: a dimensional key of the root `defaults:` is the default of that
// labelled series for every tenant whose map does not write the key — the
// value a subtree `_defaults.yaml` would hand down, one level shallower. It
// used to be served by resolveBaseRows as a row of its own, the whole key as
// its metric label. With that default to fall back to, a lapsed `expires:`
// override of the key is treated as absent, as resolveBaseRows does.
//
// ADR-038 §11 (#3475): a dimensional key — the tenant's or a root default —
// is served only when every label of its selector is declared under
// `dimensions:` for its base (dimensionDeclared). Any other (a misspelt base,
// a label no rule pack keeps) has no row and is not claimed, so it is
// unconsumed: the shared key verdict reads it as unread.
func (c *ThresholdConfig) resolveDimensionalRows(tenant string, defaults map[string]float64, overrides map[string]ScheduledValue, now time.Time, sink rowSink, logf func(format string, args ...any), rec *rejectRecorder) []ResolvedThreshold {
	var rows []ResolvedThreshold
	// #3046: whether the tenant switches the family of base off, asked once
	// per base (familyHeadOff); a base found off is claimed — its `disable`
	// is read, by the phase that switches its family off — which matters for
	// a base only `dimensions:` names, which no other phase reads.
	headOff := map[string]bool{}
	familyOff := func(key string) bool {
		base, _, _ := parseKeyWithLabels(key)
		off, asked := headOff[base]
		if !asked {
			off = c.familyHeadOff(base, defaults, overrides, now)
			headOff[base] = off
			if off && rec != nil {
				rec.claim(base)
			}
		}
		return off
	}
	for key, v := range defaults {
		if !dimensionalRowRead(key, c.Dimensions) {
			continue
		}
		// The tenant's own value is served below. An expired one the merge
		// left in place has nothing beneath to give way to (decideExpiry,
		// #4263): it is served, never re-judged here.
		if _, own := overrides[key]; own {
			continue
		}
		if familyOff(key) {
			continue // a root default of a family the tenant switched off
		}
		// Its parse failure is warnUnparsedRootDims' line, once per resolve.
		rows = c.appendDimensionalRow(rows, tenant, key, ScheduledValue{Default: thresholdNumberText(v)}, false, now, sink, discardLogf, nil)
	}
	for key, sv := range overrides {
		if !dimensionalRowRead(key, c.Dimensions) {
			// Not dimensional, a `_` key (#3045), or a label `dimensions:`
			// does not name (ADR-038 §11, #3475) — unconsumed.
			continue
		}
		if rec != nil {
			rec.claim(key) // #3378
		}
		rows = c.appendDimensionalRow(rows, tenant, key, sv, familyOff(key), now, sink, logf, rec)
	}
	return rows
}

func discardLogf(string, ...any) {}

// warnUnparsedRootDims logs, once per resolve rather than once per tenant,
// each root dimensional default whose labels the exporter cannot parse, so
// no tenant is served it (#2031).
func warnUnparsedRootDims(defaults map[string]float64, logf func(format string, args ...any)) {
	for key := range defaults {
		if !isDimensionalKey(key) {
			continue
		}
		if _, exact, regex := parseKeyWithLabels(key); exact == nil && regex == nil {
			logf("WARN: failed to parse dimensional key %q of the root defaults, so no tenant is served it", key)
		}
	}
}

// appendDimensionalRow appends the row (and #1231 twin) dimensional key's
// value sv serves for tenant — nothing for a disabled or unparseable value,
// nor when familyOff: the tenant switches the key's base off (#3046).
func (c *ThresholdConfig) appendDimensionalRow(rows []ResolvedThreshold, tenant, key string, sv ScheduledValue, familyOff bool, now time.Time, sink rowSink, logf func(format string, args ...any), rec *rejectRecorder) []ResolvedThreshold {
	baseKey, customLabels, regexLabels := parseKeyWithLabels(key)
	if len(customLabels) == 0 && len(regexLabels) == 0 {
		logf("WARN: failed to parse dimensional key %q for tenant=%s, skipping", key, tenant)
		return rows
	}

	// PREVENT #656 v1: `expires:` is intentionally NOT honored here — with no
	// root default to fail-safe to, reverting would go SILENT. expires is then
	// a no-op; ValidateTenantKeys warns. resolveDimensionalRows honors it for
	// a key the root `defaults:` writes (#2031).
	valStr := sv.resolveValue(now, logf)
	if rec != nil {
		rec.noteInvalidWindows(tenant, key, sv)
	}
	off, suffixedOff := thresholdRowDisabled(valStr)
	if off {
		return rows
	}

	component, metric := parseMetricKey(baseKey)
	v, severity, ok := parseThresholdValue(valStr)
	if !ok {
		logf("WARN: invalid dimensional threshold %q for tenant=%s key=%s, skipping%s", valStr, tenant, key, suffixedHint(suffixedOff, key))
		if rec != nil {
			rec.note(tenant, key, NotServedValueUnparsedDropped)
		}
		return rows
	}
	// Asked after the value is read, as resolveCriticalRows does: an
	// unreadable value is reported whatever the base does.
	if familyOff {
		if rec != nil {
			rec.note(tenant, key, NotServedBaseDisabled)
		}
		return rows
	}

	return appendWithLegacyTwin(rows, baseKey, ResolvedThreshold{
		Tenant:       tenant,
		Metric:       metric,
		Value:        v,
		Severity:     severity,
		Component:    component,
		CustomLabels: customLabels,
		RegexLabels:  regexLabels,
	}, sink, key)
}

// truncationSortKey produces a deterministic ordering key for one tenant's
// resolved thresholds, used to make the per-tenant cardinality-cap truncation
// in Resolve stable across scrapes (ADR-024 §Consequences).
//
// Two-tier contract:
//   - Tier "0" (sorts first → protected, kept under the cap): thresholds with
//     no `version` dimensional label, or version="default" — the baseline that
//     must survive truncation so the tenant never loses its un-versioned alert.
//   - Tier "1" (sorts last → dropped from the lexicographic tail first):
//     explicitly versioned thresholds (e.g. {version="v2"}). Ordering by the
//     canonical identity below guarantees the SAME version is dropped on every
//     scrape when a tenant is over the cap.
//
// The remainder of the key (component, metric, severity, sorted dimensional
// labels) makes the order total and stable so the sort result is identical
// across processes regardless of map iteration order.
//
// #1231 twin sub-ordering (review F3, WITHIN the tier contract above, which is
// unchanged): a transition-window legacy twin sorts under its CANONICAL
// identity plus a trailing twin rank — i.e. immediately after the canonical
// row it shadows. A cardinality cut landing inside the pair therefore drops
// the twin first (the only row rule packs no longer consume); a cut above the
// pair drops both together. Without this, the twin's legacy identity (e.g.
// "cpu" < "threads_running") sorted AHEAD of its canonical within the same
// tier, so an over-cap boundary could keep the unconsumed shadow and kill the
// only row with a consumer. Tier itself needs no twin handling: the twin
// copies its canonical row's labels, so their version tier is identical by
// construction.
func truncationSortKey(r ResolvedThreshold) string {
	version := r.CustomLabels["version"]
	if version == "" {
		version = r.RegexLabels["version"]
	}
	tier := "0"
	if version != "" && version != "default" {
		tier = "1"
	}

	component, metric := r.Component, r.Metric
	twinRank := "0"
	if r.legacyTwinOf != "" {
		component, metric = parseMetricKey(r.legacyTwinOf)
		twinRank = "1"
	}

	var b strings.Builder
	b.Grow(64) // pre-size: tier+component+metric+severity+labels rarely exceeds this
	b.WriteString(tier)
	b.WriteByte(0)
	b.WriteString(component)
	b.WriteByte(0)
	b.WriteString(metric)
	b.WriteByte(0)
	b.WriteString(r.Severity)
	b.WriteByte(0)
	b.WriteString(canonicalLabelKey(r.CustomLabels, r.RegexLabels))
	b.WriteByte(0)
	b.WriteString(twinRank)
	return b.String()
}

// canonicalLabelKey renders dimensional labels as a deterministic, sorted
// string (exact labels as "k=v", regex labels as "k=~v") joined by commas.
func canonicalLabelKey(custom, regex map[string]string) string {
	if len(custom) == 0 && len(regex) == 0 {
		return ""
	}
	parts := make([]string, 0, len(custom)+len(regex))
	for k, v := range custom {
		parts = append(parts, k+"="+v)
	}
	for k, v := range regex {
		parts = append(parts, k+"=~"+v)
	}
	sort.Strings(parts)
	return strings.Join(parts, ",")
}

// ResolveStateFiltersAt resolves state-based monitoring filters for all
// tenants at now. For each state filter defined in config, a tenant that does
// not write `_state_<filter_name>` gets the filter's default_state (on unless
// it is a disable word); a tenant that writes it gets the one reading of the
// value (stateValueOf, #3620): `enable` or a structured value that is on
// turns it on, a disable word or a switch that says off turns it off, and a
// value the reader does not read is NOT on (with a WARN naming tenant, key
// and value) — fail-closed: more alerts, never silenced.
//
// _state_maintenance's structured form may carry expires: past → off; not
// RFC3339 → the setting is ignored and the filter is not emitted for that
// tenant (#2000: fail-closed — never mute without an end).
//
// Returns the list of enabled state filters to expose as Prometheus metrics.
func (c *ThresholdConfig) ResolveStateFiltersAt(now time.Time) []ResolvedStateFilter {
	return c.resolveStateFiltersAt(now, log.Printf)
}

// resolveStateFiltersAt is ResolveStateFiltersAt with its WARN sink as a
// parameter (#2467, same shape as resolveAtWithStats); nil = silent.
func (c *ThresholdConfig) resolveStateFiltersAt(now time.Time, logf func(format string, args ...any)) []ResolvedStateFilter {
	if logf == nil {
		logf = func(string, ...any) {}
	}
	var result []ResolvedStateFilter

	if len(c.StateFilters) == 0 {
		return result
	}

	for filterName, filter := range c.StateFilters {
		severity := filter.Severity
		if severity == "" {
			severity = "warning"
		}

		// default_state: "disable" → 預設關閉，需明確 enable
		// default_state: "" 或 "enable" → 預設開啟 (向後相容)
		defaultEnabled := !isDisabled(strings.TrimSpace(strings.ToLower(filter.DefaultState)))

		for tenant, overrides := range c.Tenants {
			stateKey := "_state_" + filterName
			// A tenant-side null is no key (tenantReserved, #3341): the
			// filter follows default_state.
			if sv, exists := tenantReserved(overrides, stateKey); exists {
				// #3620: the one reading. A value it does not read (and #2000's
				// invalid expires) is not on, with a WARN — never the
				// default_state, never on.
				r := stateValueOf(filterName, sv)
				if w := r.warn(tenant, filterName, strings.TrimSpace(sv.Default)); w != "" {
					logf("%s", w)
				}
				if !r.onAt(now) {
					continue
				}
			} else if !defaultEnabled {
				continue // 無覆寫 + 預設關閉 = 跳過
			}

			result = append(result, ResolvedStateFilter{
				Tenant:     tenant,
				FilterName: filterName,
				Severity:   severity,
			})
		}
	}

	return result
}

// maintenanceExpiresIgnoredWarn is the one WARN text for an unparseable
// _state_maintenance expires (#2000), shared by ResolveStateFiltersAt and
// ResolveMaintenanceExpiriesAt so the two call sites cannot drift apart.
func maintenanceExpiresIgnoredWarn(tenant, expires string, err error) string {
	return fmt.Sprintf("WARN: invalid expires %q in _state_maintenance for tenant=%s: %v — expires is not RFC3339 (e.g. 2026-07-01T00:00:00Z), so this _state_maintenance setting is IGNORED (maintenance not active) until it is fixed", expires, tenant, err)
}

// ResolveSilentModesAt resolves silent mode preferences for all tenants at
// now. Supports both scalar format ("warning"/"critical"/"all"/"disable")
// and structured format ({target, expires, reason}).
//
// When expires is set and in the past (relative to `now`), the entry is marked Expired=true
// and the sentinel metric should NOT be emitted (silent mode auto-deactivates).
// When expires is set but is not RFC3339, the structured setting is ignored
// entirely — no entry, so nothing is silenced (#2000: fail-closed).
// The caller (collector) uses Expired entries to emit da_config_event instead.
//
// Returns one ResolvedSilentMode per tenant+severity combination.
// "all" expands to two entries: one for "warning" and one for "critical".
func (c *ThresholdConfig) ResolveSilentModesAt(now time.Time) []ResolvedSilentMode {
	return c.resolveSilentModesAt(now, log.Printf)
}

// resolveSilentModesAt is ResolveSilentModesAt with its WARN sink as a
// parameter (#2467); nil = silent.
func (c *ThresholdConfig) resolveSilentModesAt(now time.Time, logf func(format string, args ...any)) []ResolvedSilentMode {
	if logf == nil {
		logf = func(string, ...any) {}
	}
	var result []ResolvedSilentMode

	for tenant, overrides := range c.Tenants {
		sv, exists := tenantReserved(overrides, "_silent_mode")
		if !exists {
			continue // Normal mode (default) — no silent entries
		}

		// One reading of the value, shared with silentModeProblem (#3227).
		r := silentModeOf(sv)
		r.logWarn(logf, tenant)
		if r.kind != silentModeActive {
			continue
		}
		expired := r.hasExpires && now.After(r.expires)
		result = append(result, resolveSilentTarget(tenant, r.target, r.expires, r.reason, expired)...)
	}

	return result
}

// resolveSilentTarget expands a target string into ResolvedSilentMode entries.
func resolveSilentTarget(tenant, target string, expires time.Time, reason string, expired bool) []ResolvedSilentMode {
	base := ResolvedSilentMode{
		Tenant:  tenant,
		Expires: expires,
		Reason:  reason,
		Expired: expired,
	}
	switch target {
	case "warning":
		e := base
		e.TargetSeverity = "warning"
		return []ResolvedSilentMode{e}
	case "critical":
		e := base
		e.TargetSeverity = "critical"
		return []ResolvedSilentMode{e}
	case "all":
		w := base
		w.TargetSeverity = "warning"
		c := base
		c.TargetSeverity = "critical"
		return []ResolvedSilentMode{w, c}
	default:
		return nil
	}
}

// ResolveMaintenanceExpiriesAt resolves maintenance mode expiry state for all
// tenants at now. Only returns entries for tenants whose structured
// _state_maintenance is on with an expires field (stateValueOf, #3620: not
// one whose switch says off, nor one the reader does not read). Used by the collector to
// emit da_config_event when maintenance mode expires.
func (c *ThresholdConfig) ResolveMaintenanceExpiriesAt(now time.Time) []ResolvedMaintenanceExpiry {
	return c.resolveMaintenanceExpiriesAt(now, true, log.Printf)
}

// ResolveMaintenanceExpiriesAfterStateFiltersAt is ResolveMaintenanceExpiriesAt
// for a caller that has already run ResolveStateFiltersAt over the same config
// in the same pass — the collector's scrape, through OperationalStatesAt.
//
// When the config declares `state_filters.maintenance`, ResolveStateFiltersAt
// has already parsed every tenant's structured _state_maintenance and logged
// its parse / invalid-expires WARN, so this reading stays quiet about them;
// otherwise ResolveStateFiltersAt never reached those values and this reading
// is the one that logs. Either way one scrape prints each such WARN once
// (#2426). The returned entries are identical to ResolveMaintenanceExpiriesAt's.
func (c *ThresholdConfig) ResolveMaintenanceExpiriesAfterStateFiltersAt(now time.Time) []ResolvedMaintenanceExpiry {
	return c.ResolveMaintenanceExpiriesAfterStateFiltersAtLogf(now, log.Printf)
}

// ResolveMaintenanceExpiriesAfterStateFiltersAtLogf is
// ResolveMaintenanceExpiriesAfterStateFiltersAt with the WARN sink as a
// parameter; nil = silent (OperationalStatesAtLogf's rule: a parameter, not
// a process-global switch). The entries are identical whatever the sink.
func (c *ThresholdConfig) ResolveMaintenanceExpiriesAfterStateFiltersAtLogf(now time.Time,
	logf func(format string, args ...any)) []ResolvedMaintenanceExpiry {
	_, stateFiltersWarned := c.StateFilters[maintenanceFilterName]
	return c.resolveMaintenanceExpiriesAt(now, !stateFiltersWarned, logf)
}

// resolveMaintenanceExpiriesAt resolves the expiries; warn=false skips the
// WARNs for values ResolveStateFiltersAt has already logged. Both readers
// classify a tenant's _state_maintenance with stateValueOf (#3620), so they
// cannot disagree about a value: an expiry entry exists exactly for a value
// that reading turns on with an expires — none for a switch that says off,
// a value it does not read, or #2000's invalid expires. ResolveStateFiltersAt
// logs a structured value's WARN exactly when the maintenance filter is
// declared; otherwise this reading is the one that logs it (a scalar's WARN
// is the state-filter reader's alone: a scalar has no expiry).
func (c *ThresholdConfig) resolveMaintenanceExpiriesAt(now time.Time, warn bool,
	logf func(format string, args ...any)) []ResolvedMaintenanceExpiry {
	if logf == nil {
		warn = false
	}
	var result []ResolvedMaintenanceExpiry

	for tenant, overrides := range c.Tenants {
		sv, exists := tenantReserved(overrides, "_state_"+maintenanceFilterName)
		if !exists {
			continue
		}

		r := stateValueOf(maintenanceFilterName, sv)
		if warn && r.structured {
			if w := r.warn(tenant, maintenanceFilterName, strings.TrimSpace(sv.Default)); w != "" {
				logf("%s", w)
			}
		}
		if r.kind != stateValueOn || !r.hasExpires {
			continue
		}
		// #3639: expires does not limit the recurring windows — say so, on
		// every scrape like the other value WARNs, once it has passed, so a
		// "maintenance until X" is not read as over while the
		// maintenance_expired event says it is. Gated on the sink, NOT on
		// warn: warn only dedupes the parse WARNs ResolveStateFiltersAt
		// already printed, and it never prints this one — gated on warn, it
		// would be silent exactly when a declared maintenance filter makes
		// the windows matter.
		if logf != nil && now.After(r.expires) && len(r.windows) > 0 {
			logf("WARN: _state_maintenance for tenant=%s: expires %s has passed, but its %d recurring window(s) still switch maintenance on — expires does not limit them; remove recurring to end them",
				tenant, r.expiresText, len(r.windows))
		}

		result = append(result, ResolvedMaintenanceExpiry{
			Tenant:  tenant,
			Expires: r.expires,
			Reason:  r.reason,
			Expired: now.After(r.expires),
		})
	}

	return result
}

// ResolveThresholdExpiriesAt resolves time-boxed threshold expiry state for
// all tenants at now (PREVENT #656). Used by the collector to emit
// da_config_event when a loosened threshold's TTL lapses. v1: base standard
// metrics only.
func (c *ThresholdConfig) ResolveThresholdExpiriesAt(now time.Time) []ResolvedThresholdExpiry {
	return c.ResolveThresholdExpiriesAtLogf(now, log.Printf)
}

// ResolveThresholdExpiriesAtLogf is ResolveThresholdExpiriesAt with the WARN
// sink as a parameter; nil = silent. The entries are identical whatever the
// sink.
func (c *ThresholdConfig) ResolveThresholdExpiriesAtLogf(now time.Time, logf func(format string, args ...any)) []ResolvedThresholdExpiry {
	if logf == nil {
		logf = discardLogf
	}
	var result []ResolvedThresholdExpiry
	// #4263: a config built from a tree decided its `expires:` where it
	// merged them (decideExpiry): the values that give way, at any layer.
	if c.expiry != nil {
		// Read where the resolver reads `expires:` (expiryReadAt: the
		// build's instant). One event per key all the same, the one the
		// tenant got — decideExpiry lists it first: one series twice fails
		// the whole Gather, so the guard does not rest on how the list was
		// built.
		readAt := c.expiryReadAt(now)
		named := map[string]bool{}
		for _, e := range c.expiry.events {
			e.Expired = !e.Expires.After(readAt)
			if e.Expired {
				canon, _ := canonicalKeyFor(e.MetricKey)
				if named[e.Tenant+"\x00"+canon] {
					continue
				}
				named[e.Tenant+"\x00"+canon] = true
			}
			result = append(result, e)
		}
		// An `expires:` that does not parse never takes effect (fail-open)
		// and names no event; it is logged, as before the decision moved.
		for tenant, overrides := range c.Tenants {
			eachUnparsedExpiry(overrides, func(metricKey, text string, err error) {
				logf("WARN: invalid expires %q in threshold %q for tenant=%s: %v", text, metricKey, tenant, err)
			})
		}
		return result
	}
	// #1231: membership goes through the same canonical view as
	// Resolve — an old-spelled override whose default has already
	// been renamed still HAS its expiry honored by resolveBaseRows, so the
	// da_config_event for it must keep emitting too (skipping here would be a
	// silent gap: value reverts, cleanup alert never fires).
	canonDefaults := c.Defaults // keyed canonically by the decode (#4253)
	for tenant, overrides := range c.Tenants {
		for metricKey, sv := range overrides {
			if sv.Expiry == nil || sv.Expiry.Expires == "" {
				continue
			}
			// v1 scope: expires is honored only on base standard metrics — those
			// with a platform default to fail-safe back to (resolveBaseRows is the
			// only resolution path with the expiry hook). Reserved keys, dimensional
			// ({...}), _critical variants and custom alerts are NOT in defaults →
			// skipped here so we never emit an expiry event for a threshold whose
			// value won't actually revert. The same promise covers the dedup-loser
			// case below: a deprecated-spelled entry whose canonical sibling is
			// ALSO set never governed the value at all. ValidateTenantKeys warns on
			// out-of-scope expires so it isn't a silent no-op.
			canonKey, wasAlias := canonicalKeyFor(metricKey)
			// #1231 review F2: same-map conflict — resolve's canonical-wins dedup
			// ignores this entry entirely, so its lapsed expires reverts nothing.
			// Emitting "expired and auto-reverted" here would page the tenant
			// about a value that was never in effect. Mirrors ValidateTenantKeys'
			// conflict notice, which already tells the author to delete the entry.
			if wasAlias {
				if _, canonAlsoSet := overrides[canonKey]; canonAlsoSet {
					continue
				}
			}
			// A `_` key is no base row wherever it is declared
			// (baseRowsSkipKey, #3045): nothing reverts.
			if !expiryHonoured(canonKey, canonDefaults) || baseRowsSkipKey(canonKey) {
				continue
			}
			t, err := time.Parse(time.RFC3339, sv.Expiry.Expires)
			if err != nil {
				logf("WARN: invalid expires %q in threshold %q for tenant=%s: %v", sv.Expiry.Expires, metricKey, tenant, err)
				continue
			}
			result = append(result, ResolvedThresholdExpiry{
				Tenant:      tenant,
				MetricKey:   metricKey,
				Expires:     t,
				ExpiresText: sv.Expiry.Expires,
				Reason:      sv.Expiry.Reason,
				Expired:     now.After(t),
			})
		}
	}
	return result
}

// ResolveSeverityDedup resolves severity deduplication preferences for all tenants.
// Default: "enable" (backward compatible — suppress warning notification when critical fires).
// Tenants can set _severity_dedup: "disable" to receive both notifications.
//
// Returns one ResolvedSeverityDedup per tenant where mode="enable".
// Tenants with "disable" produce no entry (sentinel alert won't fire → no inhibit).
func (c *ThresholdConfig) ResolveSeverityDedup() []ResolvedSeverityDedup {
	return c.ResolveSeverityDedupLogf(log.Printf)
}

// ResolveSeverityDedupLogf is ResolveSeverityDedup with the WARN sink as a
// parameter; nil = silent. The entries are identical whatever the sink.
func (c *ThresholdConfig) ResolveSeverityDedupLogf(logf func(format string, args ...any)) []ResolvedSeverityDedup {
	if logf == nil {
		logf = discardLogf
	}
	var result []ResolvedSeverityDedup

	for tenant, overrides := range c.Tenants {
		sv, exists := tenantReserved(overrides, "_severity_dedup")
		if !exists {
			// Default: enable (backward compatible); a tenant-side null too
			// (tenantReserved, #3341) — no "unknown value" WARN.
			result = append(result, ResolvedSeverityDedup{Tenant: tenant, Mode: "enable"})
			continue
		}

		val := strings.TrimSpace(strings.ToLower(sv.Default))
		switch val {
		case "enable", "enabled", "on", "true":
			result = append(result, ResolvedSeverityDedup{Tenant: tenant, Mode: "enable"})
		case "disable", "disabled", "off", "false":
			// No entry → sentinel won't fire → no inhibit → both notifications sent
			continue
		default:
			logf("WARN: unknown severity_dedup value %q for tenant=%s, defaulting to enable (valid: enable, disable)", val, tenant)
			result = append(result, ResolvedSeverityDedup{Tenant: tenant, Mode: "enable"})
		}
	}

	return result
}

// severityDedupModeOf is how the exporter reads one `_severity_dedup`
// value: ResolveSeverityDedupLogf itself, on a config of one tenant holding
// it — so the `severity_dedup` value check (#3591) refuses exactly what the
// resolver does not read, with no second word list. val is the value as the
// resolver compares it; mode is "enable" or "disable", or "" for a value the
// resolver does not read (it serves enable and writes a WARN).
func severityDedupModeOf(sv ScheduledValue) (val, mode string) {
	val = strings.TrimSpace(strings.ToLower(sv.Default))
	warned := false
	c := ThresholdConfig{Tenants: map[string]map[string]ScheduledValue{"": {"_severity_dedup": sv}}}
	got := c.ResolveSeverityDedupLogf(func(string, ...any) { warned = true })
	switch {
	case warned:
		return val, ""
	case len(got) == 0:
		return val, "disable"
	}
	return val, "enable"
}

// severityDedupProblem is the `severity_dedup` check's problem: "" for a
// value severityDedupModeOf reads — a null too, which the resolver reads as
// no key.
func severityDedupProblem(sv ScheduledValue) string {
	if _, mode := severityDedupModeOf(sv); mode == "" {
		return "unknown severity_dedup value (valid: enable, disable)"
	}
	return ""
}

// severityDedupReading is the `severity_dedup` check's reading: the mode,
// and for a value the resolver does not read the text itself — two such
// values are alike only when they are the same text, or a write could
// replace one unread value with another and get a NOTICE (as
// stateFilterValueReading).
func severityDedupReading(sv ScheduledValue) any {
	if sv.deleted {
		return "deleted"
	}
	val, mode := severityDedupModeOf(sv)
	if mode == "" {
		return "unread|raw=" + val
	}
	return mode
}

// ResolveMetadata returns metadata for ALL tenants unconditionally.
// Tenants without _metadata get empty strings — every tenant has a
// tenant_metadata_info series for alert annotations to query (#3483).
//
// _metadata is stored as a re-serialized YAML string in ScheduledValue.Default
// (arbitrary mapping path in UnmarshalYAML). We parse it back into TenantMetadata.
// The value is already every layer's merged per key — the root platform
// files' `tenants:` entries and the tenant file (#2370, overlayTenantLayer).
func (c *ThresholdConfig) ResolveMetadata() []ResolvedMetadata {
	return c.ResolveMetadataLogf(log.Printf)
}

// ResolveMetadataLogf is ResolveMetadata with the WARN sink as a parameter;
// nil = silent (tenantMetadataOf's own rule). The entries are identical
// whatever the sink.
func (c *ThresholdConfig) ResolveMetadataLogf(logf func(format string, args ...any)) []ResolvedMetadata {
	var result []ResolvedMetadata

	for tenant, overrides := range c.Tenants {
		meta, _ := tenantMetadataOf(tenant, overrides, logf)
		result = append(result, meta)
	}

	// Sort by tenant name for deterministic output
	sort.Slice(result, func(i, j int) bool {
		return result[i].Tenant < result[j].Tenant
	})

	return result
}

// tenantMetadataOf is ResolveMetadata for one tenant's merged overrides,
// shared with MetadataResolver (#2830) so the tenant-api reads `_metadata`
// with this decode. The value is decoded into TenantMetadata: a non-string
// scalar is read as its text, and a decode error leaves every field empty
// (logf receives the WARN; nil = silent). decoded is false exactly then.
func tenantMetadataOf(tenant string, overrides map[string]ScheduledValue, logf func(format string, args ...any)) (meta ResolvedMetadata, decoded bool) {
	meta = ResolvedMetadata{Tenant: tenant}
	sv, exists := overrides["_metadata"]
	if !exists || sv.Default == "" {
		return meta, true
	}
	tm, err := decodeTenantMetadata(sv)
	if err != nil {
		// The string form is named once per config commit (the
		// da_config_metadata_string_form WARN, #2859), not on every scrape.
		if logf != nil && err != errMetadataString {
			logf("WARN: tenant=%s: failed to parse _metadata: %v", tenant, err)
		}
		return meta, false
	}
	meta.RunbookURL = tm.RunbookURL
	meta.Owner = tm.Owner
	meta.Tier = tm.Tier
	meta.Environment = tm.Environment
	meta.Region = tm.Region
	meta.Domain = tm.Domain
	meta.Tags = tm.Tags
	meta.Groups = tm.Groups
	return meta, true
}

// KeyValidation is the two-channel result of ValidateTenantKeys (#1231 c2).
//
// Errors carries everything that gates a tenant-api write (gitops/writer.go
// turns any entry into ErrValidation). Notices carries advisory,
// never-blocking messages (deprecated-key alias notices, and a reserved
// value a write left as it was — see Ratchet), so a tenant whose config
// still uses an old spelling keeps writing successfully during the
// transition window while being told to migrate.
//
// ⛔ Whether any reader reads a key — an unknown or misspelt key, an
// unregistered `_` key, a `_critical` or dimensional key whose base has no
// platform value — is NOT judged here: that is the shared key verdict's
// (ADR-038 §11; the readers' own report through da-guard). Only the checks on
// a key's VALUE and spelling are.
//
// Values repeats, one finding each, the Errors entries that are about a
// reserved key's VALUE (CheckReservedValue), a reserved key's schedule
// (#3269) or a threshold key's value the row resolvers refuse
// (thresholdRefusalIn, #3267). They are in Errors too, so a
// caller that does not Ratchet stays strict; Ratchet is how a write gate
// lets a value already on disk through when the write leaves it as the
// exporter reads it.
//
// A named struct (not a bare ([]string, []string) pair) on purpose: a
// positional swap at a call site would compile clean and silently invert the
// gate semantics.
type KeyValidation struct {
	Errors  []string       // blocking channel: bad expires, version-label violations, an unknown _profile, a reserved value the exporter ignores, ...
	Notices []string       // advisory channel: #1231 deprecation notices, ratcheted reserved values; MUST never block a write
	Values  []ValueFinding // the Errors entries about a reserved or threshold value, for Ratchet (#3227, #3267)
	// KeyChecks is, one record each, the Errors entries about a dimensional
	// key's `version` label (ADR-024 §1) and the Notices about a retired
	// key spelling (#1231) — each entry is its record's Message: the two key
	// checks da-guard served-values hands the CI readers (key_checks), which
	// no longer judge keys themselves (ADR-038 §11).
	KeyChecks []KeyCheck
}

// ValidateTenantKeys checks the values and spellings of all tenant config keys
// (see KeyValidation): Errors lists what a write must not carry (a bad
// `expires:`, a `version` label, a reserved value the exporter ignores, an
// unknown `_profile`); Notices lists non-blocking deprecation advisories
// (#1231). Whether any reader reads a key is the shared key verdict's
// (ADR-038 §11), not this function's.
//
// Alias handling mirrors the resolve boundary: each key is canonicalized
// first (exact-match table, never prefix-match) and validated under its
// canonical spelling against a canonical defaults view — so messages for
// aliased keys name the NEW key, and the paired notice ties old→new. When
// both spellings appear in the same map, the canonical entry wins and the
// deprecated one is reported as ignored (matching resolve's dedup).
func (c *ThresholdConfig) ValidateTenantKeys() KeyValidation {
	return c.validateTenantKeys()
}

// validateTenantKeys is ValidateTenantKeys' body, shared with the tenant-api
// merge core (TenantMerge.ValidateTenantKeys).
//
// ⚠️ There used to be an `aliasShadow` hook here (#2208): a tenant's legacy
// key whose canonical spelling a root platform file supplied was reported as
// "not applied", because the platform's canonical spelling won. #2368 made
// the tenant win across spellings on every plane, so no layer can shadow a
// tenant key any more; the hook and its "not applied" notice were removed
// rather than left describing a merge that no longer happens.
func (c *ThresholdConfig) validateTenantKeys() KeyValidation {
	v := KeyValidation{Notices: c.defaultsKeyNotices()}
	o := c.validateOverrideKeys()
	v.Errors = append(v.Errors, o.Errors...)
	v.Notices = append(v.Notices, o.Notices...)
	v.Values = append(v.Values, o.Values...)
	v.KeyChecks = append(v.KeyChecks, o.KeyChecks...)
	return v
}

// defaultsKeyNotices is ValidateTenantKeys' defaults-side check: the
// messages about c.Defaults, which name no tenant.
func (c *ThresholdConfig) defaultsKeyNotices() []string {
	var out []string
	// Defaults-side conflict: both spellings of the same threshold present.
	// Resolve lets the canonical entry win and ignores the deprecated one —
	// say so, or the losing value would just silently never apply.
	// (A defaults map carrying ONLY the old spelling is the expected
	// pre-migration state during the transition window — no notice for that;
	// the platform-side rename is its own tracked commit in #1231.)
	// #4253: the decode folded both lines into one (foldSpellings); the fold
	// record says which was kept and which was folded away.
	for canon, f := range c.rootFolds {
		switch {
		case f.folded == "":
		case f.written == "":
			out = append(out, fmt.Sprintf(
				"NOTICE: defaults: deprecated key %q is ignored because its replacement %q is also set — remove %q (#1231 rename)",
				f.folded, canon, f.folded))
		default:
			out = append(out, fmt.Sprintf(
				"NOTICE: defaults: %q is refused, so the deprecated %q beside it is served — fix %q and remove %q (#1231 rename)",
				canon, f.written, canon, f.written))
		}
	}
	sort.Strings(out)
	return out
}

// KeyValidationByTenant is ValidateTenantKeys split by what each message is
// about, for a caller that may tell a reader only about some tenants
// (tenant-api, #3039): a file can declare several tenants, and a message
// about one names it and its keys.
type KeyValidationByTenant struct {
	// Platform is the messages about the platform defaults; they name no
	// tenant.
	Platform KeyValidation
	// Tenants is, per tenant c.Tenants declares, the messages about it.
	Tenants map[string]KeyValidation
}

// ValidateTenantKeysByTenant is ValidateTenantKeys split by tenant: the same
// messages, each under the tenant it is about.
func (c *ThresholdConfig) ValidateTenantKeysByTenant() KeyValidationByTenant {
	out := KeyValidationByTenant{
		Platform: KeyValidation{Notices: c.defaultsKeyNotices()},
		Tenants:  make(map[string]KeyValidation, len(c.Tenants)),
	}
	for tid, keys := range c.Tenants {
		one := c.tenantLayer(tid, keys)
		out.Tenants[tid] = one.validateOverrideKeys()
	}
	return out
}

// tenantLayer is c with keys as tenant tid's whole map and no other tenant:
// the one-tenant copy a key check judges a layer on (ValidateTenantKeysByTenant,
// TenantMerge's own, platform and profile layers). Every root field —
// `defaults:`, `optional_overrides:`, `dimensions:`, profiles — comes along
// by copying c whole, so a check reading one of them reads the tree's value,
// not an empty one: a copy that named its fields dropped `dimensions:` and
// judged a dimensional row no one serves (#3684).
func (c *ThresholdConfig) tenantLayer(tid string, keys map[string]ScheduledValue) ThresholdConfig {
	layer := *c
	if layer.universeTenants == nil {
		layer.universeTenants = c.Tenants
	}
	layer.Tenants = map[string]map[string]ScheduledValue{tid: keys}
	return layer
}

// validateOverrideKeys is ValidateTenantKeys without the defaults-side
// check: every message it returns is about one entry of c.Tenants. Split out
// for the tenant-api merge core (#2208), which judges a root platform file's
// per-tenant entries on their own and must not repeat the defaults-side
// notice once per platform file.
func (c *ThresholdConfig) validateOverrideKeys() KeyValidation {
	var v KeyValidation
	// keyCheck records c in KeyChecks and its Message in Errors (a `version`
	// label) or Notices (a retired spelling).
	keyCheck := func(c KeyCheck) {
		if c.Kind.IsRenamed() {
			v.Notices = append(v.Notices, c.Message())
		} else {
			v.Errors = append(v.Errors, c.Message())
		}
		v.KeyChecks = append(v.KeyChecks, c)
	}
	canonDefaults := c.Defaults // keyed canonically by the decode (#4253)
	// The platform surface is TWO sets, not one (#1189 / TRK-337): keys the
	// platform gives a value to (defaults), and keys it merely RECOGNISES
	// (optional_overrides — declared, tenant-settable, platform asserts
	// nothing). Both go through the same canonicalization, or a deprecated
	// spelling on the declared list would silently never match.
	canonOptional := canonicalizeOptionalOverrides(c.OptionalOverrides)

	for tenant, overrides := range c.Tenants {
		// #3502: the map as /metrics reads it — of two spellings of one
		// dimensional key, the one served (normalizeKeys) — so a dead entry
		// is judged on the value served, not on a spelling that loses.
		normalized, _ := normalizeKeys(overrides)
		// Validate _profile reference (v1.12.0)
		// Note: applyProfiles() also warns on unknown profiles during merging.
		// This check ensures validation is complete even if applyProfiles is skipped.
		if sv, exists := overrides["_profile"]; exists {
			if problem := unknownProfileProblem(c.Profiles, sv); problem != "" {
				v.Errors = append(v.Errors, fmt.Sprintf("WARN: tenant=%s: _profile %q %s",
					tenant, strings.TrimSpace(sv.Default), problem))
			}
		}

		for key, sv := range overrides {
			// #4253: the decode folded the retired spelling into the
			// canonical key (foldSpellings); what was written is the line's
			// fold record. Notices only, never an error.
			if f := sv.fold; f != nil {
				switch {
				case f.written != "" && f.folded != "":
					keyCheck(newKeyCheck(KeyCheckRenamedOverRefused, tenant, f.written, key, ""))
				case f.written != "":
					if head, labels := splitKeyHead(key); labels != "" && DimensionBaseRefused(head) {
						keyCheck(newKeyCheck(KeyCheckRenamedCriticalDimensional, tenant, f.written, key, ""))
					} else {
						keyCheck(newKeyCheck(KeyCheckRenamed, tenant, f.written, key, ""))
					}
				case f.folded != "":
					keyCheck(newKeyCheck(KeyCheckRenamedShadowed, tenant, f.folded, key, ""))
				}
			}
			// #1231 alias canonicalization — BEFORE any other check, mirroring
			// the resolve boundary. Aliased keys get a notice (never an error);
			// validation below then runs on the canonical spelling.
			canonKey, wasAlias := canonicalKeyFor(key)
			if wasAlias {
				if _, canonAlsoSet := overrides[canonKey]; canonAlsoSet {
					// Same-map conflict: resolve ignores this entry entirely
					// (canonical wins), so don't validate it either — the
					// canonical sibling gets validated on its own turn.
					keyCheck(newKeyCheck(KeyCheckRenamedShadowed, tenant, key, canonKey, ""))
					continue
				}
				if head, labels := splitKeyHead(canonKey); labels != "" && DimensionBaseRefused(head) {
					// #3556: the new spelling serves no row either — a
					// `_critical` tier takes no dimensions — so it is no fix.
					keyCheck(newKeyCheck(KeyCheckRenamedCriticalDimensional, tenant, key, canonKey, ""))
				} else {
					keyCheck(newKeyCheck(KeyCheckRenamed, tenant, key, canonKey, ""))
				}
			}

			// #3045: a `_` key the registry does not list is read in no layer;
			// whether that refuses it is the shared key verdict's (ADR-038 §11),
			// and none of the value checks below applies to it.
			if IsUnregisteredUnderscoreKey(canonKey) {
				continue
			}

			// PREVENT #656 v1: `expires:` is honored only on base standard metrics
			// (resolveBaseRows is the only resolution path with the fail-safe hook).
			// Warn when it appears elsewhere (silent no-op) or is malformed (would
			// never auto-revert) — fail-loud per dev-rule #5.
			//
			// #3269: not on a reserved key's schedule — the reserved branch
			// below refuses it as one finding (scheduledReserved), naming
			// every field the readers ignore, with the ratchet a value
			// finding gets. Two messages for one value would be one too many.
			if sv.Expiry != nil && sv.Expiry.Expires != "" && !scheduledReserved(canonKey, sv) {
				// ⛔ Order matters, and it is defaults-first — matching the
				// _critical branch below. Nothing forbids a key from being in
				// BOTH sets (mergePartialInto only unions the list; no schema
				// or loader cross-checks it against defaults), and a key that
				// HAS a platform value has something to revert to no matter
				// what else names it. Checking declared first would refuse a
				// perfectly good time-boxed override while telling the author
				// "there is no default to revert to" about a key whose default
				// is right there — and would refuse it while
				// ResolveThresholdExpiriesAt (which gates on canonDefaults
				// alone) still emitted its expiry event, splitting the very
				// pair the contract test below exists to hold together.
				if c.expiryCanLapse(tenant, canonKey, canonDefaults) && !baseRowsSkipKey(canonKey) {
					if _, err := time.Parse(time.RFC3339, sv.Expiry.Expires); err != nil {
						v.Errors = append(v.Errors, fmt.Sprintf(
							"WARN: tenant=%s: invalid `expires:` %q on %q (need RFC3339 e.g. 2026-07-01T00:00:00Z) — override will NOT auto-revert", tenant, sv.Expiry.Expires, canonKey))
					}
				} else if _, valued := canonDefaults[canonKey]; valued && BuiltinOff(canonKey) {
					// #4163: the built-in layer values the key off — the
					// declared key's case, reached through the layer instead of
					// the list, refused for the reason given below.
					v.Errors = append(v.Errors, fmt.Sprintf(
						"WARN: tenant=%s: `expires:` on %q is refused — the platform ships no value for %q, so there is no default to revert to: on expiry the threshold would have NO value and the alert would go silent. Remove `expires:`; delete the override itself when you want it gone.",
						tenant, canonKey, canonKey))
				} else if _, isDeclared := canonOptional[canonKey]; isDeclared {
					// ⛔ Declared keys are refused their OWN message rather than
					// folded into the generic out-of-scope one below, because
					// this is the single shape where `expires:` looks like it
					// ought to work: the platform names the key, so an author
					// reasonably expects the time-boxing base metrics get.
					//
					// It cannot work. `expires:` is a fail-SAFE hook — it
					// reverts an override TO the platform default
					// (resolveBaseRows is the only path carrying it). A
					// declared key has no platform value to revert to, so
					// lapsing leaves the threshold with no value at all —
					// whatever the tenant was getting stops, and the alert
					// goes quiet with nothing said. That is the silent revert
					// PREVENT #656 forbids, and it is verbatim why
					// resolveCriticalRows and resolveDimensionalRows refuse
					// expires too — declared keys are the fourth member of
					// that same "nothing to fall back to" family.
					v.Errors = append(v.Errors, fmt.Sprintf(
						"WARN: tenant=%s: `expires:` on %q is refused — %q is declared without a platform value (optional_overrides), so there is no default to revert to: on expiry the threshold would have NO value and the alert would go silent. Remove `expires:`; delete the override itself when you want it gone.",
						tenant, canonKey, canonKey))
				} else {
					// #4263: nothing beneath the value serves the key and the
					// root gives it no number (expiryCanLapse).
					v.Errors = append(v.Errors, fmt.Sprintf(
						"WARN: tenant=%s: `expires:` on %q is refused — nothing else gives %q a value (no other layer writes it and the root `defaults:` gives it no number), so on expiry the threshold would have NO value and the alert would go silent. Remove `expires:`, or give %q a value at the root.", tenant, canonKey, canonKey, canonKey))
				}
			}

			// #1822: the shape and the platform key it is judged against come
			// from overrideKeyShape, which PlatformKeyFor (da-guard key-refs)
			// shares, so "which metric does this key belong to" has one answer.
			// ADR-038 §11: whether any reader reads the key — an unknown key, a
			// `_routing` key the generator does not read, a `_critical` or
			// dimensional key whose base has no platform value — is the shared
			// key verdict's; only the value checks are judged here.
			shape, _ := overrideKeyShape(canonKey)
			if shape == shapeReserved {
				// #3227: a value the exporter's reader ignores (`_silent_mode:
				// purple`) is refused where it is written, by that reader's own
				// judgement. Written to Errors AND Values: a caller that does
				// not Ratchet stays strict.
				problem := CheckReservedValue(canonKey, sv)
				if problem == "" && canonKey == partitionOwnersKey {
					// #4391: whether each entry's tenant exists, and is not
					// this one, is judged against the whole tree's tenants.
					problem = partitionOwnersFullProblem(tenant, sv, c.tenantUniverse())
				}
				if problem != "" {
					f := newValueFinding(tenant, canonKey, sv, problem)
					v.Errors = append(v.Errors, f.Message)
					v.Values = append(v.Values, f)
				}
				// #3269: a schedule on a reserved key is read by no one —
				// every reader takes the `default` alone (servedValue).
				// Refused where it is written; an unchanged one already on
				// disk is a notice (Ratchet compares it as written).
				if scheduledReserved(canonKey, sv) {
					f := newScheduleFinding(tenant, canonKey, sv)
					v.Errors = append(v.Errors, f.Message)
					v.Values = append(v.Values, f)
				}
				continue
			}

			// #3267: a threshold value the row resolvers refuse (`abc`,
			// `70:high`, `1e999`; thresholdRefusalIn — not a non-finite
			// number, which #3140 refuses strictly elsewhere) is refused
			// where it is written. Errors AND Values, as a reserved value:
			// an unchanged one already on disk is a notice (Ratchet, by the
			// resolver's reading — readAlike).
			if f, ok := newThresholdFinding(tenant, canonKey, sv); ok {
				v.Errors = append(v.Errors, f.Message)
				v.Values = append(v.Values, f)
			}
			// #3502: a schedule entry /metrics serves at no minute of the
			// day is refused where it is written; one already on disk, left
			// as it is, is a notice (Ratchet, by the dead entries as
			// written).
			if deadEntriesJudged(key, canonKey, sv, normalized, canonDefaults, canonOptional, c.Dimensions) {
				if f, ok := newDeadEntryFinding(tenant, canonKey, sv); ok {
					v.Errors = append(v.Errors, f.Message)
					v.Values = append(v.Values, f)
				}
				// #3683: a `window:` the exporter cannot read
				// (window_invalid) applies at no minute either; refused
				// where it is written, ratcheted as a dead entry. Its
				// value is not judged as a threshold (thresholdRefusalIn).
				if f, ok := newInvalidWindowFinding(tenant, canonKey, sv); ok {
					v.Errors = append(v.Errors, f.Message)
					v.Values = append(v.Values, f)
				}
			}

			// A dimensional key's `version` label (ADR-024 §1) is a value
			// check, judged whatever the base.
			if shape == shapeDimensional {
				_, customLabels, regexLabels := parseKeyWithLabels(canonKey)
				for _, c := range validateVersionLabel(tenant, sv.writtenAs(key), canonKey, customLabels, regexLabels) {
					keyCheck(c)
				}
			}
		}
	}

	return v
}

// unknownProfileProblem is the one check of a `_profile` value against the
// profiles the root platform files define (profiles): "" when it names one,
// or names none (an empty value); otherwise the problem — one constant
// sentence, without the name (#3703: the key verdict prints it; a caller
// that words its own message names the value itself). It does not say
// "platform file": tenant-api's notices use those words for a problem that
// is a root platform file's, and this one is the tenant's. validateOverrideKeysOf
// and the shared key verdict's value findings (LayerValueProblems) both
// read it (#3591).
func unknownProfileProblem(profiles map[string]map[string]ScheduledValue, sv ScheduledValue) string {
	name := strings.TrimSpace(sv.Default)
	if name == "" {
		return ""
	}
	if _, found := profiles[name]; found {
		return ""
	}
	return unknownProfileSentence
}

// unknownProfileSentence is unknownProfileProblem's problem.
const unknownProfileSentence = "references a profile that is not defined under the root profiles:"

// validateVersionLabel enforces the rules on a dimensional `version` label
// found in a tenant key: a documented charset, no reserved values (empty /
// literal "default", reserved for the fallback by ADR-024 §1), and exact
// (non-regex) selectors. key is the key as written, canon its canonical
// spelling, which custom / regex were parsed from. It returns one KeyCheck
// per violation, whose Message rides KeyValidation.Errors; the actual
// consumers are (1) the exporter's config-load log (logConfigStats), (2) the
// tenant-api write path — gitops/writer.go treats any Errors entry as
// ErrValidation, so a bad version label is hard-rejected at the write
// boundary — and (3) the CI readers, through da-guard's key_checks
// (ADR-038 §11), which print the record's structured fields and Reason.
//
// The Go side is intentionally observability-grade: the exporter logs these
// at config load so operators see violations even if a tenant bypasses CI.
func validateVersionLabel(tenant, key, canon string, custom, regex map[string]string) []KeyCheck {
	exact, hasExact := custom["version"]
	pattern, hasRegex := regex["version"]
	if !hasExact && !hasRegex {
		return nil // no version label on this key — nothing to validate
	}

	var w []KeyCheck

	// Which bases a version label is served on is `dimensions:`'s (#3475):
	// a version label on an undeclared base is not served (unconsumed), so
	// the hand-written pilot list that used to warn here is gone.

	if hasRegex {
		// An exact version="..." selector is expected; a regex matcher on
		// version is almost certainly a mistake and defeats per-version join.
		w = append(w, newKeyCheck(KeyCheckVersionRegex, tenant, key, canon, pattern))
	}

	if hasExact {
		switch {
		case exact == "":
			w = append(w, newKeyCheck(KeyCheckVersionEmpty, tenant, key, canon, exact))
		case exact == "default":
			w = append(w, newKeyCheck(KeyCheckVersionDefault, tenant, key, canon, exact))
		case !versionLabelRe.MatchString(exact):
			w = append(w, newKeyCheck(KeyCheckVersionCharset, tenant, key, canon, exact))
		}
	}

	return w
}

// ApplyProfiles expands profile values into tenant overrides (fill-in, not overwrite).
// For each tenant with _profile: "<name>", profile keys that are NOT already set
// by the tenant are copied into the tenant's overrides map.
//
// Four-layer inheritance chain (v1.12.0):
//  1. Global Defaults (_defaults.yaml) — handled by Resolve fallback
//  2. Rule Pack Baseline — embedded in defaults
//  3. Profile Overlay (_profiles.yaml) — expanded HERE into tenant overrides
//  4. Tenant Override (tenant-*.yaml) — already in overrides, never overwritten
//
// This approach ensures all existing Resolve* functions work unchanged —
// they see a single merged overrides map without knowing about profiles.
func (c *ThresholdConfig) ApplyProfiles() {
	c.applyProfiles(log.Printf)
}

// applyProfiles is ApplyProfiles with its WARN sink as a parameter: logf
// receives the two WARNs (unknown profile, declared-key fill) exactly as
// ApplyProfiles writes them; nil = silent. The tenant-api merge core
// (#1385) passes nil — it runs per request, and it hands both facts to its
// caller as an Error / a notice (TenantMerge.ValidateTenantKeys) instead of
// writing them to the process log on every GET. BuildFlatConfig passes its
// FlatBuildInput.Logger (#2513), so LoadDirAt's logger decides where they go.
func (c *ThresholdConfig) applyProfiles(logf func(format string, args ...any)) {
	if logf == nil {
		logf = func(string, ...any) {}
	}
	if len(c.Profiles) == 0 {
		return
	}
	// Hoisted for the same reason Resolve hoists it: the declared
	// surface is per-config, not per-tenant.
	canonDeclared := canonicalizeOptionalOverrides(c.OptionalOverrides)
	// One line per (profile, key), not per tenant: the mistake belongs to
	// whoever wrote the profile, and 1000 tenants sharing it is still one
	// mistake. The unknown-profile WARN below is deliberately per-tenant
	// because each tenant independently referenced a bad name.
	warnedProfileKeys := make(map[string]struct{})

	for tenant, overrides := range c.Tenants {
		sv, exists := overrides["_profile"]
		if !exists {
			continue
		}

		profileName := strings.TrimSpace(sv.Default)
		if profileName == "" {
			continue
		}

		profile, found := c.Profiles[profileName]
		if !found {
			logf("WARN: tenant=%s references unknown profile %q, ignoring", tenant, profileName)
			continue
		}

		// Fill-in: copy profile keys that the tenant has NOT overridden.
		// #1231: "overridden" is checked across alias spellings — a tenant's
		// old-spelled mysql_cpu override must still beat a profile's
		// mysql_threads_running value (and vice versa), otherwise resolve's
		// canonical-wins dedup would let the profile displace the tenant's
		// own setting (four-layer priority inversion).
		//
		// #1231 review F4: the PROFILE side is canonicalized FIRST (same
		// canonical-wins dedup as tenant overrides), for two reasons:
		// (a) a dual-spelled profile must not flip its effective value with
		//     Go's randomized map iteration — this was the only
		//     order-dependent layer in the four-layer chain;
		// (b) the fill-in lands under the CANONICAL spelling, so a clean
		//     tenant is never handed a deprecated key it did not write (no
		//     false tenant-facing rename notice, no phantom
		//     da_config_deprecated_keys count). The dropped deprecated-count
		//     signal belongs to the profile AUTHOR's surface, which has no
		//     notification channel today — deliberately not invented here.
		//
		// ⛔ #1189: a profile may NOT fill in a declared-without-value key.
		// `_profiles.yaml` is platform-owned by enforcement — applyBoundaryRules
		// strips `profiles:` from tenant files, the reserved `_` prefix
		// (pkg/confdname IsReserved, which tenant-api's confd composes) makes
		// the file unaddressable by any tenant id, and assemble_config_dir lists it
		// under PLATFORM_FILES. A tenant's `_profile: X` elects a REFERENCE, not
		// its contents: what X expands to is decided by the platform and can
		// change under the tenant with no action or notice on their side. So a
		// profile value is a platform assertion, and the whole meaning of the
		// declared tier is that the platform asserts nothing — filling one in
		// here would let resolveDeclaredRows emit it for every tenant on the
		// profile, which is the global-arming the third slot exists to avoid,
		// arriving through a side door.
		//
		// This also keeps today's behaviour exactly: such an entry produces no
		// row now (resolveBaseRows walks defaults, where a declared key never
		// is), so skipping is the conservative reading, not a new restriction.
		//
		// ⚠️ This closes the PROFILE path and only that one. A platform file
		// can still reach a declared key through its own `tenants:` block —
		// applyBoundaryRules strips Defaults/StateFilters/OptionalOverrides/
		// Profiles by file class but never Tenants, and the schema calls
		// `tenants:` in a _defaults.yaml loader-legitimate. Measured: one such
		// entry emits, with no tenant opt-in at all. It is left open here
		// deliberately — telling those two writers apart needs per-key
		// provenance on ScheduledValue, which was weighed and declined (the
		// struct is deliberately small; #871 caught a bench regression from
		// growing it). Per-tenant enumeration by the platform is also a
		// materially different act from a profile that fans out, so it is not
		// obviously the same defect. Tracked with the rest of the tier's
		// write-path questions rather than fixed by a half-measure here.
		//
		// The per-key decision is profileFill (profile_overlay.go), shared
		// with the walker plane's expansion (/effective, da-guard; #2117) so
		// the two planes cannot pick different keys.
		fill := profileFill(profile, overrides, canonDeclared, func(key string) {
			if _, seen := warnedProfileKeys[profileName+"\x00"+key]; !seen {
				warnedProfileKeys[profileName+"\x00"+key] = struct{}{}
				logf("WARN: profile %q supplies %q, but that key is declared without a platform value (optional_overrides) — ignoring. The platform not asserting a value is the point of that tier; to hand tenants a starting number, write it into their own file (scaffold_tenant does), and move the key to defaults: only if you mean to arm it for every tenant", profileName, key)
			}
		})
		for key, profileValue := range fill {
			// #4253: laid canonically — the profile's spelling of the line,
			// and the twin its decode folded beside it, are the profile's
			// text, not lines the tenant wrote (as canonicalView drops the
			// twin above).
			profileValue.fold = nil
			overrides[key] = profileValue
		}
	}
}

// ResolveRouting resolves alert routing configurations for all tenants.
// Tenants set _routing as a structured map in their config.
// Returns one RoutingConfig per tenant that has a valid _routing section.
//
// Guardrails:
//   - group_wait: 5s–5m (clamped with warning)
//   - group_interval: 5s–5m (clamped with warning)
//   - repeat_interval: 1m–72h (clamped with warning)
//   - receiver is required; skip tenant if missing
func (c *ThresholdConfig) ResolveRouting() []RoutingConfig {
	return c.ResolveRoutingLogf(log.Printf)
}

// ResolveRoutingLogf is ResolveRouting with the WARN sink as a parameter;
// nil = silent. The configs are identical whatever the sink.
func (c *ThresholdConfig) ResolveRoutingLogf(logf func(format string, args ...any)) []RoutingConfig {
	if logf == nil {
		logf = discardLogf
	}
	var result []RoutingConfig

	for tenant, overrides := range c.Tenants {
		sv, exists := overrides["_routing"]
		if !exists {
			continue
		}

		// _routing is read from the mapping it was written as (#3638): a
		// scalar is no routing, whatever its text holds — the route
		// generator, which owns routing, reads `_routing: "receiver: …"` as
		// neither a mapping nor a disabling string, and so does this. A
		// disabling string (`_routing: disable`, the documented opt-out) is
		// no routing either, and is not told to become a mapping.
		node, structured, err := structureOf(sv)
		if !structured {
			if sv.Default != "" && !isDisabled(strings.ToLower(strings.TrimSpace(sv.Default))) {
				logf("WARN: invalid _routing config for tenant=%s: written as a scalar, not a mapping (#3638)", tenant)
			}
			continue
		}
		var routingMap map[string]interface{}
		if err == nil {
			err = node.Decode(&routingMap)
		}
		if err != nil {
			logf("WARN: invalid _routing config for tenant=%s: %v", tenant, err)
			continue
		}

		rc := RoutingConfig{Tenant: tenant}

		// Extract receiver (required, must be a map with 'type')
		recvRaw, hasRecv := routingMap["receiver"]
		if !hasRecv {
			logf("WARN: _routing for tenant=%s missing required 'receiver' field, skipping", tenant)
			continue
		}
		recvMap, ok := recvRaw.(map[interface{}]interface{})
		if !ok {
			// Try map[string]interface{} (depends on YAML parser)
			if rm, ok2 := recvRaw.(map[string]interface{}); ok2 {
				rc.ReceiverConfig = rm
			} else {
				logf("WARN: _routing for tenant=%s: 'receiver' must be a map with 'type', skipping", tenant)
				continue
			}
		} else {
			rc.ReceiverConfig = make(map[string]interface{}, len(recvMap))
			for k, v := range recvMap {
				if ks, ok := k.(string); ok {
					rc.ReceiverConfig[ks] = v
				}
			}
		}
		if rtype, ok := rc.ReceiverConfig["type"].(string); ok && receiverspec.Known(rtype) { // #2295: the one Go receiver contract
			rc.ReceiverType = rtype
		} else {
			logf("WARN: _routing for tenant=%s: invalid or missing receiver 'type', skipping", tenant)
			continue
		}

		// Extract group_by (optional)
		if gb, ok := routingMap["group_by"].([]interface{}); ok {
			for _, v := range gb {
				if s, ok := v.(string); ok {
					rc.GroupBy = append(rc.GroupBy, s)
				}
			}
		}

		// Extract and validate timing parameters with guardrails
		if gw, ok := routingMap["group_wait"].(string); ok && gw != "" {
			rc.GroupWait = clampDurationLogf(gw, "group_wait", tenant, logf)
		}
		if gi, ok := routingMap["group_interval"].(string); ok && gi != "" {
			rc.GroupInterval = clampDurationLogf(gi, "group_interval", tenant, logf)
		}
		if ri, ok := routingMap["repeat_interval"].(string); ok && ri != "" {
			rc.RepeatInterval = clampDurationLogf(ri, "repeat_interval", tenant, logf)
		}

		result = append(result, rc)
	}

	return result
}
