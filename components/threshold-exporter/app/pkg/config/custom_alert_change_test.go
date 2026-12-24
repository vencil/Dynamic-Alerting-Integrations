package config

import (
	"strings"
	"testing"

	promparser "github.com/prometheus/prometheus/promql/parser"
	"gopkg.in/yaml.v3"
)

// change: how far a gauge moved over a window (now against window ago),
// as a delta or a fraction of the value window ago, set as the tenant's sums
// (tenant_total, the default) or per instance (per_instance_any). Its
// behaviour against data is tests/dx/fixtures/custom_alerts_promtool/change.yaml
// and the instance matrix of tests/dx/test_custom_alerts_instance_semantics.py.

func changeSpec(op, measure, instances string) CustomAlertSpec {
	return CustomAlertSpec{Recipe: "change", Name: "replicas_dropped", Metric: "kube_deployment_status_replicas_available",
		Op: op, Window: "1h", Measure: measure, Instances: instances, Threshold: "-2:critical"}
}

// The measure and the instance semantic are always in the slug, each
// default materialised; min_base only when set.
func TestChangeSlug(t *testing.T) {
	t.Parallel()
	const base = "change__kube_deployment_status_replicas_available__lt__w1h__"
	for _, tc := range []struct {
		measure, instances, minBase, want string
	}{
		{"", "", "", base + "delta__inst_tenant_total__for1m"},
		{"delta", "tenant_total", "", base + "delta__inst_tenant_total__for1m"},
		{"", "per_instance_any", "", base + "delta__inst_per_instance_any__for1m"},
		{"percent", "", "", base + "percent__inst_tenant_total__for1m"},
		{"percent", "per_instance_any", "100", base + "percent__minb100__inst_per_instance_any__for1m"},
		{"percent", "", "0.5", base + "percent__minb0_5__inst_tenant_total__for1m"},
	} {
		s := changeSpec("<", tc.measure, tc.instances)
		s.MinBase = singleValueText(tc.minBase)
		if got := mustRecipeID(t, s); got != tc.want {
			t.Errorf("measure %q instances %q min_base %q: recipe_id %q, want %q", tc.measure, tc.instances, tc.minBase, got, tc.want)
		}
	}
}

// measure, min_base and instances take no hash slot: with a selector, the
// shapes that differ in them alone carry the same hash.
func TestChangeChoicesTakeNoHashSlot(t *testing.T) {
	t.Parallel()
	var hashes []string
	for _, mut := range []func(*CustomAlertSpec){
		func(*CustomAlertSpec) {},
		func(s *CustomAlertSpec) { s.Measure = "percent"; s.MinBase = "10" },
		func(s *CustomAlertSpec) { s.Instances = "per_instance_any" },
	} {
		s := changeSpec("<", "", "")
		s.Selectors = map[string]string{"deployment": "api"}
		mut(&s)
		id := mustRecipeID(t, s)
		hashes = append(hashes, id[strings.LastIndex(id, "__x"):])
	}
	if hashes[0] != hashes[1] || hashes[0] != hashes[2] {
		t.Errorf("a choice moved the hash: %v", hashes)
	}
	s := changeSpec("<", "", "")
	s.Selectors = map[string]string{"deployment": "api"}
	a := mustRecipeID(t, s)
	s.Window = "6h"
	s.For = "1h"
	if b := mustRecipeID(t, s); a[strings.LastIndex(a, "__x"):] == b[strings.LastIndex(b, "__x"):] {
		t.Errorf("window and for are hashed and did not move the hash: %q, %q", a, b)
	}
}

func TestChangeValidation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		mutate  func(*CustomAlertSpec)
		wantErr string // "" = accepted
	}{
		{"delta tenant_total default", func(*CustomAlertSpec) {}, ""},
		{"per_instance_any", func(s *CustomAlertSpec) { s.Instances = "per_instance_any" }, ""},
		{"percent", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Threshold = "-0.3" }, ""},
		{"percent with min_base", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Threshold = "-0.3"; s.MinBase = "100" }, ""},
		{"min_base fraction", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Threshold = "-0.3"; s.MinBase = "0.25" }, ""},
		{"percent fell to 0", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Op = "<="; s.Threshold = "-1" }, ""},
		{"percent rise above 100%", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Op = ">"; s.Threshold = "1.5" }, ""},
		{"percent below -1", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Threshold = "-1.5" }, "can never be crossed"},
		{"percent below -1 with >", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Op = ">"; s.Threshold = "-1.5" }, "can never be crossed"},
		{"percent -1 with <", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Threshold = "-1" }, "can never be crossed"},
		{"percent -1 with >=", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Op = ">="; s.Threshold = "-1" }, "can never be crossed"},
		{"delta takes any threshold", func(s *CustomAlertSpec) { s.Threshold = "-50" }, ""},
		{"min_base not a single value", func(s *CustomAlertSpec) {
			s.Measure = "percent"
			s.Threshold = "-0.3"
			s.MinBase = "<not a single value>"
		}, "min_base"},
		{"rise", func(s *CustomAlertSpec) { s.Op = ">"; s.Threshold = "5" }, ""},
		{"group_by", func(s *CustomAlertSpec) { s.GroupBy = []string{"persistentvolumeclaim"} }, ""},
		{"for shorter than window", func(s *CustomAlertSpec) { s.For = "30m" }, ""},
		{"every window of the enum", func(s *CustomAlertSpec) { s.Window = "24h"; s.For = "1h" }, ""},
		{"for equal to window", func(s *CustomAlertSpec) { s.For = "1h" }, `for "1h" must be shorter than window "1h"`},
		{"for longer than window", func(s *CustomAlertSpec) { s.Window = "15m"; s.For = "30m" }, `for "30m" must be shorter than window "15m"`},
		{"window outside the enum", func(s *CustomAlertSpec) { s.Window = "5m" }, `window "5m" must be one of`},
		{"window 7d", func(s *CustomAlertSpec) { s.Window = "7d" }, `window "7d"`},
		{"missing window", func(s *CustomAlertSpec) { s.Window = "" }, "missing required field window"},
		{"unknown measure", func(s *CustomAlertSpec) { s.Measure = "abs" }, `measure "abs" must be one of`},
		{"min_base on delta", func(s *CustomAlertSpec) { s.MinBase = "100" }, `min_base applies to measure "percent" only`},
		{"min_base 0", func(s *CustomAlertSpec) { s.Measure = "percent"; s.Threshold = "-0.3"; s.MinBase = "0" }, `min_base "0" must be a decimal number above 0`},
		{"min_base leading zero", func(s *CustomAlertSpec) { s.Measure = "percent"; s.MinBase = "0100" }, "min_base"},
		{"min_base trailing zero", func(s *CustomAlertSpec) { s.Measure = "percent"; s.MinBase = "1.50" }, "min_base"},
		{"min_base exponent", func(s *CustomAlertSpec) { s.Measure = "percent"; s.MinBase = "1e3" }, "min_base"},
		{"min_base negative", func(s *CustomAlertSpec) { s.Measure = "percent"; s.MinBase = "-5" }, "min_base"},
		{"unknown instances", func(s *CustomAlertSpec) { s.Instances = "per_instance_all" }, `instances "per_instance_all" must be one of`},
		{"counter", func(s *CustomAlertSpec) { s.Metric = "http_requests_total" }, `metric "http_requests_total" ends in "_total"`},
		{"bucket", func(s *CustomAlertSpec) { s.Metric = "lat_bucket" }, `ends in "_bucket"`},
		{"created", func(s *CustomAlertSpec) { s.Metric = "jobs_created" }, `ends in "_created"`},
		{"==", func(s *CustomAlertSpec) { s.Op = "==" }, `op "==" is only allowed`},
		{"denominator_metric forbidden", func(s *CustomAlertSpec) { s.DenominatorMetric = "x" }, "change does not take denominator_metric"},
		{"capacity_metric forbidden", func(s *CustomAlertSpec) { s.CapacityMetric = "x" }, "change does not take capacity_metric"},
		{"reduce forbidden", func(s *CustomAlertSpec) { s.Reduce = "avg" }, "change does not take reduce"},
		{"horizon forbidden", func(s *CustomAlertSpec) { s.Horizon = "4h" }, "change does not take horizon"},
		{"quantile forbidden", func(s *CustomAlertSpec) { s.Quantile = "0.9" }, "change does not take quantile"},
		{"objective forbidden", func(s *CustomAlertSpec) { s.Objective = taggedScalar{value: "99", tag: "!!str"} }, "change does not take objective"},
		{"slo_period forbidden", func(s *CustomAlertSpec) { s.SloPeriod = "30d" }, "change does not take slo_period"},
		{"min_events forbidden", func(s *CustomAlertSpec) { s.MinEvents = &strictInt{raw: "5", tag: "!!int"} }, "change does not take min_events"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s := changeSpec("<", "", "")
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

// A min_base written as a list or a map is not read as "not written": the
// entry is refused with the field named (a dropped floor would judge every
// base without a word), and the block still decodes, so its siblings stay.
func TestChangeMinBaseNotASingleValue(t *testing.T) {
	t.Parallel()
	for _, raw := range []string{"[100]", "{v: 100}"} {
		var specs []CustomAlertSpec
		doc := "- {recipe: change, name: c, metric: m, window: 1h, measure: percent, threshold: \"-0.3\", min_base: " + raw + "}\n" +
			"- {recipe: change, name: d, metric: m, window: 1h, measure: delta, min_base: " + raw + ", threshold: \"-2\"}\n"
		if err := yaml.Unmarshal([]byte(doc), &specs); err != nil {
			t.Fatalf("%s: the block must still decode: %v", raw, err)
		}
		for _, s := range specs {
			if _, err := resolveOneCustomAlert("t1", s); err == nil || !strings.Contains(err.Error(), "min_base") {
				t.Errorf("%s (%s): error %v, want min_base refused", raw, s.Measure, err)
			}
		}
	}
}

// A counter-suffix rejection names the rate recipe, the one to use instead.
func TestChangeCounterRejectionPointsToRate(t *testing.T) {
	t.Parallel()
	s := changeSpec("<", "", "")
	s.Metric = "errors_total"
	_, err := RecipeID(s)
	if err == nil || !strings.Contains(err.Error(), "use the rate recipe") {
		t.Fatalf("error %v, want it to point to the rate recipe", err)
	}
}

// measure and min_base are the change recipe's own choices: every other
// recipe refuses them rather than ignoring them.
func TestChangeChoicesRefusedElsewhere(t *testing.T) {
	t.Parallel()
	for _, r := range contract.Recipes {
		if r.Name == "change" {
			continue
		}
		for _, s := range []CustomAlertSpec{{Recipe: r.Name, Measure: "percent"}, {Recipe: r.Name, MinBase: "10"}} {
			if err := checkRecipeFields(s, r.FixedOp, false); err == nil || !strings.Contains(err.Error(), "a choice of the change recipe only") {
				t.Errorf("recipe %s: %+v accepted or refused for another reason: %v", r.Name, s, err)
			}
		}
	}
}

// The metric side per measure and semantic. tenant_total sets the tenant's
// sums against each other (not by version); per_instance_any sets each
// series against its own past and takes max for >/>= and min for </<=. The
// offset sits on every selector of both tenantRead reads, the percent guard
// is `> 0` or `>= min_base`, and every form parses.
func TestChangeMetricSide(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		op, measure, instances, minBase string
		want, notWant                   []string
	}{
		{"<", "", "", "", []string{"sum by(tenant, da_cluster, persistentvolumeclaim) (", "\n  -\nsum by("},
			[]string{"max by", "min by", "version, da_cluster", " > 0", " - 1"}},
		{"<", "percent", "", "", []string{"\n  /\n(sum by(tenant, da_cluster, persistentvolumeclaim) (", ") > 0)\n  - 1"},
			[]string{"max by", "min by"}},
		{"<", "percent", "", "100", []string{") >= 100)\n  - 1"}, []string{" > 0"}},
		{"<", "", "per_instance_any", "", []string{"min by(tenant, version, da_cluster, persistentvolumeclaim) (", "\n  -\n  "},
			[]string{"sum by", "max by"}},
		{">", "", "per_instance_any", "", []string{"max by(tenant, version, da_cluster, persistentvolumeclaim) ("}, []string{"sum by", "min by"}},
		{"<=", "percent", "per_instance_any", "", []string{"min by(tenant, version, da_cluster, persistentvolumeclaim) (", " offset 1h) > 0)\n  - 1"},
			[]string{"sum by"}},
		{">=", "percent", "per_instance_any", "0.5", []string{"max by(", " offset 1h) >= 0.5)\n  - 1"}, []string{"sum by", " > 0"}},
	} {
		s := changeSpec(tc.op, tc.measure, tc.instances)
		s.MinBase = singleValueText(tc.minBase)
		s.GroupBy = []string{"persistentvolumeclaim"}
		sh, err := recipeShape(s)
		if err != nil {
			t.Fatal(err)
		}
		rec := metricRecord(sh.ID(), sh, sh.selector())
		what := tc.op + " " + tc.measure + " " + tc.instances + " " + tc.minBase
		for _, w := range tc.want {
			if !strings.Contains(rec.expr, w) {
				t.Errorf("%s: %q not in\n%s", what, w, rec.expr)
			}
		}
		for _, w := range tc.notWant {
			if strings.Contains(rec.expr, w) {
				t.Errorf("%s: %q in\n%s", what, w, rec.expr)
			}
		}
		// kube-state-metrics is namespace-keyed: now and window ago each read
		// the tenant from the namespace, and the offset is on all four
		// selectors (per instance: once with and once without a version).
		reads := 2
		if tc.instances == instancePerInstanceAny {
			reads = 4
		}
		if strings.Count(rec.expr, `"tenant", "$1", "namespace"`) != reads || strings.Count(rec.expr, " offset 1h") != reads {
			t.Errorf("%s: want %d tenant reads and offset selectors:\n%s", what, reads, rec.expr)
		}
		if !strings.Contains(oneRead(rec.expr), `kube_deployment_status_replicas_available{tenant=""} offset 1h`) ||
			!strings.Contains(oneRead(rec.expr), `kube_deployment_status_replicas_available{tenant!=""} offset 1h`) {
			t.Errorf("%s: offset not on both tenantRead selectors:\n%s", what, rec.expr)
		}
		if _, err := promparser.NewParser(promparser.Options{}).ParseExpr(rec.expr); err != nil {
			t.Errorf("%s: does not parse: %v\n%s", what, err, rec.expr)
		}
	}
}

// The whole compiled shape: the metric side is kept to the declaring
// tenants and version-normalised, the alert text names the window, and
// every rule parses.
func TestChangeCompiles(t *testing.T) {
	t.Parallel()
	entries := []CustomAlertEntry{
		caEntry(t, CustomAlertServed, []string{"critical"},
			`- {recipe: change, name: a, metric: queue_depth, op: ">", window: 30m, threshold: "100:critical"}`),
		caEntry(t, CustomAlertServed, []string{"critical"},
			`- {recipe: change, name: b, metric: queue_depth, op: "<", window: 6h, measure: percent, min_base: "50", instances: per_instance_any, threshold: "-0.3:critical"}`),
	}
	p, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t1", Entries: entries}})
	if err != nil {
		t.Fatal(err)
	}
	if p.Shapes != 2 {
		t.Fatalf("shapes = %d, want 2", p.Shapes)
	}
	rules := packRules(t, p)
	for id, text := range map[string]string{
		"change__queue_depth__gt__w30m__delta__inst_tenant_total__for1m":              "over the last 30m",
		"change__queue_depth__lt__w6h__percent__minb50__inst_per_instance_any__for1m": "a fraction of its value 6h ago",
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
		alert, ok := rules["Custom_"+id+"/critical"]
		if !ok {
			t.Fatalf("%s: no alert", id)
		}
		desc := alert.get("annotations").(orderedMap).get("description").(string)
		if !strings.Contains(desc, text) {
			t.Errorf("%s: description %q does not say %q", id, desc, text)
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

// Fields carries measure and min_base: a reader of the served spec must see
// what was chosen.
func TestFieldsCarriesChangeChoices(t *testing.T) {
	t.Parallel()
	s := changeSpec("<", "percent", "per_instance_any")
	s.MinBase = "100"
	f := s.Fields()
	if f["measure"] != "percent" || f["min_base"] != "100" || f["instances"] != "per_instance_any" {
		t.Fatalf("Fields() = %v", f)
	}
}
