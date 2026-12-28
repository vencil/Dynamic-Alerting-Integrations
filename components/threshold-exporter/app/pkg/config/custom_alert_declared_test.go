package config

import (
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/common/model"
)

// declaredProbe has every recipe with a metric side, in every form the
// compiler builds one differently: per_instance_any and tenant_total, a
// reduce, a namespace-keyed metric (tenant derived from namespace), group_by,
// both forecast modes, slo's per-window records, absence, and threshold
// `==`, which has none.
var declaredProbe = []string{
	`- {recipe: threshold, name: a, metric: m_thr, op: ">", window: 5m, threshold: "1"}`,
	`- {recipe: threshold, name: b, metric: m_thr_r, op: "<", window: 5m, reduce: avg, threshold: "1"}`,
	`- {recipe: threshold, name: c, metric: kube_pod_container_status_ready, op: "<", window: 5m, threshold: "1", group_by: [persistentvolumeclaim]}`,
	`- {recipe: threshold, name: d, metric: m_eq, op: "==", window: 5m, threshold: "3"}`,
	`- {recipe: rate, name: e, metric: m_rate, window: 5m, threshold: "1"}`,
	`- {recipe: ratio, name: f, metric: m_num, denominator_metric: m_den, window: 5m, threshold: "0.1"}`,
	`- {recipe: absence, name: g, metric: m_abs, window: 5m, threshold: "1"}`,
	`- {recipe: p99_latency, name: h, metric: m_lat, window: 5m, threshold: "1"}`,
	`- {recipe: forecast, name: i, metric: kubelet_volume_stats_available_bytes, horizon: 4h, capacity_metric: kubelet_volume_stats_capacity_bytes, threshold: "0.1", group_by: [persistentvolumeclaim]}`,
	`- {recipe: forecast, name: j, metric: m_fc, op: ">", horizon: 4h, threshold: "10"}`,
	`- {recipe: slo_burn_rate, name: l, metric: m_bad, denominator_metric: m_all, objective: "99.9"}`,
}

// rangeRead is `name[<duration>]`, a record read over a range by another.
var rangeRead = regexp.MustCompile(`(custom:[A-Za-z0-9_:]+)\[([0-9a-z]+)\]`)

// Every metric-side record of every shape ends in the one filter that keeps
// it to the tenants with a user_threshold row of that shape — the series the
// core cannot read without a threshold row are not recorded — and a record
// another one reads over a range keeps the tenants seen declaring within that
// range, capped at the forecast lookback floor (declaredOnly says why).
func TestEveryMetricSideRecordKeepsOnlyTheDeclaringTenants(t *testing.T) {
	t.Parallel()
	var entries []CustomAlertEntry
	metricOf := map[string]string{}
	for _, y := range declaredProbe {
		e := caEntry(t, CustomAlertServed, []string{"warning"}, y)
		entries = append(entries, e)
		metricOf[e.RecipeID] = e.Spec.Metric
	}
	p, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "probe", Entries: entries}})
	if err != nil {
		t.Fatal(err)
	}
	if p.Shapes != len(declaredProbe) {
		t.Fatalf("shapes = %d, want %d (one per probe entry)", p.Shapes, len(declaredProbe))
	}
	rules := packRules(t, p)

	// The longest range each record is read over, from every expression,
	// as the expression writes it.
	type rangeOf struct {
		d    model.Duration
		text string
	}
	history := map[string]rangeOf{}
	for _, r := range rules {
		expr, _ := r.get("expr").(string)
		for _, m := range rangeRead.FindAllStringSubmatch(expr, -1) {
			d, err := model.ParseDuration(m[2])
			if err != nil {
				t.Fatalf("%s read over %q: %v", m[1], m[2], err)
			}
			if d > history[m[1]].d {
				history[m[1]] = rangeOf{d, m[2]}
			}
		}
	}

	ids := make([]string, 0, len(metricOf))
	for id := range metricOf {
		ids = append(ids, id)
	}
	// Longest first, so a recipe_id that another one starts with does not
	// claim the other's records.
	sort.Slice(ids, func(i, j int) bool { return len(ids[i]) > len(ids[j]) })
	owner := func(name string) string {
		for _, id := range ids {
			for _, pre := range []string{"custom:metric:", "custom:bad:", "custom:fcbase:", forecastInstanceBase, absencePresent} {
				if name == pre+id || strings.HasPrefix(name, pre+id+":") {
					return id
				}
			}
		}
		return ""
	}

	sides := map[string]int{}
	for name, r := range rules {
		if r.get("record") == nil || name == tenantNamespaceRecord || name == "custom_recipe_info" || strings.HasPrefix(name, "custom_recipe_info/") ||
			strings.HasPrefix(name, "custom:threshold:") || strings.HasSuffix(name, ":core") {
			continue
		}
		id := owner(name)
		if id == "" {
			t.Errorf("record %s is neither a threshold, a core nor a metric side of a probed shape", name)
			continue
		}
		sides[id]++
		if name == absencePresent+id {
			// Read by subtraction: filtered by user_threshold, it would vanish
			// with that series and every healthy tenant would read as absent.
			if expr := r.get("expr").(string); strings.Contains(expr, "user_threshold") {
				t.Errorf("%s depends on user_threshold:\n%s", name, expr)
			}
			continue
		}
		set := declaredRows(id, metricOf[id])
		if h, ok := history[name]; ok {
			// The set is read over the range the record is read over, capped
			// at the contract's lookback floor (declaredOnly says why).
			floor, err := model.ParseDuration(contract.Forecast.LookbackFloor)
			if err != nil {
				t.Fatal(err)
			}
			text := h.text
			if h.d > floor {
				text = contract.Forecast.LookbackFloor
			}
			set = "count_over_time(" + set + "[" + text + "])"
		}
		expr := r.get("expr").(string)
		if !strings.HasPrefix(expr, "(\n") || !strings.HasSuffix(expr, "\n)\nand on(tenant)\n  "+set) {
			t.Errorf("%s is not kept to the tenants declaring %s (want the expression in parentheses, then `and on(tenant) %s`):\n%s",
				name, id, set, expr)
		}
	}

	// Which shapes have a metric side, and how many records it has: the
	// test is not passing because nothing was looked at.
	want := map[string]int{}
	for _, e := range entries {
		n := 1
		switch {
		case e.Spec.Recipe == "threshold" && e.Spec.Op == "==":
			n = 0
		case e.Spec.Recipe == "forecast":
			n = 2 // its base and custom:metric
		case e.Spec.Recipe == "slo_burn_rate":
			n = 2*len(contract.SloBurnRate.Tiers) + len(contract.SloBurnRate.Tiers)
		}
		if n > 0 {
			want[e.RecipeID] = n
		}
	}
	for id, n := range want {
		if sides[id] != n {
			t.Errorf("%s: %d metric-side records checked, want %d", id, sides[id], n)
		}
	}
	for id := range sides {
		if _, ok := want[id]; !ok {
			t.Errorf("%s: has a metric side the probe does not expect", id)
		}
	}
}
