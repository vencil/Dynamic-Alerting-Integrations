//config:layer value

package config

// `clusters:` (ADR-401): the clusters whose tenant exporters must reach the
// central Prometheus.
//
// A platform section of the conf.d root `_defaults.yaml`, a list of cluster
// ids — each the `da_cluster` external label of that cluster's Prometheus:
//
//	clusters: [edge-asia-1, edge-europe-1]
//
// /metrics serves one da_expected_cluster{expected_cluster} per id, so a rule
// can say a cluster is missing without having seen it: what should exist is
// declared here, never read off past series. An absent, null or empty list
// declares nothing, and nothing is judged against it.
//
// ⛔ PLATFORM-SCOPED: applyBoundaryRules strips it from every file that is
// not a defaults carrier, so a tenant cannot take a cluster off the list.
//
// An entry the exporter does not read (ClusterProblem) is left out alone,
// the others are served: unlike a tenant's `_expected_exporters`, where half
// an expectation would look like the whole, dropping the list over one typo
// would stop the alert for every other cluster.

import (
	"fmt"
	"log"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

// Clusters is `clusters:` as written, in the order written.
type Clusters []string

// UnmarshalYAML keeps the entries apart: one that is not a string is held as
// "", which is no cluster id, and so is a value that is not a list. Failing
// the decode would drop the whole root file with it.
func (c *Clusters) UnmarshalYAML(node *yaml.Node) error {
	var items []yaml.Node
	if node.Kind != yaml.SequenceNode {
		*c = Clusters{""}
		return nil
	}
	if err := node.Decode(&items); err != nil {
		return err
	}
	out := make(Clusters, len(items))
	for i := range items {
		if items[i].Kind == yaml.ScalarNode && items[i].Tag == "!!str" {
			out[i] = items[i].Value
		}
	}
	*c = out
	return nil
}

// ClusterProblem is one entry of `clusters:` the exporter does not read.
type ClusterProblem struct {
	// Index: the entry's position in the list.
	Index int
	// Problem: the reason, built from constants only — never the value.
	Problem string
}

// resolveClusters is the one reading of `clusters:`: the ids it declares,
// sorted, and the entries it does not read.
func (c *ThresholdConfig) resolveClusters() (ids []string, problems []ClusterProblem) {
	seen := make(map[string]bool, len(c.Clusters))
	for i, id := range c.Clusters {
		switch {
		case !isExpectedClusterID(id):
			problems = append(problems, ClusterProblem{Index: i,
				Problem: "it is not a cluster id (" + clusterIDRuleText + "): `clusters:` is a list of the `da_cluster` values of the clusters"})
		case seen[id]:
			problems = append(problems, ClusterProblem{Index: i, Problem: "it repeats an earlier entry"})
		default:
			seen[id] = true
			ids = append(ids, id)
		}
	}
	sort.Strings(ids)
	return ids, problems
}

// DeclaredClusters is every cluster `clusters:` declares, sorted; nil when it
// declares none.
func (c *ThresholdConfig) DeclaredClusters() []string {
	ids, _ := c.resolveClusters()
	return ids
}

// ClusterProblems is every entry of `clusters:` the exporter does not read,
// in the order written.
func (c *ThresholdConfig) ClusterProblems() []ClusterProblem {
	_, problems := c.resolveClusters()
	return problems
}

// UndeclaredExporterClusters is the entries of a tenant's
// `_expected_exporters` that name a cluster `clusters:` does not declare, as
// written; nil when `clusters:` declares none, since there is then nothing to
// judge a name by.
func (c *ThresholdConfig) UndeclaredExporterClusters(tenant string) []string {
	ids := c.DeclaredClusters()
	if len(ids) == 0 {
		return nil
	}
	declared := make(map[string]bool, len(ids))
	for _, id := range ids {
		declared[id] = true
	}
	var out []string
	for _, e := range ExpectedExporterEntriesOf(c.Tenants[tenant]) {
		if e.Cluster != "" && !declared[e.Cluster] {
			out = append(out, e.String())
		}
	}
	return out
}

// undeclaredClusterFix is what to do about an undeclaredClusterFindings entry.
const undeclaredClusterFix = "Correct the cluster name, or ask the platform to add it to `clusters:`"

// undeclaredClusterFindings is one finding per UndeclaredExporterClusters
// entry of tenant, so Ratchet judges each entry on its own.
//
// ⛔ validateOverrideKeys asks only under judgeExporterClusters: the exporter
// runs it on every load, where the declaration is served as written.
func (c *ThresholdConfig) undeclaredClusterFindings(tenant string) []ValueFinding {
	var out []ValueFinding
	for _, e := range c.UndeclaredExporterClusters(tenant) {
		problem := fmt.Sprintf("%s entry `%s` names a cluster the platform's `clusters:` does not list (listed: %s), "+
			"so the alert for that missing exporter would never stop",
			expectedExportersKey, e, strings.Join(c.DeclaredClusters(), ", "))
		out = append(out, ValueFinding{
			Tenant:  tenant,
			Key:     expectedExportersKey,
			Value:   c.Tenants[tenant][expectedExportersKey],
			Problem: problem,
			Message: fmt.Sprintf("WARN: tenant=%s: %s. %s", tenant, problem, undeclaredClusterFix),
			offList: e,
		})
	}
	return out
}

// declaresExporterEntry reports whether sv, an `_expected_exporters` value,
// has entry, as written.
func declaresExporterEntry(sv ScheduledValue, entry string) bool {
	entries, _ := expectedExportersOf(sv)
	for _, e := range entries {
		if e.String() == entry {
			return true
		}
	}
	return false
}

// WarnClusters logs c's ClusterProblems, one line each.
func WarnClusters(c *ThresholdConfig, logger *log.Logger) {
	if logger == nil {
		return
	}
	for _, p := range c.ClusterProblems() {
		logger.Printf("WARN: clusters: %s", fmt.Sprintf("entry [%d]: %s (the entry is not read)", p.Index, p.Problem))
	}
}
