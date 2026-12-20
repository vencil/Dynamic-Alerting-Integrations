package config

import (
	"reflect"
	"sort"
	"strings"
	"testing"
)

// threshold's reduce: last (the default) is the instant read every
// existing rule compiles to; avg/max/min read <reduce>_over_time over the
// window. The behaviour against data is
// tests/dx/test_custom_alerts_instance_semantics.py's.

func thrReduce(reduce, op string, extra ...string) CustomAlertSpec {
	s := CustomAlertSpec{Recipe: "threshold", Name: "q", Metric: "m1", Op: op, Window: "5m", Reduce: reduce, Threshold: "1"}
	if len(extra) == 2 {
		s.Selectors = map[string]string{extra[0]: extra[1]}
	}
	return s
}

// The slug carries reduce_<value> right after the window, only when it is
// not the instant read; omitted and an authored `last` mint one recipe_id.
func TestThresholdReduceSlug(t *testing.T) {
	t.Parallel()
	for reduce, want := range map[string]string{
		"":     "threshold__m1__gt__w5m__for1m",
		"last": "threshold__m1__gt__w5m__for1m",
		"avg":  "threshold__m1__gt__w5m__reduce_avg__for1m",
		"max":  "threshold__m1__gt__w5m__reduce_max__for1m",
		"min":  "threshold__m1__gt__w5m__reduce_min__for1m",
	} {
		if got := mustRecipeID(t, thrReduce(reduce, ">")); got != want {
			t.Errorf("reduce %q: recipe_id %q, want %q", reduce, got, want)
		}
	}
}

// reduce takes no hash slot: a selector-bearing shape keeps the hash it had
// before reduce existed, and reduce shows in the slug in front of it.
func TestThresholdReduceTakesNoHashSlot(t *testing.T) {
	t.Parallel()
	base := mustRecipeID(t, thrReduce("", ">", "region", "x_1"))
	if base != "threshold__m1__s_region_x_1__gt__w5m__for1m__x"+base[len(base)-16:] {
		t.Fatalf("unexpected base slug %q", base)
	}
	hash := base[strings.LastIndex(base, "__x"):]
	for _, r := range []string{"last", "avg", "max", "min"} {
		id := mustRecipeID(t, thrReduce(r, ">", "region", "x_1"))
		if !strings.HasSuffix(id, hash) {
			t.Errorf("reduce %q moved the hash: %q vs base %q", r, id, base)
		}
		if r != "last" && !strings.Contains(id, "__w5m__reduce_"+r+"__for1m__x") {
			t.Errorf("reduce %q is not in the slug after the window: %q", r, id)
		}
	}
}

// An authored `reduce: last` is the same rule as none: same shape, same
// served row, the same compiled pack byte for byte.
func TestThresholdReduceLastIsOmitted(t *testing.T) {
	t.Parallel()
	omitted := `- {recipe: threshold, name: q, metric: qd, op: ">", window: 5m, threshold: "1"}`
	last := `- {recipe: threshold, name: q, metric: qd, op: ">", window: 5m, reduce: last, threshold: "1"}`
	a, b := caSpec(t, omitted), caSpec(t, last)
	sa, err := recipeShape(a)
	if err != nil {
		t.Fatal(err)
	}
	sb, err := recipeShape(b)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(sa, sb) {
		t.Fatalf("reduce last forks the shape: %+v vs %+v", sa, sb)
	}
	ra, err := resolveOneCustomAlert("t", a)
	if err != nil {
		t.Fatal(err)
	}
	rb, err := resolveOneCustomAlert("t", b)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(ra, rb) {
		t.Fatalf("reduce last changes the served row: %+v vs %+v", ra, rb)
	}
	pa, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, omitted)}}})
	if err != nil {
		t.Fatal(err)
	}
	pb, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, last)}}})
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(pa, pb) {
		t.Fatal("reduce last compiles to a different pack than no reduce")
	}
	// Two tenants, one omitting and one writing last, share one rule.
	pc, err := CompileCustomAlertPack([]TenantCustomAlerts{
		{Tenant: "a", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, omitted)}},
		{Tenant: "b", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, last)}},
	})
	if err != nil {
		t.Fatal(err)
	}
	ka, kc := keys(packRules(t, pa)), keys(packRules(t, pc))
	sort.Strings(ka)
	sort.Strings(kc)
	if !reflect.DeepEqual(ka, kc) {
		t.Errorf("two tenants on one shape compile to other rules: %v vs %v", ka, kc)
	}
}

func TestThresholdReduceRejected(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		spec CustomAlertSpec
		want string
	}{
		"unknown value":  {thrReduce("median", ">"), `reduce "median" must be one of last/avg/max/min`},
		"wrong case":     {thrReduce("AVG", ">"), `reduce "AVG" must be one of`},
		"== with avg":    {thrReduce("avg", "=="), `reduce "avg" is not supported for op "=="`},
		"== with max":    {thrReduce("max", "=="), `reduce "max" is not supported for op "=="`},
		"== with min":    {thrReduce("min", "=="), `reduce "min" is not supported for op "=="`},
		"injection text": {thrReduce("avg_over_time(x[1m])) or vector(1", ">"), `must be one of`},
	} {
		if _, err := RecipeID(c.spec); err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: RecipeID error %v, want it to contain %q", name, err, c.want)
		}
		if _, err := resolveOneCustomAlert("t", c.spec); err == nil {
			t.Errorf("%s: resolve accepted it", name)
		}
	}
	// With a reduce the window is a PromQL range: zero and Go-only units are
	// refused, while the instant read keeps taking them as before (window
	// there only identifies the rule).
	for _, w := range []string{"0s", "1ns", "500us"} {
		spec := thrReduce("avg", ">")
		spec.Window = w
		if _, err := RecipeID(spec); err == nil || !strings.Contains(err.Error(), "not a positive PromQL range duration") {
			t.Errorf("reduce avg, window %q: RecipeID error %v", w, err)
		}
		spec.Reduce = ""
		if _, err := RecipeID(spec); err != nil {
			t.Errorf("reduce last, window %q: %v", w, err)
		}
	}
	// `==` keeps the instant read, written or not.
	for _, r := range []string{"", "last"} {
		if got := mustRecipeID(t, thrReduce(r, "==")); got != "threshold__m1__eq__w5m__for1m" {
			t.Errorf("== with reduce %q: %q", r, got)
		}
	}
}

// A non-threshold recipe does not take reduce: like any field outside a
// recipe's params (forecast's `window`), an authored one is ignored — it
// neither changes the recipe_id nor the rules.
func TestReduceOutsideThresholdIsIgnored(t *testing.T) {
	t.Parallel()
	for _, y := range []string{
		`{recipe: rate, name: q, metric: m1, op: ">", window: 5m, threshold: "1"`,
		`{recipe: forecast, name: q, metric: m1, op: ">", horizon: 4h, threshold: "1"`,
		`{recipe: absence, name: q, metric: m1, window: 5m, threshold: "1"`,
	} {
		without, with := "- "+y+"}", "- "+y+", reduce: avg}"
		if a, b := mustRecipeID(t, caSpec(t, without)), mustRecipeID(t, caSpec(t, with)); a != b {
			t.Errorf("reduce forks %s: %q vs %q", y, a, b)
		}
		pa, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, without)}}})
		if err != nil {
			t.Fatal(err)
		}
		pb, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, with)}}})
		if err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(pa, pb) {
			t.Errorf("reduce changes the rules of %s", y)
		}
	}
}

// avg/max/min read each series over the window, then the instance
// aggregation of per_instance_any (max for >/>=, min for </<=) runs as it
// does for the instant read.
func TestThresholdReduceCompiledMetricExpr(t *testing.T) {
	t.Parallel()
	judged := 0
	for _, reduce := range []string{"", "last", "avg", "max", "min"} {
		for op, agg := range map[string]string{">": "max", ">=": "max", "<": "min", "<=": "min"} {
			spec := `- {recipe: threshold, name: a, metric: m_i, op: "` + op + `", window: 5m, reduce: "` + reduce + `", threshold: "1"}`
			if reduce == "" {
				spec = `- {recipe: threshold, name: a, metric: m_i, op: "` + op + `", window: 5m, threshold: "1"}`
			}
			read := "(m_i)"
			if reduce == "avg" || reduce == "max" || reduce == "min" {
				read = "(" + reduce + "_over_time(m_i[5m]))"
			}
			p, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "t", Entries: []CustomAlertEntry{caEntry(t, CustomAlertServed, []string{"warning"}, spec)}}})
			if err != nil {
				t.Fatal(err)
			}
			found := false
			for name, rule := range packRules(t, p) {
				if !strings.HasPrefix(name, "custom:metric:") {
					continue
				}
				found = true
				judged++
				expr := rule.get("expr").(string)
				if !strings.Contains(expr, agg+" by(tenant, version, da_cluster) "+read) {
					t.Errorf("reduce %q op %q: %s does not read %s under %s:\n%s", reduce, op, name, read, agg, expr)
				}
			}
			if !found {
				t.Fatalf("reduce %q op %q: no custom:metric record", reduce, op)
			}
		}
	}
	if judged != 20 {
		t.Fatalf("judged %d records, want 20", judged)
	}
}
