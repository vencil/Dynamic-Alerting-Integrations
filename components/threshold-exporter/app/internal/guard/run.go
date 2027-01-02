package guard

// Top-level entry point — runs every check, collates findings,
// computes summary, returns the GuardReport.
//
// Determinism: every internal check returns findings in a stable
// order, and run.go does ONE final sort so the report is identical
// across runs (the GitHub Actions wrapper diffs reports between
// PR pushes — non-deterministic ordering would create noise
// comments). Sort key: severity (errors first), then tenant ID,
// then field path.

import (
	"sort"

	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
)

// CheckDefaultsImpact runs the guard against a single proposed
// `_defaults.yaml` change and returns the GuardReport.
//
// The function is pure (no IO, no globals). Caller errors are not
// thrown via panic — invalid input becomes a fatal error return so
// CI runners can distinguish "input bad" from "tenant bad".
//
// No tenants (empty EffectiveConfigs) is a valid input: the
// per-tenant checks then find nothing, and what is judged without a tenant
// — the defaults carriers (DefaultsFiles), the /metrics gather verdict — is
// reported as with tenants. A caller with an empty scope decides
// "vacuously safe" from the report having no finding, never by skipping
// this call: a list of the inputs that matter without tenants would miss
// the next one added.
//
// CheckDefaultsImpact never errors today; the error return is kept for
// callers' contract. A clean run is a GuardReport with zero Findings and
// PassedTenantCount equal to the number of tenants.
func CheckDefaultsImpact(input CheckInput) (*GuardReport, error) {
	var findings []Finding
	findings = append(findings, checkRequiredFields(input)...)
	findings = append(findings, checkRedundantOverrides(input)...)
	findings = append(findings, checkCardinality(input)...)
	findings = append(findings, checkDefaultsWrapper(input)...)
	findings = append(findings, checkRootCriticalKeys(input)...)
	findings = append(findings, checkRootDefaultsRefused(input)...)
	findings = append(findings, checkRootOptionalBuiltin(input)...)
	findings = append(findings, checkRootDisableFamily(input)...)
	findings = append(findings, checkRootReservedKeys(input)...)
	findings = append(findings, checkRootDimensionsCriticalBase(input)...)
	findings = append(findings, checkNamespaceTenants(input)...)
	findings = append(findings, checkClusters(input)...)
	findings = append(findings, checkExpectedExporterClusters(input)...)
	findings = append(findings, checkSubtreeUndeliverable(input)...)
	findings = append(findings, checkSubtreeReservedKeys(input)...)
	findings = append(findings, checkRootNullUndeclared(input)...)
	findings = append(findings, checkScheduleNullValues(input)...)
	findings = append(findings, checkControlChars(input)...)
	findings = append(findings, checkValuesNotServed(input)...)
	findings = append(findings, checkCustomAlertDuplicates(input)...)
	findings = append(findings, checkCustomAlertsRejected(input)...)
	findings = append(findings, checkCustomAlertsOverCap(input)...)
	findings = append(findings, checkMetricsNotGatherable(input)...)

	return newGuardReport(findings, len(input.EffectiveConfigs)), nil
}

// NewGuardReport builds a report from findings over totalTenants tenants
// the way CheckDefaultsImpact does: sealed (seal.go), sorted and summarised.
// findings is not modified.
func NewGuardReport(findings []Finding, totalTenants int) *GuardReport {
	return newGuardReport(append([]Finding(nil), findings...), totalTenants)
}

// newGuardReport is NewGuardReport on a slice it may reorder and change.
// It seals first, so the summary — and the exit code callers derive from
// it — counts the findings as they are written.
func newGuardReport(findings []Finding, totalTenants int) *GuardReport {
	unregistered := 0
	for i := range findings {
		if needsSeal(findings[i]) {
			findings[i].Kind = findingkind.Unregistered()
			findings[i].Severity = SeverityError
			unregistered++
		}
	}

	// Stable sort: errors before warnings, then by tenant id, then
	// by field path; the final tie-breaker on Kind keeps the order
	// defined when two checks report the same (severity, tenant, field).
	sort.SliceStable(findings, func(i, j int) bool {
		fi, fj := findings[i], findings[j]
		if fi.Severity != fj.Severity {
			// SeverityError comes first.
			return fi.Severity == SeverityError
		}
		if fi.TenantID != fj.TenantID {
			return fi.TenantID < fj.TenantID
		}
		if fi.Field != fj.Field {
			return fi.Field < fj.Field
		}
		return fi.Kind.String() < fj.Kind.String()
	})

	report := &GuardReport{
		Findings: findings,
		Summary: GuardSummary{
			TotalTenants: totalTenants,
		},
		unregistered: unregistered,
	}

	// Roll-up counts. PassedTenantCount needs the per-tenant view
	// of "any error?" — a tenant with two warnings still passes,
	// a tenant with one error doesn't.
	failingTenants := make(map[string]struct{})
	for _, f := range findings {
		switch f.Severity {
		case SeverityError:
			report.Summary.Errors++
			// A finding with an empty TenantID is a platform file's.
			if f.TenantID != "" {
				failingTenants[f.TenantID] = struct{}{}
			}
		case SeverityWarn:
			report.Summary.Warnings++
		}
	}
	report.Summary.PassedTenantCount = totalTenants - len(failingTenants)
	return report
}

// sortedTenantIDs returns the keys of m sorted alphabetically.
// Defined here so both schema.go and redundant.go share one
// implementation; keeping it package-private avoids an external API
// we'd have to maintain for downstream consumers.
func sortedTenantIDs(m map[string]map[string]any) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// sortedKeys is the map[string]any cousin of sortedTenantIDs. Used
// by checkRedundantOverrides to walk flattened leaves in stable
// order so the eventual report is reproducible.
func sortedKeys(m map[string]any) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
