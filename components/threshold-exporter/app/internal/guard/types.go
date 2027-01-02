// Package guard is the Dangling Defaults Guard. It answers "if I merge
// this `_defaults.yaml` change, will any tenant under it become invalid or
// carry redundant overrides?" before the change reaches the WatchLoop.
//
// The guard exists to defend the conf.d contract (ADR-201 §12): shared
// structure lives in directory-level `_defaults.yaml` files. That move only
// stays safe if subsequent edits to those defaults can't (a) silently break
// tenants by removing fields they rely on, or (b) leave tenants with
// overrides that are exact duplicates of the new defaults. The guard is the
// automation that flags both.
//
// Callers: CI on any `**/_defaults.yaml` change, and the customer-side
// pre-commit hook (the same Go code behind a CLI subcommand).
//
// Pure library — operates on already-merged effective configs supplied by
// the caller, never touches disk; the one YAML decode is of the root
// defaults carrier's bytes, also supplied by the caller (rootdefaults.go).
//
// The checks, and the order they run in, are the check* calls in
// CheckDefaultsImpact (run.go); each check's doc comment, in its own file,
// states what it flags, the Severity of each Finding it builds is set where
// it builds it (SeverityError blocks merge, SeverityWarn does not), and every
// finding's Kind is declared in package findingkind. This header deliberately does not list
// them: a second list here is one more place to forget when a check is
// added. Where a check reads a set the exporter's own build computed
// (CheckInput.UndeliverableInherited, SubtreeReservedKeys, ValuesNotServed,
// …), it reports that set and does not re-derive it.
//
// Routing and domain policy are not judged here: the route generator
// (`da-tools generate-routes --config-dir <dir> --validate --strict`) is
// their one judge, and the CLI names a tree that holds them as undetermined
// (cmd/da-guard/undetermined.go, exit 4) (ADR-203 §7).
//
// A programmatic caller merges defaults + tenant overrides itself, then
// hands the merged maps to CheckDefaultsImpact.
package guard

import (
	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// Severity classifies a Finding.
type Severity string

const (
	// SeverityError — blocks merge. The guard caller (CI, pre-commit
	// hook) returns non-zero exit code when any error is present.
	SeverityError Severity = "error"

	// SeverityWarn — surfaces in the report but doesn't block.
	// Used for hints such as redundant overrides.
	SeverityWarn Severity = "warn"
)

// Finding is one issue the guard surfaced. Stable JSON serialisation
// — the GitHub Actions wrapper reads these directly to post
// PR comments + annotations.
type Finding struct {
	Severity Severity         `json:"severity"`
	Kind     findingkind.Kind `json:"kind"`

	// TenantID identifies which tenant the finding applies to.
	// Empty for findings that span the whole defaults change rather
	// than any one tenant (a platform file's finding, or one over the
	// whole tree such as checkMetricsNotGatherable's).
	TenantID string `json:"tenant_id,omitempty"`

	// Field is a dotted-path pointer into the merged config map,
	// e.g. `thresholds.cpu_threshold` or
	// `routing._labels.severity`. Empty when the finding isn't
	// scoped to a single field.
	Field string `json:"field,omitempty"`

	// Message is the human-readable explanation. Stable wording
	// across runs — a CI diff against the previous report should
	// only show real changes, not text drift.
	Message string `json:"message"`
}

// GuardReport is the top-level result of one CheckDefaultsImpact
// run. Apply tooling (CI / pre-commit / CLI) decides go/no-go from
// Summary.Errors > 0; the rendered Markdown body comes from
// (*GuardReport).Markdown().
//
// Do not embed GuardReport anonymously; use a named field, since its
// MarshalJSON would replace the outer struct's encoding.
type GuardReport struct {
	// Findings are sorted: errors before warnings, then by
	// (TenantID, Field) within each severity bucket. Stable across
	// runs given the same input.
	Findings []Finding    `json:"findings"`
	Summary  GuardSummary `json:"summary"`

	// unregistered counts the findings sealed when the report was built
	// (seal.go); UnregisteredKinds reads it.
	unregistered int
}

// GuardSummary is a cheap-to-display roll-up. Apply tooling shows
// these counts upfront so a reviewer can sanity-check the scope of
// findings before reading the full list.
type GuardSummary struct {
	// TotalTenants is the number of tenants the guard considered
	// (i.e. len(CheckInput.EffectiveConfigs)). Useful to confirm
	// the caller passed the expected scope of impact.
	TotalTenants int `json:"total_tenants"`

	// Errors counts SeverityError findings. > 0 → block merge.
	Errors int `json:"errors"`

	// Warnings counts SeverityWarn findings. Informational.
	Warnings int `json:"warnings"`

	// PassedTenantCount is the number of tenants with zero error-
	// severity findings. (A tenant with warnings but no errors
	// counts as "passed".) Helps reviewers see "92/100 tenants
	// pass; here are the 8 that need attention".
	PassedTenantCount int `json:"passed_tenant_count"`
}

// CheckInput is the contract between the caller and the guard.
// It deliberately carries already-merged maps so the guard package has
// zero dependency on YAML parsing or the main package's merge engine; the
// CLI (cmd/da-guard) is where YAML → map[string]any conversion lives.
type CheckInput struct {
	// EffectiveConfigs maps tenant ID → the post-merge effective
	// config (i.e. new defaults deep-merged with the tenant's
	// override). Caller is responsible for the merge — see package
	// header for why we don't pull a merge engine into this package.
	EffectiveConfigs map[string]map[string]any `json:"effective_configs"`

	// TenantOverrides maps tenant ID → the raw tenant.yaml content
	// pre-merge. Required for the redundant-override check; pass
	// nil to skip that check entirely.
	TenantOverrides map[string]map[string]any `json:"tenant_overrides,omitempty"`

	// NewDefaults is the proposed new `_defaults.yaml` content
	// (already merged with any cascading parent defaults if the
	// affected scope sits below the root). Required for the
	// redundant-override check WHEN every tenant in scope shares
	// one merged-defaults map (the simple "single _defaults.yaml
	// at level X" case). Pass nil to skip the check.
	//
	// When tenants under the scope inherit *different* merged
	// defaults (cascading L0/L1/L2 trees with multiple defaults
	// files at different depths), use NewDefaultsByTenant instead
	// — the per-tenant variant is checked first and falls back to
	// NewDefaults only when a tenant lacks a per-tenant entry.
	NewDefaults map[string]any `json:"new_defaults,omitempty"`

	// NewDefaultsByTenant maps tenant ID → what that tenant falls back
	// to, per reserved key the redundant-override check judges by value
	// (config.RedundancyJudgedByValue), when it deletes its own line:
	// the CLI fills it from `pkg/config.EffectiveConfig.MergedDefaults`,
	// which holds those keys only — the chain at the tenant's directory
	// under its platform `tenants:` entries and profile. A threshold
	// key is not read from it (RedundantThresholds judges those).
	//
	// Resolution rule per tenant: NewDefaultsByTenant[id] wins when
	// present; otherwise fall back to NewDefaults (the single-map
	// form). A tenant absent from both has its reserved keys skipped
	// silently — no finding emitted for them.
	NewDefaultsByTenant map[string]map[string]any `json:"new_defaults_by_tenant,omitempty"`

	// RequiredFields is the dotted-path list the schema validator
	// asserts non-nil presence for in every tenant's effective
	// config. Empty/nil disables the schema check. A path under a
	// routing key is the CLI's caller error (exit 2, ADR-203 §9): the
	// route generator judges routing, and the effective config is not
	// what it renders. The list is caller-supplied; the guard has no
	// built-in schema.
	RequiredFields []string `json:"required_fields,omitempty"`

	// CardinalityLimit is the per-tenant ceiling the cardinality
	// check compares each tenant's predicted row count
	// (PredictedRowCounts) against. ≤ 0 disables the cardinality check
	// entirely.
	//
	// Should equal the cap the exporter enforces for the tree:
	// config.RootMaxMetricsPerTenant (the ROOT `_defaults.yaml`'s
	// `max_metrics_per_tenant`, unset = DefaultMaxMetricsPerTenant),
	// which is what cmd/da-guard passes when --cardinality-limit is
	// omitted. A negative cap (no truncation) maps to 0 here.
	CardinalityLimit int `json:"cardinality_limit,omitempty"`

	// CardinalityWarnRatio is the fraction of CardinalityLimit that
	// triggers a Severity=warn finding (the error finding fires at
	// 100% + 1). Out of [0, 1] or zero defaults to 0.8 — early
	// warning at 80% gives operators a buffer to act before runtime
	// truncation kicks in. Set to 1.0 to disable the warning tier
	// (errors only).
	CardinalityWarnRatio float64 `json:"cardinality_warn_ratio,omitempty"`

	// PredictedRowCounts maps tenant ID → the user_threshold rows the
	// exporter's resolver produces for it over the exporter's build, at the
	// busiest minute of the UTC day, before the max_metrics_per_tenant cut
	// (config.ThresholdConfig.PeakTenantRowCounts). The cardinality
	// check compares it with CardinalityLimit for a tenant in
	// EffectiveConfigs; a tenant absent from it counts 0.
	PredictedRowCounts map[string]int `json:"-"`

	// ExporterRowCap is the per-tenant cap the exporter's resolver itself
	// truncates at (config.EffectiveMaxMetricsPerTenant of the build's
	// max_metrics_per_tenant): > 0 the cap, < 0 no truncation, 0 unknown.
	// CardinalityLimit is the budget compared against and may differ from it
	// (an explicit --cardinality-limit); the findings say whether the
	// exporter truncates by this one, and a count over it is
	// cardinality_exceeded whatever CardinalityLimit is (> 0).
	ExporterRowCap int `json:"-"`

	// DefaultsFiles are the defaults carriers of the scan
	// (config.ScopedTenants.DefaultsFiles), checked for the `defaults:`
	// wrapper shapes (rootdefaults.go); nil skips the check.
	DefaultsFiles []config.DefaultsFile `json:"-"`

	// ParseFailed are the files the exporter drops
	// (config.ScopedTenants.ParseFailed); the wrapper check skips them, so a
	// broken file is named once, by exit 3.
	ParseFailed []string `json:"-"`

	// UndeliverableInherited maps tenant ID → the threshold keys it inherits from a
	// subtree `_defaults.yaml` that the exporter's build cannot deliver
	// (config.ScopedTenants.Undeliverable, i.e. FlatBuild.Undeliverable —
	// the set the exporter's ERROR and gauge read too). Each
	// becomes a subtree_default_undeliverable error for a tenant in
	// EffectiveConfigs; nil skips the check.
	UndeliverableInherited map[string][]string `json:"-"`

	// SubtreeReservedKeys maps tenant ID → reserved key → the subtree
	// `_defaults.yaml` files (root-relative) in the tenant's defaults chain
	// whose defaults write that key, each with its value
	// (config.ScopedTenants.SubtreeReserved). Each (tenant, key) becomes a
	// subtree_default_reserved_key error for a tenant in EffectiveConfigs;
	// nil skips the check.
	SubtreeReservedKeys map[string]map[string][]config.SubtreeReservedWrite `json:"-"`

	// DeclaredStateFilters is the root `state_filters:` names
	// (config.ScopedTenants.DeclaredStateFilters); the
	// subtree_default_reserved_key fix for `_state_<f>` depends on whether f
	// is declared. nil = none declared.
	DeclaredStateFilters map[string]bool `json:"-"`

	// RootNullUndeclared maps tenant ID → the threshold keys its config sets
	// that are not served because the conf.d root `_defaults.yaml` writes
	// them (or a `_critical` key's base) as null — not declared (config.ScopedTenants.RootNullUndeclared, i.e.
	// FlatBuild.RootNullUndeclared). Each becomes a
	// root_default_null_undeclared warning for a tenant in EffectiveConfigs;
	// nil skips the check.
	RootNullUndeclared map[string][]config.RootNullKey `json:"-"`

	// NamespaceTenants is what is wrong with the root `namespace_tenants:`
	// (config.ThresholdConfig.NamespaceTenantProblems), judged on the whole
	// tree whatever the scope; nil skips the check.
	NamespaceTenants []config.NamespaceTenantProblem `json:"-"`

	// ClusterProblems is the entries of the root `clusters:` the exporter
	// does not read (config.ThresholdConfig.ClusterProblems), whatever the
	// scope; nil skips the check.
	ClusterProblems []config.ClusterProblem `json:"-"`

	// UndeclaredExporterClusters is, per in-scope tenant, the
	// `_expected_exporters` entries naming a cluster `clusters:` does not
	// list (config.ThresholdConfig.UndeclaredExporterClusters); nil skips
	// the check.
	UndeclaredExporterClusters map[string][]string `json:"-"`

	// ScheduleNulls are the thresholds, in the files the exporter reads that
	// bear on the scope, written as a schedule with override windows and a
	// null in it (config.ScopedTenants.ScheduleNulls). Each becomes a
	// schedule_null_value error; nil skips the check.
	ScheduleNulls []config.ScheduleNull `json:"-"`

	// ControlChars are the keys and values, in the files that bear on the
	// scope, holding a control character or a line break their field does
	// not take (config.ScopedTenants.ControlChars). Each becomes a
	// control_character error; nil skips the check.
	ControlChars []config.ControlChar `json:"-"`

	// RedundantThresholds maps tenant ID → threshold key of the tenant's own
	// file (TenantOverrides' top-level keys not starting with `_`) →
	// whether that line is redundant (da-guard's redundantThresholds):
	// deleting it leaves what the exporter serves for the tenant the same from
	// now on — two builds and two resolves by the exporter's code
	// (config.ScopedTenants.ServedUnchangedWithout) — and no other finding
	// owns the line, by that finding's own verdict. redundant_override
	// reports a threshold key only when this says true; nil reports none.
	RedundantThresholds map[string]map[string]bool `json:"-"`

	// ReservedOwnedElsewhere maps tenant ID → reserved key of the tenant's
	// own file → whether another finding owns the line (da-guard's
	// redundantThresholds, #4331: value_not_served, or a finding of the
	// shared key verdict naming it): redundant_override then leaves it to
	// that finding. nil: none is owned.
	ReservedOwnedElsewhere map[string]map[string]bool `json:"-"`

	// ValuesNotServed maps tenant ID → key → why /metrics does not serve
	// that key as the tenant's effective config shows it
	// (config.EffectiveConfig.NotServed, filled by ScopeEffective). The
	// reasons value_unparsed, value_unparsed_dropped, window_invalid,
	// value_rejected and spelling_duplicate (#2031;
	// config.ValueNotServedReasons) become value_not_served errors for a
	// tenant in EffectiveConfigs; nil skips the check.
	ValuesNotServed map[string]map[string]config.NotServedKey `json:"-"`

	// CustomAlertsRefused maps tenant ID → the `_custom_alerts` entries the
	// exporter rejects because it refuses their `threshold:` as a threshold
	// value (config.CustomAlertEntry.Refused over the exporter's build,
	// #3209). Each becomes the same value_not_served error a refused
	// threshold row does, for a tenant in EffectiveConfigs; nil skips.
	CustomAlertsRefused map[string][]RefusedCustomAlert `json:"-"`

	// CustomAlertsRejected maps tenant ID → the `_custom_alerts` entries
	// CustomAlertFindingKind reports as custom_alert_rejected: rejected for
	// a field other than `threshold:`. Each becomes that error for a
	// tenant in EffectiveConfigs; nil skips.
	CustomAlertsRejected map[string][]RejectedCustomAlert `json:"-"`

	// CustomAlertBlockErrors maps tenant ID → why its `_custom_alerts` is
	// no list (config.CustomAlertEntries' blockErr): the exporter serves
	// none of it. Each becomes one custom_alert_rejected error on Field
	// `_custom_alerts` (CustomAlertBlockFindingKind), for a tenant in
	// EffectiveConfigs; nil skips.
	CustomAlertBlockErrors map[string]string `json:"-"`

	// CustomAlertDuplicates maps tenant ID → the `_custom_alerts` entries
	// the exporter drops because an earlier entry of the list already serves
	// their series (config.CustomAlertDuplicates over the exporter's build).
	// Each becomes a custom_alert_duplicate_series error for a tenant in
	// EffectiveConfigs; nil skips the check.
	CustomAlertDuplicates map[string][]config.CustomAlertDuplicate `json:"-"`

	// CustomAlertsOverCap maps tenant ID → the custom-alert rows the exporter
	// serves it from its OWN `_custom_alerts` (not a profile's), for each
	// tenant over config.MaxCustomRecipesDefault. Each becomes a
	// custom_alert_over_cap error for a tenant in EffectiveConfigs;
	// nil skips the check.
	CustomAlertsOverCap map[string]int `json:"-"`

	// MetricsNotGatherable is why the exporter's /metrics cannot be gathered
	// for the whole tree:
	// two keys giving one series fail the scrape for every tenant (HTTP 500).
	// Non-empty becomes one metrics_not_gatherable error; "" skips.
	MetricsNotGatherable string `json:"-"`
}

// RefusedCustomAlert is one entry of CheckInput.CustomAlertsRefused: a
// `_custom_alerts` element the exporter rejects for its `threshold:`
// (config.CustomAlertEntry with Refused set).
type RefusedCustomAlert struct {
	Index     int    // the entry's index in the tenant's built list
	Name      string // its `name:` as decoded
	Threshold string // its `threshold:` as decoded
	// Refused is config.RefusedNonFinite or config.RefusedUnparsed.
	Refused string
	// Reason is the exporter's own rejection text (CustomAlertEntry.Reason).
	Reason string
}
