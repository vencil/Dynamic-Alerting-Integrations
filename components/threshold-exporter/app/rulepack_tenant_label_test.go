package main

// rulepack_tenant_label_test.go — a tenant alert always names its tenant.
//
// A customer who keeps the scrape they had before the platform has every
// exporter in Prometheus twice: once with `tenant` (the platform's job) and
// once without. A rule that reads the raw metric without asking for the label
// fires for both, so each incident also raises an alert that no tenant route
// matches. promtool fixtures do not show it: they carry the platform's copy
// only.
//
// TestTenantAlertsAlwaysNameTheirTenant works out, on the PromQL AST, whether
// every series an alert can return carries a non-empty `tenant`, following
// recording rules into the rules that write them. Where it cannot tell, the
// answer is no.

import (
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/prometheus/prometheus/model/labels"
	promqlparser "github.com/prometheus/prometheus/promql/parser"
	"gopkg.in/yaml.v3"
)

const tenantLabel = "tenant"

// tenantOwnedPrefixes: metrics threshold-exporter writes per tenant, always
// with the label.
var tenantOwnedPrefixes = []string{"user_", "da_", "tenant_"}

// noTenantByDesign: alerts of the tenant packs that are about the cluster's
// own setup, and so about no single tenant.
var noTenantByDesign = []string{
	"KubernetesTenantScopeMissing",  // the cluster has no namespace mapping at all
	"KubernetesTenantScopeStale",    // the cluster's mapping is out of date
	"NamespaceTenantConflict",       // two tenants claim one namespace
	"NamespaceTenantScrapeMismatch", // names both tenants in labels of its own
	"VersionAwareThresholdInert",    // the cluster lacks the version label
}

type tenantLabelAnalysis struct {
	records map[string][]promqlparser.Expr
	memo    map[string]bool
}

func (a *tenantLabelAnalysis) selector(vs *promqlparser.VectorSelector) bool {
	for _, m := range vs.LabelMatchers {
		if m.Name == tenantLabel && !m.Matches("") {
			return true
		}
		// The platform's own scrape job: its relabeling sets `tenant` last.
		if m.Name == "job" && m.Type == labels.MatchEqual && m.Value == "tenant-exporters" {
			return true
		}
	}
	if exprs, ok := a.records[vs.Name]; ok {
		if got, seen := a.memo[vs.Name]; seen {
			return got
		}
		a.memo[vs.Name] = true // a record that reads itself adds no series of its own
		all := true
		for _, e := range exprs {
			all = all && a.always(e)
		}
		a.memo[vs.Name] = all
		return all
	}
	return slices.ContainsFunc(tenantOwnedPrefixes, func(p string) bool { return strings.HasPrefix(vs.Name, p) })
}

// always: every series e returns carries a non-empty `tenant`.
func (a *tenantLabelAnalysis) always(e promqlparser.Expr) bool {
	switch n := e.(type) {
	case *promqlparser.VectorSelector:
		return a.selector(n)
	case *promqlparser.MatrixSelector:
		return a.always(n.VectorSelector)
	case *promqlparser.SubqueryExpr:
		return a.always(n.Expr)
	case *promqlparser.ParenExpr:
		return a.always(n.Expr)
	case *promqlparser.UnaryExpr:
		return a.always(n.Expr)
	case *promqlparser.StepInvariantExpr:
		return a.always(n.Expr)
	case *promqlparser.AggregateExpr:
		switch n.Op {
		case promqlparser.TOPK, promqlparser.BOTTOMK, promqlparser.LIMITK, promqlparser.LIMIT_RATIO:
			return a.always(n.Expr) // these pick series and keep their labels
		}
		return slices.Contains(n.Grouping, tenantLabel) != n.Without && a.always(n.Expr)
	case *promqlparser.Call:
		switch n.Func.Name {
		case "absent", "absent_over_time", "scalar": // the argument's labels are not the result's
			return false
		}
		if n.Func.Name == "label_replace" || n.Func.Name == "label_join" {
			// Args[1] is the label written; written over, `tenant` may be empty.
			if dst, ok := n.Args[1].(*promqlparser.StringLiteral); !ok || dst.Val == tenantLabel {
				return false
			}
		}
		return slices.ContainsFunc(n.Args, func(x promqlparser.Expr) bool { return a.always(x) })
	case *promqlparser.BinaryExpr:
		return a.binary(n)
	}
	return false
}

func (a *tenantLabelAnalysis) binary(n *promqlparser.BinaryExpr) bool {
	l, r := a.always(n.LHS), a.always(n.RHS)
	vm := n.VectorMatching
	if vm == nil { // one side is a scalar
		return l || r
	}
	// The two sides pair on `tenant`: one side having it means both do.
	paired := slices.Contains(vm.MatchingLabels, tenantLabel) == vm.On
	switch n.Op {
	case promqlparser.LOR:
		return l && r
	case promqlparser.LUNLESS:
		return l
	case promqlparser.LAND:
		return l || (r && paired)
	}
	if paired {
		return l || r
	}
	many, one := l, r
	switch vm.Card {
	case promqlparser.CardManyToOne:
	case promqlparser.CardOneToMany:
		many, one = r, l
	default: // one-to-one: a label the sides do not pair on is dropped
		return false
	}
	if slices.Contains(vm.Include, tenantLabel) {
		return one
	}
	return many
}

// tenantlessAlerts: the tenant alerts of docs that can return a series without
// `tenant`, and how many tenant alerts there were.
func tenantlessAlerts(t *testing.T, docs []rulePackDoc) (bad []string, checked int) {
	t.Helper()
	a := &tenantLabelAnalysis{records: map[string][]promqlparser.Expr{}, memo: map[string]bool{}}
	type alert struct {
		name string
		expr promqlparser.Expr
	}
	var alerts []alert
	for _, doc := range docs {
		for _, g := range doc.Groups {
			for _, r := range g.Rules {
				expr, err := promParser.ParseExpr(r.Expr)
				if err != nil {
					t.Fatalf("%s: %v", ruleID(r.Record, r.Alert), err)
				}
				if r.Record != "" {
					// A static `tenant` in labels: would answer it, and no record has one.
					a.records[r.Record] = append(a.records[r.Record], expr)
				} else if r.Labels["alert_source"] == "tenant" {
					alerts = append(alerts, alert{r.Alert, expr})
				}
			}
		}
	}
	for _, al := range alerts {
		if !a.always(al.expr) {
			bad = append(bad, al.name)
		}
	}
	return bad, len(alerts)
}

func TestTenantAlertsAlwaysNameTheirTenant(t *testing.T) {
	root := findRepoRoot(t)
	var docs []rulePackDoc
	for _, p := range globDeclared(t, root, "rule-packs/rule-pack-*.yaml", "rule-packs/rule-pack-*.yml") {
		raw, err := os.ReadFile(p)
		if err != nil {
			t.Fatal(err)
		}
		var doc rulePackDoc
		if err := yaml.Unmarshal(raw, &doc); err != nil {
			t.Fatalf("%s: %v", p, err)
		}
		docs = append(docs, doc)
	}
	bad, checked := tenantlessAlerts(t, docs)
	if checked < 200 {
		t.Fatalf("only %d tenant alerts found: the scan undershot", checked)
	}
	for _, name := range noTenantByDesign {
		if !slices.Contains(bad, name) {
			t.Errorf("%s always carries a tenant now (or is gone): take it out of noTenantByDesign", name)
		}
	}
	for _, name := range bad {
		if slices.Contains(noTenantByDesign, name) {
			continue
		}
		t.Errorf("%s can fire without a tenant: add `tenant!=\"\"` to the exporter metric it reads, "+
			"or the exporter's other scrape raises a second alert no tenant receives", name)
	}
}

// TestTenantlessAlertIsCaught: what keeps the scan above honest.
func TestTenantlessAlertIsCaught(t *testing.T) {
	for _, tc := range []struct {
		expr string
		ok   bool
	}{
		{`mysql_up == 0`, false},
		{`mysql_up{tenant!=""} == 0`, true},
		{`mysql_up{tenant=~".*"} == 0`, false},
		{`mysql_up{job="tenant-exporters"} == 0`, true},
		{`max by(tenant) (mysql_up) == 0`, false},
		{`max by(instance) (mysql_up{tenant!=""}) == 0`, false},
		{`max without(tenant) (mysql_up{tenant!=""}) == 0`, false},
		{`mysql_up == 0 unless on(tenant) user_state_filter`, false},
		{`mysql_x > on(tenant) group_left user_threshold`, true},
		{`mysql_up{tenant!=""} == 0 or redis_up == 0`, false},
		{`mysql_up == 0 and on(tenant) redis_up{tenant!=""}`, true},
		{`mysql_up == 0 and on(instance) redis_up{tenant!=""}`, false},
		{`kube_x * on(namespace) group_left(tenant) da_tenant_namespace`, true},
		{`kube_x * on(namespace) group_left da_tenant_namespace`, false},
		{`rec:bare > 1`, false},
		{`rec:gated > 1`, true},
		{`(time() - pg_start) < 300`, false},
		{`rec:self_bare > 1`, false},
		{`rec:self_gated > 1`, true},
		{`absent(mysql_up{tenant!=""})`, false},
		{`mysql_up == scalar(mysql_x{tenant!=""})`, false},
		{`mysql_up{tenant!=""} == scalar(mysql_x)`, true},
		{`label_replace(mysql_up{tenant!=""}, "tenant", "", "", "") == 0`, false},
		{`label_replace(mysql_up{tenant!=""}, "pod", "x", "", "") == 0`, true},
	} {
		var doc rulePackDoc
		src := "groups: [{name: g, rules: [" +
			"{record: 'rec:bare', expr: 'max by(tenant) (mysql_up)'}," +
			"{record: 'rec:gated', expr: 'max by(tenant) (mysql_up{tenant!=\"\"})'}," +
			"{record: 'rec:self_bare', expr: 'mysql_up or rec:self_bare offset 1m'}," +
			"{record: 'rec:self_gated', expr: 'mysql_up{tenant!=\"\"} or rec:self_gated offset 1m'}," +
			"{alert: A, expr: '" + tc.expr + "', labels: {alert_source: tenant}}]}]"
		if err := yaml.Unmarshal([]byte(src), &doc); err != nil {
			t.Fatal(err)
		}
		if bad, _ := tenantlessAlerts(t, []rulePackDoc{doc}); (len(bad) == 0) != tc.ok {
			t.Errorf("%s: always carries a tenant = %v, want %v", tc.expr, len(bad) == 0, tc.ok)
		}
	}
}
