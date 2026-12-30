//config:layer value

package config

import (
	"strings"
	"time"
)

// StateFilter defines a state-based monitoring filter (Scenario C).
// Each filter maps to kube_pod_container_status_waiting_reason or similar K8s state metrics.
// Per-tenant enable/disable is controlled via _state_<filter_name> in the tenants map.
type StateFilter struct {
	Reasons      []string `yaml:"reasons"`       // K8s waiting/terminated reasons to match
	Severity     string   `yaml:"severity"`      // Alert severity (default: "warning")
	DefaultState string   `yaml:"default_state"` // "enable" (default) or "disable" — 控制未設定 _state_ 時的預設行為
}

// ResolvedStateFilter is the resolved state for one tenant+filter pair.
// Exposed as user_state_filter{tenant, filter, severity} = 1.0 (flag gauge).
// Disabled filters produce no metric (same "absent = disabled" pattern as numeric thresholds).
type ResolvedStateFilter struct {
	Tenant     string
	FilterName string
	Severity   string
}

// ResolvedSilentMode is the resolved silent mode for one tenant.
// Exposed as user_silent_mode{tenant, target_severity} = 1.0 (flag gauge).
// Silent mode: alerts fire (TSDB records exist) but Alertmanager notifications are suppressed.
// This is distinct from maintenance mode which suppresses alerts at PromQL level (no TSDB records).
//
// Tenant config (scalar, backward compatible):
//
//	_silent_mode: "warning" | "critical" | "all" | "disable"
//
// Tenant config (structured, v1.7.0+):
//
//	_silent_mode:
//	  target: "warning" | "critical" | "all"
//	  expires: "2026-04-01T00:00:00Z"  # ISO 8601, optional
//	  reason: "Planned DB migration"    # optional
//
// Default (absent): Normal — no silent mode, all notifications delivered.
// When expires is set and past, the silent mode is treated as expired — sentinel metric stops emitting.
type ResolvedSilentMode struct {
	Tenant         string
	TargetSeverity string    // "warning" or "critical" — one struct per severity
	Expires        time.Time // zero value = no expiry
	Reason         string    // human-readable reason (optional)
	Expired        bool      // true if expires is set and past
}

// ResolvedMaintenanceExpiry tracks maintenance mode expiry state for a tenant.
// Used to emit da_config_event metric when maintenance mode expires.
type ResolvedMaintenanceExpiry struct {
	Tenant  string
	Expires time.Time
	Reason  string
	Expired bool
}

// ResolvedThresholdExpiry tracks a time-boxed threshold override's expiry state
// for a tenant+metric (PREVENT #656). Used by the collector to emit
// da_config_event{event="threshold_expired"} when a loosened threshold's TTL
// lapses (the value itself fail-safes back to the platform default in
// resolveBaseRows). v1: base standard metrics only (those in _defaults.yaml).
type ResolvedThresholdExpiry struct {
	Tenant    string
	MetricKey string // full conf.d key, e.g. "mysql_connection_usage_percent"
	Expires   time.Time
	// ExpiresText is the `expires:` as written (the value may be
	// one the merge at the instant left out, so readers take it from here).
	ExpiresText string
	Reason      string
	Expired     bool
}

// silentModeStructured is the intermediate struct for parsing structured _silent_mode YAML.
type silentModeStructured struct {
	Target  string `yaml:"target"`
	Expires string `yaml:"expires"`
	Reason  string `yaml:"reason"`
}

// maintenanceModeStructured is the intermediate struct for parsing
// structured _state_maintenance YAML; stateValueOf (state_value.go) is its
// one reader and decides what the fields mean.
type maintenanceModeStructured struct {
	Target string `yaml:"target"` // the switch: "enable" or a disable word; no default
	// Enabled is the boolean switch. stateValueOf checks its type on the
	// generic decode first: decoded into a bool, yaml.v3 takes `off` / `yes`
	// as booleans.
	Enabled   *bool               `yaml:"enabled"`
	Expires   string              `yaml:"expires"` // RFC3339
	Reason    string              `yaml:"reason"`
	Recurring []RecurringSchedule `yaml:"recurring"` // #3639: weekly windows the exporter evaluates
}

// RecurringSchedule is one recurring maintenance window: the
// weekdays it opens on and a UTC "HH:MM-HH:MM" window — the threshold
// time-window dialect. The exporter evaluates it on every scrape and turns
// the maintenance filter on inside it (maintenance_window.go, which reads
// the generic decode and refuses unknown fields; this typed form only
// carries the shape).
type RecurringSchedule struct {
	Weekdays []string `yaml:"weekdays"` // sun, mon, tue, wed, thu, fri, sat
	Window   string   `yaml:"window"`   // UTC "HH:MM-HH:MM"; may cross midnight
	Reason   string   `yaml:"reason"`   // Human-readable reason (optional)
}

// TenantMetadata holds optional metadata labels for a tenant.
// Prometheus metric: tenant_metadata_info{tenant, runbook_url, owner, tier} = 1 (info metric).
// Unconditionally emitted for ALL tenants — unset fields default to empty string.
// This guarantees PromQL group_left joins always succeed (no False Negatives).
//
// environment, region, domain, tags and groups are for API/UI grouping.
// `db_type` is retired — what a tenant runs is the top-level
// `_expected_exporters` (expected_exporters.go) — and a `_metadata` that
// still writes it is refused (metadataWritesRetiredField).
// These new fields are NOT emitted as Prometheus labels (cardinality concern) —
// they are consumed by tenant-api and generate_tenant_metadata.py only.
type TenantMetadata struct {
	RunbookURL  string   `yaml:"runbook_url"`
	Owner       string   `yaml:"owner"`
	Tier        string   `yaml:"tier"`
	Environment string   `yaml:"environment"` // v2.5.0: production | staging | development
	Region      string   `yaml:"region"`      // v2.5.0: cloud region (e.g., ap-northeast-1)
	Domain      string   `yaml:"domain"`      // v2.5.0: business domain (e.g., finance, cache)
	Tags        []string `yaml:"tags"`        // v2.5.0: free-form tags for ad-hoc filtering
	Groups      []string `yaml:"groups"`      // v2.5.0: group memberships (references _groups.yaml)
}

// ResolvedMetadata is the resolved metadata for one tenant.
// v2.5.0: Extended with grouping fields for API/UI consumption.
type ResolvedMetadata struct {
	Tenant      string
	RunbookURL  string
	Owner       string
	Tier        string
	Environment string
	Region      string
	Domain      string
	Tags        []string
	Groups      []string
}

// TimeWindowOverride defines a UTC time window with an override value.
// Window format: "HH:MM-HH:MM" (UTC-only, cross-midnight supported).
//
// Example:
//
//	overrides:
//	  - window: "01:00-09:00"
//	    value: "1000"
type TimeWindowOverride struct {
	Window string `yaml:"window"` // "HH:MM-HH:MM" (UTC)
	Value  string `yaml:"value"`  // same value syntax as existing ("70", "disable", "500:critical")
}

// ScheduledValue supports both simple scalar strings (backward compatible)
// and structured values with time-window overrides (Phase 11 — B4).
//
// Scalar format (existing):
//
//	mysql_connection_usage_percent: "70"
//
// Structured format (new):
//
//	mysql_connection_usage_percent:
//	  default: "70"
//	  overrides:
//	    - window: "01:00-09:00"
//	      value: "1000"
type ScheduledValue struct {
	Default   string
	Overrides []TimeWindowOverride
	// Expiry (PREVENT #656): non-nil makes this a *time-boxed* override that
	// auto-reverts to the platform default after Expiry.Expires (fail-safe: more
	// protection, never silent) and emits da_config_event{event="threshold_expired"}.
	// nil = permanent override. Behind a POINTER so the common (no-expiry)
	// ScheduledValue stays small — it is held per-override in
	// map[tenant]map[metric]ScheduledValue and copied on every config merge /
	// scrape, so two inline strings measurably regressed ResolveSilentModesAt /
	// MergePartialConfigs (bench-gate #871). Honored only on base standard metrics
	// (those in _defaults.yaml); ignored elsewhere (v1).
	Expiry *ExpiryMeta
	// fold is what the decode's fold did to this line (foldSpellings):
	// nil for a line written under the canonical key with no other
	// spelling beside it — every line but a retired spelling's. Behind a
	// pointer for Expiry's reason.
	fold *valueFold
	// deleted marks a reserved (`_`) key a `tenants:` / `profiles:` body
	// wrote as null: "delete the inherited value"
	// (reservedNullMarker). Its Default is "", so a reader that does not ask
	// reads what it always read; the readers for which "" and "no key" part
	// ask through tenantReserved.
	deleted bool
	// structured marks a Default that is a YAML mapping or sequence the
	// decode re-serialised as text (UnmarshalYAML's mapping and sequence
	// branches). Only such a value is read for structure, and only
	// through structureOf (structured_value.go); a scalar whose text looks
	// like YAML (`"target: critical"`) stays the scalar it was written as.
	// Beside deleted, in the struct's padding: ScheduledValue stays 56 bytes.
	structured bool
	// scheduleForm marks a value UnmarshalYAML decoded through its schedule
	// branch (a mapping with a `default` key): what keepReservedMappings
	// re-reads whole for a reserved mapping key. Exact where the text
	// sniff it replaces missed a `default` whose text holds `:`.
	// Same padding, same 56 bytes.
	scheduleForm bool
}

// ExpiryMeta carries a ScheduledValue's optional time-box (PREVENT #656).
// Allocated only when `expires:` / `reason:` are present (rare — an incident
// loosening), keeping the hot ScheduledValue struct small in the common case.
type ExpiryMeta struct {
	Expires string // RFC3339 instant; empty = no time-box
	Reason  string // human-readable reason (surfaced on expiry)
}

// DefaultMaxMetricsPerTenant is the per-tenant cardinality limit used when
// ThresholdConfig.MaxMetricsPerTenant is 0 (unset). A NEGATIVE value there
// disables truncation entirely (resolve.go only truncates when limit > 0).
// In directory mode only the ROOT `_defaults.yaml` may set it.
const DefaultMaxMetricsPerTenant = 500

// ThresholdConfig represents the YAML config structure.
//
// Example config:
//
//	defaults:
//	  mysql_connection_usage_percent: 80
//	  mysql_threads_running: 30              # threads_running saturation, NOT host CPU% (renamed from mysql_cpu)
//	state_filters:
//	  container_crashloop:
//	    reasons: ["CrashLoopBackOff"]
//	    severity: "critical"
//	tenants:
//	  db-a:
//	    mysql_connection_usage_percent: "70"
//	    mysql_connections_backup:             # B4: scheduled override
//	      default: "70"
//	      overrides:
//	        - window: "01:00-09:00"
//	          value: "1000"
//	  db-b:
//	    mysql_connection_usage_percent: "disable"
//	    _state_container_crashloop: "disable"
type ThresholdConfig struct {
	Defaults map[string]float64 `yaml:"defaults"`
	// OptionalOverrides names keys the platform RECOGNISES but asserts no value
	// for. Every threshold-registry key is built into the readers (and the
	// registry has no `tier`), so this list only
	// matters for keys outside the registry — an operator's own rules.
	//
	// The config model used to have exactly two expressible states: a key is in
	// Defaults (⇒ resolveBaseRows emits a platform value for EVERY tenant), or
	// it is not (⇒ nothing is emitted AND any tenant that tries to set it is
	// refused on write — today by the shared key verdict, ADR-205 §11).
	// There was no slot for "declared, tenant-enablable, platform asserts
	// nothing", so "dormant, waiting for the tenant" was not a state such a key
	// could be in: it was dead, and the tenant could not help themselves.
	//
	// This field IS that slot, and it is now wired end to end —
	// resolveDeclaredRows emits a row
	// for it, State 1 only: a row exists iff the tenant supplied a value, with
	// no platform fallback because there is no platform value to fall back to.
	//
	// ⚠️ A list, not a map: membership is the entire payload. Putting these in
	// Defaults with a null value would not work — a null there is no write
	// (ParseConfigFile, #2518; before it, a threshold of zero for every
	// tenant), so the key would not be declared at all.
	//
	// ⛔ This field is PLATFORM-scoped. applyBoundaryRules strips it from
	// tenant-owned files for the same reason it strips Defaults: a tenant that
	// could name its own keys here would be self-authorising past the write
	// gate via a direct GitOps push.
	OptionalOverrides []string `yaml:"optional_overrides"`
	// Dimensions names, per base threshold key, the labels a dimensional key
	// of that base may carry (ADR-205 §11): `container_cpu: [version]`
	// lets `container_cpu{version="v2"}` be served. A dimensional key is
	// served only when EVERY label of its selector is listed under its
	// canonical base (dimensionDeclared) — whichever layer writes it, the
	// root `defaults:` included. The shipped list is generated from the
	// threshold registry, which a test pins to the labels the rule packs
	// keep through their normalisation; a platform adds a base and label
	// here when its own rules read that dimension.
	//
	// ⛔ PLATFORM-scoped, as OptionalOverrides: applyBoundaryRules strips it
	// from every file that is not a defaults carrier.
	Dimensions map[string][]string `yaml:"dimensions"`
	// NamespaceTenants maps a Kubernetes namespace to the tenant it belongs
	// to (namespace_tenants.go).
	//
	// ⛔ PLATFORM-scoped, as Dimensions, and for isolation: an entry claims a
	// namespace's series for a tenant.
	NamespaceTenants NamespaceTenants `yaml:"namespace_tenants"`
	// Clusters lists the clusters whose tenant exporters must reach the
	// central Prometheus (clusters.go).
	//
	// ⛔ PLATFORM-scoped, as Dimensions.
	Clusters            Clusters                             `yaml:"clusters"`
	StateFilters        map[string]StateFilter               `yaml:"state_filters"`
	Tenants             map[string]map[string]ScheduledValue `yaml:"tenants"`
	Profiles            map[string]map[string]ScheduledValue `yaml:"profiles"`
	MaxMetricsPerTenant int                                  `yaml:"max_metrics_per_tenant"`

	// spelled is set by ParseConfigFile when the file writes a dimensional
	// key in another spelling than the canonical one, or a threshold under
	// two spellings in one map (normalizeKeys): the readers that give
	// keys back as written, or count the duplicates, resolve the effective
	// config of the tenants it bears on (spellingCandidates). Not merged:
	// only a file's own decode carries it.
	spelled bool

	// notes is set by ParseConfigFile when the file has something to say
	// about entries it decoded (fileNotes); nil otherwise, and for a merged
	// config. Behind a pointer so the common file pays one word, not a slice
	// header per note (ThresholdConfig is held per file and copied on
	// every merge).
	notes *fileNotes

	// written is the file's tenants as written — what ParseTenantDoc gives
	// for the same bytes — taken by ParseTenantFile from the generic decode
	// it makes of its own parse (WrittenTenantsOf). nil for every other
	// config: one read through ParseConfigFile, a merge, one made by hand.
	// Shared, never written after the decode (TenantDoc).
	written *TenantDoc

	// rootFolds is what the decode folded in `defaults:` (foldSpellings),
	// per canonical key: the spelling the kept line was written in,
	// and the line folded away beside it. Merged with Defaults, key by key,
	// for the readers that report what the root wrote (defaultsKeyNotices,
	// RootSpellingKept). nil when no root file writes a retired spelling.
	rootFolds map[string]spellingFold

	// expiry is what the build decided about `expires:` at its instant
	// (expiry.go): nil for a config assembled by hand or one file's
	// decode, which read `expires:` at resolve time against the root alone.
	expiry *expiryState

	// knownTenants is the tenants of the whole conf.d tree, for a caller
	// that judges part of it (WithKnownTenants); nil = the tenants
	// Tenants (or universeTenants) holds. universeTenants is the tenant map
	// of the config a one-tenant layer was cut from (tenantLayer), so a
	// layer still judges `_partition_owners` against every tenant.
	knownTenants    map[string]bool
	universeTenants map[string]map[string]ScheduledValue

	// judgeExporterClusters makes validateOverrideKeys judge the clusters
	// `_expected_exporters` names by Clusters: the tenant-api merge sets it
	// (mergeTenantConfig), a config the exporter loads does not.
	judgeExporterClusters bool
}

// fileNotes is what one file's decode records, without changing any value
// the readers read, about its `tenants:` / `profiles:` entries.
type fileNotes struct {
	// stringMetadata: the entries that write `_metadata` as a string rather
	// than a mapping (stringMetadataEntries).
	stringMetadata []string
	// scheduledReserved: the entries whose reserved key the file wrote with
	// a schedule, which the decode kept only the `default` of
	// (stripScheduledReserved).
	scheduledReserved []ScheduledReservedEntry
	// chainRespelled: the file is the root defaults carrier and its level
	// holds a re-spelled key (rootLevelOf), kept here so a build that
	// reuses the partial knows it without the bytes.
	chainRespelled bool
	// platform: a root platform file's `tenants:` and `profiles:` bodies
	// as written — what the platform overlay and the profile expansion
	// read — taken by parseRootPlatformFile from its own parse (writtenOf).
	// nil for every other config. Shared, never written after the decode
	// (platformWritten). Here rather than a field of ThresholdConfig: a
	// larger ThresholdConfig no longer fits a map slot inline, and the
	// build's per-file map then allocates once per file.
	platform *platformWritten
}

// ResolvedThreshold is the final resolved state for one tenant+metric pair.
// Phase 2B: CustomLabels supports dimensional metrics (e.g., queue="tasks").
// Phase 11 B1: RegexLabels supports regex dimensional metrics (e.g., tablespace=~"SYS.*").
type ResolvedThreshold struct {
	Tenant       string
	Metric       string
	Value        float64
	Severity     string
	Component    string
	CustomLabels map[string]string // dimensional labels from {key="value"} syntax
	RegexLabels  map[string]string // regex labels from {key=~"pattern"} syntax

	// legacyTwinOf carries the canonical base key when this row is the
	// transition-window legacy dual-emit twin of that key, and is
	// empty on every other row. Unexported by design: it is resolve-internal
	// ordering metadata — truncationSortKey sorts a twin immediately AFTER
	// its canonical row so the cardinality-cap cut can never keep the twin
	// while dropping the canonical — and it must never leak into the
	// tenant-api JSON (encoding/json skips unexported fields) or the
	// Prometheus label set (the collector reads exported fields only).
	legacyTwinOf string
}

// ResolvedSeverityDedup represents a tenant's severity deduplication preference.
// When mode="enable", Alertmanager inhibit rules suppress warning notifications
// when critical fires for the same tenant+metric_group.
// When mode="disable" or absent, both warning and critical notifications are sent.
//
// Default (absent): "enable" — backward compatible, suppress warning when critical fires.
// Tenant config: _severity_dedup: "enable" | "disable"
type ResolvedSeverityDedup struct {
	Tenant string
	Mode   string // "enable" or "disable"
}

// validReservedKeys, validReservedPrefixes, tenantRoutingKeys,
// platformRoutingKeys, topLevelReadElsewhere and retiredReservedKeys live in
// reserved_keys_gen.go, generated by scripts/tools/dx/sync_schema.py from
// reserved_keys.json — the one list of top-level `_` keys (ADR-205); the
// Python constants and the two schemas' `_` keys come from the same file.
// tenantRoutingKeys / platformRoutingKeys are the `_routing`-prefixed keys
// the route generator reads: a tenant's own, and those it takes from
// the top level of a conf.d `_` file. The `_routing` PREFIX keeps every
// other spelling reserved (not a metric), so `_routing_profle` passed every
// key check while nothing read it; the generator names such a key
// (_grar_validate, pinned by tests/shared/routing_unknown_keys_cases.json).

// keySet is the set of keys, for the generated tables.
func keySet(keys ...string) map[string]bool {
	out := make(map[string]bool, len(keys))
	for _, k := range keys {
		out[k] = true
	}
	return out
}

// retiredKey is a key nothing reads any more and the hint printed for it.
type retiredKey struct {
	key, hint string
}

// retiredHint is the hint for a retired key k, or "" when k is not one.
func retiredHint(k string) string {
	for _, r := range retiredReservedKeys {
		if r.key == k {
			return r.hint
		}
	}
	return ""
}

// RetiredHint is retiredHint, for da-guard.
func RetiredHint(k string) string { return retiredHint(k) }

// prefixReaders is one registered prefix and its readers.
type prefixReaders struct {
	prefix  string
	readers map[string][]string
}

// RegisteredReaders is what the reserved-key registry declares for the `_`
// key k: each reader → the layers it reads k in (ADR-205 §2), taken
// from the key's own entry, else from the first registered prefix k carries.
// registered is false for a key the registry does not list and for a
// retired key (RetiredHint). A copy: the caller may keep or change it.
func RegisteredReaders(k string) (readers map[string][]string, registered bool) {
	src, ok := registeredReaders(k)
	if !ok {
		return nil, false
	}
	out := make(map[string][]string, len(src))
	for r, layers := range src {
		out[r] = append([]string(nil), layers...)
	}
	return out, true
}

// registeredReaders is RegisteredReaders without the copy: the registry's
// own map, which the caller only reads.
func registeredReaders(k string) (map[string][]string, bool) {
	if retiredHint(k) != "" {
		return nil, false
	}
	if src, ok := reservedKeyReaders[k]; ok {
		return src, true
	}
	for _, p := range reservedPrefixReaders {
		if strings.HasPrefix(k, p.prefix) {
			return p.readers, true
		}
	}
	return nil, false
}

// IsReservedKey reports whether k is a reserved tenant config key: one of
// validReservedKeys, or starting with one of validReservedPrefixes.
func IsReservedKey(k string) bool {
	if validReservedKeys[k] {
		return true
	}
	for _, prefix := range validReservedPrefixes {
		if strings.HasPrefix(k, prefix) {
			return true
		}
	}
	return false
}

// IsUnregisteredUnderscoreKey reports whether k starts with `_` and the
// reserved-key registry (reserved_keys.json) does not list it: not a key, a
// prefix or a retired key of it — `_myth`, `_myth_critical`,
// `_myth{x="a"}`, `_silent_bogus`. The `_` namespace is the registry's, as
// the JSON schema says: nothing reads such a key in any layer — no row
// phase reads ANY `_` key (baseRowsSkipKey), not even one a root
// `defaults:` values — so it is the not_served reason
// `unregistered`, which the shared key verdict refuses on write, even when a
// `defaults:` declares it (ADR-205 §11).
//
// A retired key is not unregistered: its verdict is `retired`, with the
// registry's hint. `_routing_receiver_type` is under the `_routing` prefix
// IsReservedKey already accepts; `_namespaces` is under none, and
// the retired-key test is what keeps it out.
func IsUnregisteredUnderscoreKey(k string) bool {
	if !strings.HasPrefix(k, "_") || IsReservedKey(k) {
		return false
	}
	// The registry's top-level keys that are no tenant key (`_policies`,
	// `_routing_defaults`, …) are listed too.
	if _, listed := reservedKeyReaders[k]; listed {
		return false
	}
	return retiredHint(k) == ""
}

// IsUnreadUnderscoreKey reports whether k is a `_` key nothing reads in any
// layer: one the registry does not list (IsUnregisteredUnderscoreKey) or
// one it lists as retired outside every reserved prefix (`_namespaces`).
// The exporter's paths that ask "served in no layer" use this; the
// shared key verdict tells the two apart (`unregistered`, or `retired` with
// the registry's hint). A retired key under a prefix
// (`_routing_receiver_type`) stays reserved, as IsReservedKey says.
func IsUnreadUnderscoreKey(k string) bool {
	return IsUnregisteredUnderscoreKey(k) || (strings.HasPrefix(k, "_") && !IsReservedKey(k) && retiredHint(k) != "")
}

// IsRoutingKey reports whether k is a routing key: `_routing` or
// `_routing_<…>` — the keys the route generator reads by name (its
// own predicate is _grar_parse._is_routing_key). Narrower than the
// `_routing` reserved PREFIX: `_routingProfile` / `_routings` are reserved
// keys (IsReservedKey) but not routing keys. The #2388 report
// (subtreeReservedKeys) calls it to leave routing keys to the generator.
func IsRoutingKey(k string) bool {
	return k == "_routing" || strings.HasPrefix(k, "_routing_")
}

// IsRoutingLayerKey reports whether k is a routing-layer key:
// `_severity_dedup`, or any key starting with `_routing` (Python:
// _grar_parse._is_routing_layer_key). The resolvers skip such a key when they
// build threshold rows (baseRowsSkipKey, resolveDimensionalRows,
// reservedShapeWins); profileFill does not fill one in from a threshold
// profile and ProfileRoutingKeys names each one a profile writes (why:
// routing_in_unread_location in docs/cli-reference.md#guard). Broader than
// IsRoutingKey, which is the routing keys alone (`_routing`, `_routing_<…>`).
// Every key the registry says the route generator reads must be one
// (TestIsRoutingLayerKey_CoversEveryKeyTheGeneratorReads): da-guard's exit 4
// names a tree "only the generator judges" by it.
func IsRoutingLayerKey(k string) bool {
	return k == "_severity_dedup" || strings.HasPrefix(k, "_routing")
}

// IsRecognisedReservedKey reports whether k is a reserved key something
// reads by name: one of validReservedKeys, a routing key (IsRoutingKey), or a
// `_state_<filter>` key (read for each declared filter). Narrower than
// IsReservedKey, which also accepts anything under a reserved PREFIX —
// `_routingProfile` and `_routings` pass IsReservedKey, yet no reader looks
// them up (#2388 r3).
//
// A bare `_state_` is the filter named "" — declarable like any other name
// (measured: a root `state_filters: {"": …}` is read) — so it is recognised
// like any `_state_<filter>` (#2388 r5).
func IsRecognisedReservedKey(k string) bool {
	return validReservedKeys[k] || IsRoutingKey(k) || strings.HasPrefix(k, "_state_")
}

// RoutingConfig represents a tenant's alert routing preferences.
// Used by generate_alertmanager_routes.py to produce Alertmanager route/receiver fragments.
//
// NOTE: ResolveRouting() is currently not called by the exporter (routing config is
// consumed by the Python tooling, not by Prometheus). It is retained as:
//   - Guardrail reference implementation (must stay consistent with Python's GUARDRAILS)
//   - Foundation for potential future routing metrics (e.g., user_routing_configured{tenant})
//   - Validation test coverage (TestResolveRouting_* tests verify YAML round-trip fidelity)
//
// Tenant config (v1.3.0 structured receiver):
//
//	_routing:
//	  receiver:
//	    type: "webhook"
//	    url: "https://webhook.example.com/alerts"
//	  group_by: ["alertname", "severity"]
//	  group_wait: "30s"
//	  group_interval: "1m"
//	  repeat_interval: "4h"
type RoutingConfig struct {
	Tenant         string
	ReceiverType   string                 // "webhook" | "email" | "slack" | "teams"
	ReceiverConfig map[string]interface{} // type-specific config fields
	GroupBy        []string               // optional, platform default if absent
	GroupWait      string                 // optional, guardrail 5s–5m
	GroupInterval  string                 // optional, guardrail 5s–5m
	RepeatInterval string                 // optional, guardrail 1m–72h
}

// Timing guardrail bounds for routing config.
var routingGuardrails = map[string][2]time.Duration{
	"group_wait":      {5 * time.Second, 5 * time.Minute},
	"group_interval":  {5 * time.Second, 5 * time.Minute},
	"repeat_interval": {1 * time.Minute, 72 * time.Hour},
}

// ConfigInfo holds config source metadata for the threshold_exporter_config_info metric.
type ConfigInfo struct {
	ConfigSource string
	GitCommit    string
}
