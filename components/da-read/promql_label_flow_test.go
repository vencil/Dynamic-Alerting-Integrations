package main

import (
	"bytes"
	"context"
	"encoding/json"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/prometheus/promql/parser"
	"github.com/prometheus/prometheus/promql/promqltest"
)

// labelFlowCases: the left side of the outermost `unless on(tenant)` and
// what `carries` must say about `tenant`. Every case is also EVALUATED by
// Prometheus' engine below, so the static answer is pinned to what the
// engine does, not to this file's reading of engine.go.
var labelFlowCases = []struct {
	name, lhs string
	want      flow
}{
	{"selector", `up == 0`, flowKept},
	{"by tenant", `max by(tenant) (up) == 0`, flowKept},
	{"by other", `max by(job) (up) == 0`, flowDropped},
	{"without tenant (#3678 F2)", `sum without(tenant) (up == 0)`, flowDropped},
	{"without other", `sum without(job) (up == 0)`, flowKept},
	{"plain sum", `sum(up) == 0`, flowDropped},
	{"topk keeps inputs", `topk by(job) (1, up)`, flowKept},
	{"vector", `vector(1)`, flowDropped},
	{"rate", `rate(c[5m]) > 0`, flowKept},
	{"absent with tenant matcher", `absent(nope{tenant="t1"})`, flowKept},
	// createLabelsForAbsentFunction (#4098 review): a second or a negative
	// matcher of the label removes it; an empty value is no label.
	{"absent with a second tenant matcher", `absent(nope{tenant="t1", tenant!="t2"})`, flowDropped},
	{"absent with tenant twice", `absent(nope{tenant="t1", tenant="t1"})`, flowDropped},
	{"absent with an empty tenant", `absent(nope{tenant=""})`, flowDropped},
	{"absent negative then equal", `absent(nope{tenant!="t2", tenant="t1"})`, flowDropped},
	{"absent without", `absent(nope{job="x"})`, flowDropped},
	{"label_replace other", `label_replace(up, "x", "1", "", "")`, flowKept},
	{"label_replace tenant", `label_replace(up, "tenant", "", "", "")`, flowUnknown},
	{"tenant copied whole from namespace", `label_replace(sum by(namespace) (up), "tenant", "$1", "namespace", "(.*)")`, flowKept},
	{"tenant copied from a non-alias label (CodeRabbit)", `label_replace(sum by(job) (up), "tenant", "$1", "job", "(.*)")`, flowUnknown},
	{"(.*) over a dropped namespace empties tenant", `label_replace(sum by(tenant) (up{tenant="t1"}), "tenant", "$1", "namespace", "(.*)")`, flowDropped},
	{"(.+) over a dropped namespace leaves tenant (CodeRabbit)", `label_replace(sum by(tenant) (up), "tenant", "$1", "namespace", "(.+)")`, flowKept},
	{"absent of an aggregation has no labels (CodeRabbit)", `absent(sum(nope{tenant="t1"}))`, flowDropped},
	{"tenant from a partial regex", `label_replace(up, "tenant", "$1", "job", "j(.*)")`, flowUnknown},
	{"on tenant one-to-one", `up >= on(tenant, job) up`, flowKept},
	{"on other one-to-one", `up >= on(job) up`, flowDropped},
	{"ignoring tenant", `up >= ignoring(tenant) up`, flowDropped},
	{"ignoring other", `up >= ignoring(instance) up`, flowKept},
	{"group_left keeps many side", `up * on(job) group_left max by(job) (up)`, flowKept},
	// The copied tenant is the matched "one" series': matched on other
	// labels, it can be another tenant's (#4098 review).
	{"group_left include tenant matched on another label", `sum by(job) (up) * on(job) group_left(tenant) up`, flowUnknown},
	{"group_left include tenant matched on nothing", `up * on() group_left(tenant) max by(tenant) (up{tenant="t2"})`, flowUnknown},
	{"group_left include tenant matched by ignoring others", `up * ignoring(instance, job, ns, namespace) group_left(tenant) up`, flowKept},
	// ADR-110: an owner's row hands its series to the tenant in
	// `partition_tenant`. Matched on(tenant, …) against rows that keep
	// tenant, the copy is the owner's own row; matched on anything less it
	// may be another tenant's (#4098), and a row side that dropped tenant
	// proves nothing.
	{"tenant moved by the owner's own row (ADR-110)", `label_replace(up * on(tenant, job) group_left(partition_tenant) da_partition_owner, "tenant", "$1", "partition_tenant", "(.+)")`, flowKept},
	{"tenant moved by a row matched on another label", `label_replace(up * on(job) group_left(partition_tenant) da_partition_owner, "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"tenant moved by a row side that dropped tenant", `label_replace(up * on(tenant, job) group_left(partition_tenant) max by(job, partition_tenant) (da_partition_owner), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	// ADR-110 review: matched on(tenant), any other metric of the same
	// tenant carrying the alias label (a tenant exporter's own) is not a
	// declaration — its value is whatever that exporter writes.
	{"tenant moved by another metric's alias label", `label_replace(up * on(tenant) group_left(partition_tenant) c, "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"tenant moved by a one side mixing in another metric", `label_replace(up * on(tenant, job) group_left(partition_tenant) (da_partition_owner or c), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	// The rows prove partition_tenant and nothing else: a group_left of
	// another alias from them copies a label the rows do not carry, and
	// `(.*)` then removes tenant (CodeRabbit 4803365244).
	{"namespace copied from the declaration rows", `label_replace(up * on(tenant, job) group_left(namespace) da_partition_owner, "tenant", "$1", "namespace", "(.*)")`, flowUnknown},
	// The value must be a declaration the exporter served, not one the
	// expression makes up (CodeRabbit 4803365257): absent() writes its
	// selector's equality matchers, label_replace / label_join write any
	// text into partition_tenant.
	{"partition_tenant synthesised by absent", `label_replace(up * on(tenant) group_left(partition_tenant) absent(da_partition_owner{tenant="t1", partition_tenant="t3"}), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"partition_tenant synthesised by absent_over_time", `label_replace(up * on(tenant) group_left(partition_tenant) absent_over_time(da_partition_owner{tenant="t1", partition_tenant="t3"}[5m]), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"partition_tenant written by label_replace on the rows", `label_replace(up * on(tenant, job) group_left(partition_tenant) label_replace(da_partition_owner, "partition_tenant", "t3", "", ""), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"partition_tenant copied from another label of the rows", `label_replace(up * on(tenant, job) group_left(partition_tenant) label_replace(da_partition_owner, "partition_tenant", "$1", "namespace", "(.*)"), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"partition_tenant written by label_join on the rows", `label_replace(up * on(tenant, job) group_left(partition_tenant) label_join(da_partition_owner, "partition_tenant", "", "job"), "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	// A raw metric's own partition_tenant is no declaration (CodeRabbit
	// 4803365338): copied into tenant without the join, it is whatever the
	// exporter wrote — with or without a matcher that selects it.
	{"partition_tenant copied from a raw metric", `label_replace(c, "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"partition_tenant pinned on a raw metric", `label_replace(c{partition_tenant="t3"}, "tenant", "$1", "partition_tenant", "(.+)")`, flowUnknown},
	{"group_right many side lost it", `max by(job) (up) * on(job) group_right sum by(job) (up)`, flowDropped},
	{"scalar arithmetic", `up * 2`, flowKept},
	{"or with a dropped side (review)", `up or sum(up)`, flowDropped},
	{"or both kept", `up or c`, flowKept},
	{"count_values into tenant (review)", `count_values("tenant", up)`, flowUnknown},
	{"count_values into another label", `count_values("v", up)`, flowDropped},
	{"or both dropped", `sum(up) or vector(1)`, flowDropped},
	{"and keeps left", `sum(up) and on() up`, flowDropped},
	{"paren", `(max by(tenant) (up))`, flowKept},
}

const labelFlowSeries = `
load 1m
  up{tenant="t1", job="j1", instance="i1", ns="t1", namespace="t1"} 0 0 0 0 0 0 0 0 0 0
  up{tenant="t2", job="j2", instance="i2", ns="t2", namespace="t2"} 0 0 0 0 0 0 0 0 0 0
  c{tenant="t1", job="j1"} 0 1 2 3 4 5 6 7 8 9
  da_partition_owner{tenant="t1", job="j1", partition_tenant="t2"} 1 1 1 1 1 1 1 1 1 1
  da_partition_owner{tenant="t1", job="tex", instance="tex-0", db_name="d1", tablespace="s1", partition_tenant="t2"} 1 1 1 1 1 1 1 1 1 1
  ts{tenant="t1", instance="i1", db_name="d1", tablespace="s1"} 5 5 5 5 5 5 5 5 5 5
  ts{tenant="t1", instance="i1", db_name="d1", tablespace="s2"} 7 7 7 7 7 7 7 7 7 7
`

func TestCarriesMatchesTheEngine(t *testing.T) {
	t.Parallel()
	storage := promqltest.LoadedStorage(t, labelFlowSeries)
	engine := promqltest.NewTestEngine(t, false, 5*time.Minute, promqltest.DefaultMaxSamplesPerQuery)
	at := time.Unix(0, 0).Add(9 * time.Minute)
	for _, c := range labelFlowCases {
		// Parenthesised: `and`/`unless` bind tighter than `or`, so a bare
		// `a or b unless …` would test only `b`.
		hits := newFlow(nil).setMatchesOn(mustParse(t, "("+c.lhs+`) unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`))
		if len(hits) != 1 || hits[0].LHS != c.want.String() {
			t.Errorf("%s: got %+v, want one hit with lhs %s", c.name, hits, c.want)
			continue
		}
		if c.want == flowUnknown {
			continue
		}
		q, err := engine.NewInstantQuery(context.Background(), storage, nil, c.lhs, at)
		if err != nil {
			t.Fatalf("%s: %v", c.name, err)
		}
		res := q.Exec(context.Background())
		if res.Err != nil {
			t.Fatalf("%s: %v", c.name, res.Err)
		}
		vec, err := res.Vector()
		if err != nil {
			t.Fatalf("%s: %v", c.name, err)
		}
		if len(vec) == 0 {
			t.Fatalf("%s: the engine returned nothing; the case proves nothing", c.name)
		}
		// The property the clause relies on: EVERY series keeps a tenant of
		// the input (kept), or some series has none (dropped).
		var lacking, foreign int
		for _, smp := range vec {
			switch v := smp.Metric.Get("tenant"); v {
			case "":
				lacking++
			case "t1", "t2":
			default:
				foreign++
			}
		}
		if c.want == flowKept && (lacking > 0 || foreign > 0) {
			t.Errorf("%s: static kept, but %d series lack tenant and %d carry one not of the input: %v", c.name, lacking, foreign, vec)
		}
		if c.want == flowDropped && lacking == 0 {
			t.Errorf("%s: static dropped, but every series the engine returned has tenant: %v", c.name, vec)
		}
		q.Close()
	}
}

func mustParse(t *testing.T, expr string) parser.Expr {
	t.Helper()
	n, err := ruleParser.ParseExpr(expr)
	if err != nil {
		t.Fatalf("%s: %v", expr, err)
	}
	return n
}

func TestLabelFlowOnlyReportsSetOpsOnTheLabel(t *testing.T) {
	t.Parallel()
	for expr, n := range map[string]int{
		`a unless on(tenant) b`:                       1,
		`a and on(tenant, job) b`:                     1,
		`a unless b`:                                  0,
		`a unless on(job) b`:                          0,
		`a * on(tenant) b`:                            0,
		`(a unless on(tenant) b) unless on(tenant) c`: 2,
	} {
		node, err := ruleParser.ParseExpr(expr)
		if err != nil {
			t.Fatal(err)
		}
		if got := len(newFlow(nil).setMatchesOn(node)); got != n {
			t.Errorf("%s: %d hits, want %d", expr, got, n)
		}
	}
}

func TestPromQLLabelFlowCommand(t *testing.T) {
	t.Parallel()
	var stdout, stderr bytes.Buffer
	in := `{"expressions": ["sum without(tenant) (up) unless on(tenant) (user_state_filter{filter=\"maintenance\"} == 1)"], "records": {}}`
	if rc := run([]string{"promql-label-flow", "tenant", "-"}, strings.NewReader(in), &stdout, &stderr); rc != exitOK {
		t.Fatalf("rc %d: %s", rc, stderr.String())
	}
	var got struct {
		Documents [][]exprFlow `json:"documents"`
	}
	if err := json.Unmarshal(stdout.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if len(got.Documents) != 1 || len(got.Documents[0]) != 1 || len(got.Documents[0][0].SetMatches) != 1 ||
		got.Documents[0][0].SetMatches[0].LHS != "dropped" || got.Documents[0][0].SetMatches[0].Op != "unless" ||
		got.Documents[0][0].Result != "dropped" {
		t.Fatalf("got %s", stdout.String())
	}
	// An empty expression list is an answer about no expressions.
	stdout.Reset()
	if rc := run([]string{"promql-label-flow", "tenant", "-"}, strings.NewReader(`{"expressions": []}`), &stdout, &stderr); rc != exitOK ||
		stdout.String() != `{"documents":[[]]}`+"\n" {
		t.Fatalf("empty expressions: rc %d stdout %q", rc, stdout.String())
	}
	// Records with string exprs, string aliases: read as before; a null
	// label value is "" (Prometheus' reading of `labels: {x: ~}`).
	stdout.Reset()
	ok := `{"expressions": ["r"], "records": {"r": [{"expr": "up", "labels": {"tenant": null}}]}, "aliases": ["namespace"]}`
	if rc := run([]string{"promql-label-flow", "tenant", "-"}, strings.NewReader(ok), &stdout, &stderr); rc != exitOK ||
		stdout.String() != `{"documents":[[{"result":"dropped","presence":"never","set_matches":[]}]]}`+"\n" {
		t.Fatalf("records and aliases: rc %d stdout %q stderr %s", rc, stdout.String(), stderr.String())
	}
	// An expression or record the parser refuses is the input refused: the
	// refusal document. An empty <label> or standard input that is not the
	// request object is the caller's error: no document (#3943).
	for _, bad := range []struct {
		label, in string
		refused   bool
	}{
		{"tenant", `{"expressions": ["up +"]}`, true},
		{"tenant", `{"expressions": [], "records": {"r": [{"expr": "up +"}]}}`, true},
		{"", `{"expressions": ["up"]}`, false},
		{"tenant", `["up"]`, false},
		{"tenant", `{"records": {}}`, false},
		// json.Unmarshal reads a null element as "": framing, not an
		// expression the parser refuses.
		{"tenant", `{"expressions": null}`, false},
		{"tenant", `{"expressions": [null]}`, false},
		{"tenant", `{"expressions": ["up", {}]}`, false},
		// the same for a record's "expr" and an alias: null is framing,
		// not an expression the parser refuses or an alias passed unseen
		{"tenant", `{"expressions": ["up"], "records": {"r": [{"expr": null}]}}`, false},
		{"tenant", `{"expressions": ["up"], "records": {"r": [null]}}`, false},
		{"tenant", `{"expressions": ["up"], "aliases": ["namespace", null]}`, false},
		{"tenant", `{"expressions": ["up"], "aliases": null}`, false},
	} {
		stdout.Reset()
		want := ""
		if bad.refused {
			want = refusedOut
		}
		if rc := run([]string{"promql-label-flow", bad.label, "-"}, strings.NewReader(bad.in), &stdout, &stderr); rc != exitCallerErr ||
			stdout.String() != want {
			t.Errorf("label %q, %s: rc %d stdout %q, want rc %d stdout %q", bad.label, bad.in, rc, stdout.String(), exitCallerErr, want)
		}
	}
}

func newFlow(records map[string]string) *flowReader {
	f := &flowReader{label: "tenant", records: map[string][]recordDef{}, visiting: map[visit]bool{},
		aliases: map[string]bool{"namespace": true, "partition_tenant": true}}
	for name, e := range records {
		n, err := ruleParser.ParseExpr(e)
		if err != nil {
			panic(err)
		}
		f.records[name] = append(f.records[name], recordDef{expr: n})
	}
	return f
}

// TestRecordLabelsOverride: a recording rule's own `labels:` set or remove
// the label on every series it writes (CodeRabbit on #3690).
func TestRecordLabelsOverride(t *testing.T) {
	t.Parallel()
	clause := ` unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`
	for _, c := range []struct {
		lbls map[string]string
		want flow
	}{
		{map[string]string{"tenant": ""}, flowDropped},
		// No template: the literal text on every series (#4098 review).
		{map[string]string{"tenant": "t1"}, flowUnknown},
		{map[string]string{"tenant": "{{ $labels.tenant }}"}, flowUnknown},
		{map[string]string{"x": "y"}, flowKept},
	} {
		f := newFlow(nil)
		f.records["r:x"] = []recordDef{{expr: mustParse(t, `max by(tenant) (up)`), labels: c.lbls}}
		hits := f.setMatchesOn(mustParse(t, `r:x`+clause))
		if len(hits) != 1 || hits[0].LHS != c.want.String() {
			t.Errorf("labels %v: got %+v, want %s", c.lbls, hits, c.want)
		}
	}
}

// TestFunctionsThatDropALabel: histogram_quantile and histogram_fraction
// drop `le` (CodeRabbit on #3690); for any other label they follow the vector.
func TestFunctionsThatDropALabel(t *testing.T) {
	t.Parallel()
	e := mustParse(t, `histogram_quantile(0.9, rate(b[5m]))`)
	if got := newFlow(nil).forLabel("le").carries(e); got != flowDropped {
		t.Errorf("le: got %s, want dropped", got)
	}
	if got := newFlow(nil).carries(e); got != flowKept {
		t.Errorf("tenant: got %s, want kept", got)
	}
}

// TestRecordsAreFollowed: a record that aggregated tenant away cannot hide
// it from the clause reading it (review of #3678: the F2 shape moved one
// rule away — and every compiled custom alert reads a record).
func TestRecordsAreFollowed(t *testing.T) {
	t.Parallel()
	recs := map[string]string{
		"job:probe_up:min":    `min by(job) (up)`,
		"tenant:probe_up:min": `min by(tenant) (up)`,
		"a:loop":              `b:loop`,
		"b:loop":              `a:loop`,
		"self:tenant":         `max by(tenant) (up) or on() self:tenant or on() last_over_time(self:tenant[1h])`,
		"self:job":            `max by(job) (up) or on() self:job`,
	}
	clause := ` unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`
	for lhs, want := range map[string]flow{
		`(job:probe_up:min == 0 or up == 0)`: flowDropped,
		`job:probe_up:min == 0`:              flowDropped,
		`tenant:probe_up:min == 0`:           flowKept,
		`up == 0`:                            flowKept,
		// A record reading itself adds no series; its other terms decide. Two
		// that read only each other never have one.
		`self:tenant`:               flowKept,
		`self:job`:                  flowDropped,
		`a:loop`:                    flowKept,
		`{__name__=~"job:.*"} == 0`: flowUnknown,
		// #4098 review: a record outside the given ones is unseen — a
		// regex name can match one, a colon name is one.
		`{__name__=~"nothing_here.*"} == 0`: flowUnknown,
		`tenant:not_given:sum == 0`:         flowUnknown,
		`not_a_record == 0`:                 flowKept,
	} {
		hits := newFlow(recs).setMatchesOn(mustParse(t, lhs+clause))
		if len(hits) != 1 || hits[0].LHS != want.String() {
			t.Errorf("%s: got %+v, want %s", lhs, hits, want)
		}
	}
}

// TestNamespaceMatchTakesOnlyTheServedPairs: `* on(namespace)
// group_left(tenant) <one>` keeps tenant only when <one> is the (tenant,
// namespace) pairs threshold-exporter serves (#5327). The refused shapes each
// let a rule hand a namespace's series to a tenant nobody declared for it.
func TestNamespaceMatchTakesOnlyTheServedPairs(t *testing.T) {
	t.Parallel()
	const pairs = `label_replace(da_tenant_namespace or on() last_over_time(da_tenant_namespace[5m]), "namespace", "$1", "tenant_namespace", "(.+)")`
	const byID = `label_replace(max by(tenant) (last_over_time(tenant_metadata_info[5m])), "namespace", "$1", "tenant", "(.+)")`
	const record = `topk by(namespace) (1, max by(tenant, namespace) (` + pairs + ` or on() ` + byID + `))`
	recs := map[string]string{
		"tenant:namespace_declared:info": record,
		"r:mixed":                        pairs + ` or up`,
		"r:self":                         `topk by(namespace) (1, max by(tenant, namespace) (` + pairs + ` or on() r:self or on() last_over_time(r:self[1h])))`,
		"r:self_mixed":                   pairs + ` or up or on() r:self_mixed`,
		"r:and":                          `(r:and and on(tenant, namespace) ` + pairs + `) or on(namespace) ` + pairs,
		"r:and_mixed":                    `up and on(tenant, namespace) ` + pairs,
		"r:loop":                         `max by(tenant) (up) or label_replace(r:loop, "tenant", "$1", "namespace", "(.*)")`,
	}
	for one, want := range map[string]flow{
		`tenant:namespace_declared:info`:              flowKept,
		`tenant:namespace_declared:info{tenant="t1"}`: flowKept,
		`(` + record + `)`:                            flowKept,
		`group by(tenant, namespace) (` + byID + `)`:  flowKept,
		// The pairs without tenant: nothing to copy.
		`max by(namespace) (` + pairs + `)`: flowDropped,
		`r:mixed`:                           flowUnknown,
		`r:self`:                            flowKept,
		`r:self_mixed`:                      flowUnknown,
		// `and` keeps rows of its left side only.
		`r:and`:       flowKept,
		`r:and_mixed`: flowUnknown,
		// Its own namespace is another question than its tenant.
		`r:loop`:      flowUnknown,
		`r:not_given`: flowUnknown,
		`up`:          flowUnknown,
		// The raw row's own namespace is the exporter's, not the pair's.
		`da_tenant_namespace`: flowUnknown,
		`label_replace(da_tenant_namespace{tenant="t2"}, "namespace", "t1", "", "")`:                                               flowUnknown,
		`label_replace(da_tenant_namespace, "namespace", "$1", "tenant", "(.+)")`:                                                  flowUnknown,
		`label_replace(da_tenant_namespace, "namespace", "$1", "tenant_namespace", "a(.+)")`:                                       flowUnknown,
		`label_replace(up, "namespace", "$1", "tenant_namespace", "(.+)")`:                                                         flowUnknown,
		`label_replace(label_replace(da_tenant_namespace, "tenant", "t2", "", ""), "namespace", "$1", "tenant_namespace", "(.+)")`: flowUnknown,
		`label_replace(` + pairs + `, "tenant", "t2", "", "")`:                                                                     flowUnknown,
		`(` + pairs + ` * on() group_left(x) up)`:                                                                                  flowUnknown,
		`count_values by(namespace) ("tenant", ` + pairs + `)`:                                                                     flowUnknown,
	} {
		e := mustParse(t, `sum by(namespace) (up) * on(namespace) group_left(tenant) `+one)
		if got := newFlow(recs).carries(e); got != want {
			t.Errorf("%s: got %s, want %s", one, got, want)
		}
	}
	// Matched on anything but the namespace the pairs prove nothing, and a
	// record whose `labels:` rewrite the pair is not one.
	if got := newFlow(recs).carries(mustParse(t, `sum by(job) (up) * on(job) group_left(tenant) tenant:namespace_declared:info`)); got != flowUnknown {
		t.Errorf("on(job): got %s, want unknown", got)
	}
	f := newFlow(nil)
	f.records["r:x"] = []recordDef{{expr: mustParse(t, pairs), labels: map[string]string{"namespace": "t1"}}}
	if got := f.carries(mustParse(t, `sum by(namespace) (up) * on(namespace) group_left(tenant) r:x`)); got != flowUnknown {
		t.Errorf("rule label: got %s, want unknown", got)
	}
}

// TestResultIsTheWholeExpressionsVerdict: "result" is carries() of the whole
// expression (#4098: the lint's preserved_labels reads it), for every case
// the engine pins above.
func TestResultIsTheWholeExpressionsVerdict(t *testing.T) {
	t.Parallel()
	exprs := make([]string, 0, len(labelFlowCases))
	for _, c := range labelFlowCases {
		exprs = append(exprs, c.lhs)
	}
	out, err := readPromQLLabelFlow("tenant", &labelFlowRequest{Expressions: exprs, Aliases: []string{"namespace", "partition_tenant"}})
	if err != nil {
		t.Fatal(err)
	}
	var got struct {
		Documents [][]exprFlow `json:"documents"`
	}
	if err := json.Unmarshal(out, &got); err != nil {
		t.Fatal(err)
	}
	for i, c := range labelFlowCases {
		if r := got.Documents[0][i].Result; r != c.want.String() {
			t.Errorf("%s: result %s, want %s", c.name, r, c.want)
		}
	}
}

// generatorRecord is what scripts/tools/_lib_partition_owner.py record_expr
// renders (ADR-110), over the fixture's ts / tablespace: the row reduction,
// topk, the owner kept aside, the undeclared remainder.
const generatorRecord = `max by(tenant) (
  label_replace(
    label_replace(
      ts
      * on(tenant, db_name, tablespace) group_left(partition_tenant)
      topk by(tenant, db_name, tablespace) (1,
        max by(tenant, db_name, tablespace, partition_tenant) (da_partition_owner{tablespace!=""})
      ),
      "partition_owner", "$1", "tenant", "(.*)"),
    "tenant", "$1", "partition_tenant", "(.+)")
  or
  (
    ts
    unless on(tenant, db_name, tablespace)
    max by(tenant, db_name, tablespace, partition_tenant) (da_partition_owner{tablespace!=""})
  )
)`

// TestGeneratorPartitionRecordKeepsTenant: the counter-examples above refuse
// what does not come from a served declaration; what the generator renders
// must still be kept, and the engine must move s1 to t2 and leave s2 with t1.
// tests/rulepacks/test_partition_owner.py runs the rendered records
// themselves through the binary.
func TestGeneratorPartitionRecordKeepsTenant(t *testing.T) {
	t.Parallel()
	if got := newFlow(nil).carries(mustParse(t, generatorRecord)); got != flowKept {
		t.Fatalf("generator record: %s, want kept", got)
	}
	storage := promqltest.LoadedStorage(t, labelFlowSeries)
	engine := promqltest.NewTestEngine(t, false, 5*time.Minute, promqltest.DefaultMaxSamplesPerQuery)
	q, err := engine.NewInstantQuery(context.Background(), storage, nil,
		generatorRecord, time.Unix(0, 0).Add(9*time.Minute))
	if err != nil {
		t.Fatal(err)
	}
	defer q.Close()
	res := q.Exec(context.Background())
	vec, err := res.Vector()
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]float64{}
	for _, smp := range vec {
		got[smp.Metric.Get("tenant")] = smp.F
	}
	if want := map[string]float64{"t1": 7, "t2": 5}; !maps.Equal(got, want) {
		t.Fatalf("engine: %v, want %v", got, want)
	}
}

// scrapeFactSeries: the scrape as label flow is told about it (#4137) — ksm
// from a job that writes no tenant (kube-state-metrics: namespace only),
// `up` per target (tenant on the tenant exporters' job "tex" only), m from
// the tenant exporters.
const scrapeFactSeries = `
load 1m
  ksm{namespace="t1", job="ksm"} 1 1 1 1 1 1 1 1 1 1
  up{job="tex", tenant="t1", instance="i1"} 0 0 0 0 0 0 0 0 0 0
  up{job="ksm", instance="i2"} 0 0 0 0 0 0 0 0 0 0
  m{job="tex", tenant="t1"} 1 1 1 1 1 1 1 1 1 1
`

// TestScrapeFactsMatchTheEngine: what the request's "metrics" and "jobs" say
// about the scrape decides a raw metric's selector (#4137: `up{job="x"}` and
// kube-state-metrics' series were taken to carry tenant), pinned to what
// Prometheus' engine returns on series built to that scrape.
func TestScrapeFactsMatchTheEngine(t *testing.T) {
	t.Parallel()
	storage := promqltest.LoadedStorage(t, scrapeFactSeries)
	engine := promqltest.NewTestEngine(t, false, 5*time.Minute, promqltest.DefaultMaxSamplesPerQuery)
	at := time.Unix(0, 0).Add(9 * time.Minute)
	for _, c := range []struct {
		expr string
		want flow
		// empty: the engine returns nothing (the matcher selects no
		// series of this scrape), so only the static answer is pinned.
		empty bool
	}{
		{`ksm > 0`, flowDropped, false},
		{`label_replace(ksm, "tenant", "$1", "namespace", "(.+)")`, flowKept, false},
		// a record: no series in the storage, the static answer only
		{`r:ksm > 0`, flowDropped, true},
		{`up{job="tex"} == 0`, flowKept, false},
		{`up{job="ksm"} == 0`, flowDropped, false},
		{`up == 0`, flowDropped, false},
		{`up{job=~"tex"} == 0`, flowUnknown, false},
		{`up{job!="ksm"} == 0`, flowUnknown, false},
		{`up{job="tex", job="tex"} == 0`, flowUnknown, false},
		{`huh > 0`, flowUnknown, true},
		{`m > 0`, flowKept, false},
		// A matcher on the label that does not match "" selects only
		// series that carry it, whatever the metric.
		{`up{tenant=~".+"} == 0`, flowKept, false},
		{`up{tenant!=""} == 0`, flowKept, false},
		{`ksm{tenant="t1"}`, flowKept, true},
		// One that matches "" selects series without it too.
		{`up{tenant=~".*"} == 0`, flowDropped, false},
		{`ksm{tenant=""}`, flowDropped, false},
		// …and selects only series without it, whatever the metric (#4137
		// review: it read kept).
		{`m{tenant=""}`, flowDropped, true},
		{`up{job="tex", tenant=""}`, flowDropped, true},
		{`up{tenant=""} == 0`, flowDropped, false},
		// A record's kept is where its value came from: a non-empty matcher
		// on its reference proves presence, not that (#4137 review).
		{`r:podcopy{tenant!=""}`, flowUnknown, false},
		{`r:literal{tenant="db-a"}`, flowUnknown, false},
	} {
		f := newFlow(map[string]string{"r:ksm": `ksm`, "r:podcopy": `label_replace(m, "tenant", "$1", "pod", "(.*)")`})
		f.records["r:literal"] = []recordDef{{expr: mustParse(t, `m`), labels: map[string]string{"tenant": "db-a"}}}
		f.metrics = map[string]string{"ksm": metricWithout, "up": metricByJob, "huh": metricUnknown}
		f.jobs = map[string]bool{"tex": true}
		if got := f.carries(mustParse(t, c.expr)); got != c.want {
			t.Errorf("%s: got %s, want %s", c.expr, got, c.want)
			continue
		}
		if c.want == flowUnknown {
			continue
		}
		q, err := engine.NewInstantQuery(context.Background(), storage, nil, c.expr, at)
		if err != nil {
			t.Fatalf("%s: %v", c.expr, err)
		}
		res := q.Exec(context.Background())
		if res.Err != nil {
			t.Fatalf("%s: %v", c.expr, res.Err)
		}
		vec, err := res.Vector()
		if err != nil {
			t.Fatalf("%s: %v", c.expr, err)
		}
		if (len(vec) == 0) != c.empty {
			t.Fatalf("%s: the engine returned %d series, empty=%v", c.expr, len(vec), c.empty)
		}
		lacking := 0
		for _, smp := range vec {
			if smp.Metric.Get("tenant") == "" {
				lacking++
			}
		}
		if c.want == flowKept && lacking > 0 {
			t.Errorf("%s: static kept, but %d series lack tenant: %v", c.expr, lacking, vec)
		}
		if c.want == flowDropped && lacking == 0 && !c.empty {
			t.Errorf("%s: static dropped, but every series has tenant: %v", c.expr, vec)
		}
		q.Close()
	}
}

// TestScrapeFactsAreTheRequestLabelsOnly: "metrics" speak of the request's
// label; the reader judging an alias (label_replace from namespace) takes a
// raw metric to carry the alias, as kube-state-metrics' series carry
// namespace (#4137).
func TestScrapeFactsAreTheRequestLabelsOnly(t *testing.T) {
	t.Parallel()
	var stdout, stderr bytes.Buffer
	in := `{"expressions": ["ksm", "label_replace(ksm, \"tenant\", \"$1\", \"namespace\", \"(.+)\")", "up{job=\"tex\"}"],
		"aliases": ["namespace"], "metrics": {"ksm": "without", "up": "by-job"}, "jobs": ["tex"]}`
	if rc := run([]string{"promql-label-flow", "tenant", "-"}, strings.NewReader(in), &stdout, &stderr); rc != exitOK {
		t.Fatalf("rc %d: %s", rc, stderr.String())
	}
	want := `{"documents":[[{"result":"dropped","presence":"never","set_matches":[]},{"result":"kept","presence":"maybe","set_matches":[]},{"result":"kept","presence":"maybe","set_matches":[]}]]}` + "\n"
	if stdout.String() != want {
		t.Fatalf("got %s want %s", stdout.String(), want)
	}
	for _, bad := range []string{
		`{"expressions": ["up"], "metrics": {"up": "by_job"}}`,
		`{"expressions": ["up"], "metrics": {"up": null}}`,
		`{"expressions": ["up"], "metrics": ["up"]}`,
		`{"expressions": ["up"], "jobs": "tex"}`,
		`{"expressions": ["up"], "jobs": ["tex", null]}`,
		`{"expressions": ["up"], "jobs": null}`,
		`{"expressions": ["up"], "metrics": null}`,
	} {
		stdout.Reset()
		if rc := run([]string{"promql-label-flow", "tenant", "-"}, strings.NewReader(bad), &stdout, &stderr); rc != exitCallerErr || stdout.Len() != 0 {
			t.Errorf("%s: rc %d stdout %q, want the caller's error", bad, rc, stdout.String())
		}
	}
}

// presenceCases: what `presence` must say about `tenant` (#4447). Every case
// is EVALUATED by the engine: "never" — no series the engine returns has a
// tenant; "maybe" with seen — some series it returns has one (the case is
// not a "never" this reading missed). "maybe" without seen is a reading that
// cannot prove "never" (a label writer), pinned as such.
var presenceCases = []struct {
	name, expr string
	never      bool
	seen       bool
}{
	{"selector", `up`, false, true},
	{"plain sum", `sum(up)`, true, false},
	{"sum by other", `max by(job) (up)`, true, false},
	{"sum without tenant", `sum without(tenant) (up)`, true, false},
	{"sum by tenant", `max by(tenant) (up)`, false, true},
	{"sum without other", `sum without(job) (up)`, false, true},
	{"number", `vector(1) * 0 + 3`, true, false},
	{"topk keeps inputs", `topk(1, up)`, false, true},
	{"topk of a sum", `topk(1, sum by(job) (up))`, true, false},
	// The case #4447 is about: dropped, yet some series carry it.
	{"or vector(0) of a kept side", `up or vector(0)`, false, true},
	{"or of two never", `sum(up) or vector(0)`, true, false},
	{"and keeps the left side", `sum(up) and on() up`, true, false},
	{"unless keeps the left side", `up unless on(job) sum by(job) (c)`, false, true},
	{"on other one-to-one", `up >= on(job) up`, true, false},
	{"ignoring tenant", `up >= ignoring(tenant) up`, true, false},
	{"on tenant one-to-one", `up >= on(tenant, job) up`, false, true},
	{"group_left many side lost it", `sum by(job) (up) * on(job) group_left max by(job) (up)`, true, false},
	{"group_left include from a side without it", `sum by(job) (up) * on(job) group_left(tenant) max by(job) (up)`, true, false},
	{"group_left include from a side with it", `sum by(job) (up) * on(job) group_left(tenant) up`, false, true},
	{"rate", `rate(c[5m])`, false, true},
	{"rate of a sum", `rate(sum by(job) (c)[5m:1m])`, true, false},
	{"histogram_quantile keeps tenant", `histogram_quantile(0.9, sum by(tenant, le) (rate(c[5m])))`, false, false},
	{"absent with a tenant matcher", `absent(nope{tenant="t1"})`, false, true},
	{"absent without one", `absent(nope{job="x"})`, true, false},
	{"selector of an empty tenant", `plain{tenant=""}`, true, false},
	{"selector of an empty tenant, any name", `{__name__=~"up|plain", tenant=""}`, true, false},
	{"a metric that has no tenant is not known to lack it", `plain`, false, false},
	{"count_values into tenant", `count_values("tenant", up)`, false, true},
	{"count_values into another label", `count_values("v", up)`, true, false},
	{"label_replace writes tenant", `label_replace(sum(up), "tenant", "x", "", "")`, false, true},
	{"label_replace writes another", `label_replace(sum(up), "x", "y", "", "")`, true, false},
	{"scalar comparison", `sum(up) == 0`, true, false},
}

func TestPresenceMatchesTheEngine(t *testing.T) {
	t.Parallel()
	// plain: a series without tenant, which `never` must not assume.
	storage := promqltest.LoadedStorage(t, labelFlowSeries+"  plain{job=\"j3\"} 1 1 1 1 1 1 1 1 1 1\n")
	engine := promqltest.NewTestEngine(t, false, 5*time.Minute, promqltest.DefaultMaxSamplesPerQuery)
	at := time.Unix(0, 0).Add(9 * time.Minute)
	for _, c := range presenceCases {
		if got := newFlow(nil).never(mustParse(t, c.expr)); got != c.never {
			t.Errorf("%s: never = %v, want %v", c.name, got, c.never)
			continue
		}
		q, err := engine.NewInstantQuery(context.Background(), storage, nil, c.expr, at)
		if err != nil {
			t.Fatalf("%s: %v", c.name, err)
		}
		res := q.Exec(context.Background())
		if res.Err != nil {
			t.Fatalf("%s: %v", c.name, res.Err)
		}
		vec, err := res.Vector()
		if err != nil {
			t.Fatalf("%s: %v", c.name, err)
		}
		if (c.never || c.seen) && len(vec) == 0 {
			t.Fatalf("%s: the engine returned nothing; the case proves nothing", c.name)
		}
		with := 0
		for _, smp := range vec {
			if smp.Metric.Get("tenant") != "" {
				with++
			}
		}
		if c.never && with > 0 {
			t.Errorf("%s: static never, but %d series carry tenant: %v", c.name, with, vec)
		}
		if c.seen && with == 0 {
			t.Errorf("%s: the case says some series carry tenant, the engine's do not: %v", c.name, vec)
		}
		q.Close()
	}
}

// Records: a record whose every definition yields none (its own `labels:`
// removing the label counts) is never; one whose labels write a value, or a
// cycle, is maybe. A raw metric the request says is "without" is never.
func TestPresenceFollowsRecordsAndScrapeFacts(t *testing.T) {
	t.Parallel()
	f := newFlow(nil)
	f.records = map[string][]recordDef{
		"r:sum":     {{expr: mustParse(t, `sum(up)`)}},
		"r:kept":    {{expr: mustParse(t, `up`)}},
		"r:removed": {{expr: mustParse(t, `up`), labels: map[string]string{"tenant": ""}}},
		"r:written": {{expr: mustParse(t, `sum(up)`), labels: map[string]string{"tenant": "x"}}},
		"r:mixed":   {{expr: mustParse(t, `sum(up)`)}, {expr: mustParse(t, `up`)}},
		"r:loop":    {{expr: mustParse(t, `r:loop * 1`)}},
	}
	f.metrics = map[string]string{"gauge_without": metricWithout, "gauge_unknown": metricUnknown}
	for expr, want := range map[string]bool{
		`r:sum`: true, `r:kept`: false, `r:removed`: true, `r:written`: false, `r:mixed`: false,
		`r:missing`: false, `gauge_without`: true, `gauge_unknown`: false,
		// The selector's own matcher first: it selects only series with it.
		`gauge_without{tenant!=""}`: false, `gauge_unnamed{tenant=""}`: true, `gauge_unnamed`: false,
		`{__name__=~"gauge_.*"}`: false, `r:loop`: false, `sum(r:loop)`: true,
	} {
		if got := f.never(mustParse(t, expr)); got != want {
			t.Errorf("%s: never = %v, want %v", expr, got, want)
		}
	}
}
