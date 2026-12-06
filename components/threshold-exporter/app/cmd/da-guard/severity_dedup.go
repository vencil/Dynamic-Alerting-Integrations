package main

// Each tenant's `_severity_dedup` as the exporter reads it, for the route
// generator (#3621), which renders a tenant's static severity-dedup inhibit
// rule from that mode and refuses a value the exporter does not read. It is
// part of `served-values --config-facts` (#4535): one load of the tree
// gives the generator both readings it needs, where the retired
// `da-guard severity-dedup` loaded the tree a second time.
//
// ⛔ NO SEMANTICS OF ITS OWN. Every field is the exporter's own load's:
//   - mode: config.ThresholdConfig.ResolveSeverityDedupLogf, the resolver
//     the exporter's collector runs — a tenant it gives an entry is its
//     Mode, a tenant it gives none is "disable" (its contract: "Tenants with
//     disable produce no entry"), as the default mode's
//     `values._severity_dedup` reads it;
//   - problems: the load's LoadReport.ValueProblems whose key is
//     `_severity_dedup` (config.LayerValueProblems: each value the exporter
//     does not read, judged in the file and layer that writes it) — the one
//     source of key-verdict's value_unread for the key;
//   - schedules: the load's LoadReport.ScheduledReserved whose key is
//     `_severity_dedup`, in a `tenants:` section: each entry written with a
//     time window or expires, of which the exporter reads the `default`
//     alone (#3269). A `profiles:` entry is left out, as it is of problems:
//     the exporter does not apply a profile's `_severity_dedup` at all, not
//     even its default (#2914).
//
// TestConfigFactsSeverityDedup_MatchesServedValues keeps every mode equal to
// the default mode's `values._severity_dedup` over the same tree.

import (
	"sort"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// severityDedupKey is the one key these fields report on.
const severityDedupKey = "_severity_dedup"

// severityDedupProblem is one config.LayerValueProblem of the key.
type severityDedupProblem struct {
	File string `json:"file"`
	// Layer: config.ValueLayerTenant, ValueLayerPlatform or ValueLayerProfile.
	Layer string `json:"layer"`
	// Owner: the tenant id, or for the profile layer the profile name.
	Owner string `json:"owner"`
	// Problem: the exporter's own words — a fixed sentence that does not
	// quote the value (#3703: config.LayerValueProblem.Problem).
	Problem string `json:"problem"`
	// Value: the value as the file wrote it (LayerValueProblem.Value), so a
	// reader can show it its own way — or not at all — apart from Problem.
	Value string `json:"value"`
}

// severityDedupSchedule is one config.ScheduledReservedEntry of the key.
type severityDedupSchedule struct {
	File string `json:"file"`
	// Section: "tenants" (a profiles: entry is not listed: the exporter
	// does not apply a profile's _severity_dedup).
	Section string `json:"section"`
	// Owner: the tenant id.
	Owner string `json:"owner"`
}

// severityDedupModes is every tenant of cfg → its mode, "enable" or
// "disable". The resolver's WARN lines are not printed: the default mode
// prints them from the collector's own scrape (#2374), and a value the
// exporter does not read is named in severity_dedup_problems instead.
func severityDedupModes(cfg *config.ThresholdConfig) map[string]string {
	out := make(map[string]string, len(cfg.Tenants))
	for tenant := range cfg.Tenants {
		out[tenant] = "disable"
	}
	for _, d := range cfg.ResolveSeverityDedupLogf(nil) {
		out[d.Tenant] = d.Mode
	}
	return out
}

// severityDedupReport is the key's problems and schedules from a load whose
// LoadReport carries the layer reports (config.LoadDirReportLayersAt), each
// sorted by file ([] when none).
func severityDedupReport(rep config.LoadReport) ([]severityDedupProblem, []severityDedupSchedule) {
	problems, schedules := []severityDedupProblem{}, []severityDedupSchedule{}
	for _, p := range rep.ValueProblems {
		if p.Key == severityDedupKey {
			problems = append(problems, severityDedupProblem{File: p.File, Layer: p.Layer,
				Owner: p.Owner, Problem: p.Problem, Value: p.Value})
		}
	}
	for _, e := range rep.ScheduledReserved {
		if e.Key == severityDedupKey && e.Section == "tenants" {
			schedules = append(schedules, severityDedupSchedule{File: e.File, Section: e.Section, Owner: e.Owner})
		}
	}
	// Both already sorted by file (LayerValueProblems, ScheduledReserved);
	// kept stable whatever the source's order becomes.
	sort.SliceStable(problems, func(i, j int) bool { return problems[i].File < problems[j].File })
	sort.SliceStable(schedules, func(i, j int) bool { return schedules[i].File < schedules[j].File })
	return problems, schedules
}
