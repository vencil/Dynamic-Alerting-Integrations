package guard

// A control character or a line break in a conf.d key or value,
// refused as an error. Which ones are is pkg/config's answer
// (config.ScopedTenants.ControlChars), not re-judged here.

import "github.com/vencil/threshold-exporter/internal/guard/findingkind"

// checkControlChars reports one findingkind.FindingControlCharacter per entry
// of input.ControlChars (already limited to the caller's scope).
func checkControlChars(input CheckInput) []Finding {
	var out []Finding
	for _, c := range input.ControlChars {
		tenant := c.Tenant
		if _, ok := input.EffectiveConfigs[tenant]; !ok {
			// A `tenants:` entry no tenant file declares (a platform file's)
			// is not a tenant the summary counts.
			tenant = ""
		}
		out = append(out, Finding{
			Severity: SeverityError,
			Kind:     findingkind.FindingControlCharacter,
			TenantID: tenant,
			Field:    c.File + ":" + c.Path,
			Message:  c.File + ": " + c.Problem() + ".",
		})
	}
	return out
}
