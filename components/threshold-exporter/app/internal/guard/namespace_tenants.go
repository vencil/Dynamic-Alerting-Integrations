package guard

// The root `namespace_tenants:` (ADR-402). No verdict of its own: what is
// wrong is config.ThresholdConfig.NamespaceTenantProblems' answer, the one
// /metrics is served by.

import (
	"fmt"

	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
)

// checkNamespaceTenants reports each problem of input.NamespaceTenants.
func checkNamespaceTenants(input CheckInput) []Finding {
	var out []Finding
	for _, p := range input.NamespaceTenants {
		f := Finding{
			Severity: SeverityError,
			Kind:     findingkind.FindingNamespaceTenantsUnread,
			Field:    "namespace_tenants." + p.Namespace,
			Message: fmt.Sprintf("`%s` under the conf.d root `namespace_tenants:` is not read, so that namespace "+
				"belongs to no tenant and raises no Kubernetes alert: %s.", p.Namespace, p.Problem),
		}
		if p.Displaced {
			f.Severity, f.Kind = SeverityWarn, findingkind.FindingNamespaceTenantsDisplaced
			f.Message = fmt.Sprintf("`%s` under the conf.d root `namespace_tenants:` goes to another tenant: %s.",
				p.Namespace, p.Problem)
		}
		out = append(out, f)
	}
	return out
}
