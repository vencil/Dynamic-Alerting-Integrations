package main

// served-values: what the exporter's /metrics serves per tenant, as JSON.
// The Python readers (`scripts/tools/_lib_tenant_values.py`) call
// this instead of re-deriving the exporter's merge, profile, schedule and
// disable rules.
//
// ⛔ NO SEMANTICS OF ITS OWN. Every value comes out of the exporter's own
// functions over the exporter's own load: config.LoadDirAt (the tree the
// collector serves), ThresholdConfig.Resolve with Keys (the user_threshold
// rows, each paired by the resolver itself with the tenant-config key it
// serves), the exporter's own /metrics registry gathered privately (which of
// those rows /metrics really carries, and whether it serves at all —
// internal/scrape) and the reserved-key resolvers the collector and the
// routing tooling read. Nothing here decides which key a row belongs to.
// TestServedValues_MatchesResolveAt is the guard that keeps it so.

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"math"
	"reflect"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/vencil/threshold-exporter/internal/guard"
	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// servedValuesCmd is the subcommand name: `da-guard served-values ...`.
const servedValuesCmd = "served-values"

// servedValuesSchema names this document's shape. A reader refuses any other
// value (and a document without one), so a change to the shape a reader
// relies on is a new value here (ADR-204), and a reader names an earlier
// value as a da-guard older than itself. v1 wrote each tenant's key_checks
// as sentences that quoted the key; v2 writes records; v3 adds
// `ungathered` beside the schedules; v4 adds each --schedules-only
// tenant's `unserved_thresholds`; v5 adds each --config-facts
// tenant's `routing`; v6 serves `_expected_exporters` (`values`, and
// `expected_exporters` of a --config-facts tenant) and drops `db_type` from
// `_metadata`; v7 adds each --config-facts tenant's `severity_dedup`
// and the document's `severity_dedup_problems` / `severity_dedup_schedules`,
// which replace the retired `da-guard severity-dedup`; v8 adds each
// --config-facts tenant's `namespaces`; v9 adds `next_expiry` to a
// --schedules-only document.
const servedValuesSchema = "da-guard.served-values/v9"

// customAlertsKey is the reserved key whose rows are the tenant's custom
// alerts; its value is the list of those rows rather than one number.
const customAlertsKey = "_custom_alerts"

// servedValuesDoc is the JSON document on stdout.
//
// The --config-dir argument is not echoed back: it is the caller's own
// input, no reader uses it, and a path that is not valid UTF-8 is no reason
// to refuse the tree.
type servedValuesDoc struct {
	Schema string `json:"schema"`
	// ConfigHash: the identity of the walk this document read (configHashField).
	ConfigHash *string `json:"config_hash"`
	// At: the instant the document was read at (--at, default the run's
	// clock). Absent with --config-facts, which reads no instant:
	// the document must not change with the time the run starts at.
	At string `json:"at,omitempty"`
	// ParseFailed is LoadDirAt's parseFailed: the files the exporter's load
	// skips because they do not decode. Always present ([] when none).
	ParseFailed []string `json:"parse_failed"`
	// Skipped: the files the exporter's load read but serves no tenant from
	// (config.LoadReport.NoTenant), each with the load's reason, so a reader
	// can name them without judging a file's format itself.
	// Always present ([] when none).
	Skipped []skippedFile `json:"skipped"`
	// Unreadable: the config-named files the exporter's load could not stat
	// or read, and the directories below the root it could not list
	// (config.LoadReport.Unreadable), each with a closed-set reason —
	// config.UnreadableStatError, UnreadableReadError or UnreadableWalkError,
	// never the OS error text. The exporter WARNs and serves the tree without them, so
	// the tenants they hold are absent from Tenants; the exit code is 3, as
	// for ParseFailed, so a caller that does not know this field fails too. A
	// symlink to a directory is not listed. Always present ([]
	// when none). When every config file of the tree is unreadable, the
	// document still comes out, with no tenant and those files here.
	Unreadable []skippedFile `json:"unreadable"`
	// Tenants: map[string]servedTenantValues; with --schedules-only,
	// map[string]servedTenantDay; with --config-facts,
	// map[string]servedTenantFacts.
	Tenants any `json:"tenants"`
	// Ungathered, only with --schedules or --schedules-only (absent
	// otherwise, [] when there is none): every part of the UTC day in which
	// the exporter's /metrics cannot be gathered at all — its scrape fails
	// as a whole (HTTP 500), so no tenant is served anything then — in
	// order, each {from, to, error} (ungatheredPart), adjacent parts with
	// the same error merged. The schedules' segments carry the same error,
	// but only on the keys a tenant serves: a tenant serving none there, or
	// a tree that cannot be gathered all day (every tenant's schedules {}),
	// is read here. With --tenant, over the requested tenants alone.
	Ungathered *[]ungatheredPart `json:"ungathered,omitempty"`
	// NextExpiry, only with --schedules-only (absent otherwise): the first
	// `expires:` after --at of a value a tenant gets, and the tenants that
	// get one ending then (config.ThresholdConfig.NextLapse); at "" and no
	// tenants when none is to come. Every other tenant's schedules hold past
	// it, so a reader that asks for those tenants at that instant, and so on
	// until "", reads every state the tree takes. The tree's, whatever
	// --tenant is.
	NextExpiry *nextExpiry `json:"next_expiry,omitempty"`
	// ⛔ No alias table: Values, Severities, Schedules and Dropped
	// are keyed by the canonical spelling, and a reader holding a key in a
	// retired spelling asks `key-spellings` for it. The table this field
	// once carried is what Python rebuilt its own copies of the rule from.
	// UnreadKeys: keys a config file writes that the exporter's load does
	// not read (config.LoadReport.RootDefaultsUnread), each
	// {file, key, reason}. Today one reason: root_defaults_unwrapped — the
	// root `_defaults.yaml` has no `defaults:` mapping, so its top-level
	// keys are not platform defaults to /metrics, while /effective shows
	// them (and names them in its not_served). Not a failure: the exit code
	// is unchanged. Always present ([] when none).
	UnreadKeys []unreadKey `json:"unread_keys"`
	// RootDefaultsRefused: the root `defaults:` thresholds (not `_` keys)
	// whose value the exporter refuses (parseThresholdNumber on the
	// text as written, config.RootDefaultRefusals' verdict), each {key, text,
	// refused}, sorted by key: no tenant gets a default row for one. The
	// tree's verdict, not a tenant's — a tenant that does not write the key
	// also names it in keys[] (root_default_refused). Always present: []
	// when none, null when the exporter dropped the root carrier itself (no
	// verdict), as effective's.
	RootDefaultsRefused []rootDefaultRefused `json:"root_defaults_refused"`
	// SeverityDedupProblems / SeverityDedupSchedules, with
	// --config-facts only (absent otherwise, [] when none): the tree's
	// `_severity_dedup` values the exporter does not read, and those written
	// with a schedule (severityDedupReport). The tree's verdict, as
	// RootDefaultsRefused: --tenant does not narrow them.
	SeverityDedupProblems  *[]severityDedupProblem  `json:"severity_dedup_problems,omitempty"`
	SeverityDedupSchedules *[]severityDedupSchedule `json:"severity_dedup_schedules,omitempty"`
	// tenants_requested / tenants_absent, with --tenant only
	// (tenant_subset.go): Tenants then holds those of the requested
	// tenants the tree has, judged over them alone.
	tenantSubset
}

// unreadKey is one entry of servedValuesDoc.UnreadKeys.
type unreadKey struct {
	File   string `json:"file"`
	Key    string `json:"key"`
	Reason string `json:"reason"`
}

// rootDefaultRefused is one entry of servedValuesDoc.RootDefaultsRefused.
type rootDefaultRefused struct {
	Key     string `json:"key"`
	Text    string `json:"text"`
	Refused string `json:"refused"`
}

// rootDefaultsRefused is the build's refused root thresholds (not `_` keys:
// LoadReport.RootDefaultsRefused, which refused is, holds those too), sorted
// by key — served-values' and effective's `root_defaults_refused` alike.
func rootDefaultsRefused(refused []config.RootDefaultRefusal) []rootDefaultRefused {
	out := []rootDefaultRefused{}
	for _, r := range refused {
		if config.BaseRowsSkipKey(r.Key) {
			continue
		}
		out = append(out, rootDefaultRefused{Key: r.Key, Text: r.Text, Refused: r.Reason})
	}
	return out
}

// rootDefaultsRefusedOf is the document's `root_defaults_refused`: null when
// the root carrier itself is dropped (no verdict, as effective writes it).
func rootDefaultsRefusedOf(rep config.LoadReport) []rootDefaultRefused {
	if rep.RootDefaultsUnjudged {
		return nil
	}
	return rootDefaultsRefused(rep.RootDefaultsRefused)
}

// refusedTextsOf is the text each refused root `defaults:` key was written
// as (LoadReport.RootDefaultsRefused), keyed by key.
func refusedTextsOf(rep config.LoadReport) map[string]string {
	out := make(map[string]string, len(rep.RootDefaultsRefused))
	for _, r := range rep.RootDefaultsRefused {
		out[r.Key] = r.Text
	}
	return out
}

// skippedFile is one entry of servedValuesDoc.Skipped or .Unreadable.
type skippedFile struct {
	File   string `json:"file"`
	Reason string `json:"reason"`
}

// servedTenantValues is one tenant's reading.
type servedTenantValues struct {
	// Values: every threshold key with a /metrics row (canonical spelling →
	// the row's value, always a finite JSON number), plus the reserved keys
	// as the exporter's resolvers read them at `at`. ⛔ A threshold value is
	// written as a bare float64 on purpose: the resolver refuses
	// NaN / ±Inf on every serving path (threshold_matrix_paths_test.go), and
	// should one ever reach here, encoding/json refuses the document and the
	// run fails (exit 2) — no text spelling of a non-finite value to read.
	Values map[string]any `json:"values"`
	// Severities: the severity label of each threshold key in Values.
	Severities map[string]string `json:"severities"`
	// Series: for each threshold key in Severities — exactly those
	// keys — the /metrics series its rows are (metricsSeries: the family name
	// and full label set as the Gather returns them, the resolver's metric
	// key, the legacy-twin mark, the dimensional labels). One series, or two
	// for every key derived from a #1231 alias target — the target, its
	// `_critical`, its dimensional spellings: its row, then its legacy twin
	// (LegacyTwin true; checkKeySeries). A key with no /metrics row
	// (Unserved, or only in Dropped) has no entry; `_custom_alerts` has none
	// either (its rows are its value). Always present ({} when none).
	Series map[string][]metricsSeries `json:"series"`
	// Unserved: keys of the tenant's merged config with no entry in Values
	// (switched off, or served by nothing), keyed as the merged config spells
	// them, value as written — plus the threshold keys the tenant inherits
	// from a subtree `_defaults.yaml` that the exporter's build cannot
	// deliver (config.LoadReport.Undeliverable; reserved keys, keys
	// the exporter never serves as a row and switched-off keys are not
	// included): the build leaves them out of the tenant's map, so the merged
	// config does not carry them, but the tenant's effective config shows
	// them. Keyed as that defaults file spells them; the value is NOT as
	// written but the build's normalised rendering of the deepest level that
	// writes the key in a threshold shape (a YAML `1e6` is "1e+06"). Also
	// the root `defaults:` entries the tenant does not write that serve it
	// no row: a dimensional key and a `_` key the registry does not
	// list, with the root's value.
	Unserved map[string]any `json:"unserved"`
	// Dropped: keys the resolver produced a row for but whose series the
	// exporter cannot build (client_golang rejects the label set), so
	// /metrics drops the row. Canonical key → the rejection of each dropped
	// row. Such a key is in Values only if another of its rows was kept.
	Dropped map[string][]string `json:"dropped"`
	// sameSeries, only of servedDay's reading (the key verdict's; not in this
	// document): each set of the tenant's keys that give one /metrics series
	// in some part of the day, sorted, their `{…}` as the config writes it and
	// their name canonical (keyverdict matches them to retired names).
	sameSeries [][]string
	// Schedules, only with --schedules (nil, and absent from
	// the JSON, without it — the reading costs one resolve and Gather per
	// piece of the day): the whole UTC day of every threshold key that
	// /metrics serves at some minute of it, or whose time-boxed override the
	// exporter honours (an `expires:` on a base key) — a superset of the
	// threshold keys of Values. Canonical key → its segments, read from the
	// exporter's own resolver, not from the schedule as written: see
	// addSchedules. `_custom_alerts` is not included.
	Schedules *map[string]servedSchedule `json:"schedules,omitempty"`
	// StateFilters (ADR-204): every state filter on for the tenant at `at`
	// — exactly the user_state_filter rows /metrics serves for it — with the
	// severity label of its row (config.ResolvedStateFilter). A filter that
	// is off has no entry; Values' `_state_<filter>` stays the true/false
	// reading. A sibling of Values rather than a new type for
	// `_state_<filter>` (a reader tests that value `is True`) or a key of
	// Severities (readers take those keys for threshold keys). Always
	// present ({} when none).
	StateFilters map[string]servedStateFilter `json:"state_filters"`
	// TimeBoxes: every time-box the exporter honours on an operational
	// mode, keyed by the reserved key that writes it — `_silent_mode` (one
	// entry per silenced severity) and `_state_maintenance` (structured
	// form, when the maintenance filter is declared) — with `expires` as the
	// exporter parsed it (RFC3339, sub-second digits kept) and its
	// verdict at `at`. The mode's own reading in Values says only whether
	// it is in force at `at`, so extending a silence or making it
	// open-ended changes nothing there; it changes this. A mode with no
	// time-box (or one the exporter ignores) has no entry. Always present
	// ({} when none).
	TimeBoxes map[string][]servedTimeBox `json:"time_boxes"`
	// Routing: the tenant's `_routing` as config.ResolveRouting reads it.
	// The collector does not read `_routing` — the route generator does
	// (reserved_keys.json) — so it is not in Values, and Keys says the
	// exporter does not read it; it is here for the readers that show a
	// tenant's receiver (config-diff, platform-data). Absent when the
	// resolver accepts no `_routing` for the tenant; a `_routing` it
	// rejects is in Unserved, as written.
	Routing map[string]any `json:"routing,omitempty"`
	// Keys (ADR-205 §5): for every key of the tenant's merged
	// config and every key of Unserved, whether the exporter reads it, why
	// not, and what the reserved-key registry declares for a `_` key — and
	// for every threshold key the root `defaults:` writes as a
	// value the root decode refuses that the tenant does not write (reason
	// root_default_refused). Facts only: no verdict on keys another
	// reader owns. Always present.
	Keys map[string]servedKey `json:"keys"`
	// KeyChecks (ADR-205 §11): the two checks on the tenant's keys as
	// written that the CI readers print and no longer judge themselves —
	// ValidateTenantKeys' records about a `version` label and about a
	// retired spelling, as structured fields with a constant reason.
	// Always present ([] when none).
	KeyChecks servedKeyChecks `json:"key_checks"`
	// CustomAlertRows: the custom-alert rows the tenant's `_custom_alerts`
	// asks /metrics to serve, counted before the per-tenant metric limit
	// (max_metrics_per_tenant) truncates them (config.CustomAlertRowCount)
	// — what the per-tenant cap on custom alerts is judged on. The
	// `_custom_alerts` entry of Values is what survives the truncation.
	// Always present (0 when none).
	CustomAlertRows int `json:"custom_alert_rows"`
	// CustomAlerts: every element of the tenant's `_custom_alerts`, in
	// declaration order, as the exporter's resolver judges it
	// (config.CustomAlertEntries): what the custom-alert compiler builds its
	// rules from. Not truncated: truncation is per scrape and depends
	// on the tenant's other keys. Always present ([] when none, and when the
	// block is no list — CustomAlertsError then says why).
	CustomAlerts []servedCustomAlert `json:"custom_alerts"`
	// CustomAlertsError: why the tenant's `_custom_alerts` is no list
	// (the exporter serves none of it); absent when it is one.
	CustomAlertsError string `json:"custom_alerts_error,omitempty"`
	// CustomAlertsFinding: the kind of the error da-guard reports for
	// a block that is no list (guard.CustomAlertBlockFindingKind,
	// custom_alert_rejected on Field `_custom_alerts`); null when it is one.
	// Always present, like custom_alerts[].finding.
	CustomAlertsFinding *string `json:"custom_alerts_finding"`
}

// servedCustomAlert is one entry of servedTenantValues.CustomAlerts.
type servedCustomAlert struct {
	Index int `json:"index"`
	// Spec: config.CustomAlertSpec.Fields — the entry as decoded.
	Spec map[string]any `json:"spec"`
	// Status: served, disabled, rejected or duplicate (config.CustomAlertServed,
	// CustomAlertDisabled, CustomAlertRejected, CustomAlertDuplicated).
	Status string `json:"status"`
	// Reason: why a rejected or duplicate entry is not served.
	Reason string `json:"reason,omitempty"`
	// RecipeID and Severities, for a served or disabled entry: the rows it
	// serves (would serve, switched back on), in row order.
	RecipeID   string   `json:"recipe_id,omitempty"`
	Severities []string `json:"severities,omitempty"`
	// Refused, on a rejected entry only: the exporter rejects it
	// because it refuses its `threshold:` as a threshold value —
	// "non_finite" or "unparsed" (config.CustomAlertEntry.Refused), the
	// classes keys[].refused uses. da-guard reports such an entry as
	// value_not_served. Absent for any other rejection.
	Refused string `json:"refused,omitempty"`
	// Finding: the kind of the error da-guard reports for this
	// entry (guard.CustomAlertFindingKind) — value_not_served,
	// custom_alert_duplicate_series or custom_alert_rejected; null when
	// da-guard reports none (served, disabled, or switched off). Always
	// present, so a reader tells a da-guard older than the field from "no
	// finding".
	Finding *string `json:"finding"`
}

// customAlertFinding is servedCustomAlert.Finding of e.
func customAlertFinding(e config.CustomAlertEntry) *string {
	return kindOrNil(guard.CustomAlertFindingKind(e))
}

// customAlertsOf is a tenant's `custom_alerts`, `custom_alerts_error` and
// `custom_alerts_finding` (overrides: its built map) — the exporter's walk of
// its `_custom_alerts` (config.CustomAlertEntries), which reads no instant:
// the one builder of those fields, for every mode of served-values.
func customAlertsOf(tenant string, overrides map[string]config.ScheduledValue) ([]servedCustomAlert, string, *string) {
	entries, blockErr := config.CustomAlertEntries(tenant, overrides)
	out := make([]servedCustomAlert, 0, len(entries))
	for _, e := range entries {
		out = append(out, servedCustomAlert{Index: e.Index, Spec: e.Spec.Fields(),
			Status: e.Status, Reason: e.Reason, RecipeID: e.RecipeID, Severities: e.Severities,
			Refused: e.Refused, Finding: customAlertFinding(e)})
	}
	return out, blockErr, kindOrNil(guard.CustomAlertBlockFindingKind(blockErr))
}

// metadataReading is a tenant's `_metadata` as the exporter's resolver reads
// it (config.ResolvedMetadata, which reads no instant): `values._metadata`
// of the default mode and `metadata` of --config-facts.
func metadataReading(m config.ResolvedMetadata) map[string]any {
	return map[string]any{
		"runbook_url": m.RunbookURL,
		"owner":       m.Owner,
		"tier":        m.Tier,
		"environment": m.Environment,
		"region":      m.Region,
		"domain":      m.Domain,
		"tags":        nonNilStrings(m.Tags),
		"groups":      nonNilStrings(m.Groups),
	}
}

// kindOrNil is k's name, or nil for the zero Kind.
func kindOrNil(k findingkind.Kind) *string {
	if k.IsZero() {
		return nil
	}
	s := k.String()
	return &s
}

// servedKeyChecks is servedTenantValues.KeyChecks: one entry per
// config.KeyCheck of the tenant, sorted by key, then kind.
type servedKeyChecks []servedKeyCheck

// servedKeyCheck is one config.KeyCheck. Key and Head are the only
// fields that carry what the author wrote; every other field is a closed-set
// kind, a name from the alias table, or a constant sentence — so a reader
// that prints them names the key from Key / Head its own way (Python's
// shown_key), never from a sentence Go built around it.
type servedKeyCheck struct {
	// Kind is one of config.KeyCheckKinds.
	Kind string `json:"kind"`
	// Key is the key as the tenant's config writes it.
	Key string `json:"key"`
	// Head is Key's metric name (Key before its first `{`).
	Head string `json:"head"`
	// ReplacementHead is the metric name of the spelling that replaces Key,
	// for a renamed kind; null for a `version` label kind.
	ReplacementHead *string `json:"replacement_head"`
	// Reason is the kind's constant sentence (config.KeyCheck.Reason).
	Reason string `json:"reason"`
}

// keyChecksOf fills KeyChecks of every tenant of tenants from cfg.
func keyChecksOf(cfg *config.ThresholdConfig, tenants map[string]servedTenantValues) {
	kv := cfg.ValidateTenantKeysByTenant()
	for tid, tv := range tenants {
		tv.KeyChecks = servedKeyChecksOf(kv.Tenants[tid].KeyChecks)
		tenants[tid] = tv
	}
}

// servedKeyChecksOf is checks as servedKeyChecks, sorted by key, then kind;
// [] for none.
func servedKeyChecksOf(checks []config.KeyCheck) servedKeyChecks {
	out := make(servedKeyChecks, 0, len(checks))
	for _, c := range checks {
		e := servedKeyCheck{Kind: string(c.Kind), Key: c.Key, Head: c.Head, Reason: c.Reason()}
		if c.Kind.IsRenamed() {
			r := c.ReplacementHead
			e.ReplacementHead = &r
		}
		out = append(out, e)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Key != out[j].Key {
			return out[i].Key < out[j].Key
		}
		return out[i].Kind < out[j].Kind
	})
	return out
}

// servedKey is one entry of servedTenantValues.Keys.
//
// Exporter, for a key that is not `_`-prefixed and `_custom_alerts`: the
// key owns a row the resolver produced — kept (Values) or dropped (Dropped).
// For a `_` key the registry does not list it is false: the exporter reads
// it in no layer. For any other registered `_` key it is what
// the registry declares (reserved_keys.json, whose layers
// tests/shared/test_reserved_key_probes.py measures; the merged config holds
// only what the exporter's build took in), whether or not the resolver
// accepts its value, except that a `_state_<filter>` whose filter the root
// does not declare has no reading and is not read.
type servedKey struct {
	Exporter bool `json:"exporter"`
	// Reason is why the exporter does not read the key, one of the
	// keyReasonDisabled… constants; absent when Exporter is true.
	Reason string `json:"reason,omitempty"`
	// Registered is set for a `_` key only: whether reserved_keys.json lists
	// it (or a prefix of it). A retired key is not registered.
	Registered *bool `json:"registered,omitempty"`
	// Declared: the registry's other readers of a registered `_` key, reader
	// → the layers it reads the key in. The caller joins them with the
	// key's layer (da-guard effective's key_sources). Absent when none.
	Declared map[string][]string `json:"declared,omitempty"`
	// Hint is the registry's hint for a retired key: a retired reserved
	// key (Reason retired), or a retired threshold key (the threshold
	// registry's `retired_keys:`), whose Exporter / Reason stay what
	// /metrics measured.
	Hint string `json:"hint,omitempty"`
	// Refused, for a threshold key only: why the row resolver
	// refused the key's value at --at — config.RefusedNonFinite
	// ("non_finite": NaN or ±Inf) or config.RefusedUnparsed ("unparsed") —
	// whether it then served the platform default (a base key: Exporter
	// true) or no row (Reason value_non_finite / value_unparsed). Absent
	// when the value is read: a number, or a disable (Reason disabled). Set
	// only when the resolver itself recorded the refusal
	// (config.TenantValuesNotServed), so a key the platform does not declare
	// stays no_row whatever it holds. Also set on a key with Reason
	// root_default_refused: the value refused is the root default's, which
	// leaves the tenant no row.
	Refused string `json:"refused,omitempty"`
	// Disable, only with --disable-effects and only for a key that reads
	// `disable` in some part of the day and is not a registered `_` key:
	// what switching it off does to the user_threshold rows /metrics serves — effective or
	// noop — by resolving the tree again without it (served_disable.go).
	Disable string `json:"disable,omitempty"`
	// SwitchedOffWith, only with --disable-effects: for a `<key>_critical`
	// / `<key>{…}` key the tenant's base `<key>: disable` switches off in
	// some part of the day, that base (as the tenant's config spells it) —
	// read off /metrics by the same counterfactual.
	SwitchedOffWith string `json:"switched_off_with,omitempty"`
	// DeadEntries, for a threshold key the tenant's merged config
	// writes as a schedule: the entries of that schedule /metrics serves at
	// no minute of the UTC day (config.ScheduledValue.DeadEntries — the
	// resolver's own reading of which entry serves a minute), read off the
	// schedule as written whatever --at is (deadEntriesOf). Absent
	// when none, and for a key shadowed or undeliverable, whose value is
	// never the one served. A key with no row at --at (no_row) keeps its
	// entries: whether it is read is judged over the whole day.
	DeadEntries []config.DeadEntry `json:"dead_entries,omitempty"`
	// foldedBeside / inPlaceOf / rootDisable are keyverdict.ServedKey's
	// FoldedBeside, InPlaceOf (both set by servedDay only) and RootDisable:
	// the verdict's, not fields of this document.
	foldedBeside, inPlaceOf, rootDisable bool
}

// Reasons of servedKey.Reason — a closed set.
const (
	// keyReasonDisabled: the value at --at switches the key off. Whether
	// switching it off changed what /metrics serves is not decided here.
	keyReasonDisabled = "disabled"
	// keyReasonNoRow: a threshold key (or `_custom_alerts`) the resolver
	// produced no row for — a misspelt key and a key the platform does not
	// declare alike.
	keyReasonNoRow = "no_row"
	// keyReasonDimensionUndeclared: a dimensional key of a base the
	// platform declares, with no row because its selector carries a label
	// the root `dimensions:` does not declare for that base
	// (config.DimensionUndeclared) — declared there, or the
	// label respelt, it is served.
	keyReasonDimensionUndeclared = "dimension_undeclared"
	// keyReasonUndeliverable: LoadReport.Undeliverable.
	keyReasonUndeliverable = "undeliverable"
	// keyReasonShadowed: a line whose threshold the same tenant also writes
	// in its other spelling (canonical, retired), that other line being the
	// one served (config.FoldedAway).
	keyReasonShadowed = "shadowed"
	// keyReasonNotExporterKey: a registered `_` key the exporter does not
	// read (Declared names who does).
	keyReasonNotExporterKey = "not_exporter_key"
	// keyReasonStateFilterUndeclared: `_state_<filter>` for a filter the
	// root `state_filters:` does not declare.
	keyReasonStateFilterUndeclared = "state_filter_undeclared"
	// keyReasonUnregistered: a `_` key the registry does not list; the
	// exporter reads it in no layer, a `disable` included.
	keyReasonUnregistered = "unregistered"
	// keyReasonRetired: a retired key (Hint says what replaced it).
	keyReasonRetired = "retired"
	// keyReasonValueNonFinite: the resolver refused the key's value
	// as a non-finite number (NaN, ±Inf) and serves no row for it — not a
	// switch-off: the alert the value was written for can never fire.
	keyReasonValueNonFinite = "value_non_finite"
	// keyReasonValueUnparsed: the resolver refused the key's value
	// as one it cannot read and serves no row for it.
	keyReasonValueUnparsed = "value_unparsed"
	// keyReasonRootDefaultRefused: a threshold key the
	// tenant does not write, whose root `defaults:` value the resolver
	// refuses (config.RefusedRootDefaults: parseThresholdNumber on the text
	// as written): it serves no default row for it, so the tenant has none —
	// not a switch-off, and not a key nobody declares. Refused is why, in the
	// tenant values' own words (non_finite, unparsed). da-guard reports the
	// root value as root_default_refused.
	keyReasonRootDefaultRefused = "root_default_refused"
	// keyReasonBaseDisabled: a `<base>_critical` / `<base>{…}` key
	// the critical or dimensional phase reads and serves no row for at --at,
	// because the tenant switches its base off there
	// (config.FamilyHeadOffAt) — what the base's `disable` asks. Read: the
	// phase read it to switch it off with its base.
	keyReasonBaseDisabled = "base_disabled"
)

// refusedReason is the keyReasonDisabled… / segment reason of a refusal
// (config.RefusedValueAt) that leaves no row.
func refusedReason(refused string) string {
	if refused == config.RefusedNonFinite {
		return keyReasonValueNonFinite
	}
	return keyReasonValueUnparsed
}

// recordedReasons is, lazily, the verdict the resolver recorded over the
// whole UTC day for a canonical key of tenant (config.TenantValuesNotServed;
// "" for none).
func recordedReasons(cfg *config.ThresholdConfig, tenant string, at time.Time) func(canon string) string {
	var table map[string]string
	return func(canon string) string {
		if table == nil {
			table = cfg.TenantValuesNotServed(tenant, at)
			if table == nil {
				table = map[string]string{}
			}
		}
		return table[canon]
	}
}

// isRecordedRefusal reports whether a recorded verdict is a refused value
// (NotServedValueUnparsed / NotServedValueUnparsedDropped): the condition
// under which served-values names a refusal at all (servedKey.Refused).
func isRecordedRefusal(r string) bool {
	return r == config.NotServedValueUnparsed || r == config.NotServedValueUnparsedDropped
}

// servedTimeBox is one entry of servedTenantValues.TimeBoxes.
type servedTimeBox struct {
	// Target is the silenced severity for `_silent_mode`; empty (absent)
	// for `_state_maintenance`.
	Target  string `json:"target,omitempty"`
	Expires string `json:"expires"`
	Expired bool   `json:"expired"`
}

// servedStateFilter is one entry of servedTenantValues.StateFilters.
type servedStateFilter struct {
	Severity string `json:"severity"`
}

// servedSchedule is one key's day. Segments cover 00:00–24:00 UTC in order,
// with no gap, adjacent segments with the same value and severity merged.
// Expires / Expired are there only when the exporter honours an `expires:`
// on the key (config.ResolveThresholdExpiriesAt — base keys only): Expires
// as written, Expired the exporter's verdict at `at`. The segments already
// follow that verdict (an expired override serves the platform default);
// they do not follow `expires:` passing later.
type servedSchedule struct {
	Segments []scheduleSegment `json:"segments"`
	Expires  string            `json:"expires,omitempty"`
	Expired  *bool             `json:"expired,omitempty"`
}

// scheduleSegment is [From, To) of the UTC day ("HH:MM"; To of the last is
// "24:00"). Value is the served number (as in Values), or null (jsonNull):
// the key has no /metrics row in that segment (switched off, dropped, or
// nothing to serve). Severity is the row's severity label, written whenever
// Value is a number — also when it is empty (`"70:"` serves severity="", as
// Severities says) — and absent when Value is null. It is a pointer
// for that reason: nil is "absent", a pointer to "" is the empty label.
// Series is the key's series in that segment, as in
// servedTenantValues.Series — read from that segment's own Gather, since a
// window's `N:critical` serves another series; absent when Value is null.
// Error, set only on a segment in which the exporter's /metrics cannot be
// gathered at all (HTTP 500 — nothing is served, for any key), is that
// Gather's failure; Value, Severity and Series are then absent.
type scheduleSegment struct {
	From     string          `json:"from"`
	To       string          `json:"to"`
	Value    any             `json:"value,omitempty"`
	Severity *string         `json:"severity,omitempty"`
	Series   []metricsSeries `json:"series,omitempty"`
	Error    string          `json:"error,omitempty"`
	// Reason, only on a segment whose Value is null: why the key
	// serves no row there — "disabled" (a disable written for that part of
	// the day), "value_non_finite" or "value_unparsed" (a value the resolver
	// refused; the keyReasonDisabled… constants). Absent when there is nothing to serve.
	Reason string `json:"reason,omitempty"`
}

// jsonNull is a segment's Value when the key is not served: an explicit JSON
// null, where a nil Value (an Error segment) leaves the field out.
var jsonNull = json.RawMessage("null")

type servedValuesFlags struct {
	configDir      string
	at             string
	schedules      bool
	schedulesOnly  bool
	configFacts    bool
	disableEffects bool
	tenants        tenantList
}

func parseServedValuesFlags(args []string, errOut io.Writer) (*servedValuesFlags, error) {
	fs := flag.NewFlagSet(programName+" "+servedValuesCmd, flag.ContinueOnError)
	fs.SetOutput(errOut)
	f := &servedValuesFlags{}
	fs.StringVar(&f.configDir, "config-dir", "",
		"Path to the conf.d/ root. Required.")
	fs.StringVar(&f.at, "at", "",
		"Instant to resolve at, RFC3339 (e.g. 2026-07-01T03:00:00Z). Empty = now.")
	fs.BoolVar(&f.schedules, "schedules", false,
		"Also print each tenant's schedules: every threshold key over the whole UTC day.\n"+
			"Resolves the tree once per part of the day in which some schedule changes.")
	fs.BoolVar(&f.schedulesOnly, "schedules-only", false,
		"Print each tenant's schedules and nothing read at --at alone (#3877): a tenant's\n"+
			"entry is {\"schedules\"} only, and a part of the day in which /metrics cannot be\n"+
			"gathered is a segment carrying that error wherever --at falls, never exit 2 —\n"+
			"so the time of day of --at (default now) cannot change the outcome.\n"+
			"--at still decides what has expired. Not with --schedules or --disable-effects.")
	fs.BoolVar(&f.configFacts, "config-facts", false,
		"Print each tenant's fields the exporter reads at no instant and nothing else (#3918):\n"+
			"custom_alerts, custom_alerts_error, custom_alerts_finding (as the default mode writes them)\n"+
			"metadata (the default mode's values._metadata), expected_exporters (its\n"+
			"values._expected_exporters), routing, severity_dedup (its values._severity_dedup) and\n"+
			"namespaces (the Kubernetes namespaces that are the tenant's);\n"+
			"the document adds severity_dedup_problems and severity_dedup_schedules, the tree's\n"+
			"_severity_dedup values the exporter does not read or reads the default of alone.\n"+
			"Nothing is resolved or gathered: a part\n"+
			"of the day /metrics cannot be gathered in, or the time the run starts at, changes nothing.\n"+
			"Not with --at, --schedules, --schedules-only or --disable-effects.")
	fs.BoolVar(&f.disableEffects, "disable-effects", false,
		"For every key a tenant switches off (disable), say in keys[].disable whether that changes\n"+
			"what /metrics serves (effective / noop), by resolving the tree again without it, and\n"+
			"in keys[].switched_off_with the base whose disable switches a family key off (#3046).\n"+
			"Costs (most switched-off keys of one tenant) x (parts of the day) resolves.")
	fs.Var(&f.tenants, "tenant",
		"Compute only this tenant (repeatable): the whole tree is still loaded, every platform file read;\n"+
			"the document then carries tenants_requested and tenants_absent (requested, not in the tree),\n"+
			"and whether /metrics can be gathered is judged over the requested tenants only.")
	fs.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s --config-dir <dir> [--at <RFC3339>] [--schedules | --schedules-only] [--disable-effects] [--tenant <id> ...]\n"+
			"       %s %s --config-dir <dir> --config-facts [--tenant <id> ...]\n",
			programName, servedValuesCmd, programName, servedValuesCmd)
		fmt.Fprintf(errOut, "Print, as JSON, the values the exporter's /metrics serves per tenant.\n\n")
		fmt.Fprintf(errOut, "Each tenant's \"series\" maps every threshold key of \"severities\" to the /metrics series\n"+
			"its rows are, read back from the Gather: [{\"name\", \"labels\" (the full label set),\n"+
			"\"metric_key\" (the key the resolver parsed the component/metric labels from, e.g. X for\n"+
			"X_critical and X{db=\"a\"}), \"legacy_twin\", \"dimensions\", \"dimensions_regex\"}]. Every key\n"+
			"derived from a retired alias's target (the target, its _critical, its dimensional\n"+
			"spellings) has two: its own row (\"legacy_twin\": false) first, then the same value\n"+
			"under the retired metric identity (\"legacy_twin\": true). A key with no /metrics row\n"+
			"(unserved, or only dropped) and _custom_alerts have no entry. With --schedules each\n"+
			"served segment carries its own \"series\" (an `N:critical` window serves another one);\n"+
			"a segment with a null value or an error has none.\n\n"+
			"With --schedules or --schedules-only the document also carries \"ungathered\" (#3991):\n"+
			"every part of the UTC day in which /metrics cannot be gathered at all, [{\"from\", \"to\",\n"+
			"\"error\"}] in order ([] when none). A segment carries that error only on a key its tenant\n"+
			"serves; a tenant serving no key then, or a tree never gathered all day, is read here.\n\n"+
			"Each tenant's \"state_filters\" maps every state filter on for it at --at to the severity\n"+
			"label of its user_state_filter row ({\"severity\"}); a filter that is off has no entry.\n"+
			"The document's \"schema\" is "+servedValuesSchema+"; a reader refuses any other value.\n\n")
		fs.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  ok\n  2  caller error, a tree the exporter rejects (e.g. a tenant declared twice),\n"+
			"     a conf.d path or any output string that is not valid UTF-8, or a Gather failure of the same\n"+
			"     collectors production /metrics serves (e.g. two keys producing one series) at --at\n"+
			"     (with --schedules-only such a failure is the segment's error instead; --config-facts\n"+
			"     gathers nothing, so it never exits 2 for it)\n"+
			"  3  config files the exporter cannot decode or cannot read; the JSON is still written and\n"+
			"     names them in parse_failed / unreadable\n\n"+
			"Served means served to a UTF-8-negotiated scrape (the Prometheus 3 default); a scrape with\n"+
			"legacy or underscores escaping may see labels such as {a-b} and {a.b} collide.\n")
	}
	if err := fs.Parse(args); err != nil {
		return nil, err
	}
	if fs.NArg() > 0 {
		fmt.Fprintf(errOut, "%s %s: unexpected argument %q\n", programName, servedValuesCmd, fs.Arg(0))
		return nil, errors.New("unexpected argument")
	}
	if f.schedulesOnly && f.schedules {
		// Two documents of different shapes: say which one, never pick.
		fmt.Fprintf(errOut, "%s %s: --schedules and --schedules-only print different documents; give one of them\n", programName, servedValuesCmd)
		return nil, errors.New("--schedules with --schedules-only")
	}
	if f.schedulesOnly && f.disableEffects {
		// keys[].disable is read at --at; --schedules-only prints no keys.
		fmt.Fprintf(errOut, "%s %s: --schedules-only prints no keys, so --disable-effects has nothing to fill\n", programName, servedValuesCmd)
		return nil, errors.New("--schedules-only with --disable-effects")
	}
	if f.configFacts {
		// A flag accepted and then never read is a caller error.
		for _, other := range []struct {
			given bool
			name  string
		}{{f.at != "", "--at"}, {f.schedules, "--schedules"}, {f.schedulesOnly, "--schedules-only"},
			{f.disableEffects, "--disable-effects"}} {
			if other.given {
				fmt.Fprintf(errOut, "%s %s: --config-facts reads nothing at an instant or over the day, so %s has nothing to do\n",
					programName, servedValuesCmd, other.name)
				return nil, errors.New("--config-facts with " + other.name)
			}
		}
	}
	return f, nil
}

// runServedValues is the subcommand's entry point. LoadDirAt gets its own
// logger on errOut; the resolvers' log lines go wherever the process's `log`
// already goes (stderr in the binary).
func runServedValues(c *cmdCtx, args []string) int {
	return runServedValuesFilled(c, args, addSchedules)
}

// runServedValuesFilled is runServedValues with fill as what --schedules
// runs (addSchedules); a test passes the whole-tree reading it replaced
// to compare the two documents byte for byte.
func runServedValuesFilled(c *cmdCtx, args []string, fill scheduleFiller) int {
	f, err := parseServedValuesFlags(args, c.errOut)
	if err != nil {
		return flagParseExit(err)
	}
	if f.configDir == "" {
		return c.fail("--config-dir is required")
	}
	at, ok := c.parseAt(f.at, time.Now().UTC())
	if !ok {
		return exitCallerErr
	}

	// --config-facts also reports the `_severity_dedup` values of the files
	// themselves (the load's layer reports): the same one load.
	cfg, rep, written, allUnreadable, ok := loadJSONTree(c, f.configDir, at, f.configFacts)
	if !ok {
		return exitCallerErr
	}
	// What fill returned last, kept for the document: a run calls
	// it once at most when it does not fail — servedSchedulesOnly calls it
	// itself only where the reading at --at, which would have, failed first.
	// [] until then: a tree whose every file is unreadable reads nothing,
	// and its document still says so with the field present.
	var ungathered *[]ungatheredPart
	if f.schedules || f.schedulesOnly {
		ungathered = &[]ungatheredPart{}
	}
	recorded := func(cfg *config.ThresholdConfig, at time.Time, tenants map[string]servedTenantValues,
		expiries []config.ResolvedThresholdExpiry, name keyNamer, instantGathered bool) ([]ungatheredPart, error) {
		parts, err := fill(cfg, at, tenants, expiries, name, instantGathered)
		ungathered = &parts
		return parts, err
	}
	tenants := map[string]servedTenantValues{}
	days := map[string]servedTenantDay{}
	facts := map[string]servedTenantFacts{}
	requested := f.tenants.requested()
	if !allUnreadable {
		sub := subsetConfig(cfg, requested)
		if f.configFacts {
			facts = servedConfigFacts(sub)
		} else if f.schedulesOnly {
			days, err = servedSchedulesOnly(sub, at, rep.Undeliverable, recorded, written, refusedTextsOf(rep))
		} else {
			var withSchedules scheduleFiller
			if f.schedules {
				withSchedules = recorded
			}
			tenants, err = servedValuesFilled(sub, at, rep.Undeliverable, withSchedules, written, refusedTextsOf(rep), false)
			if err == nil && f.disableEffects {
				err = addDisableEffects(sub, at, tenants, written)
			}
		}
		if err != nil {
			return c.fail("%v", err)
		}
		if !f.schedulesOnly && !f.configFacts {
			spellAsWritten(tenants, written)
			keyChecksOf(sub, tenants)
		}
	}
	var docTenants any = tenants
	present := func(t string) bool { _, ok := tenants[t]; return ok }
	if f.schedulesOnly {
		docTenants = days
		present = func(t string) bool { _, ok := days[t]; return ok }
	}
	if f.configFacts {
		docTenants = facts
		present = func(t string) bool { _, ok := facts[t]; return ok }
	}
	parseFailed := rep.ParseFailed
	if parseFailed == nil {
		parseFailed = []string{}
	}
	skipped := make([]skippedFile, 0, len(rep.NoTenant))
	for _, name := range rep.NoTenant {
		skipped = append(skipped, skippedFile{File: name, Reason: config.NoTenantReason})
	}
	unreadable := unreadableEntries(rep.Unreadable)
	unreadKeys := make([]unreadKey, 0, len(rep.RootDefaultsUnread))
	for _, u := range rep.RootDefaultsUnread {
		unreadKeys = append(unreadKeys, unreadKey{File: u.File, Key: u.Key, Reason: config.NotServedRootDefaultsUnwrapped})
	}
	doc := servedValuesDoc{
		Schema:              servedValuesSchema,
		ConfigHash:          configHashField(rep.TreeIdentity),
		At:                  at.Format(time.RFC3339),
		ParseFailed:         parseFailed,
		Skipped:             skipped,
		Unreadable:          unreadable,
		Tenants:             docTenants,
		Ungathered:          ungathered,
		UnreadKeys:          unreadKeys,
		RootDefaultsRefused: rootDefaultsRefusedOf(rep),
		tenantSubset:        subset(requested, present),
	}
	if f.schedulesOnly {
		doc.NextExpiry = nextExpiryOf(cfg)
	}
	if f.configFacts {
		doc.At = "" // reads no instant (#3918): omitted
		problems, schedules := severityDedupReport(rep)
		doc.SeverityDedupProblems, doc.SeverityDedupSchedules = &problems, &schedules
	}
	return c.emitJSONDoc(doc, parseFailed, unreadable)
}

// nextExpiry is servedValuesDoc.NextExpiry: At in UTC, as --at takes it.
type nextExpiry struct {
	At      string   `json:"at"`
	Tenants []string `json:"tenants"`
}

// nextExpiryOf is cfg's NextLapse. An instant past the year 9999 in UTC has
// no RFC 3339 text: it is none to come.
func nextExpiryOf(cfg *config.ThresholdConfig) *nextExpiry {
	at, tenants := cfg.NextLapse()
	if len(tenants) == 0 || at.UTC().Year() > 9999 {
		return &nextExpiry{Tenants: []string{}}
	}
	return &nextExpiry{At: at.UTC().Format(time.RFC3339Nano), Tenants: tenants}
}

// loadJSONTree is the load every JSON subcommand that reads a whole tree as
// the exporter serves it starts with (served-values, compile-custom-alerts):
// refuse a conf.d path that is not valid UTF-8 (utf8_names.go), load
// the tree, and refuse what JSON cannot carry (checkUTF8). A tree whose every
// config file is unreadable is not "no .yaml files": the exporter
// serves nothing from it, so allUnreadable is set and the caller writes a
// document that names the files in unreadable (exit 3) — a --config-dir the
// walk cannot list too, named as "." (walk_error). Only a tree with no
// config file at all is refused. ok=false: refused, the reason already on
// errOut (exit 2).
func loadJSONTree(c *cmdCtx, dir string, at time.Time, layers bool) (cfg *config.ThresholdConfig, rep config.LoadReport,
	written map[string]map[string]string, allUnreadable, ok bool) {
	if c.refusesTree(dir) {
		return nil, rep, nil, false, false
	}
	load := config.LoadDirReportWrittenAt
	if layers {
		load = config.LoadDirReportLayersAt
	}
	cfg, rep, written, err := load(dir, log.New(c.errOut, "", 0), at)
	allUnreadable = errors.Is(err, config.ErrNoYAMLFiles) && len(rep.Unreadable) > 0
	if err != nil && !allUnreadable {
		c.say("%v", err)
		return nil, rep, nil, false, false
	}
	if rep.RootListErr != nil {
		// The reason; the root itself is named in unreadable as ".".
		c.say("%v", rep.RootListErr)
	}
	if !allUnreadable {
		if err := checkUTF8(cfg); err != nil {
			c.say("%v", err)
			return nil, rep, nil, false, false
		}
	}
	return cfg, rep, written, allUnreadable, true
}

// checkUTF8 refuses, before anything is resolved, a tree whose tenant ids or
// keys are not valid UTF-8, naming where in the config the string sits. JSON
// cannot carry such a string: encoding/json writes U+FFFD for the bad bytes,
// so two distinct keys can come out as one and a reader silently loses one of
// them. It must run before the Gather: the exporter's collector panics on
// such a tenant id. checkOutputUTF8 is the net over everything else
// the output carries.
func checkUTF8(cfg *config.ThresholdConfig) error {
	for tenant, overrides := range cfg.Tenants {
		if !utf8.ValidString(tenant) {
			return fmt.Errorf("tenant %q: the tenant id is not valid UTF-8; JSON cannot carry it", tenant)
		}
		for k := range overrides {
			if !utf8.ValidString(k) {
				return fmt.Errorf("tenant %q: key %q is not valid UTF-8; JSON cannot carry it", tenant, k)
			}
		}
	}
	for k := range cfg.Defaults {
		if !utf8.ValidString(k) {
			return fmt.Errorf("defaults: key %q is not valid UTF-8; JSON cannot carry it", k)
		}
	}
	for name := range cfg.StateFilters {
		if !utf8.ValidString(name) {
			return fmt.Errorf("state_filters: name %q is not valid UTF-8; JSON cannot carry it", name)
		}
	}
	return nil
}

// checkOutputUTF8 walks every string the output document carries — struct
// fields, map keys and values, list items, whatever their nesting — and
// refuses the first that is not valid UTF-8, naming its path (keys and the
// string itself shown with %q). It follows the value structure, so a plain
// field added later is walked without being listed. ⚠️ Not walked: what JSON
// encodes through a custom MarshalJSON, a TextMarshaler used as a map key,
// json.RawMessage, and fields tagged `json:"-"` (a skipped field is walked
// anyway). None of today's output types use them. An embedded struct,
// exported or not, is walked as JSON promotes it: its fields at the
// embedding struct's path (tenantSubset is one).
func checkOutputUTF8(path string, v reflect.Value) error {
	if !holdsInvalidUTF8(v) {
		return nil
	}
	return checkOutputUTF8Walk(path, v)
}

// holdsInvalidUTF8 reports whether a string checkOutputUTF8Walk visits is
// not valid UTF-8: the same walk, with no path built and no key sorted, so
// the common document — every string valid — costs one pass. Only when it
// finds one does checkOutputUTF8Walk run, to name the first in its order.
func holdsInvalidUTF8(v reflect.Value) bool {
	switch v.Kind() {
	case reflect.Interface, reflect.Pointer:
		return !v.IsNil() && holdsInvalidUTF8(v.Elem())
	case reflect.String:
		return !utf8.ValidString(v.String())
	case reflect.Struct:
		t := v.Type()
		for i := 0; i < v.NumField(); i++ {
			f := t.Field(i)
			if (f.Anonymous && f.Type.Kind() == reflect.Struct) || f.IsExported() {
				if holdsInvalidUTF8(v.Field(i)) {
					return true
				}
			}
		}
	case reflect.Map:
		it := v.MapRange()
		for it.Next() {
			if holdsInvalidUTF8(it.Key()) || holdsInvalidUTF8(it.Value()) {
				return true
			}
		}
	case reflect.Slice, reflect.Array:
		for i := 0; i < v.Len(); i++ {
			if holdsInvalidUTF8(v.Index(i)) {
				return true
			}
		}
	}
	return false
}

// checkOutputUTF8Walk is checkOutputUTF8's naming walk: map keys in sorted
// order, the path of the first string that is not valid UTF-8.
func checkOutputUTF8Walk(path string, v reflect.Value) error {
	switch v.Kind() {
	case reflect.Interface, reflect.Pointer:
		if v.IsNil() {
			return nil
		}
		return checkOutputUTF8Walk(path, v.Elem())
	case reflect.String:
		if !utf8.ValidString(v.String()) {
			return fmt.Errorf("%s: %q is not valid UTF-8; JSON cannot carry it", path, v.String())
		}
	case reflect.Struct:
		t := v.Type()
		for i := 0; i < v.NumField(); i++ {
			if f := t.Field(i); f.Anonymous && f.Type.Kind() == reflect.Struct {
				if err := checkOutputUTF8Walk(path, v.Field(i)); err != nil {
					return err
				}
				continue
			}
			if !t.Field(i).IsExported() {
				continue
			}
			name := t.Field(i).Name
			if tag := strings.Split(t.Field(i).Tag.Get("json"), ",")[0]; tag != "" {
				name = tag
			}
			if err := checkOutputUTF8Walk(joinPath(path, name), v.Field(i)); err != nil {
				return err
			}
		}
	case reflect.Map:
		keys := v.MapKeys()
		sort.Slice(keys, func(i, j int) bool { return fmt.Sprint(keys[i]) < fmt.Sprint(keys[j]) })
		for _, k := range keys {
			kp := fmt.Sprintf("%s[%q]", path, fmt.Sprint(k.Interface()))
			if err := checkOutputUTF8Walk(kp+" (key)", k); err != nil {
				return err
			}
			if err := checkOutputUTF8Walk(kp, v.MapIndex(k)); err != nil {
				return err
			}
		}
	case reflect.Slice, reflect.Array:
		for i := 0; i < v.Len(); i++ {
			if err := checkOutputUTF8Walk(fmt.Sprintf("%s[%d]", path, i), v.Index(i)); err != nil {
				return err
			}
		}
	}
	return nil
}

func joinPath(path, name string) string {
	if path == "" {
		return name
	}
	return path + "." + name
}

// scheduleFiller fills the Schedules of servedValuesFilled'ss tenants: addSchedules.
// instantGathered says whether /metrics could be gathered at `at` itself:
// when it could not (--schedules-only), tenants hold nothing read at
// `at` and only Schedules is filled. It returns the document's Ungathered.
type scheduleFiller func(cfg *config.ThresholdConfig, at time.Time, tenants map[string]servedTenantValues,
	expiries []config.ResolvedThresholdExpiry, name keyNamer, instantGathered bool) ([]ungatheredPart, error)

// servedTenantDay is one tenant of the --schedules-only document:
// its schedules, as --schedules writes them, and nothing read at --at alone.
type servedTenantDay struct {
	Schedules map[string]servedSchedule `json:"schedules"`
	// UnservedThresholds: the threshold keys (no `_` prefix) the
	// default mode's Unserved would list at every minute of the day — keys
	// of the tenant's merged config, root `defaults:` dimensional defaults
	// and the build's undeliverable keys, keyed and valued as Unserved —
	// judged on Schedules: a key in none of whose segments the tenant has a
	// row. An `expires:` is judged at --at, as Schedules judges it. Null
	// when the document's Ungathered is not empty: in such a part of the day
	// nothing is served, so whether a key would have been is not known (its
	// schedule may even be missing). Not Unserved: a `_` key's reading is
	// Keys' and --config-facts', not the day's.
	UnservedThresholds *map[string]any `json:"unserved_thresholds"`
}

// servedTenantFacts is one tenant of the --config-facts document:
// the fields the exporter reads at no instant, as the default mode writes
// them, read without resolving or gathering anything — so neither the time
// of day nor whether /metrics can be gathered changes them, and the reading
// costs one load of the tree. Status is the exporter's walk of the entry
// (customAlertsOf): whether /metrics can be gathered, and the per-scrape
// max_metrics_per_tenant truncation, are not in it.
type servedTenantFacts struct {
	CustomAlerts        []servedCustomAlert `json:"custom_alerts"`
	CustomAlertsError   string              `json:"custom_alerts_error,omitempty"`
	CustomAlertsFinding *string             `json:"custom_alerts_finding"`
	// Metadata: the tenant's `_metadata` as the exporter's resolver reads it
	// (metadataReading) — the default mode's `values._metadata`.
	Metadata map[string]any `json:"metadata"`
	// ExpectedExporters: the default mode's
	// `values._expected_exporters` — the kinds the tenant declares, as the
	// exporter reads them ([] for none).
	ExpectedExporters []string `json:"expected_exporters"`
	// Routing: the default mode's `routing` (routingReading) — the
	// resolver takes no instant. Absent when it accepts no `_routing`.
	Routing map[string]any `json:"routing,omitempty"`
	// SeverityDedup: "enable" or "disable", the default mode's
	// `values._severity_dedup` (severityDedupModes).
	SeverityDedup string `json:"severity_dedup"`
	// Namespaces: the Kubernetes namespaces that are the tenant's
	// (ADR-402), as da_tenant_namespace is served for them; [] when the one
	// named like the tenant is another's.
	Namespaces []string `json:"namespaces"`
}

// servedConfigFacts is --config-facts' tenants. The resolvers'
// `_metadata` and `_routing` WARN lines are printed here once, as the
// default mode prints them (never twice in one run).
func servedConfigFacts(cfg *config.ThresholdConfig) map[string]servedTenantFacts {
	out := make(map[string]servedTenantFacts, len(cfg.Tenants))
	routing := map[string]config.RoutingConfig{}
	for _, r := range cfg.ResolveRoutingLogf(log.Printf) {
		routing[r.Tenant] = r
	}
	dedup := severityDedupModes(cfg)
	namespaces := map[string][]string{}
	for _, n := range cfg.ResolveTenantNamespaces() {
		namespaces[n.Tenant] = append(namespaces[n.Tenant], n.Namespace)
	}
	for _, m := range cfg.ResolveMetadataLogf(log.Printf) {
		f := servedTenantFacts{Metadata: metadataReading(m),
			ExpectedExporters: nonNilStrings(config.ExpectedExportersOf(cfg.Tenants[m.Tenant]))}
		f.CustomAlerts, f.CustomAlertsError, f.CustomAlertsFinding = customAlertsOf(m.Tenant, cfg.Tenants[m.Tenant])
		if rc, ok := routing[m.Tenant]; ok {
			f.Routing = routingReading(rc)
		}
		f.SeverityDedup = dedup[m.Tenant]
		f.Namespaces = nonNilStrings(namespaces[m.Tenant])
		out[m.Tenant] = f
	}
	return out
}

// routingReading is a tenant's `_routing` as the default mode's `routing`
// and --config-facts' write it.
func routingReading(rc config.RoutingConfig) map[string]any {
	return map[string]any{
		"receiver_type":   rc.ReceiverType,
		"receiver":        rc.ReceiverConfig,
		"group_by":        nonNilStrings(rc.GroupBy),
		"group_wait":      rc.GroupWait,
		"group_interval":  rc.GroupInterval,
		"repeat_interval": rc.RepeatInterval,
	}
}

// servedSchedulesOnly is --schedules-only's tenants. The tree is
// read as --schedules reads it — the reading at `at` included, so the piece
// of the day holding `at` is still checked against it (sameAsValues) — but
// a /metrics that cannot be gathered at `at` does not fail the run: the
// schedules are read without that reading, and the piece holding `at`
// carries the Gather error as every other such piece does. What the document
// says then depends on `at` only through what has expired, never on the time
// of day: no field read at `at` alone is written.
func servedSchedulesOnly(cfg *config.ThresholdConfig, at time.Time,
	undeliverable map[string]map[string]config.ScheduledValue, fill scheduleFiller,
	written map[string]map[string]string, refusedTexts map[string]string,
) (map[string]servedTenantDay, error) {
	var parts []ungatheredPart
	recorded := func(cfg *config.ThresholdConfig, at time.Time, tenants map[string]servedTenantValues,
		expiries []config.ResolvedThresholdExpiry, name keyNamer, instantGathered bool) ([]ungatheredPart, error) {
		p, err := fill(cfg, at, tenants, expiries, name, instantGathered)
		parts = p
		return p, err
	}
	tenants, err := servedValuesFilled(cfg, at, undeliverable, recorded, written, refusedTexts, false)
	// Only the reading at `at` itself returns a bare *notGatherableError
	// (keyedRowsWith); the schedule readings name their pieces' failures as
	// segments, and wrap any error of their own.
	if _, ng := err.(*notGatherableError); ng {
		name := func(tenant, key string) string { return config.WrittenKey(written[tenant], key) }
		tenants = make(map[string]servedTenantValues, len(cfg.Tenants))
		for tenant := range cfg.Tenants {
			tenants[tenant] = servedTenantValues{}
		}
		// The expiry reading the collector's scrape made (Hooks.Observe),
		// resolved again silently: that scrape already wrote its WARN lines.
		_, err = recorded(cfg, at, tenants, cfg.ResolveThresholdExpiriesAtLogf(at, nil), name, false)
	}
	if err != nil {
		return nil, err
	}
	// Both ways of reading meet here, so Unserved is the day's whichever
	// one ran: the reading at `at` filled it at that instant, and the
	// ungathered one not at all.
	rootRefused := cfg.RefusedRootDefaults()
	for tenant, tv := range tenants {
		if tv.Schedules == nil {
			return nil, fmt.Errorf("internal: tenant %s: no schedules were read", tenant)
		}
		day := *tv.Schedules
		tv.Unserved = map[string]any{}
		unservedOf(tv.Unserved, cfg, cfg.Tenants[tenant], rootRefused, refusedTexts,
			func(canon string) bool { return servesARow(day[canon]) })
		for k := range tv.Unserved {
			if strings.HasPrefix(k, "_") {
				delete(tv.Unserved, k)
			}
		}
		for k, sv := range undeliverable[tenant] {
			tv.Unserved[k] = rawScheduledValue(sv)
		}
		tenants[tenant] = tv
	}
	spellAsWritten(tenants, written)
	out := make(map[string]servedTenantDay, len(tenants))
	for tenant, tv := range tenants {
		d := servedTenantDay{Schedules: *tv.Schedules}
		if len(parts) == 0 {
			unserved := tv.Unserved
			d.UnservedThresholds = &unserved
		}
		out[tenant] = d
	}
	return out, nil
}

// servesARow says whether the key has a /metrics row in some segment of its
// day: a segment with a value, not null (no row) nor an Error.
func servesARow(s servedSchedule) bool {
	for _, seg := range s.Segments {
		if seg.Error != "" || seg.Value == nil {
			continue
		}
		if raw, null := seg.Value.(json.RawMessage); null && string(raw) == "null" {
			continue
		}
		return true
	}
	return false
}

// servedValuesFilled reads every tenant of cfg at `at`. undeliverable is the
// same load's LoadReport.Undeliverable; its keys go to Unserved.
// withSchedules, when not nil, fills Schedules (--schedules: addSchedules).
// refusedTexts is the same load's refusedTextsOf: the text a refused root
// default shows in Unserved. quiet discards every resolver WARN line (the
// rows', the collector's reserved keys', _routing's) instead of writing it to
// the process log — for a reader that resolves a tree only to judge it
// (`da-guard write`'s key verdict). The reading is the same.
func servedValuesFilled(cfg *config.ThresholdConfig, at time.Time,
	undeliverable map[string]map[string]config.ScheduledValue, withSchedules scheduleFiller,
	written map[string]map[string]string, refusedTexts map[string]string, quiet bool,
) (map[string]servedTenantValues, error) {
	name := func(tenant, key string) string { return config.WrittenKey(written[tenant], key) }
	routingLogf := log.Printf
	if quiet {
		routingLogf = nil
	}
	ownedBy, droppedBy, seriesBy, res, err := keyedRowsWith(cfg, at, quiet, name, quiet)
	if err != nil {
		return nil, err
	}

	// The reserved keys are read from what the collector's scrape resolved
	// (Hooks.Observe), not by calling those resolvers a second time: a second
	// call would print each of their WARN lines twice.
	metadata := map[string]config.ResolvedMetadata{}
	for _, m := range res.Metadata {
		metadata[m.Tenant] = m
	}
	dedup := map[string]string{}
	for _, d := range res.SeverityDedup {
		dedup[d.Tenant] = d.Mode
	}
	// The entries (ADR-110) da_partition_owner is served from, per
	// owner (ResolvePartitionOwners logs nothing, so it is read here).
	partitionOwners := map[string][]config.PartitionOwner{}
	for _, o := range cfg.ResolvePartitionOwners() {
		partitionOwners[o.Owner] = o.Entries
	}
	// The collector does not read _routing, so its resolver runs only here
	// (Routing, not Values).
	routing := map[string]config.RoutingConfig{}
	for _, r := range cfg.ResolveRoutingLogf(routingLogf) {
		routing[r.Tenant] = r
	}
	byTenant := res.Ops.ByTenant(cfg)
	type keyedBox struct {
		key string
		box servedTimeBox
	}
	timeBoxes := map[string][]keyedBox{}
	for _, sm := range append(append([]config.ResolvedSilentMode(nil), res.Ops.Silences...), res.Ops.ExpiredSilences...) {
		if sm.Expires.IsZero() {
			continue
		}
		timeBoxes[sm.Tenant] = append(timeBoxes[sm.Tenant], keyedBox{"_silent_mode", servedTimeBox{
			Target: sm.TargetSeverity, Expires: sm.Expires.UTC().Format(time.RFC3339Nano), Expired: sm.Expired}})
	}
	// A maintenance time-box is listed only when the maintenance filter is
	// declared: without it the mode is not in force at all, so its time-box
	// changes nothing (the expiry reading itself does not look at the
	// declaration).
	if _, declared := cfg.StateFilters["maintenance"]; declared {
		for _, me := range res.MaintenanceExpiries {
			timeBoxes[me.Tenant] = append(timeBoxes[me.Tenant], keyedBox{"_state_maintenance", servedTimeBox{
				Expires: me.Expires.UTC().Format(time.RFC3339Nano), Expired: me.Expired}})
		}
	}
	for _, boxes := range timeBoxes {
		sort.Slice(boxes, func(i, j int) bool {
			if boxes[i].key != boxes[j].key {
				return boxes[i].key < boxes[j].key
			}
			return boxes[i].box.Target < boxes[j].box.Target
		})
	}
	stateOn := map[string]map[string]servedStateFilter{}
	for _, sf := range res.Ops.StateFilters {
		if stateOn[sf.Tenant] == nil {
			stateOn[sf.Tenant] = map[string]servedStateFilter{}
		}
		stateOn[sf.Tenant][sf.FilterName] = servedStateFilter{Severity: sf.Severity}
	}

	// The root defaults the resolver serves no default row for.
	rootRefused := cfg.RefusedRootDefaults()

	out := make(map[string]servedTenantValues, len(cfg.Tenants))
	for tenant, overrides := range cfg.Tenants {
		tv := servedTenantValues{
			Values:     map[string]any{},
			Severities: map[string]string{},
			Series:     map[string][]metricsSeries{},
			Unserved:   map[string]any{},
			Dropped:    map[string][]string{},

			StateFilters: map[string]servedStateFilter{},
			TimeBoxes:    map[string][]servedTimeBox{},

			CustomAlertRows: config.CustomAlertRowCount(tenant, overrides),
		}
		tv.CustomAlerts, tv.CustomAlertsError, tv.CustomAlertsFinding = customAlertsOf(tenant, overrides)
		for _, b := range timeBoxes[tenant] {
			tv.TimeBoxes[b.key] = append(tv.TimeBoxes[b.key], b.box)
		}
		for name, sf := range stateOn[tenant] {
			tv.StateFilters[name] = sf
		}
		for name, errs := range droppedBy[tenant] {
			tv.Dropped[name] = errs
		}

		for name, rows := range ownedBy[tenant] {
			if name == customAlertsKey {
				tv.Values[name] = customAlertRows(rows)
				continue
			}
			r, err := keyReading(tenant, name, rows)
			if err != nil {
				return nil, err
			}
			tv.Values[name] = r.value
			tv.Severities[name] = r.severity
			tv.Series[name] = seriesBy[tenant][name]
			if len(tv.Series[name]) != len(rows) {
				return nil, fmt.Errorf("internal: tenant %s: key %q owns %d rows but %d series", tenant, name, len(rows), len(tv.Series[name]))
			}
			if err := checkKeySeries(tenant, name, tv.Series[name]); err != nil {
				return nil, err
			}
		}

		// Reserved keys, as the exporter's own resolvers read them.
		reserved := map[string]any{}
		m := metadata[tenant]
		reserved["_metadata"] = metadataReading(m)
		// The declared exporter kinds, as tenant_expected_exporter is
		// served from them ([] for a tenant that declares none, or a value
		// the exporter does not read).
		reserved["_expected_exporters"] = nonNilStrings(config.ExpectedExportersOf(cfg.Tenants[tenant]))
		// The partitions the tenant hands to others, as
		// da_partition_owner is served from them ([] for none, or a value the
		// exporter does not read).
		reserved["_partition_owners"] = partitionOwnerRows(partitionOwners[tenant])
		if mode, ok := dedup[tenant]; ok {
			reserved["_severity_dedup"] = mode
		} else {
			reserved["_severity_dedup"] = "disable"
		}
		reserved["_silent_mode"] = nonNilStrings(byTenant[tenant].SilentTargets)
		for name := range cfg.StateFilters {
			_, on := stateOn[tenant][name]
			reserved["_state_"+name] = on
		}
		if rc, ok := routing[tenant]; ok {
			tv.Routing = routingReading(rc)
		}
		for k, v := range reserved {
			if _, clash := tv.Values[k]; clash {
				return nil, fmt.Errorf("tenant %s: reserved key %q also owns /metrics threshold rows", tenant, k)
			}
			tv.Values[k] = v
		}

		addUnserved(tv, cfg, overrides, rootRefused, refusedTexts)
		// The build's own verdict (LoadReport.Undeliverable:
		// FlatBuild.Undeliverable, undeliverableThresholds' filter — the set
		// the exporter's ERROR and gauge read), never re-judged here. Invariant, so no membership check: such
		// a key is in neither Unserved nor Values. Not in Unserved — Unserved
		// above comes from the tenant's merged map, and the build judges only
		// keys the tenant's map lacks under every spelling
		// (tenantAuthoredThreshold; a platform `tenants:` entry or a profile
		// is already in that map) and writes no refused key into it. Not in
		// Values — the non-row entries of Values are reserved keys
		// (`_metadata`, `_state_<filter>`, `_silent_mode`, …), all of which
		// IsReservedKey accepts and the filter removes; and a key reaches
		// Values as a threshold only by owning a /metrics row, which needs the
		// key, its canonical or its legacy spelling declared at the root or in
		// `optional_overrides:` — exactly what made the build refuse it.
		for k, sv := range undeliverable[tenant] {
			tv.Unserved[k] = rawScheduledValue(sv)
		}
		view := cfg.FamilyView(tenant)
		// Keys are the tenant's lines as written — an expired one
		// included, which the merge at --at left out of what is served.
		tv.Keys = servedKeys(tv, cfg.DescribedTenant(tenant), undeliverable[tenant], at, recordedReasons(cfg, tenant, at),
			func(k string) bool { return view.SwitchedOffWithBase(k, at, at) }, func(k string) bool { return config.DimensionUndeclared(cfg, k) })
		addRootRefused(tv, overrides, rootRefused)
		addRootDisabled(tv, cfg, tenant, at)
		out[tenant] = tv
	}
	if withSchedules != nil {
		if _, err := withSchedules(cfg, at, out, res.ThresholdExpiries, name, true); err != nil {
			return nil, err
		}
	}
	return out, nil
}

// addUnserved fills tv.Unserved with the keys of the tenant's merged config
// (overrides) that tv.Values does not serve, and the root `defaults:`
// entries the tenant does not write that serve it no row — not the build's
// undeliverable keys, which the caller adds. tv.Values and tv.Routing are
// the reading's; rootRefused / refusedTexts are cfg.RefusedRootDefaults()
// and refusedTextsOf.
func addUnserved(tv servedTenantValues, cfg *config.ThresholdConfig, overrides map[string]config.ScheduledValue,
	rootRefused map[string]string, refusedTexts map[string]string) {
	unservedOf(tv.Unserved, cfg, overrides, rootRefused, refusedTexts, func(canon string) bool {
		_, served := tv.Values[canon]
		return served || (canon == "_routing" && tv.Routing != nil)
	})
}

// unservedOf is addUnserved's rule, with served saying whether the tenant
// is served the key under its canonical spelling (at one instant, or
// at some minute of the day); it writes into dst.
func unservedOf(dst map[string]any, cfg *config.ThresholdConfig, overrides map[string]config.ScheduledValue,
	rootRefused map[string]string, refusedTexts map[string]string, served func(canon string) bool) {
	for k, sv := range overrides {
		// The decode holds one line per threshold, the one the
		// tenant layer takes, under the canonical key; the other spelling's
		// line beside it is never served, and is listed as written.
		if spelling, line, folded := config.FoldedLine(sv); folded {
			dst[spelling] = rawScheduledValue(line)
		}
		canon, _ := config.CanonicalKeyFor(k)
		if served(canon) {
			continue
		}
		dst[config.WrittenSpellingOf(overrides, k)] = rawScheduledValue(sv)
	}
	// A root dimensional default the tenant does not write is the
	// tenant's labelled series; one with no row is unserved. So is
	// a root default under a `_` key the registry does not list, which
	// serves no row for any tenant. So is a root `<base>_critical`
	// (every tenant's critical default) with no row — its base switched off
	// (base_disabled) or unvalued.
	for k, v := range cfg.Defaults {
		canon, _ := config.CanonicalKeyFor(k)
		_, own := overrides[canon]
		perTenant := strings.Contains(k, "{") || config.IsUnreadUnderscoreKey(k) || config.CriticalRowKey(k)
		if _, refused := rootRefused[k]; refused {
			// In Keys instead (addRootRefused): its value is no number to show.
			continue
		}
		if served(canon) || own || !perTenant {
			continue
		}
		// A refused `_` key's value is the text the file wrote,
		// as for a tenant's (rawScheduledValue): JSON has no NaN.
		if _, refused := config.RefusedDefault(v); refused {
			dst[k] = refusedTexts[k]
			continue
		}
		dst[k] = v
	}
}

// addDisableEffects fills Keys[].Disable (--disable-effects).
// Runs before spellAsWritten: tenants' keys are still cfg's spelling.
func addDisableEffects(cfg *config.ThresholdConfig, at time.Time,
	tenants map[string]servedTenantValues, written map[string]map[string]string,
) error {
	return addDisableEffectsWith(cfg, at, tenants, written, false)
}

// addDisableEffectsWith is addDisableEffects; quiet as for servedValuesFilled.
func addDisableEffectsWith(cfg *config.ThresholdConfig, at time.Time,
	tenants map[string]servedTenantValues, written map[string]map[string]string, quiet bool,
) error {
	name := func(tenant, key string) string { return config.WrittenKey(written[tenant], key) }
	effects, err := disableEffects(cfg, at, name, quiet)
	if err != nil {
		return err
	}
	for tenant, byKey := range effects {
		tv := tenants[tenant]
		for k, eff := range byKey {
			if eff.effect == "" {
				// A family key is named as /metrics serves it — canonical; the
				// tenant's map may spell it the retired way.
				k = keyAsSpelt(tv.Keys, k)
			}
			e, ok := tv.Keys[k]
			if !ok {
				if eff.effect == "" {
					continue // a root `defaults:` dimensional default: no keys entry of the tenant's
				}
				return fmt.Errorf("internal: tenant %s: switched-off key %q has no keys entry", tenant, k)
			}
			// One entry may have two effects, under the two spellings of its
			// key: its own `disable` (as written) and the base it goes off
			// with (as /metrics serves it). Neither clears the other's.
			if eff.effect != "" {
				e.Disable = eff.effect
			}
			if eff.switchedOffWith != "" {
				e.SwitchedOffWith = name(tenant, eff.switchedOffWith)
			}
			tv.Keys[k] = e
		}
	}
	return nil
}

// keyAsSpelt is the key of keys spelling canonical key k: k itself when
// keys holds it, else the retired spelling keys holds; k when none. When
// keys holds both, a shadowed line is never the one: the other is kept.
func keyAsSpelt(keys map[string]servedKey, k string) string {
	if e, ok := keys[k]; ok && e.Reason != keyReasonShadowed {
		return k
	}
	for kk, e := range keys {
		if c, _ := config.CanonicalKeyFor(kk); c == k && kk != k && e.Reason != keyReasonShadowed {
			return kk
		}
	}
	return k
}

// servedKeys is servedTenantValues.Keys for one tenant: an entry for every
// key of its merged config (overrides) and of tv.Unserved, read off what
// servedValuesFilled already holds for it — no reading of its own beyond the
// registry lookup and the switch-off test (config.DisabledAt, the
// resolver's own).
func servedKeys(tv servedTenantValues,
	overrides map[string]config.ScheduledValue, undeliverable map[string]config.ScheduledValue,
	at time.Time, recorded func(canon string) string,
	withBase func(k string) bool, dimensionUndeclared func(k string) bool,
) map[string]servedKey {
	out := map[string]servedKey{}
	add := func(k string) {
		if _, done := out[k]; done {
			return
		}
		canon, isAlias := config.CanonicalKeyFor(k)
		_, kept := tv.Values[canon]
		_, dropped := tv.Dropped[canon]
		shadowed := shadowedLine(overrides, k, canon, isAlias)
		var e servedKey
		// threshold is the reading of a key the resolver treats as a
		// threshold: rows, or why none.
		threshold := func() {
			_, inUndeliverable := undeliverable[k]
			sv, written := overrides[k]
			if !written {
				sv, written = undeliverable[k]
			}
			refused := ""
			if written && !inUndeliverable && !shadowed {
				if r := config.RefusedValueAt(canon, sv, at); r != "" && isRecordedRefusal(recorded(canon)) {
					refused = r
				}
			}
			e.DeadEntries = deadEntriesOf(overrides, undeliverable, k)
			switch {
			case shadowed:
				e.Reason = keyReasonShadowed
			case kept || dropped:
				e.Exporter, e.Refused = true, refused
			case written && config.DisabledAt(sv, at):
				e.Reason = keyReasonDisabled
			case inUndeliverable:
				e.Reason = keyReasonUndeliverable
			case refused != "":
				e.Reason, e.Refused = refusedReason(refused), refused
			case withBase(k):
				// Written or inherited — a root `defaults:` dimensional
				// default the tenant's base switches off too.
				e.Reason = keyReasonBaseDisabled
			case dimensionUndeclared(k):
				e.Reason = keyReasonDimensionUndeclared
			default:
				e.Reason = keyReasonNoRow
			}
		}
		if !strings.HasPrefix(k, "_") {
			threshold()
			// A retired threshold key keeps what /metrics measured
			// (Exporter, Reason) and carries the registry's hint, which the
			// shared key verdict refuses it with.
			e.Hint = config.RetiredThresholdHint(k)
			out[k] = e
			return
		}
		readers, registered := config.RegisteredReaders(k)
		e.Registered = &registered
		for r, layers := range readers {
			if r == "exporter" {
				continue
			}
			if e.Declared == nil {
				e.Declared = map[string][]string{}
			}
			e.Declared[r] = layers
		}
		_, byExporter := readers["exporter"]
		switch {
		case config.RetiredHint(k) != "":
			e.Reason, e.Hint = keyReasonRetired, config.RetiredHint(k)
		case !registered:
			// The row generator reads no `_` key the registry does not
			// list, wherever it is written: no row, no switch-off.
			e.Reason = keyReasonUnregistered
		case k == customAlertsKey:
			// Measured: the recipes the exporter serves are its rows.
			if kept || dropped {
				e.Exporter = true
			} else {
				e.Reason = keyReasonNoRow
			}
		case !byExporter:
			e.Reason = keyReasonNotExporterKey
		case strings.HasPrefix(k, "_state_") && !kept:
			e.Reason = keyReasonStateFilterUndeclared
		default:
			// Registered for the exporter: read, whether or not its value
			// is one the resolver accepts (ADR-205 §10 judges that).
			e.Exporter = true
		}
		out[k] = e
	}
	for k := range overrides {
		add(k)
	}
	for k := range tv.Unserved {
		add(k)
	}
	return out
}

// deadEntriesOf is threshold key k's dead entries: the entries of the
// schedule the tenant's merged config (overrides) writes for it that /metrics
// serves at no minute of the UTC day (config.ScheduledValue.DeadEntries) —
// read off the schedule as written, so the same at every instant.
// None for a key the merged config does not write, a key the build cannot
// deliver (undeliverable), and a line whose other spelling is the one served
// (shadowed: its value never is).
func deadEntriesOf(overrides, undeliverable map[string]config.ScheduledValue, k string) []config.DeadEntry {
	sv, written := overrides[k]
	if _, in := undeliverable[k]; !written || in {
		return nil
	}
	if canon, isAlias := config.CanonicalKeyFor(k); shadowedLine(overrides, k, canon, isAlias) {
		return nil
	}
	return sv.DeadEntries()
}

// shadowedLine reports whether k (canonical spelling canon) is not served
// because the tenant's line of its other spelling is: k is a line of
// overrides the decode folded away, or a retired spelling that is no line of
// overrides (an undeliverable subtree default) beside the canonical one.
func shadowedLine(overrides map[string]config.ScheduledValue, k, canon string, isAlias bool) bool {
	if _, line := overrides[k]; line {
		return config.FoldedAway(overrides, k)
	}
	_, canonWritten := overrides[canon]
	return isAlias && canonWritten
}

// addRootRefused gives tv.Keys an entry, reason root_default_refused
// and Refused the reason, for every key of rootRefused
// (config.RefusedRootDefaults) the tenant does not write under any
// spelling and has no row for: the root's value is refused, so the tenant
// gets no default row. A tenant that writes the key is read as
// any key it writes (servedKeys).
func addRootRefused(tv servedTenantValues, overrides map[string]config.ScheduledValue, rootRefused map[string]string) {
	if len(rootRefused) == 0 {
		return
	}
	written := map[string]bool{}
	for k := range overrides {
		canon, _ := config.CanonicalKeyFor(k)
		written[canon] = true
	}
	for k, reason := range rootRefused {
		canon, _ := config.CanonicalKeyFor(k)
		_, served := tv.Values[canon]
		_, listed := tv.Keys[canon]
		if written[canon] || served || listed {
			continue
		}
		// Keyed by the canonical spelling, as tv.Values is: a root that still
		// writes a retired alias (mysql_cpu) names the key readers know.
		tv.Keys[canon] = servedKey{Reason: keyReasonRootDefaultRefused, Refused: reason}
	}
}

// addRootDisabled gives tv.Keys an entry, reason disabled, for every root
// `disable` of a built-in key the tenant inherits
// (config.InheritedRootDisables): read as the `disable`
// a subtree `_defaults.yaml` hands the tenant is, whose effect
// --disable-effects decides.
func addRootDisabled(tv servedTenantValues, cfg *config.ThresholdConfig, tenant string, at time.Time) {
	keys := cfg.InheritedRootDisables(tenant, at)
	if len(keys) == 0 {
		return
	}
	described := cfg.DescribedTenant(tenant)
	for _, k := range keys {
		if _, listed := tv.Keys[k]; !listed {
			tv.Keys[k] = servedKey{Reason: keyReasonDisabled, rootDisable: true}
		}
		// A tenant line that expired and gave way is read as
		// deleted — the root's `disable` is what the tenant is served, not
		// the no_row servedKeys made of the line as written.
		if line, ok := gaveWayLine(cfg, described, tenant, k); ok && tv.Keys[line].Reason == keyReasonNoRow {
			tv.Keys[line] = servedKey{Reason: keyReasonDisabled}
		}
	}
}

// gaveWayLine is the line of described (DescribedTenant), as the tenant
// spelt it, that wrote canonical key k and gave way past its `expires:`
// (config.GaveWay); a line folded away beside it is not it.
func gaveWayLine(cfg *config.ThresholdConfig, described map[string]config.ScheduledValue, tenant, k string) (string, bool) {
	if !cfg.GaveWay(tenant, k) {
		return "", false
	}
	_, spellings := config.SpellingsOf(k)
	for _, s := range spellings {
		if _, written := described[s]; written && !config.FoldedAway(described, s) {
			return s, true
		}
	}
	return "", false
}

// spellAsWritten re-keys each tenant's maps with its keys as written
// (config.LoadDirReportWrittenAt): the exporter's config keys a dimensional
// key by its canonical spelling, and `da-guard effective` shows it as the
// layer that supplied it wrote it — a reader joins the two documents by key.
// The base keeps this document's canonical #1231 spelling (config.WrittenKey).
func spellAsWritten(tenants map[string]servedTenantValues, written map[string]map[string]string) {
	for tenant, tv := range tenants {
		w := written[tenant]
		if len(w) == 0 {
			continue
		}
		name := func(k string) string { return config.WrittenKey(w, k) }
		tv.Values = renamed(tv.Values, name)
		tv.Severities = renamed(tv.Severities, name)
		tv.Series = renamed(tv.Series, name)
		tv.Unserved = renamed(tv.Unserved, name)
		tv.Dropped = renamed(tv.Dropped, name)
		tv.Keys = renamed(tv.Keys, name)
		for i, keys := range tv.sameSeries {
			spelt := make([]string, len(keys))
			for j, k := range keys {
				spelt[j] = name(k)
			}
			sort.Strings(spelt)
			tv.sameSeries[i] = spelt
		}
		if tv.Schedules != nil {
			s := renamed(*tv.Schedules, name)
			tv.Schedules = &s
		}
		tenants[tenant] = tv
	}
}

// renamed is m with each key spelled by name. Never nil: a nil m gives an
// empty map, which the document writes as {} (pkg/config's renamedKeys keeps
// nil, and is not this).
func renamed[V any](m map[string]V, name func(string) string) map[string]V {
	out := make(map[string]V, len(m))
	for k, v := range m {
		out[name(k)] = v
	}
	return out
}

// keyNamer spells a key of the exporter's config for a message: as written.
type keyNamer func(tenant, key string) string

// writtenNamer is a keyNamer over the written-key table written returns
// (config.WrittenKey), asked for it only when a key is first named — a
// Gather that fails — so a caller may compute it lazily.
func writtenNamer(written func() map[string]map[string]string) keyNamer {
	var w map[string]map[string]string
	done := false
	return func(tenant, key string) string {
		if !done {
			w, done = written(), true
		}
		return config.WrittenKey(w[tenant], key)
	}
}

// notGatherableError is keyedRowsWith's verdict that the exporter's /metrics
// cannot be gathered for the tree: the config keys behind it when they can
// be named (sameSeriesKeys), and client_golang's error.
type notGatherableError struct {
	keys []string
	err  error
}

// Error is verdict, with client_golang's text only when no key is named: that
// text quotes the series' values in collection order, which differs between
// runs of one tree.
func (e *notGatherableError) Error() string {
	if len(e.keys) > 0 {
		return e.verdict()
	}
	return e.verdict() + ": " + e.err.Error()
}

// verdict is the error without client_golang's text: the main gate's finding
// message, the same for one tree on every run.
func (e *notGatherableError) verdict() string {
	return "the exporter's /metrics cannot be gathered for this tree, so its scrape fails " +
		"as a whole (HTTP 500) and nothing is served" + inParens(e.keys)
}

// gatherVerdict is keyedRowsWith's Gather verdict over cfg at every schedule cut
// of the day (ScheduleCuts; `at` only for expiry readings), read with the
// resolver's WARN lines discarded: one notGatherableError.verdict naming the
// keys of every part of the day that cannot be gathered (two tenants colliding
// in different windows are both named), ""
// when /metrics can be gathered all day (or when the reading failed for
// another reason, which served-values reports). For the main gate's
// metrics_not_gatherable.
func gatherVerdict(cfg *config.ThresholdConfig, at time.Time, name keyNamer) string {
	if cfg == nil {
		return ""
	}
	var failed *notGatherableError
	for _, m := range cfg.ScheduleCuts() {
		_, _, _, _, err := keyedRowsWith(cfg.AtMinuteOfDay(m), at, true, name, false)
		var ng *notGatherableError
		if !errors.As(err, &ng) {
			continue
		}
		if failed == nil {
			failed = &notGatherableError{err: ng.err}
		}
		failed.keys = append(failed.keys, ng.keys...)
	}
	if failed == nil {
		return ""
	}
	sort.Strings(failed.keys)
	failed.keys = slices.Compact(failed.keys)
	return failed.verdict()
}

// keyedRowsWith gathers, at `at`, the registry the exporter's /metrics serves —
// the same collector and config metrics, wired by the same scrape.Register —
// and groups the user_threshold rows it keeps by tenant and key. Rows the
// collector drops are returned apart, with client_golang's reason.
//
// ⛔ /metrics decides, not this file. A Gather error in any family means the
// exporter's scrape fails as a whole (HTTP 500) and nothing is served, so it
// is an error here too, with client_golang's text. The user_threshold rows
// are resolved by config.Resolve with Keys (Silent when silent: the
// collector's Resolve hook), so each row the collector reports on carries its
// key. quiet discards the collector's reserved-key WARN lines
// (scrape.Hooks.Quiet).
//
// It also returns the reserved-key readings that scrape resolved
// (Hooks.Observe), for servedValuesFilled to read instead of resolving them again,
// and each kept row's series as that same Gather returned it (keySeries).
//
// Not registered: the Go runtime collector the exporter adds — it reads no
// config, so no tree can make it fail. The config metrics are a fresh set,
// registered so a name the collector emits that collides with one of them
// fails here as it would on /metrics; the collector writes nothing to them.
//
// That failure is a *notGatherableError: the main gate's
// metrics_not_gatherable reads this same verdict (gatherVerdict).
func keyedRowsWith(cfg *config.ThresholdConfig, at time.Time,
	silent bool, name keyNamer, quiet bool,
) (
	served map[string]map[string][]config.ResolvedThreshold, dropped map[string]map[string][]string,
	series map[string]map[string][]metricsSeries, reserved scrape.Reserved, err error,
) {
	var keyed []config.KeyedThreshold
	observed := 0
	var keyErr error
	var results []emitResult
	metrics := scrape.NewConfigMetrics()
	collector := scrape.NewCollectorWithHooks(staticSource{cfg, at}, scrape.Hooks{
		Quiet: quiet,
		Resolve: func(c *config.ThresholdConfig, now time.Time) ([]config.ResolvedThreshold, config.ResolveStats) {
			var res config.Resolution
			res, keyErr = c.Resolve(now, config.ResolveOptions{Keys: true, Silent: silent})
			keyed = res.Keyed
			rows := make([]config.ResolvedThreshold, len(keyed))
			for i, k := range keyed {
				rows[i] = k.ResolvedThreshold
			}
			results = make([]emitResult, len(rows))
			return rows, res.Stats
		},
		Report: func(i int, m prometheus.Metric, err error) {
			results[i] = emitResult{reported: true, metric: m, err: err}
		},
		Observe: func(r scrape.Reserved) {
			reserved = r
			observed++
		},
	})
	reg := prometheus.NewRegistry()
	scrape.Register(reg, collector, metrics)
	gathered, gerr := gatherSeries(reg)
	if keyErr != nil {
		return nil, nil, nil, scrape.Reserved{}, keyErr
	}
	if gerr != nil {
		return nil, nil, nil, scrape.Reserved{}, &notGatherableError{keys: sameSeriesKeys(keyed, results, name), err: gerr}
	}
	if observed != 1 {
		return nil, nil, nil, scrape.Reserved{}, fmt.Errorf("internal: the collector reported its reserved-key readings %d times, want 1", observed)
	}
	served, dropped, err = groupRows(keyed, results)
	if err != nil {
		return nil, nil, nil, scrape.Reserved{}, err
	}
	series, err = keySeries(keyed, results, gathered)
	if err != nil {
		return nil, nil, nil, scrape.Reserved{}, err
	}
	return served, dropped, series, reserved, nil
}

// groupRows groups the rows of one Gather by tenant and key: those the
// collector kept, and apart, the rejection of each it dropped.
func groupRows(keyed []config.KeyedThreshold, results []emitResult) (
	served map[string]map[string][]config.ResolvedThreshold, dropped map[string]map[string][]string, err error,
) {
	if len(results) != len(keyed) {
		return nil, nil, fmt.Errorf("internal: the collector resolved %d rows, %d have a verdict", len(keyed), len(results))
	}
	served = map[string]map[string][]config.ResolvedThreshold{}
	dropped = map[string]map[string][]string{}
	for i, k := range keyed {
		switch r := results[i]; {
		case !r.reported:
			return nil, nil, fmt.Errorf("internal: the collector gave no verdict on row %d (key %q)", i, k.Key)
		case r.err != nil:
			if dropped[k.Tenant] == nil {
				dropped[k.Tenant] = map[string][]string{}
			}
			dropped[k.Tenant][k.Key] = append(dropped[k.Tenant][k.Key], r.err.Error())
		default:
			if served[k.Tenant] == nil {
				served[k.Tenant] = map[string][]config.ResolvedThreshold{}
			}
			served[k.Tenant][k.Key] = append(served[k.Tenant][k.Key], k.ResolvedThreshold)
		}
	}
	return served, dropped, nil
}

// reading is what one threshold key serves: its rows' value and severity,
// and (schedule readings) the series they are.
type reading struct {
	value    float64
	severity string
	series   []metricsSeries
}

// keyReading is the value and severity of the rows a key owns: one row, or a
// row and its #1231 legacy twin, which carries the same value and severity
// under the old metric name.
func keyReading(tenant, name string, rows []config.ResolvedThreshold) (reading, error) {
	first := rows[0]
	for _, r := range rows[1:] {
		if !sameFloat(r.Value, first.Value) || r.Severity != first.Severity {
			return reading{}, fmt.Errorf("tenant %s: key %q owns rows with different values (%v %s, %v %s)",
				tenant, name, first.Value, first.Severity, r.Value, r.Severity)
		}
	}
	return reading{value: first.Value, severity: first.Severity}, nil
}

// staticSource serves one loaded config to the collector, at one instant
// (--at, else the run's clock read). ConfigInfo is the zero value: the
// exporter fills it from its deployment (flags / git), not from the tree.
type staticSource struct {
	cfg *config.ThresholdConfig
	at  time.Time
}

func (s staticSource) GetConfig() *config.ThresholdConfig { return s.cfg }
func (s staticSource) GetConfigInfo() config.ConfigInfo   { return config.ConfigInfo{} }
func (s staticSource) Now() time.Time                     { return s.at }

// emitResult is the collector's verdict on one row.
type emitResult struct {
	reported bool
	metric   prometheus.Metric
	err      error
}

// seriesCollision is two or more rows of one tenant whose built metrics carry
// the same label set: keys, the config key each row comes from (canonical,
// sorted, one entry per row), and labels, the label set.
type seriesCollision struct {
	tenant, labels string
	keys           []string
}

// seriesCollisionsOf is every seriesCollision among the metrics the exporter's
// builder made for keyed, sorted by tenant then labels. A registry gathering
// those rows fails on each (client_golang refuses a repeated series).
func seriesCollisionsOf(keyed []config.KeyedThreshold, results []emitResult) []seriesCollision {
	byID := map[string]*seriesCollision{}
	for i, r := range results {
		if r.metric == nil {
			continue
		}
		var pb dto.Metric
		if r.metric.Write(&pb) != nil {
			continue
		}
		var pairs []string
		for _, lp := range pb.GetLabel() {
			pairs = append(pairs, lp.GetName()+"="+strconv.Quote(lp.GetValue()))
		}
		sort.Strings(pairs)
		labels := strings.Join(pairs, ",")
		id := keyed[i].Tenant + "\x00" + labels
		if byID[id] == nil {
			byID[id] = &seriesCollision{tenant: keyed[i].Tenant, labels: labels}
		}
		byID[id].keys = append(byID[id].keys, keyed[i].Key)
	}
	var out []seriesCollision
	for _, id := range sortedKeys(byID) {
		if c := byID[id]; len(c.keys) > 1 {
			sort.Strings(c.keys)
			out = append(out, *c)
		}
	}
	return out
}

// sameSeriesKeys names, for the Gather error message only, the keys of rows
// whose built metrics carry the same label set (seriesCollisionsOf), spelled
// by name: every key of one series together, sorted, and the series sorted, so
// the message does not depend on map order. Gather has already decided the
// tree fails; this just points at the config keys behind it.
func sameSeriesKeys(keyed []config.KeyedThreshold, results []emitResult, name keyNamer) []string {
	var named []string
	for _, c := range seriesCollisionsOf(keyed, results) {
		keys := make([]string, len(c.keys))
		for i, k := range c.keys {
			keys[i] = name(c.tenant, k)
		}
		sort.Strings(keys)
		for i, k := range keys {
			keys[i] = strconv.Quote(k)
		}
		last := len(keys) - 1
		named = append(named, fmt.Sprintf("tenant %s: keys %s and %s give one series user_threshold{%s}",
			c.tenant, strings.Join(keys[:last], ", "), keys[last], c.labels))
	}
	sort.Strings(named)
	return named
}

// inParens is named (sameSeriesKeys) as the tail of a message; "" for none.
func inParens(named []string) string {
	if len(named) == 0 {
		return ""
	}
	return " (" + strings.Join(named, "; ") + ")"
}

// rowOrder is a stable sort key for rendering rows.
func rowOrder(r config.ResolvedThreshold) string {
	var labels []string
	for k, v := range r.CustomLabels {
		labels = append(labels, k+"="+v)
	}
	sort.Strings(labels)
	return strings.Join(append([]string{r.Metric, r.Severity, strconv.FormatFloat(r.Value, 'g', -1, 64)}, labels...), "\x00")
}

func sameFloat(a, b float64) bool {
	return a == b || (math.IsNaN(a) && math.IsNaN(b))
}

// customAlertRows renders the custom-alert rows, sorted for a stable output.
func customAlertRows(rows []config.ResolvedThreshold) []map[string]any {
	sorted := append([]config.ResolvedThreshold(nil), rows...)
	sort.Slice(sorted, func(i, j int) bool { return rowOrder(sorted[i]) < rowOrder(sorted[j]) })
	out := make([]map[string]any, 0, len(sorted))
	for _, r := range sorted {
		labels := map[string]string{}
		for k, v := range r.CustomLabels {
			labels[k] = v
		}
		out = append(out, map[string]any{
			"metric":   r.Metric,
			"severity": r.Severity,
			"value":    r.Value,
			"labels":   labels,
		})
	}
	return out
}

// rawScheduledValue is a merged-config value as written: the scalar text, or
// the schedule / time-box fields when it has them.
func rawScheduledValue(sv config.ScheduledValue) any {
	if len(sv.Overrides) == 0 && sv.Expiry == nil {
		return sv.Default
	}
	out := map[string]any{"default": sv.Default}
	if len(sv.Overrides) > 0 {
		ws := make([]map[string]string, 0, len(sv.Overrides))
		for _, o := range sv.Overrides {
			ws = append(ws, map[string]string{"window": o.Window, "value": o.Value})
		}
		out["overrides"] = ws
	}
	if sv.Expiry != nil {
		out["expires"] = sv.Expiry.Expires
		out["reason"] = sv.Expiry.Reason
	}
	return out
}

func nonNilStrings(s []string) []string {
	if s == nil {
		return []string{}
	}
	return s
}

// partitionOwnerRows is one owner's served `_partition_owners` entries in
// the shape they are written (db_name, label, value, tenant), in the order
// written; never nil.
func partitionOwnerRows(entries []config.PartitionOwner) []map[string]string {
	out := make([]map[string]string, 0, len(entries))
	for _, e := range entries {
		out = append(out, map[string]string{"db_name": e.DBName, "label": e.Label, "value": e.Value, "tenant": e.Tenant})
	}
	return out
}
