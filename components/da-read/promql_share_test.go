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

// What each tenant's chart was installed as: one name begins another.
var shareInstalls = map[string]string{"shop-1": "pg", "shop-2": "pg-1", "shop-3": "db"}

func shareOne(t *testing.T, expr, value string) shareAnswer {
	t.Helper()
	req, _ := json.Marshal(shareRequest{Label: "namespace", Enrolled: enrolledMetric, Install: "install",
		Expressions: []shareExpr{{Expr: expr, Value: value, Name: shareInstalls[value]}}})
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
	`(max_over_time(sum(x{N})[10m:1m]) or on() vector(0)) < 50`,
	`label_replace(x{N}, "c", "$1", "namespace", "(.+)") > 50`,
	`label_replace(sum by (job) (x{N}), "c", "$1", "job", "(.+)") > 50`,
	`sum(x{N}) - on() group_right() y{N} > 50`,
	`max by (job) (x{N}) * on() max by (namespace) (y{N}) > 50`,
	`time() - timestamp(x{N}) >= 0`,
	// the name the chart was installed as
	`x{N,pod=~"$IN-[0-9]+"} > 50`,
	`x{N,pod="$IN-0"} > 50`,
	`x{N,app="$IN"} > 50`,
	`x{N,disk=~"data-$IN-([1-9][0-9]*|0)$"} > 50`,
	`x{N,disk="data-$IN-0",pod=~"$IN-.",app=~"$IN"} > 50`,
	`sum by (pod) (x{N,pod=~"$IN-([0-9]+)$"}) / max by (pod) (y{N,pod=~"$IN-([0-9]+)$"}) > 0.5`,
	`max(rate(c_total{N,pod=~"$IN-[0-9]+"}[5m] offset 1m)) > 0.5`,
	`-x{N,pod=~"$IN-[0-9]"} offset 2m < -50`,
	`time() - timestamp((x{N,pod=~"$IN-[0-9]+"})) >= 0`,
	`time() - timestamp(x{N,pod=~"$IN-[0-9]+"} > 50) >= 0`,
	`(count(x{N,pod=~"$IN-[0-9]+"} > 50) or on() vector(0)) < 1`,
	`x{N} > 50 unless on(pod) y{N,pod=~"$IN-\\d"} > 20`,
}

func forTenant(expr, tenant string) string {
	return strings.NewReplacer("{N}", `{namespace="`+tenant+`"}`, "{N,", `{namespace="`+tenant+`",`, "$NS", tenant, "$IN", shareInstalls[tenant]).Replace(expr)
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
		{`x{N,pod=~"$IN-[0-9]+"} > 50`, "on (namespace, install)", "on (namespace)"},
		{`x{N,pod=~"$IN-[0-9]+"} > 50`, "(.+?)", "(.+)-1|(.+?)"},
		{`x{N,pod=~"$IN-[0-9]+"} > 50`, `"install", "", "", ""`, `"pod", "", "", ""`},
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
		`(max by (namespace) (x{namespace="a"}) or vector(0)) == 0`:                                          "one side of `or` has `namespace`",
		`max by (namespace) (x{namespace="a"}) unless max(y{namespace="a"})`:                                 "one side of `unless`",
		`max by (namespace) (x{namespace="a"}) + max(y{namespace="a"}) > 1`:                                  "one side of `+`",
		`sum(x{namespace="a"}) > on(namespace) y{namespace="a"}`:                                             "one side of `>`",
		`sum by (namespace) (x{namespace="a"} or on() vector(1))`:                                            "only some of the series",
		`count_values(("namespace"), x{namespace="a"}) > 1`:                                                  "writes `namespace`",
		`label_replace(x{namespace="a"}, ("namespace"), "b", "", "")`:                                        "writes `namespace`",
		`label_replace(sum(x{namespace="a"}), "c", "$1", "namespace", "(.+)") unless on(c) y{namespace="a"}`: "`label_replace()` reads `namespace`",
		`label_join(sum(x{namespace="a"}), "c", "-", "job", "namespace") > 1`:                                "`label_join()` reads `namespace`",
		`count_over_time((count(x{namespace="a"}) or vector(0))[1h:1m]) < 30`:                                "`vector(0)` inside a subquery",
		`max_over_time((max_over_time(x{namespace="a"}[5m:1m]) or on() vector(7))[1h:1m]) > 30`:              "`vector(7)` inside a subquery",
		`scalar(sum(x{namespace="a"}))`:                                                                      "is one number",
		`time() > bool 5`:                                                                                    "is one number",
		`absent(x{namespace="a"})`:                                                                           "which tenant is missing",
		`absent_over_time(x{namespace="a"}[5m])`:                                                             "which tenant is missing",
		`x{namespace="a"} > scalar(sum(y{namespace="a"}))`:                                                   "drops the tenant",
		`topk(scalar(y{namespace="a"}), x{namespace="a"})`:                                                   "drops the tenant",
		`x{namespace="a"} and on() hour() > 8`:                                                               "without labels",
		`x{namespace="a"} > on() vector(3)`:                                                                  "without labels",
		`vector(1)`:                                                                                          "without labels",
		`x{namespace="a"} or vector(time())`:                                                                 "without labels",
		`sum without (namespace) (x{namespace="a"})`:                                                         "drops the tenant",
		`count_values("namespace", x{namespace="a"})`:                                                        "writes `namespace`",
		`x{namespace="a"} / ignoring(namespace) y{namespace="a"}`:                                            "ignores `namespace`",
		`x{namespace="a"} * on(pod) group_left(namespace) y`:                                                 "copies `namespace`",
		`label_replace(x{namespace="a"}, "namespace", "b", "", "")`:                                          "writes `namespace`",
		`label_join(x{namespace="a"}, "namespace", "", "pod")`:                                               "writes `namespace`",
		`x{namespace="b"} > 1`:                                                                               "is not a condition",
		`x{namespace!="a"} > 1`:                                                                              "is not a condition",
		`x{namespace=~"a|b"} > 1`:                                                                            "is not a condition",
		`x{namespace="a"} > 1 or y{namespace="b"} > 1`:                                                       "is not a condition",
		`x{namespace="a",namespace!~"b"} > 1`:                                                                "is not a condition",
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
		`{"label":"n","enrolled":"m","expressions":[{"expr":"x","value":"a","name":"b"}]}`,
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
	shareRounds      = 25
	shareRandomExprs = 5000
	shareStep        = int64(60_000)
	shareEnd         = int64(1_790_000_000_000)
	shareSpan        = 10 * shareStep // what is evaluated
	shareBefore      = 25 * shareStep // what the ranges reach back into
)

// shareDiffers says how *shared* differs from *tmpl*'s own expression per
// tenant, or "", and how many samples the latter yielded.
func shareDiffers(t *testing.T, tmpl, shared string) (string, int) {
	t.Helper()
	engine := shareEngine()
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

func shareEngine() *promql.Engine {
	return promql.NewEngine(promql.EngineOpts{MaxSamples: 1e6, Timeout: time.Minute,
		LookbackDelta: 5 * time.Minute, Parser: parser.NewParser(parser.Options{}),
		NoStepSubqueryIntervalFn: func(int64) int64 { return shareStep }})
}

// shareRandom writes expressions out of every form the rewrite decides on,
// whether or not it should take them.
type shareRandom struct{ *rand.Rand }

func (r shareRandom) of(options ...string) string { return options[r.Intn(len(options))] }

func (r shareRandom) names() string {
	return r.of("", "namespace", "job", "pod", "c", "namespace, job", "job, pod", "namespace, pod", "c, job")
}

func (r shareRandom) vector(depth int) string {
	if depth == 0 {
		return r.of(`x{N}`, `y{N}`, `x{N,job="a"}`, `rate(c_total{N}[5m])`, `avg_over_time(y{N}[5m])`,
			`x{N,pod=~"$IN-[0-9]+"}`, `y{N,app="$IN"}`, `rate(c_total{N,pod=~"$IN-.*"}[5m])`, `timestamp(y{N,pod=~"$IN-[0-9]"})`)
	}
	sub := func() string { return r.vector(r.Intn(depth)) }
	switch r.Intn(7) {
	case 0, 1:
		return fmt.Sprintf("%s %s (%s) (%s)", r.of("sum", "max", "min", "count"), r.of("by", "by", "without"), r.names(), sub())
	case 2:
		return fmt.Sprintf(`label_replace(%s, "%s", "$1", "%s", "(.+)")`, sub(), r.of("c", "job"), r.of("namespace", "job", "pod", "c"))
	case 3:
		return fmt.Sprintf(`label_join(%s, "%s", "-", "%s", "%s")`, sub(), r.of("c", "job"), r.of("namespace", "job"), r.of("pod", "c"))
	case 4:
		return fmt.Sprintf("(%s %s %s)", sub(), r.of("> 50", "< 50", "> bool 50", "== 0", "* 2", "+ count(x{N}) * 0"), "")
	case 5:
		return fmt.Sprintf("(%s %s %s)", sub(), r.of("or", "or on()", "or on(job)"), r.of("vector(0)", "vector(60)", sub()))
	default:
		side := ""
		op := r.of("and", "or", "unless", "+", "-", ">")
		if len(op) == 1 {
			side = r.of("", "", " group_left()", " group_right()", " group_left(job)")
		}
		on := r.of("", "on", "on", "ignoring")
		if on != "" {
			on += "(" + r.names() + ")"
		} else {
			side = ""
		}
		return fmt.Sprintf("(%s %s %s%s %s)", sub(), op, on, side, sub())
	}
}

// The forms nobody thought of: whatever the rewrite takes of random
// expressions yields what the tenants' own do.
func TestShareOfRandomExpressions(t *testing.T) {
	t.Parallel()
	engine := shareEngine()
	defer func() { _ = engine.Close() }()
	parse := parser.NewParser(parser.Options{})
	tenants := []string{"shop-1", "shop-2", "shop-3"}
	taken, named, fired, failed := 0, 0, 0, 0
	for seed := range int64(shareRandomExprs) {
		r := shareRandom{rand.New(rand.NewSource(seed))}
		tmpl := r.vector(1 + r.Intn(3))
		if _, err := parse.ParseExpr(forTenant(tmpl, "shop-1")); err != nil {
			continue
		}
		a := shareOne(t, forTenant(tmpl, "shop-1"), "shop-1")
		if a.Conflict != nil {
			continue
		}
		if b := shareOne(t, forTenant(tmpl, "shop-2"), "shop-2"); b.Expr == nil || *b.Expr != *a.Expr {
			continue // shop-2's name cannot be read back: the two are not one rule
		}
		taken++
		if strings.Contains(*a.Expr, `"install"`) {
			named++
		}
	rounds:
		for round := range int64(6) {
			db := randomSeries(rand.New(rand.NewSource(seed*100+round)), tenants, tenants[:2])
			want := map[string]float64{}
			for i, tenant := range tenants {
				own, err := tryEvaluate(engine, db, forTenant(tmpl, tenant), tenant)
				if err != nil {
					continue rounds // the original fails on this data
				}
				for k, v := range own {
					if i < 2 { // shop-3 is not enrolled
						want[k] = v
					}
				}
			}
			fired += len(want)
			got, err := tryEvaluate(engine, db, "("+*a.Expr+") * on (namespace) group_left () "+enrolledMetric, "")
			if err != nil && strings.Contains(err.Error(), "many-to-many matching not allowed") {
				// ADR-112, its known limits: one tenant's duplicates, which
				// its own rule has nothing to match against, fail the whole.
				failed++
				continue
			}
			if err != nil || len(got) != len(want) {
				t.Errorf("seed %d: %s\n%s\n%d samples, want %d (%v)", seed, tmpl, *a.Expr, len(got), len(want), err)
				break
			}
			for k, v := range want {
				if g, ok := got[k]; !ok || !sameSample(g, v) {
					t.Errorf("seed %d: %s\n%s\n%s is %v (there: %v), want %v", seed, tmpl, *a.Expr, k, g, ok, v)
					break rounds
				}
			}
		}
	}
	t.Logf("%d of %d taken, %d of them with a name, %d samples, %d rounds failed by duplicates", taken, shareRandomExprs, named, fired, failed)
	if taken < shareRandomExprs/5 || named < shareRandomExprs/10 || fired == 0 || failed > shareRandomExprs/100 {
		t.Errorf("%d of %d taken, %d samples, %d rounds failed by duplicates: too little compared", taken, shareRandomExprs, fired, failed)
	}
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
	out, err := tryEvaluate(engine, db, query, tenant)
	if err != nil {
		t.Fatalf("%s: %v", query, err)
	}
	return out
}

func tryEvaluate(engine *promql.Engine, db shareDB, query, tenant string) (map[string]float64, error) {
	q, err := engine.NewRangeQuery(context.Background(), db, nil, query,
		time.UnixMilli(shareEnd-shareSpan), time.UnixMilli(shareEnd), time.Duration(shareStep)*time.Millisecond)
	if err != nil {
		return nil, err
	}
	defer q.Close()
	m, err := q.Exec(context.Background()).Matrix()
	if err != nil {
		return nil, err
	}
	out := map[string]float64{}
	for _, s := range m {
		b := labels.NewBuilder(s.Metric).Del(model.MetricNameLabel)
		if tenant != "" {
			b.Set("namespace", tenant)
		}
		for _, p := range s.Floats {
			k := fmt.Sprintf("%s@%d", b.Labels(), p.T)
			if _, twice := out[k]; twice { // the rule manager refuses these
				return nil, fmt.Errorf("two samples of %s", k)
			}
			out[k] = p.F
		}
	}
	return out, nil
}

// randomSeries: the same pods for each tenant, some missing, gauges around the corpus'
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
			samples = append(samples, shareSample{ts - 7000, v}) // scraped between two evaluations
		}
		db = append(db, storage.NewListSeries(labels.FromStrings(kv...), samples))
	}
	for _, tenant := range tenants {
		if r.Intn(6) == 0 {
			continue
		}
		for _, pod := range []string{"pg-0", "pg-1", "pg-1-0", "db-0"} {
			app := pod[:strings.LastIndex(pod, "-")]
			for _, m := range []string{"x", "y", "c_total", "d_total"} {
				if r.Intn(8) != 0 {
					add(strings.HasSuffix(m, "_total"), 1, model.MetricNameLabel, m, "namespace", tenant, "pod", pod, "job", "a", "node", "n-"+pod, "app", app, "disk", "data-"+pod)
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
		db = append(db, storage.NewListSeries(labels.FromStrings(model.MetricNameLabel, enrolledMetric, "namespace", tenant, "install", shareInstalls[tenant]), samples))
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

// The name is taken out only where it can be read back, and then it is gone
// from the expression.
func TestShareTakesTheInstallsNameOut(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		m, name string
		ok      bool
	}{
		{`pod=~"pg-[0-9]+"`, "pg", true},
		{`pod=~"pg-([1-9][0-9]*)$-wal"`, "pg", true}, // matches nothing, before and after
		{`pod=~"pg-1-[0-9]+"`, "pg-1", true},
		{`pod=~"pg-1-[0-9]+.*"`, "pg-1", false}, // pg-1-0 is pg's too
		{`pod=~"pg-db-[0-9]+.*"`, "pg-db", true},
		{`pod=~"pg-db-.*"`, "pg-db", false},
		{`pod=~"pg-db(?i)-D.*"`, "pg-db", false},
		{`pod=~"pg-d-(?i:D).*"`, "pg-d", false},
		{`pod=~"pg-d-D.*"`, "pg-d", true},
		{`pod=~"pg"`, "pg", true},
		{`pod=~"pg-d-?D?[a-z].*"`, "pg-d", false},
		{`pod=~"data-pg-0"`, "pg", true},
		{`pod=~"data.pg-0"`, "pg", false}, // not one text before the name
		{`pod=~"data\\.pg-0"`, "pg", true},
		{`pod=~"pg-0|x"`, "pg", false},
		{`pod=~"pg|x"`, "pg", false},
		{`pod=~"(pg|x)-0"`, "pg", false},
		{`pod=~"pg+"`, "pg", false},
		{`pod=~"pg{2}"`, "pg", false},
		{`pod=~"[pg]-0"`, "pg", false},
		{`pod=~"(?i)pg-0"`, "pg", false},
		{`pod=~"my-(?i)pg-0"`, "pg", false},
		{`pod=~"(?U)my-pg(-[0-9]+)+"`, "pg", false},
		{`pod=~"\\Qmy-pg-0"`, "pg", false},
		{`pod=~"w0{2}"`, "2", false},
		{`pod=~"pgbouncer-0"`, "pg", false},
		{`pod=~"pgbouncer-pg-0"`, "pg", true},
		{`pod!~"pg-.*"`, "pg", false},
		{`pod!="pg-0"`, "pg", false},
		{`pod="pg.0"`, "pg", true},
		{`__name__="pg"`, "pg", false},
		{`pod="x"`, "pg", false},
	} {
		sel, err := parser.NewParser(parser.Options{}).ParseExpr(`{job="a",` + c.m + "}")
		if err != nil {
			t.Fatal(err)
		}
		got, ok := takeName(sel.(*parser.VectorSelector).LabelMatchers[1], c.name)
		if ok != c.ok {
			t.Errorf("%s as %s: taken %v (%+v)", c.m, c.name, ok, got)
		}
	}
	for _, expr := range []string{
		// A subquery reads back to when nothing was enrolled.
		`max_over_time(x{namespace="shop-1",pod=~"pg-[0-9]+"}[10m:1m]) > 1`,
		// Two metrics of another app's pod have the same labels without their names.
		`rate({__name__=~"c_total|d_total",namespace="shop-1",pod=~"pg-[0-9]+"}[5m]) > 1`,
		`timestamp({__name__!="x",namespace="shop-1",pod=~"pg-[0-9]+"}) > 1`,
	} {
		a := shareOne(t, expr, "shop-1")
		if a.Conflict != nil || !strings.Contains(*a.Expr, `"pg-[0-9]+"`) || strings.Contains(*a.Expr, "install") {
			t.Errorf("%+v", a)
		}
	}
}
