package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"math"
	"math/rand"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/common/model"
	"github.com/prometheus/prometheus/model/histogram"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/promql"
	"github.com/prometheus/prometheus/promql/parser"
	"github.com/prometheus/prometheus/storage"
	"github.com/prometheus/prometheus/tsdb/chunkenc"
	"github.com/prometheus/prometheus/tsdb/chunks"
	"github.com/prometheus/prometheus/util/annotations"
)

const enrolledMetric = "migrated:tenant_namespace:info"

func shareOne(t *testing.T, expr, value string) shareAnswer {
	t.Helper()
	req, _ := json.Marshal(shareRequest{Label: "namespace", Enrolled: enrolledMetric,
		Expressions: []shareExpr{{Expr: expr, Value: value}}})
	var stdout, stderr bytes.Buffer
	if rc := run([]string{"promql-share", "-"}, bytes.NewReader(req), &stdout, &stderr); rc != exitOK {
		t.Fatalf("rc %d: %s", rc, stderr.String())
	}
	var doc struct {
		Documents [][]shareAnswer `json:"documents"`
	}
	if err := json.Unmarshal(stdout.Bytes(), &doc); err != nil {
		t.Fatal(err)
	}
	return doc.Documents[0][0]
}

// shareCorpus: `{N}` is the tenant's condition and `{N,` the same before
// others. Every form of grouping, matching and function the rewrite takes.
var shareCorpus = []string{
	`x{N} > 50`,
	`max(x{N}) > 50`,
	`sum by (pod) (x{N}) / max by (pod) (y{N,job="a"}) * 100 > 80`,
	`sum(rate(c_total{N}[5m])) / sum(rate(d_total{N}[5m])) > 0.5`,
	`sum by (pod) (rate(c_total{N}[5m])) / on(pod) sum by (pod) (rate(d_total{N}[5m])) > 0.5`,
	`x{N} * on(pod) group_left(node) max by (pod, node) (y{N}) > 50`,
	`max by (node) (y{N}) * on(node) group_right() x{N} > 50`,
	`x{N} / ignoring(job) y{N,job="a"} > 1`,
	`x{N} > 50 unless on(pod) y{N} > 50`,
	`x{N} > 50 and on(job) (max by (job) (y{N}) > 20)`,
	`x{N} > 50 and on() (sum(y{N}) > 100)`,
	`x{N} > 90 or y{N} > 90`,
	`(count(x{N}) or on() vector(0)) == 0`,
	`(count(x{N}) or vector(0)) < 2`,
	`(sum by (job) (x{N}) or on(job) vector(7)) > 5`,
	`count(count by (pod) (x{N} > 20)) > 1`,
	`topk(1, x{N}) > 50`,
	`bottomk by (job) (1, x{N}) < 50`,
	`quantile(0.9, x{N}) > 50`,
	`stddev(x{N}) > 10`,
	`avg without (pod) (x{N}) > 50`,
	`count_values("v", x{N} > bool 50) > 1`,
	`max_over_time(sum(x{N})[10m:1m]) > 100`,
	`avg_over_time(x{N}[5m] offset 2m) > 50`,
	`histogram_quantile(0.9, sum by (le) (rate(h_bucket{N}[5m]))) > 1`,
	`label_replace(max by (namespace, job) (x{N}), "cluster", "$1", "job", "(.+)") > 50`,
	`label_join(x{N}, "both", "/", "job", "pod") > 50`,
	`time() - max(x{N}) > 100`,
	`-x{N} < -50`,
	`clamp_max(x{N}, 60) >= 60`,
	`x{N} == bool 50`,
	`x{namespace=~"$NS"} > 50`,
	`changes(x{N}[10m]) > 2`,
	`max by (namespace) (x{N}) > 50 and max by (namespace) (y{N}) > 20`,
	`max by (namespace) (x{N}) > 50 and on() (sum(y{N}) > 100)`,
	`max(x{N} or on() vector(7)) > 50`,
	`sum(x{N}) - on() group_right() y{N} > 50`,
	`max by (job) (x{N}) * on() max by (namespace) (y{N}) > 50`,
}

func forTenant(expr, tenant string) string {
	return strings.NewReplacer("{N}", `{namespace="`+tenant+`"}`, "{N,", `{namespace="`+tenant+`",`, "$NS", tenant).Replace(expr)
}

// The rewrite against Prometheus' own engine: over random data, what the
// shared expression yields for each enrolled tenant is what the tenant's own
// expression yields, sample for sample, and nothing else.
func TestShareYieldsWhatEachTenantsRuleYields(t *testing.T) {
	t.Parallel()
	for _, tmpl := range shareCorpus {
		t.Run(tmpl, func(t *testing.T) {
			t.Parallel()
			a := shareOne(t, forTenant(tmpl, "shop-1"), "shop-1")
			if a.Conflict != nil {
				t.Fatalf("conflict: %s", *a.Conflict)
			}
			if other := shareOne(t, forTenant(tmpl, "shop-2"), "shop-2"); *other.Expr != *a.Expr {
				t.Fatalf("two tenants' copies differ:\n%s\n%s", *a.Expr, *other.Expr)
			}
			if a.Unlimited != nil {
				t.Errorf("unlimited: %v", a.Unlimited)
			}
			why, fired := shareDiffers(t, tmpl, *a.Expr)
			if why != "" {
				t.Errorf("%s\n%s", *a.Expr, why)
			}
			if fired == 0 {
				t.Error("nothing ever fired: this row proves nothing")
			}
		})
	}
}

// The comparison sees a rewrite that is wrong: each of these is the shared
// expression with one part of the rewrite left out.
func TestShareComparisonSeesAWrongRewrite(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ tmpl, from, to string }{
		{`max(x{N}) > 50`, "by (namespace)", "by ()"},
		{`topk(1, x{N}) > 50`, "by (namespace)", ""},
		{`x{N} > 50 and on(job) (max by (job) (y{N}) > 20)`, "on (job, namespace)", "on (job)"},
		{`(count(x{N}) or on() vector(0)) == 0`, "(0 * max by (namespace) (" + enrolledMetric + "))", "vector(0)"},
		{`sum by (pod) (x{N}) / max by (pod) (y{N,job="a"}) * 100 > 80`, "> 80", "> 81"},
	} {
		good := *shareOne(t, forTenant(c.tmpl, "shop-1"), "shop-1").Expr
		bad := strings.Replace(good, c.from, c.to, 1)
		if bad == good {
			t.Fatalf("%q is not in %s", c.from, good)
		}
		if why, _ := shareDiffers(t, c.tmpl, bad); why == "" {
			t.Errorf("not seen: %s", bad)
		}
	}
}

func TestShareRefusesWhatLosesTheTenant(t *testing.T) {
	t.Parallel()
	for expr, want := range map[string]string{
		`(max by (namespace) (x{namespace="a"}) or vector(0)) == 0`:          "one side of `or` has `namespace`",
		`max by (namespace) (x{namespace="a"}) unless max(y{namespace="a"})`: "one side of `unless`",
		`max by (namespace) (x{namespace="a"}) + max(y{namespace="a"}) > 1`:  "one side of `+`",
		`sum(x{namespace="a"}) > on(namespace) y{namespace="a"}`:             "one side of `>`",
		`sum by (namespace) (x{namespace="a"} or on() vector(1))`:            "only some of the series",
		`count_values(("namespace"), x{namespace="a"}) > 1`:                  "writes `namespace`",
		`label_replace(x{namespace="a"}, ("namespace"), "b", "", "")`:        "writes `namespace`",
		`scalar(sum(x{namespace="a"}))`:                                      "is one number",
		`time() > bool 5`:                                                    "is one number",
		`absent(x{namespace="a"})`:                                           "which tenant is missing",
		`absent_over_time(x{namespace="a"}[5m])`:                             "which tenant is missing",
		`x{namespace="a"} > scalar(sum(y{namespace="a"}))`:                   "drops the tenant",
		`topk(scalar(y{namespace="a"}), x{namespace="a"})`:                   "drops the tenant",
		`x{namespace="a"} and on() hour() > 8`:                               "without labels",
		`x{namespace="a"} > on() vector(3)`:                                  "without labels",
		`vector(1)`:                                                          "without labels",
		`x{namespace="a"} or vector(time())`:                                 "without labels",
		`sum without (namespace) (x{namespace="a"})`:                         "drops the tenant",
		`count_values("namespace", x{namespace="a"})`:                        "writes `namespace`",
		`x{namespace="a"} / ignoring(namespace) y{namespace="a"}`:            "ignores `namespace`",
		`x{namespace="a"} * on(pod) group_left(namespace) y`:                 "copies `namespace`",
		`label_replace(x{namespace="a"}, "namespace", "b", "", "")`:          "writes `namespace`",
		`label_join(x{namespace="a"}, "namespace", "", "pod")`:               "writes `namespace`",
		`x{namespace="b"} > 1`:                                               "is not a condition",
		`x{namespace!="a"} > 1`:                                              "is not a condition",
		`x{namespace=~"a|b"} > 1`:                                            "is not a condition",
		`x{namespace="a"} > 1 or y{namespace="b"} > 1`:                       "is not a condition",
		`x{namespace="a",namespace!~"b"} > 1`:                                "is not a condition",
	} {
		a := shareOne(t, expr, "a")
		if a.Conflict == nil {
			t.Errorf("%s: shared as %s", expr, *a.Expr)
		} else if !strings.Contains(*a.Conflict, want) {
			t.Errorf("%s: %q does not say %q", expr, *a.Conflict, want)
		}
	}
}

func TestShareSaysWhichMetricsHadNoCondition(t *testing.T) {
	t.Parallel()
	a := shareOne(t, `max by (pod) (x) / max by (pod) (y{namespace="a"}) + max by (pod) (x) > 1`, "a")
	if got := strings.Join(a.Unlimited, ","); got != "x" {
		t.Errorf("unlimited %q", got)
	}
	if strings.Count(*a.Expr, `{namespace!=""}`) != 3 {
		t.Errorf("not every selector asks for a tenant: %s", *a.Expr)
	}
}

func TestShareReadsTheThreshold(t *testing.T) {
	t.Parallel()
	for expr, want := range map[string][3]string{
		`x{namespace="a"} > 80`:                     {`x{namespace!=""}`, ">", "80"},
		`(max(x{namespace="a"}) <= (-0.5))`:         {`max by (namespace) (x{namespace!=""})`, "<=", "-0.5"},
		`x{namespace="a"} >= 1e6`:                   {`x{namespace!=""}`, ">=", "1000000"},
		`x{namespace="a"} == 0`:                     {},
		`x{namespace="a"} > bool 1`:                 {},
		`80 < x{namespace="a"}`:                     {},
		`x{namespace="a"} > 60 * 2`:                 {},
		`x{namespace="a"} > Inf`:                    {},
		`x{namespace="a"} > y{namespace="a"}`:       {},
		`x{namespace="a"} > 1 and y{namespace="a"}`: {},
	} {
		a := shareOne(t, expr, "a")
		if a.Conflict != nil {
			t.Fatalf("%s: %s", expr, *a.Conflict)
		}
		if got := [3]string{a.Left, a.Op, a.Number}; got != want {
			t.Errorf("%s: %q, want %q", expr, got, want)
		}
	}
}

func TestShareRequestFraming(t *testing.T) {
	t.Parallel()
	for _, in := range []string{
		`[]`, `{}`, `{"label":"n","enrolled":"m"}`, `{"label":"n","enrolled":"m","expressions":[{"expr":"x"}]}`,
		`{"label":"","enrolled":"m","expressions":[]}`, `{"label":"n","enrolled":"m","expressions":[],"more":1}`,
		`{"label":"n","enrolled":"m","expressions":[]} {}`, `{"label":"n","enrolled":"m","expressions":[]}}`,
		`{"label":"n","enrolled":"m","expressions":[]}]`,
	} {
		var stdout, stderr bytes.Buffer
		if rc := run([]string{"promql-share", "-"}, strings.NewReader(in), &stdout, &stderr); rc != exitCallerErr || stdout.Len() != 0 {
			t.Errorf("%s: rc %d, stdout %q", in, rc, stdout.String())
		}
	}
	var stdout, stderr bytes.Buffer
	in := `{"label":"n","enrolled":"m","expressions":[{"expr":"sum(","value":"a"}]}`
	if rc := run([]string{"promql-share", "-"}, strings.NewReader(in), &stdout, &stderr); rc != exitCallerErr || !strings.Contains(stdout.String(), answerRefused) {
		t.Errorf("an expression the parser refuses: rc %d, stdout %q", rc, stdout.String())
	}
}

// ---- the engine and its data ----

const (
	shareRounds = 25
	shareStep   = int64(60_000)
	shareEnd    = int64(1_790_000_000_000)
	shareSpan   = 10 * shareStep // what is evaluated
	shareBefore = 25 * shareStep // what the ranges reach back into
)

// shareDiffers says how *shared* differs from *tmpl*'s own expression per
// tenant, or "", and how many samples the latter yielded.
func shareDiffers(t *testing.T, tmpl, shared string) (string, int) {
	t.Helper()
	engine := promql.NewEngine(promql.EngineOpts{MaxSamples: 1e6, Timeout: time.Minute,
		LookbackDelta: 5 * time.Minute, Parser: parser.NewParser(parser.Options{}),
		NoStepSubqueryIntervalFn: func(int64) int64 { return shareStep }})
	defer func() { _ = engine.Close() }()
	fired := 0
	for round := range shareRounds {
		// shop-3 is not enrolled: its data must not show.
		db := randomSeries(rand.New(rand.NewSource(int64(round))), []string{"shop-1", "shop-2", "shop-3"}, []string{"shop-1", "shop-2"})
		want := map[string]float64{}
		for _, tenant := range []string{"shop-1", "shop-2"} {
			for k, v := range evaluate(t, engine, db, forTenant(tmpl, tenant), tenant) {
				want[k] = v
			}
		}
		fired += len(want)
		got := evaluate(t, engine, db, "("+shared+") * on (namespace) group_left () "+enrolledMetric, "")
		for k, v := range want {
			if g, ok := got[k]; !ok || !sameSample(g, v) {
				return fmt.Sprintf("round %d: %s is %v (there: %v), want %v", round, k, g, ok, v), fired
			}
		}
		for k := range got {
			if _, ok := want[k]; !ok {
				return fmt.Sprintf("round %d: %s fires for no tenant's own rule", round, k), fired
			}
		}
	}
	return "", fired
}

func sameSample(a, b float64) bool {
	if math.IsNaN(a) || math.IsNaN(b) || math.IsInf(a, 0) || math.IsInf(b, 0) {
		return a == b || math.IsNaN(a) && math.IsNaN(b)
	}
	return math.Abs(a-b) <= 1e-9*math.Max(1, math.Abs(b))
}

// evaluate is *query*'s samples, "<labels>@<time>" → value; with *tenant*
// each series carries it, as the alert's own label does.
func evaluate(t *testing.T, engine *promql.Engine, db shareDB, query, tenant string) map[string]float64 {
	t.Helper()
	q, err := engine.NewRangeQuery(context.Background(), db, nil, query,
		time.UnixMilli(shareEnd-shareSpan), time.UnixMilli(shareEnd), time.Duration(shareStep)*time.Millisecond)
	if err != nil {
		t.Fatalf("%s: %v", query, err)
	}
	defer q.Close()
	m, err := q.Exec(context.Background()).Matrix()
	if err != nil {
		t.Fatalf("%s: %v", query, err)
	}
	out := map[string]float64{}
	for _, s := range m {
		b := labels.NewBuilder(s.Metric).Del(model.MetricNameLabel)
		if tenant != "" {
			b.Set("namespace", tenant)
		}
		for _, p := range s.Floats {
			out[fmt.Sprintf("%s@%d", b.Labels(), p.T)] = p.F
		}
	}
	return out
}

// randomSeries: two pods per tenant, some missing, gauges around the corpus'
// numbers, and sometimes a tenant with no data at all.
func randomSeries(r *rand.Rand, tenants, enrolled []string) shareDB {
	var db shareDB
	add := func(counter bool, slope float64, kv ...string) {
		var samples []chunks.Sample
		v := float64(r.Intn(100))
		for ts := shareEnd - shareSpan - shareBefore; ts <= shareEnd; ts += shareStep {
			switch {
			case counter:
				v += slope * float64(r.Intn(60))
			case r.Intn(4) == 0:
				v = float64(r.Intn(100))
			}
			samples = append(samples, shareSample{ts, v})
		}
		db = append(db, storage.NewListSeries(labels.FromStrings(kv...), samples))
	}
	for _, tenant := range tenants {
		if r.Intn(6) == 0 {
			continue
		}
		for _, pod := range []string{"p-0", "p-1"} {
			for _, m := range []string{"x", "y", "c_total", "d_total"} {
				if r.Intn(8) != 0 {
					add(strings.HasSuffix(m, "_total"), 1, model.MetricNameLabel, m, "namespace", tenant, "pod", pod, "job", "a", "node", "n-"+pod)
				}
			}
			for i, le := range []string{"0.5", "1", "2", "+Inf"} {
				add(true, float64(i+1), model.MetricNameLabel, "h_bucket", "namespace", tenant, "pod", pod, "le", le)
			}
		}
	}
	for _, tenant := range enrolled {
		var samples []chunks.Sample
		for ts := shareEnd - shareSpan - shareBefore; ts <= shareEnd; ts += shareStep {
			samples = append(samples, shareSample{ts, 1})
		}
		db = append(db, storage.NewListSeries(labels.FromStrings(model.MetricNameLabel, enrolledMetric, "namespace", tenant), samples))
	}
	return db
}

type shareSample struct {
	t int64
	v float64
}

func (s shareSample) ST() int64                     { return 0 }
func (s shareSample) T() int64                      { return s.t }
func (s shareSample) F() float64                    { return s.v }
func (s shareSample) H() *histogram.Histogram       { return nil }
func (s shareSample) FH() *histogram.FloatHistogram { return nil }
func (s shareSample) Type() chunkenc.ValueType      { return chunkenc.ValFloat }
func (s shareSample) Copy() chunks.Sample           { return s }

// shareDB is a storage of fixed series.
type shareDB []storage.Series

func (db shareDB) Querier(int64, int64) (storage.Querier, error) { return db, nil }
func (shareDB) Close() error                                     { return nil }
func (shareDB) LabelValues(context.Context, string, *storage.LabelHints, ...*labels.Matcher) ([]string, annotations.Annotations, error) {
	return nil, nil, nil
}

func (shareDB) LabelNames(context.Context, *storage.LabelHints, ...*labels.Matcher) ([]string, annotations.Annotations, error) {
	return nil, nil, nil
}

func (db shareDB) Select(_ context.Context, _ bool, _ *storage.SelectHints, ms ...*labels.Matcher) storage.SeriesSet {
	found := &shareSet{}
next:
	for _, s := range db {
		for _, m := range ms {
			if !m.Matches(s.Labels().Get(m.Name)) {
				continue next
			}
		}
		found.series = append(found.series, s)
	}
	return found
}

type shareSet struct {
	series []storage.Series
	at     int
}

func (s *shareSet) Next() bool                        { s.at++; return s.at <= len(s.series) }
func (s *shareSet) At() storage.Series                { return s.series[s.at-1] }
func (s *shareSet) Err() error                        { return nil }
func (s *shareSet) Warnings() annotations.Annotations { return nil }
