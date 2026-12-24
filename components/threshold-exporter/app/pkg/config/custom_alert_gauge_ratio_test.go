package config

import (
	"strings"
	"testing"

	promparser "github.com/prometheus/prometheus/promql/parser"
)

// gauge_ratio: the current value of one gauge over another, compared with a
// fraction, per instance (per_instance_any, the default) or as the tenant's
// sums (tenant_total). Its behaviour against data is
// tests/dx/fixtures/custom_alerts_promtool/gauge_ratio.yaml and the instance
// matrix of tests/dx/test_custom_alerts_instance_semantics.py.

func gaugeRatio(op, instances string, extra ...string) CustomAlertSpec {
	s := CustomAlertSpec{Recipe: "gauge_ratio", Name: "pvc_full", Metric: "kubelet_volume_stats_used_bytes",
		DenominatorMetric: "kubelet_volume_stats_capacity_bytes", Op: op, Instances: instances, Threshold: "0.9:critical"}
	if len(extra) == 2 {
		s.Selectors = map[string]string{extra[0]: extra[1]}
	}
	return s
}

// The instance semantic is always in the slug, the default materialised:
// omitted and an authored per_instance_any mint one recipe_id, tenant_total
// another.
func TestGaugeRatioSlug(t *testing.T) {
	t.Parallel()
	const per = "gauge_ratio__kubelet_volume_stats_used_bytes__gt__den_kubelet_volume_stats_capacity_bytes__inst_per_instance_any__for1m"
	const total = "gauge_ratio__kubelet_volume_stats_used_bytes__gt__den_kubelet_volume_stats_capacity_bytes__inst_tenant_total__for1m"
	for inst, want := range map[string]string{"": per, "per_instance_any": per, "tenant_total": total} {
		if got := mustRecipeID(t, gaugeRatio(">", inst)); got != want {
			t.Errorf("instances %q: recipe_id %q, want %q", inst, got, want)
		}
	}
	lt := mustRecipeID(t, gaugeRatio("<", ""))
	if !strings.Contains(lt, "__lt__den_") {
		t.Errorf("op < is not in the slug: %q", lt)
	}
}

// instances takes no hash slot: with a selector, both semantics carry the
// same hash and differ by the inst_ segment in front of it.
func TestGaugeRatioInstancesTakesNoHashSlot(t *testing.T) {
	t.Parallel()
	a := mustRecipeID(t, gaugeRatio(">", "per_instance_any", "persistentvolumeclaim", "data"))
	b := mustRecipeID(t, gaugeRatio(">", "tenant_total", "persistentvolumeclaim", "data"))
	if a == b {
		t.Fatalf("the two semantics share recipe_id %q", a)
	}
	if a[strings.LastIndex(a, "__x"):] != b[strings.LastIndex(b, "__x"):] {
		t.Errorf("instances moved the hash: %q vs %q", a, b)
	}
	if !strings.Contains(a, "__inst_per_instance_any__for1m__x") || !strings.Contains(b, "__inst_tenant_total__for1m__x") {
		t.Errorf("inst_ segment not before for/hash: %q, %q", a, b)
	}
}

func TestGaugeRatioValidation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		mutate  func(*CustomAlertSpec)
		wantErr string // "" = accepted
	}{
		{"per_instance_any default", func(*CustomAlertSpec) {}, ""},
		{"tenant_total", func(s *CustomAlertSpec) { s.Instances = "tenant_total" }, ""},
		{"op <", func(s *CustomAlertSpec) { s.Op = "<"; s.Threshold = "0.1" }, ""},
		{"threshold above 1 (working set over request)", func(s *CustomAlertSpec) { s.Threshold = "1.5:warning" }, ""},
		{"pg_stat_activity_count is a gauge", func(s *CustomAlertSpec) {
			s.Metric, s.DenominatorMetric = "pg_stat_activity_count", "pg_settings_max_connections"
		}, ""},
		{"group_by", func(s *CustomAlertSpec) { s.GroupBy = []string{"persistentvolumeclaim"} }, ""},
		{"unknown instances", func(s *CustomAlertSpec) { s.Instances = "per_instance_all" }, `instances "per_instance_all" must be one of`},
		{"counter numerator", func(s *CustomAlertSpec) { s.Metric = "http_requests_total" }, `metric "http_requests_total" ends in "_total"`},
		{"bucket denominator", func(s *CustomAlertSpec) { s.DenominatorMetric = "lat_bucket" }, `denominator_metric "lat_bucket" ends in "_bucket"`},
		{"created numerator", func(s *CustomAlertSpec) { s.Metric = "jobs_created" }, `ends in "_created"`},
		{"missing denominator", func(s *CustomAlertSpec) { s.DenominatorMetric = "" }, "missing required field denominator_metric"},
		{"bad denominator", func(s *CustomAlertSpec) { s.DenominatorMetric = "a{b}" }, "denominator_metric"},
		{"threshold 0", func(s *CustomAlertSpec) { s.Threshold = "0" }, "must be above 0"},
		{"negative threshold", func(s *CustomAlertSpec) { s.Threshold = "-0.5" }, "must be above 0"},
		{"==", func(s *CustomAlertSpec) { s.Op = "==" }, `op "==" is only allowed`},
		{"window forbidden", func(s *CustomAlertSpec) { s.Window = "5m" }, "gauge_ratio does not take window"},
		{"reduce forbidden", func(s *CustomAlertSpec) { s.Reduce = "avg" }, "gauge_ratio does not take reduce"},
		{"horizon forbidden", func(s *CustomAlertSpec) { s.Horizon = "4h" }, "gauge_ratio does not take horizon"},
		{"capacity_metric forbidden", func(s *CustomAlertSpec) { s.CapacityMetric = "cap" }, "gauge_ratio does not take capacity_metric"},
		{"objective forbidden", func(s *CustomAlertSpec) { s.Objective = taggedScalar{value: "99", tag: "!!str"} }, "gauge_ratio does not take objective"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s := gaugeRatio(">", "")
			tc.mutate(&s)
			_, err := resolveOneCustomAlert("t1", s)
			switch {
			case tc.wantErr == "" && err != nil:
				t.Fatalf("rejected: %v", err)
			case tc.wantErr != "" && (err == nil || !strings.Contains(err.Error(), tc.wantErr)):
				t.Fatalf("error %v, want one containing %q", err, tc.wantErr)
			}
		})
	}
}

// A counter-suffix rejection names the ratio recipe, the one to use instead.
func TestGaugeRatioCounterRejectionPointsToRatio(t *testing.T) {
	t.Parallel()
	s := gaugeRatio(">", "")
	s.Metric = "errors_total"
	_, err := RecipeID(s)
	if err == nil || !strings.Contains(err.Error(), "use the ratio recipe") {
		t.Fatalf("error %v, want it to point to the ratio recipe", err)
	}
}

// The metric side per semantic: per_instance_any divides each series by its
// own denominator (guarded > 0) and takes max for >/>= and min for </<=,
// never a hard-coded max; tenant_total divides the tenant's sums. Both keep
// the cluster and group_by, and both parse.
func TestGaugeRatioMetricSide(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		op, instances string
		want          []string
		notWant       []string
	}{
		{">", "", []string{"max by(tenant, version, da_cluster, persistentvolumeclaim) (", " > 0)"}, []string{"sum by"}},
		{">=", "per_instance_any", []string{"max by(tenant, version, da_cluster, persistentvolumeclaim) ("}, []string{"sum by"}},
		{"<", "", []string{"min by(tenant, version, da_cluster, persistentvolumeclaim) ("}, []string{"sum by", "max by"}},
		{"<=", "per_instance_any", []string{"min by(tenant, version, da_cluster, persistentvolumeclaim) ("}, []string{"max by"}},
		{">", "tenant_total", []string{"sum by(tenant, da_cluster, persistentvolumeclaim) (", ") > 0)"}, []string{"max by", "min by"}},
		{"<", "tenant_total", []string{"sum by(tenant, da_cluster, persistentvolumeclaim) ("}, []string{"max by", "min by"}},
	} {
		s := gaugeRatio(tc.op, tc.instances)
		s.GroupBy = []string{"persistentvolumeclaim"}
		sh, err := recipeShape(s)
		if err != nil {
			t.Fatal(err)
		}
		rec := metricRecord(sh.ID(), sh, sh.selector())
		for _, w := range tc.want {
			if !strings.Contains(rec.expr, w) {
				t.Errorf("op %s instances %q: %q not in\n%s", tc.op, tc.instances, w, rec.expr)
			}
		}
		for _, w := range tc.notWant {
			if strings.Contains(rec.expr, w) {
				t.Errorf("op %s instances %q: %q in\n%s", tc.op, tc.instances, w, rec.expr)
			}
		}
		// The kubelet's volume stats are namespace-keyed: both sides read
		// the tenant from the namespace.
		// Per instance, each is read once with and once without a version.
		reads := 4
		if tc.instances == instanceTenantTotal {
			reads = 2
		}
		if strings.Count(rec.expr, `"tenant", "$1", "namespace"`) != reads {
			t.Errorf("op %s instances %q: both sides must derive the tenant:\n%s", tc.op, tc.instances, rec.expr)
		}
		if _, err := promparser.NewParser(promparser.Options{}).ParseExpr(rec.expr); err != nil {
			t.Errorf("op %s instances %q: does not parse: %v\n%s", tc.op, tc.instances, err, rec.expr)
		}
	}
}

// The whole compiled shape, both semantics: the metric side is kept to the
// declaring tenants, the core compares it with the threshold, and every rule
// parses.
func TestGaugeRatioCompiles(t *testing.T) {
	t.Parallel()
	entries := []CustomAlertEntry{
		caEntry(t, CustomAlertServed, []string{"critical"},
			`- {recipe: gauge_ratio, name: a, metric: pg_stat_activity_count, denominator_metric: pg_settings_max_connections, threshold: "0.8:critical"}`),
		caEntry(t, CustomAlertServed, []string{"critical"},
			`- {recipe: gauge_ratio, name: b, metric: pg_stat_activity_count, denominator_metric: pg_settings_max_connections, instances: tenant_total, threshold: "0.8:critical"}`),
	}
	p, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t1", Entries: entries}})
	if err != nil {
		t.Fatal(err)
	}
	if p.Shapes != 2 {
		t.Fatalf("shapes = %d, want 2 (one per instance semantic)", p.Shapes)
	}
	rules := packRules(t, p)
	for _, id := range []string{
		"gauge_ratio__pg_stat_activity_count__gt__den_pg_settings_max_connections__inst_per_instance_any__for1m",
		"gauge_ratio__pg_stat_activity_count__gt__den_pg_settings_max_connections__inst_tenant_total__for1m",
	} {
		m, ok := rules["custom:metric:"+id]
		if !ok {
			t.Fatalf("no metric record for %s: %v", id, keys(rules))
		}
		expr := m.get("expr").(string)
		if !strings.Contains(expr, `and on(tenant)`) || !strings.Contains(expr, `recipe_id="`+id+`"`) {
			t.Errorf("%s: metric side not kept to the declaring tenants:\n%s", id, expr)
		}
		if !strings.Contains(expr, `"version", "default", "version", "^$")`) {
			t.Errorf("%s: metric side not version-normalised:\n%s", id, expr)
		}
		if _, ok := rules["Custom_"+id+"/critical"]; !ok {
			t.Errorf("%s: no alert", id)
		}
		for name, r := range rules {
			if !strings.Contains(name, id) {
				continue
			}
			if e, ok := r.get("expr").(string); ok {
				if _, err := promparser.NewParser(promparser.Options{}).ParseExpr(e); err != nil {
					t.Errorf("%s does not parse: %v\n%s", name, err, e)
				}
			}
		}
	}
}

// instances is a choice only on the recipes that list it as a param: on any
// other it is refused, not ignored, so a tenant never believes it switched a
// semantic the recipe fixes.
func TestInstancesRefusedWhereNotAParam(t *testing.T) {
	t.Parallel()
	for _, r := range contract.Recipes {
		if contains(r.Params, instancesField) {
			continue
		}
		s := CustomAlertSpec{Recipe: r.Name, Instances: "tenant_total"}
		if err := checkRecipeFields(s, r.FixedOp, false); err == nil || !strings.Contains(err.Error(), "does not take instances") {
			t.Errorf("recipe %s: instances accepted or refused for another reason: %v", r.Name, err)
		}
	}
}

// Fields carries instances: da-guard serves the entry through it, and a
// reader of the served spec must see the semantic that was chosen.
func TestFieldsCarriesInstances(t *testing.T) {
	t.Parallel()
	if got := gaugeRatio(">", "tenant_total").Fields()["instances"]; got != "tenant_total" {
		t.Fatalf("Fields()[instances] = %v, want tenant_total", got)
	}
}
