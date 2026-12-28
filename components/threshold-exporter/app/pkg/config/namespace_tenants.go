//config:layer value

package config

// `namespace_tenants:` (ADR-402): which Kubernetes namespaces belong to which
// tenant.
//
// A platform section of the conf.d root `_defaults.yaml`, namespace → tenant:
//
//	namespace_tenants:
//	  shop-read: shop
//	  shop-write: shop
//
// Infrastructure series (kube_*, container_*, kubelet_*) carry `namespace`
// and no `tenant`. A tenant nothing is written for has the namespace named
// like its id; a tenant with at least one entry has exactly the namespaces
// written for it. /metrics serves the whole answer, defaults included, as
// da_tenant_namespace{tenant, tenant_namespace}, so a rule joining it holds
// no default of its own.
//
// ⛔ PLATFORM-SCOPED, and that is what isolates tenants: an entry CLAIMS a
// namespace, and nothing in the series can tell a true claim from a false
// one (unlike `_partition_owners`, whose join key holds the owner's own
// tenant). applyBoundaryRules strips it from every file that is not a
// defaults carrier, so a tenant's file cannot claim another's namespace.
//
// Keyed by namespace, so a namespace has at most one tenant by construction
// (a repeated YAML key fails the file). An entry the exporter does not read
// (namespaceTenantProblem) still counts as written: the namespace goes to no
// tenant and the tenant it names gets no default — a typo ends in silence
// that is reported, never in another tenant's alerts.

import (
	"fmt"
	"log"
	"regexp"
	"sort"

	"gopkg.in/yaml.v3"

	"github.com/vencil/threshold-exporter/pkg/tenantid"
)

// namespaceNameRE is a Kubernetes namespace name (an RFC 1123 label).
var namespaceNameRE = regexp.MustCompile(`^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$`)

// NamespaceTenants is `namespace_tenants:` as written, namespace → tenant.
type NamespaceTenants map[string]string

// UnmarshalYAML keeps the rows apart: one whose value is not a string
// (`shop-read: [shop]`) is held as "", which is no tenant id, so that row
// alone is not read. Failing the decode would drop the whole root file, and
// with it every other entry: their namespaces would go back to the tenants
// named like them.
func (n *NamespaceTenants) UnmarshalYAML(node *yaml.Node) error {
	var rows map[string]yaml.Node
	if err := node.Decode(&rows); err != nil {
		return err
	}
	out := make(NamespaceTenants, len(rows))
	for ns, value := range rows {
		var tenant string
		if err := value.Decode(&tenant); err != nil {
			tenant = ""
		}
		out[ns] = tenant
	}
	*n = out
	return nil
}

// TenantNamespace is one namespace of a tenant.
type TenantNamespace struct {
	Tenant    string
	Namespace string
}

// NamespaceTenantProblem is one thing wrong with `namespace_tenants:`.
type NamespaceTenantProblem struct {
	// Namespace: the entry's key.
	Namespace string
	// Problem: the reason, built from constants only — never the value.
	Problem string
	// Displaced: the entry is read, but it takes the namespace named like a
	// declared tenant that has no entry of its own, so that tenant is left
	// with no namespace.
	Displaced bool
}

// namespaceTenantProblem is why the exporter does not read the entry ns →
// tenant, "" when it does. known is the tenants the conf.d tree declares.
func namespaceTenantProblem(ns, tenant string, known map[string]bool) string {
	switch {
	case !namespaceNameRE.MatchString(ns):
		return "the key is not a Kubernetes namespace name (lower-case letters, digits and `-`, at most 63 characters)"
	case !tenantid.Valid(tenant):
		return "the value is not a tenant id (" + tenantid.Description + ")"
	case !known[tenant]:
		return "the value is a tenant no conf.d file declares: declare that tenant first, or name a declared one"
	}
	return ""
}

// ResolveTenantNamespaces is every namespace of every tenant of c, sorted by
// tenant then namespace: the entries of `namespace_tenants:` the exporter
// reads, and for a tenant no entry names, the namespace named like its id
// unless an entry gives that one away. Judged against tenantUniverse, so a
// config narrowed to some tenants answers for them as the whole tree does.
func (c *ThresholdConfig) ResolveTenantNamespaces() []TenantNamespace {
	known := c.tenantUniverse()
	named := make(map[string]bool, len(c.NamespaceTenants))
	out := make([]TenantNamespace, 0, len(c.Tenants))
	for ns, tenant := range c.NamespaceTenants {
		named[tenant] = true
		if _, mine := c.Tenants[tenant]; mine && namespaceTenantProblem(ns, tenant, known) == "" {
			out = append(out, TenantNamespace{Tenant: tenant, Namespace: ns})
		}
	}
	for tenant := range c.Tenants {
		if _, given := c.NamespaceTenants[tenant]; !given && !named[tenant] {
			out = append(out, TenantNamespace{Tenant: tenant, Namespace: tenant})
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Tenant != out[j].Tenant {
			return out[i].Tenant < out[j].Tenant
		}
		return out[i].Namespace < out[j].Namespace
	})
	return out
}

// NamespaceTenantProblems is what is wrong with c's `namespace_tenants:`,
// sorted by namespace: each entry the exporter does not read, and each entry
// that leaves a declared tenant without a namespace.
func (c *ThresholdConfig) NamespaceTenantProblems() []NamespaceTenantProblem {
	if len(c.NamespaceTenants) == 0 {
		return nil
	}
	known := c.tenantUniverse()
	named := make(map[string]bool, len(c.NamespaceTenants))
	for _, tenant := range c.NamespaceTenants {
		named[tenant] = true
	}
	var out []NamespaceTenantProblem
	for ns, tenant := range c.NamespaceTenants {
		if p := namespaceTenantProblem(ns, tenant, known); p != "" {
			out = append(out, NamespaceTenantProblem{Namespace: ns, Problem: p})
			continue
		}
		if ns != tenant && known[ns] && !named[ns] {
			out = append(out, NamespaceTenantProblem{Namespace: ns, Displaced: true,
				Problem: "a tenant with this id is declared and no entry names it, so it now has no namespace " +
					"and gets no Kubernetes alert: add an entry for the namespace it runs in"})
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Namespace < out[j].Namespace })
	return out
}

// WarnNamespaceTenants logs c's NamespaceTenantProblems, one line each. The
// exporter calls it once per load, on the merged config: whether a tenant is
// declared is not known while one file is read.
func WarnNamespaceTenants(c *ThresholdConfig, logger *log.Logger) {
	if logger == nil {
		return
	}
	for _, p := range c.NamespaceTenantProblems() {
		effect := "the entry is not read and the namespace belongs to no tenant"
		if p.Displaced {
			effect = "the entry is read"
		}
		logger.Printf("WARN: namespace_tenants: entry %s: %s (%s)", fmt.Sprintf("%q", p.Namespace), p.Problem, effect)
	}
}
