package findingkind

// Every da-guard finding kind. Adding one means writing the reason here, in
// the diff. The kind names are the JSON contract.
//
// ⛔ No routing or domain-policy kind (ADR-203 §7 step 3): the route
// generator is the one judge of routing and domain policy, and da-guard
// generator is the one judge of routing and domain policy, and da-guard
// reports a tree that holds them as undetermined (exit 4). A check that
// judges routing belongs in the generator (scripts/tools/ops/_grar_*.py),
// not here.

// Schema and redundancy findings.
var (
	// FindingMissingRequired (error): a --required-fields path absent or nil
	// in the tenant's effective config.
	FindingMissingRequired = register("missing_required",
		"judges the effective config against --required-fields; a path under a routing key "+
			"there is a caller error (ADR-203 §9, #2904), never judged here")
	// FindingRedundantOverride (warn): a tenant override equal to the value
	// it inherits.
	FindingRedundantOverride = register("redundant_override",
		"judges a tenant override against the defaults value it inherits")
)

// Cardinality findings (see internal/guard/cardinality.go).
var (
	FindingCardinalityExceeded = register("cardinality_exceeded",
		"judges a tenant's predicted series count against the cardinality cap")
	FindingCardinalityWarning = register("cardinality_warning",
		"judges a tenant's predicted series count against the cardinality cap")
)

// Threshold-tree findings: what the exporter serves on /metrics from the
// defaults chain and the tenants' threshold keys.
var (
	// FindingRootDefaultsUnwrapped (error, TenantID ""; #2386): the conf.d root
	// defaults carrier has no `defaults:` mapping, and its top level holds keys
	// /effective shows but the exporter's root decode does not read. Field is
	// the file's root-relative path.
	FindingRootDefaultsUnwrapped = register("root_defaults_unwrapped",
		"judges the conf.d root defaults file's `defaults:` wrapper")
	// FindingDefaultsTopLevelIgnored (error, TenantID ""; #2386): a defaults
	// carrier whose `defaults:` is a mapping and whose top level also holds keys
	// the merge would otherwise take (actsWhenMerged). Field is the file's
	// root-relative path.
	FindingDefaultsTopLevelIgnored = register("defaults_toplevel_ignored",
		"judges a defaults file's top-level keys beside its `defaults:` mapping")
	// FindingRootDefaultsCriticalKey (warn, TenantID ""; #2544): a
	// `<metric>_critical` key under the conf.d root
	// carrier's `defaults:` mapping whose `<metric>` has no value at the root
	// or from the built-in layer. The key is every tenant's critical default,
	// but a critical row is served only over a valued base, so it serves
	// nothing. Field is `<file>:defaults.<key>`. Not blocking.
	FindingRootDefaultsCriticalKey = register("root_defaults_critical_key",
		"judges a `<metric>_critical` key in the conf.d root defaults")
	// FindingRootDefaultRefused (error, TenantID ""; #3140): a
	// threshold under the conf.d root carrier's `defaults:` mapping whose
	// value parseThresholdNumber refuses (`.nan`, `NaN`, `abc`, `0x1F`,
	// `1e999`). The exporter serves no default row for it — the key is served
	// like an `optional_overrides:` one, a tenant's own value only
	// (config.RootDefaultRefusals). Field is `<file>:defaults.<key>`.
	FindingRootDefaultRefused = register("root_default_refused",
		"judges a value the exporter refuses in the conf.d root defaults")
	// FindingRootOptionalBuiltin (error, TenantID ""; #3832): a default-armed
	// key (config.BuiltinDefault) listed under the conf.d root carrier's
	// `optional_overrides:` while its `defaults:` gives it no number (the key
	// is absent there or null). The list declares a key without a platform
	// value; it does not switch the built-in value off, which every tenant
	// keeps getting. Field is `<file>:optional_overrides.<key>`.
	FindingRootOptionalBuiltin = register("root_optional_builtin",
		"judges a default-armed key the conf.d root lists under optional_overrides without a number")
	// FindingRootDisableFamilyValue (error, TenantID ""; #3832 decision 3):
	// the conf.d root carrier's `defaults:` writes a default-armed key as
	// `disable` (config.RootDisableText) and also gives a value to a key of
	// its family — `<key>_critical` or a dimensional `<key>{…}`. Either goes
	// off with the base (#4173: a root `<key>_critical` is every tenant's
	// critical default), so its value reaches no tenant that gives the base
	// no value: the two lines contradict each other. Field is
	// `<file>:defaults.<family key>`.
	FindingRootDisableFamilyValue = register("root_disable_family_value",
		"judges a value the conf.d root defaults give a family its own root disable switches off")
	// FindingRootDefaultsReservedKey (error, TenantID ""; #3250): a `_` key
	// under the conf.d root carrier's `defaults:` mapping
	// (config.RootDefaultsReservedKey; a routing key is the route generator's
	// routing_in_unread_location). The root decode reads that mapping for
	// thresholds only, so no tenant gets it, while /effective shows it as
	// inherited. Field is `<file>:defaults.<key>`.
	FindingRootDefaultsReservedKey = register("root_defaults_reserved_key",
		"judges a `_` key in the conf.d root defaults")
	// FindingRootDimensionsCriticalBase (error, TenantID ""; #3556): a base
	// under the conf.d root carrier's `dimensions:` that is a `<base>_critical`
	// tier (config.DimensionBaseRefused). It declares
	// nothing: no `<base>_critical{…}` key is served. Field is
	// `<file>:dimensions.<base>`.
	FindingRootDimensionsCriticalBase = register("root_dimensions_critical_base",
		"judges a `_critical` tier declared as a base under the conf.d root `dimensions:`")
	// FindingNamespaceTenantsUnread (error, TenantID ""; ADR-402): an entry of
	// the conf.d root `namespace_tenants:` the exporter does not read, so the
	// namespace belongs to no tenant and the tenant it was meant for gets no
	// Kubernetes alert from it. Field is `namespace_tenants.<namespace>`.
	FindingNamespaceTenantsUnread = register("namespace_tenants_unread",
		"judges an entry of the conf.d root `namespace_tenants:` the exporter does not read")
	// FindingNamespaceTenantsDisplaced (warn, TenantID ""; ADR-402): an entry
	// gives the namespace named like a declared tenant to another one, and no
	// entry names that tenant, so it has no namespace left. Field as above.
	FindingNamespaceTenantsDisplaced = register("namespace_tenants_displaced",
		"judges an entry of the conf.d root `namespace_tenants:` that leaves a declared tenant with no namespace")
	// FindingClustersUnread (error, TenantID ""; ADR-401): an entry of the
	// conf.d root `clusters:` the exporter does not read, so nothing says
	// when that cluster stops sending. Field is `clusters[<index>]`.
	FindingClustersUnread = register("clusters_unread",
		"judges an entry of the conf.d root `clusters:` the exporter does not read")
	// FindingExpectedExporterClusterUndeclared (error; ADR-401): the tenant's
	// `_expected_exporters` names a cluster the conf.d root `clusters:` does
	// not list. Only when that list declares any.
	FindingExpectedExporterClusterUndeclared = register("expected_exporter_cluster_undeclared",
		"judges an `_expected_exporters` entry naming a cluster the conf.d root `clusters:` does not list")
	// FindingRootDefaultNullUndeclared (warn; #2518): the tenant's config sets
	// Field, which the conf.d root `_defaults.yaml` writes as null — not
	// declared — so the exporter serves no series for it. Field may also be a
	// `<base>_critical` key whose base the root writes as null: the critical row
	// needs the base in the root defaults.
	FindingRootDefaultNullUndeclared = register("root_default_null_undeclared",
		"judges a tenant threshold the conf.d root defaults write as null")
	// FindingSubtreeDefaultUndeliverable (error; #1976): the tenant inherits Field,
	// a threshold key (see undeliverableThresholds) a subtree `_defaults.yaml` names and the conf.d root `_defaults.yaml`
	// and `optional_overrides:` do not declare. The exporter serves no series for
	// it.
	FindingSubtreeDefaultUndeliverable = register("subtree_default_undeliverable",
		"judges a threshold key a subtree defaults file names and the root does not declare")
	// FindingSubtreeDefaultReservedKey (error; #2388): a subtree
	// `_defaults.yaml` in the tenant's defaults chain carries Field, a
	// reserved key, in its defaults, whatever its non-null value. The exporter
	// applies none of them.
	FindingSubtreeDefaultReservedKey = register("subtree_default_reserved_key",
		"judges a reserved key in a subtree defaults file (pkg/config subtreeReservedUnsupported)")
	// FindingScheduleNullValue (error; #2708): a threshold is written as a
	// schedule with override windows and a null in it. Field is
	// `<file>:<section>.[<owner>.]<key>`; TenantID is the tenant for a
	// `tenants:` entry, empty for a defaults block or a profile.
	FindingScheduleNullValue = register("schedule_null_value",
		"judges a null inside a threshold schedule that has override windows")
	// FindingControlCharacter (error): a key or a value holds a
	// control character or a line break its field does not take. Field is
	// `<file>:<path>`, such characters written `\uXXXX`; TenantID is the
	// tenant for a `tenants:` entry, empty elsewhere.
	FindingControlCharacter = register("control_character",
		"judges a control character or a line break in a key or value whose field the schema does not mark x-multiline")
	// FindingValueNotServed (error; #2065): the tenant's effective config shows
	// Field with a value /metrics does not serve as written. The message starts
	// with the not_served reason.
	FindingValueNotServed = register("value_not_served",
		"judges a threshold value /metrics does not serve as written")
	// FindingCustomAlertDuplicateSeries (error; #2031): a `_custom_alerts`
	// entry the exporter drops because an earlier entry already serves its
	// series, or a row of its shape and severity.
	FindingCustomAlertDuplicateSeries = register("custom_alert_duplicate_series",
		"judges `_custom_alerts` entries that put the same series on /metrics")
	// FindingCustomAlertRejected (error; #3235): a `_custom_alerts` entry the
	// exporter rejects for anything but its `threshold:` (a bad `window:`,
	// `quantile:`, `objective:`, recipe, …) — it serves no row and the alert
	// can never fire. A refused `threshold:` is value_not_served.
	FindingCustomAlertRejected = register("custom_alert_rejected",
		"judges `_custom_alerts` entries the exporter rejects for a field other than threshold")
	// FindingCustomAlertOverCap (error; #3042): a tenant's own `_custom_alerts`
	// asks the exporter to serve more rows than the per-tenant cap.
	FindingCustomAlertOverCap = register("custom_alert_over_cap",
		"judges a tenant's own `_custom_alerts` against the per-tenant cap")
	// FindingMetricsNotGatherable (error; #2031): the exporter's /metrics cannot
	// be gathered for the tree.
	FindingMetricsNotGatherable = register("metrics_not_gatherable",
		"judges whether the exporter's /metrics can be gathered for the whole tree")
)
