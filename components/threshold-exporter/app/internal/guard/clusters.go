package guard

// The root `clusters:` (ADR-401). No verdict of its own: what the list
// declares and which entry is not read are config's answers
// (ThresholdConfig.ClusterProblems, UndeclaredExporterClusters), the ones
// /metrics is served by.

import (
	"fmt"

	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
)

// checkClusters reports each entry of the list that is not read.
func checkClusters(input CheckInput) []Finding {
	var out []Finding
	for _, p := range input.ClusterProblems {
		out = append(out, Finding{
			Severity: SeverityError,
			Kind:     findingkind.FindingClustersUnread,
			Field:    fmt.Sprintf("clusters[%d]", p.Index),
			Message: fmt.Sprintf("entry [%d] of the conf.d root `clusters:` is not read, so nothing says when that "+
				"cluster stops sending: %s.", p.Index, p.Problem),
		})
	}
	return out
}

// checkExpectedExporterClusters reports each `kind@cluster` entry of an
// in-scope tenant whose cluster the list does not declare.
func checkExpectedExporterClusters(input CheckInput) []Finding {
	var out []Finding
	for tenant, entries := range input.UndeclaredExporterClusters {
		for _, entry := range entries {
			out = append(out, Finding{
				Severity: SeverityError,
				Kind:     findingkind.FindingExpectedExporterClusterUndeclared,
				TenantID: tenant,
				Field:    "_expected_exporters",
				Message: fmt.Sprintf("`%s` names a cluster the conf.d root `clusters:` does not list, so the alert for "+
					"that missing exporter never stops: correct the cluster (its `da_cluster`), or add it to `clusters:`.", entry),
			})
		}
	}
	return out
}
