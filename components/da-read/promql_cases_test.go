package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/storage"
	"github.com/prometheus/prometheus/tsdb/chunks"
)

// casesFor is the answer of `promql-cases` for one expression.
func casesFor(t *testing.T, expr string, synth bool, series ...map[string]string) casesAnswer {
	t.Helper()
	in, err := json.Marshal(map[string]any{"label": "namespace", "synth": synth, "series": series,
		"expressions": []map[string]string{{"expr": expr, "value": "shop-1"}}})
	if err != nil {
		t.Fatal(err)
	}
	var stdout, stderr bytes.Buffer
	if rc := run([]string{"promql-cases", "-"}, bytes.NewReader(in), &stdout, &stderr); rc != exitOK {
		t.Fatalf("%s: rc %d: %s", expr, rc, stderr.String())
	}
	var out struct{ Documents [][]casesAnswer }
	if err := json.Unmarshal(stdout.Bytes(), &out); err != nil {
		t.Fatal(err)
	}
	return out.Documents[0][0]
}

// yields is how many series *expr* returns on the last minute of a case.
func yields(t *testing.T, expr string, c caseOut) int {
	t.Helper()
	engine := shareEngine()
	defer func() { _ = engine.Close() }()
	var db shareDB
	for _, s := range c.Series {
		var samples []chunks.Sample
		for m, ts := 0, shareEnd-shareSpan-shareBefore; ts <= shareEnd; m, ts = m+1, ts+shareStep {
			v := s.V
			switch s.Kind {
			case "slope":
				v = s.V * float64(m)
			case "clock":
				v = float64(ts)/1000 - s.V
			case "stuck":
				v = float64(shareEnd)/1000 - s.V
			case "toggle":
				v = float64(int(float64(m)/math.Max(1, math.Floor(s.W/math.Max(1, s.V)))) % 2)
				if s.V == 0 {
					v = 0
				}
			}
			samples = append(samples, shareSample{ts, v})
		}
		db = append(db, storage.NewListSeries(labels.FromMap(s.Labels), samples))
	}
	out, err := tryEvaluate(engine, db, expr, "")
	if err != nil {
		t.Logf("%s: %v", expr, err)
		return -1
	}
	n := 0
	for k := range out {
		if strings.HasSuffix(k, fmt.Sprintf("@%d", shareEnd)) {
			n++
		}
	}
	return n
}

// Judged by Prometheus' engine: some data fires, for each side of an `or`
// alone, some data is there and does not, and no data breaks a match.
func TestCasesFireAndStayQuiet(t *testing.T) {
	t.Parallel()
	for _, expr := range []string{
		`max by (job) (x{namespace="shop-1"}) > 80`,
		`80 < sum by (job) (x{namespace="shop-1"})`,
		`min(x{namespace="shop-1"}) <= 2`,
		`avg by (pod) (x{namespace="shop-1"}) * 100 > 90`,
		`x{namespace="shop-1"} / on (pod) y{namespace="shop-1"} > 0.9`,
		`x{namespace="shop-1"} - y{namespace="shop-1"} > 5`,
		`count(x{namespace="shop-1"} == 0) > 2`,
		`rate(c_total{namespace="shop-1"}[5m]) > 0.5`,
		`changes(x{namespace="shop-1"}[5m]) > 1`,
		`time() - max(x{namespace="shop-1"}) > 600`,
		`min by (job) (x{namespace="shop-1"} - time()) / 86400 < 7`,
		`time() - x{namespace="shop-1"} > 3600 and changes(x{namespace="shop-1"}[30m]) == 0`,
		`absent(x{namespace="shop-1"})`,
		`(count(x{namespace="shop-1"}) or on() vector(0)) == 0`,
		`x{namespace="shop-1"} > 5 and on (pod) y{namespace="shop-1"} == 1`,
		`x{namespace="shop-1"} > 5 unless on (pod) y{namespace="shop-1"} == 1`,
		`x{namespace="shop-1"} > 5 or y{namespace="shop-1"} > 7 or absent(z{namespace="shop-1"})`,
		`(x{namespace="shop-1"} > 5) or (max by (job) (y{namespace="shop-1"}) > 7) or (z{namespace="shop-1"} / 1024 > 1)`,
		`{__name__=~"x|y_.+",namespace="shop-1"} > 3`,
		`histogram_quantile(0.9, sum by (le) (rate(h_bucket{namespace="shop-1"}[5m]))) > 2`,
		`x{namespace="shop-1",pod=~"pg-([1-9][0-9]*)$"} > 1`,
	} {
		a := casesFor(t, expr, true)
		branches, quiet, silent := map[string]bool{}, 0, 0
		for _, c := range a.Cases {
			switch n := yields(t, expr, c); {
			case n < 0:
				t.Errorf("%s: the data of a case breaks it: %v", expr, c.Series)
			case c.Want == "fire" && n > 0:
				branches[c.Branch] = true
			case c.Want == "quiet" && n == 0 && len(c.Series) > 0:
				quiet++
			case c.Want == "quiet" && n == 0:
				silent++
			}
		}
		for _, b := range a.Branches {
			if !branches[b.ID] {
				t.Errorf("%s: nothing fires %q (%s) alone", expr, b.ID, b.Expr)
			}
		}
		if quiet == 0 {
			t.Errorf("%s: no data keeps it quiet (%d without data)", expr, silent)
		}
		if len(a.Synth) == 0 {
			t.Errorf("%s: made-up series are not named", expr)
		}
	}
}

// One made-up series cannot tell max() from sum(): a group gets two, except
// where a second one would be a second match.
func TestCasesMakeUpTwoSeriesAGroup(t *testing.T) {
	t.Parallel()
	for expr, want := range map[string]int{
		`max by (job) (x{namespace="shop-1"}) > 1`:                      2,
		`x{namespace="shop-1"} > 1`:                                     2,
		`x{namespace="shop-1"} / on (job) y{namespace="shop-1"} > 1`:    2, // one of each
		`max by (job, pod) (x{namespace="shop-1",pod=~"pg-[0-9]"}) > 1`: 2,
	} {
		if got := casesFor(t, expr, true).Synth; len(got) != want {
			t.Errorf("%s: made up %v, want %d", expr, got, want)
		}
	}
	a := casesFor(t, `max(x{namespace="shop-1"}) > 1`, true)
	if yields(t, `sum(x{namespace="shop-1"}) > 1 != max(x{namespace="shop-1"})`, a.Cases[0]) != 1 {
		t.Errorf("max() and sum() agree on %v", a.Cases[0].Series)
	}
}

func TestCasesUseTheSeriesThereAre(t *testing.T) {
	t.Parallel()
	mine := map[string]string{"__name__": "x", "namespace": "shop-1", "pod": "a", "zone": "z1"}
	other := map[string]string{"__name__": "y", "namespace": "shop-2", "pod": "b"}
	a := casesFor(t, `x{namespace="shop-1"} > 1`, true, mine, other)
	if len(a.Synth) != 0 || a.Cases[0].Series[0].Labels["zone"] != "z1" {
		t.Errorf("not the listed series: %+v", a)
	}
	// without leave to make one up, what is missing is named
	a = casesFor(t, `y{namespace="shop-1"} > 1`, false, mine, other)
	if len(a.NoData) != 1 || len(a.Synth) != 0 {
		t.Errorf("no data: %+v", a)
	}
}

func TestCasesRequestFraming(t *testing.T) {
	t.Parallel()
	for in, refused := range map[string]bool{
		`[]`: false, `{}`: false, `{"label":"n"}`: false, `{"label":"","expressions":[]}`: false,
		`{"label":"n","expressions":[{"expr":"sum(","value":"a"}]}`: true,
	} {
		var stdout, stderr bytes.Buffer
		rc := run([]string{"promql-cases", "-"}, strings.NewReader(in), &stdout, &stderr)
		if rc != exitCallerErr || strings.Contains(stdout.String(), answerRefused) != refused {
			t.Errorf("%s: rc %d, stdout %q", in, rc, stdout.String())
		}
	}
}

// One sample of x per pod, for the tests below.
func pods(n int) (out []map[string]string) {
	for i := range n {
		out = append(out, map[string]string{"__name__": "x", "namespace": "shop-1", "pod": fmt.Sprint("db-", i)})
	}
	return out
}

func TestCasesOfAThresholdNothingPasses(t *testing.T) {
	t.Parallel()
	a := casesFor(t, `x{namespace="shop-1"} > (1/0)`, true, pods(2)...)
	for _, c := range a.Cases {
		if c.Want == "fire" {
			t.Errorf("a case to fire: %+v", c)
		}
	}
	if len(a.Why) == 0 {
		t.Error("nothing says why no data makes it fire")
	}
}

// Without synth, count() is tried on the series there are or not at all.
func TestCasesMakeUpNoSeriesUnlessAsked(t *testing.T) {
	t.Parallel()
	expr := `count(x{namespace="shop-1"}) > 2`
	for _, c := range casesFor(t, expr, false, pods(1)...).Cases {
		if len(c.Extra) > 0 || len(c.Series) > 1 {
			t.Errorf("made up: %+v", c)
		}
	}
	if a := casesFor(t, expr, false, pods(4)...); !slices.ContainsFunc(a.Cases, func(c caseOut) bool {
		return c.Want == "fire" && yields(t, expr, c) > 0
	}) {
		t.Error("four series there are do not make it fire")
	}
}

func TestCasesWindowAddsUp(t *testing.T) {
	t.Parallel()
	for expr, want := range map[string]float64{
		`x`:                        5,
		`rate(x[10m])`:             10,
		`max_over_time(x[50m:1m])`: 55,
		`max_over_time(max_over_time(x[50m:1m])[50m:1m])`:                               105,
		`max_over_time(rate(x[10m] offset 20m)[1h:1m] offset 30m) > 1`:                  120,
		`max_over_time(x[1h:1m]) > 0 and max_over_time(rate(y[5m] offset -5m)[30m:1m])`: 65,
	} {
		if got := casesFor(t, expr, true).Window; got != want {
			t.Errorf("%s: window %v, want %v", expr, got, want)
		}
	}
}

// Each level asks some() and none() of the same sides several times.
func TestCasesOfADeepExpression(t *testing.T) {
	t.Parallel()
	expr := `x{namespace="shop-1"} > 1`
	for i := range 40 {
		op := []string{"and", "or"}[i%2]
		expr = fmt.Sprintf(`(%s) %s x{namespace="shop-1"} > %d`, expr, op, i+2)
	}
	began := time.Now()
	if a := casesFor(t, expr, true, pods(1)...); len(a.Cases) == 0 {
		t.Error("no cases")
	}
	if took := time.Since(began); took > 20*time.Second {
		t.Errorf("it took %s", took)
	}
}

func TestCasesNameEachSideWhole(t *testing.T) {
	t.Parallel()
	for expr, want := range map[string][]string{
		`a > 5 and b`:               {`a > 5 and b`},
		`a > 5 or b > 5 and c < 1`:  {`a > 5`, `b > 5 and c < 1`},
		`(a > 5 or b > 5) unless c`: {`(a > 5) unless c`, `(b > 5) unless c`},
	} {
		got := []string{}
		for _, b := range casesFor(t, expr, true).Branches {
			got = append(got, b.Expr)
		}
		if !slices.Equal(got, want) {
			t.Errorf("%s: %q, want %q", expr, got, want)
		}
	}
}
