package metricdecl

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// writeTree writes files (path → Go source) below a new directory.
func writeTree(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for p, src := range files {
		full := filepath.Join(dir, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, []byte(src), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

// want is one family's expected reading: labels, or dynamic.
type want struct {
	labels  []string
	dynamic bool
}

func check(t *testing.T, got map[string]Metric, wants map[string]want) {
	t.Helper()
	for name, w := range wants {
		m, ok := got[name]
		if !ok {
			t.Errorf("%s: not read", name)
			continue
		}
		if m.Dynamic != w.dynamic {
			t.Errorf("%s: Dynamic = %v, want %v", name, m.Dynamic, w.dynamic)
		}
		if w.dynamic {
			if m.Labels != nil {
				t.Errorf("%s: Dynamic but Labels = %v (must be nil, never read as no label)", name, m.Labels)
			}
			continue
		}
		if !slices.Equal(m.Labels, w.labels) {
			t.Errorf("%s: Labels = %v, want %v", name, m.Labels, w.labels)
		}
	}
	for name := range got {
		if _, ok := wants[name]; !ok {
			t.Errorf("%s: read, but not expected", name)
		}
	}
}

func TestClientGolang(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"a.go": `package a

import "github.com/prometheus/client_golang/prometheus"

var labels = []string{"tenant"}

var (
	plain   = prometheus.NewCounter(prometheus.CounterOpts{Name: "plain_total"})
	vec     = prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "vec"}, []string{"tenant", "reason"})
	varVec  = prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "var_vec"}, labels)
	constL  = prometheus.NewGauge(prometheus.GaugeOpts{Name: "const_labels", ConstLabels: prometheus.Labels{"tenant": "x"}})
	desc    = prometheus.NewDesc("desc", "", []string{"b", "a"}, nil)
	descVar = prometheus.NewDesc("desc_var", "", labels, nil)
	descCL  = prometheus.NewDesc("desc_const", "", nil, prometheus.Labels{"tenant": "x"})
	nsEmpty = prometheus.NewGauge(prometheus.GaugeOpts{Namespace: "", Name: "ns_empty"})
	hist    = prometheus.NewHistogram(prometheus.HistogramOpts{Name: "hist_seconds"})
)
`,
		"a_test.go":         "package a\n\nvar _ = prometheus.NewDesc(\"in_test\", \"\", nil, nil)\n",
		"cmd/b.go":          "package b\n\nvar _ = prometheus.NewDesc(\"in_cmd\", \"\", nil, nil)\n",
		"testdata/c.go":     "package c\n\nvar _ = prometheus.NewDesc(\"in_testdata\", \"\", nil, nil)\n",
		"internal/d/d.go":   "package d\n\nvar _ = prometheus.NewDesc(\"nested\", \"\", []string{\"tenant\"}, nil)\n",
		".hidden/e/e.go":    "package e\n\nvar _ = prometheus.NewDesc(\"hidden\", \"\", nil, nil)\n",
		"other/notprom.go":  "package other\n\nvar _ = otherpkg.NewDesc(\"not_prometheus\", \"\", nil, nil)\n",
		"other/emptyvec.go": "package other\n\nvar _ = prometheus.NewCounterVec(prometheus.CounterOpts{Name: \"vec_no_labels_arg\"})\n",
	})
	got, err := ClientGolang(dir, "cmd")
	if err != nil {
		t.Fatal(err)
	}
	check(t, got, map[string]want{
		"plain_total":       {labels: []string{}},
		"vec":               {labels: []string{"reason", "tenant"}},
		"var_vec":           {dynamic: true},
		"const_labels":      {dynamic: true},
		"desc":              {labels: []string{"a", "b"}},
		"desc_var":          {dynamic: true},
		"desc_const":        {dynamic: true},
		"nested":            {labels: []string{"tenant"}},
		"vec_no_labels_arg": {dynamic: true},
		"ns_empty":          {labels: []string{}},
		"hist_seconds":      {labels: []string{}},
	})
	if got["hist_seconds"].Type != "histogram" || got["vec"].Type != "gauge" || got["desc"].Type != "" {
		t.Errorf("types: hist_seconds %q, vec %q, desc %q", got["hist_seconds"].Type, got["vec"].Type, got["desc"].Type)
	}
	if !HasSeriesOf(got["hist_seconds"], "hist_seconds_bucket") || HasSeriesOf(got["vec"], "vec_count") {
		t.Error("HasSeriesOf: a histogram's _bucket is its series; a gauge's _count is not")
	}
}

// The package is found by its import path, not by the name "prometheus": an
// alias wraps a Registerer as well (a family declared in another file under
// the usual name is then Dynamic too), and an aliased constructor is read; a
// dot import calls it by no name, so every family is Dynamic.
func TestClientGolang_AnAliasedImportIsTheSamePackage(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		files map[string]string
		want  map[string]want
	}{
		"aliased wrapper": {map[string]string{
			"gauge.go":    "package a\n\nvar g = prometheus.NewGauge(prometheus.GaugeOpts{Name: \"g\"})\n",
			"register.go": "package a\n\nimport p \"github.com/prometheus/client_golang/prometheus\"\n\nfunc init() {\n\tp.WrapRegistererWith(p.Labels{\"tenant\": \"x\"}, reg).MustRegister(g)\n}\n",
		}, map[string]want{"g": {dynamic: true}}},
		"aliased constructor": {map[string]string{
			"a.go": "package a\n\nimport p \"github.com/prometheus/client_golang/prometheus\"\n\nvar v = p.NewGaugeVec(p.GaugeOpts{Name: \"v\"}, []string{\"tenant\"})\n",
		}, map[string]want{"v": {labels: []string{"tenant"}}}},
		"dot import": {map[string]string{
			"gauge.go": "package a\n\nvar g = prometheus.NewGauge(prometheus.GaugeOpts{Name: \"g\"})\n",
			"dot.go":   "package a\n\nimport . \"github.com/prometheus/client_golang/prometheus\"\n\nvar r = WrapRegistererWith(nil, nil)\n",
		}, map[string]want{"g": {dynamic: true}}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			got, err := ClientGolang(writeTree(t, tc.files))
			if err != nil {
				t.Fatal(err)
			}
			check(t, got, tc.want)
		})
	}
}

// A Registerer wrapped with labels adds them to every family registered
// through it, which no declaration shows: every family is Dynamic.
func TestClientGolang_AWrappedRegistererMakesEveryFamilyDynamic(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"a.go": `package a

var g = prometheus.NewGauge(prometheus.GaugeOpts{Name: "g"})

func init() {
	prometheus.WrapRegistererWith(prometheus.Labels{"tenant": t}, reg).MustRegister(g)
}
`,
	})
	got, err := ClientGolang(dir)
	if err != nil {
		t.Fatal(err)
	}
	check(t, got, map[string]want{"g": {dynamic: true}})
}

// #4533: the reading is taken as the complete list of families served ("not
// listed" = "not served"), so a call whose served name cannot be read off a
// string literal is an error naming where it is, never a silent skip.
func TestClientGolang_RefusesANameItCannotRead(t *testing.T) {
	t.Parallel()
	const imp = "package a\n\nimport (\n\t\"fmt\"\n\n\t\"github.com/prometheus/client_golang/prometheus\"\n)\n\nvar _ = fmt.Sprint\n\n"
	for name, src := range map[string]string{
		"const name":       imp + "const n = \"x_total\"\n\nvar _ = prometheus.NewCounter(prometheus.CounterOpts{Name: n})\n",
		"desc const name":  imp + "const n = \"x\"\n\nvar _ = prometheus.NewDesc(n, \"\", nil, nil)\n",
		"Sprintf":          imp + "var _ = prometheus.NewDesc(fmt.Sprintf(\"%s_x\", \"a\"), \"\", nil, nil)\n",
		"concatenation":    imp + "var _ = prometheus.NewGauge(prometheus.GaugeOpts{Name: \"a_\" + \"x\"})\n",
		"helper parameter": imp + "func mk(n string) *prometheus.Desc { return prometheus.NewDesc(n, \"\", nil, nil) }\n",
		"Opts variable":    imp + "var o = prometheus.GaugeOpts{Name: \"x\"}\n\nvar _ = prometheus.NewGauge(o)\n",
		"Namespace set":    imp + "var _ = prometheus.NewGauge(prometheus.GaugeOpts{Namespace: \"ns\", Name: \"x\"})\n",
		"Subsystem set":    imp + "var _ = prometheus.NewGauge(prometheus.GaugeOpts{Subsystem: \"s\", Name: \"x\"})\n",
		"no Name":          imp + "var _ = prometheus.NewGauge(prometheus.GaugeOpts{Help: \"h\"})\n",
		"prefix wrapper":   imp + "func r(reg prometheus.Registerer) prometheus.Registerer { return prometheus.WrapRegistererWithPrefix(\"p_\", reg) }\n",
		"promauto":         "package a\n\nimport \"github.com/prometheus/client_golang/prometheus/promauto\"\n\nvar _ = promauto.NewGauge\n",
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			got, err := ClientGolang(writeTree(t, map[string]string{"a.go": src}))
			if err == nil {
				t.Fatalf("read %v with no error: a name it cannot read must fail the reading", got)
			}
			if !strings.Contains(err.Error(), "a.go:") {
				t.Errorf("err = %v, want it to name where the call is", err)
			}
		})
	}
}

func TestClientGolang_RefusesADuplicate(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"a.go": "package a\n\nvar _ = prometheus.NewDesc(\"twice\", \"\", nil, nil)\n",
		"b.go": "package a\n\nvar _ = prometheus.NewDesc(\"twice\", \"\", nil, nil)\n",
	})
	if _, err := ClientGolang(dir); err == nil || !strings.Contains(err.Error(), "twice declared twice") {
		t.Fatalf("err = %v, want the duplicate named", err)
	}
}

func TestExposition(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"m.go": `package m

func write() {
	fmt.Fprintf(w, "# TYPE x_up gauge\n")
	fmt.Fprintf(w, "x_up 1\n")
	fmt.Fprintf(w, "# TYPE x_writes_total counter\n")
	fmt.Fprintf(w, "x_writes_total{result=%q} %d\n", r, n)
	fmt.Fprintf(w, "x_writes_total{result=\"ok\",tenant=%q} %d\n", r, n)
	fmt.Fprintf(w, "# TYPE x_hist histogram\n")
	fmt.Fprintf(w, "x_hist_bucket{le=%q} %d\nx_hist_sum %f\nx_hist_count %d\n", le, s, c)
	fmt.Fprintf(w, "# TYPE x_open gauge\n")
	fmt.Fprintf(w, "x_open{tenant=")
	fmt.Fprintf(w, "# TYPE x_odd gauge\n")
	fmt.Fprintf(w, "x_odd{tenant=%d} 1\n", v)
	fmt.Fprintf(w, "# TYPE x_gauge gauge\n")
	fmt.Fprintf(w, "x_gauge 1\nx_gauge_count{tenant=%q} 1\n", t) // a gauge writes no _count: not its series
	fmt.Fprintf(w, "# TYPE x_unwritten gauge\n")
	_ = fmt.Errorf("%s is empty", p) // an error message, not a series
}
`,
		"m_test.go": "package m\n\nvar _ = \"# TYPE in_test gauge\\n\"\n",
	})
	got, err := Exposition(dir)
	if err != nil {
		t.Fatal(err)
	}
	check(t, got, map[string]want{
		"x_up":           {labels: []string{}},
		"x_writes_total": {labels: []string{"result", "tenant"}},
		"x_hist":         {labels: []string{"le"}},
		"x_open":         {dynamic: true},
		"x_odd":          {dynamic: true},
		"x_gauge":        {labels: []string{}},
		"x_unwritten":    {dynamic: true}, // a TYPE line and no series line: assembled elsewhere
	})
	if got["x_hist"].Type != "histogram" {
		t.Errorf("x_hist: Type = %q, want histogram", got["x_hist"].Type)
	}
	if got["x_writes_total"].Type != "counter" {
		t.Errorf("x_writes_total: Type = %q, want counter", got["x_writes_total"].Type)
	}
}

// A family whose series line is not written whole in one literal — the name
// glued to a verb, or the name alone with the rest assembled at run time —
// is Dynamic: its labels are not in the source.
func TestExposition_ASeriesAssembledAtRunTimeIsDynamic(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"m.go": `package m

func write() {
	fmt.Fprintf(w, "# TYPE x_glued gauge\n")
	fmt.Fprintf(w, "x_glued%s %d\n", block, v)
	fmt.Fprintf(w, "# TYPE x_built gauge\n")
	b.WriteString("x_built")
	b.WriteString("{tenant=\"" + t + "\"} 1\n")
	fmt.Fprintf(w, "# TYPE x_block_glued gauge\n")
	fmt.Fprintf(w, "x_block_glued{a=%q}%s %d\n", a, more, v)
}
`,
	})
	got, err := Exposition(dir)
	if err != nil {
		t.Fatal(err)
	}
	check(t, got, map[string]want{
		"x_glued":       {dynamic: true},
		"x_built":       {dynamic: true},
		"x_block_glued": {dynamic: true},
	})
}

// A series whose name the source does not spell — a verb, or a label block
// glued at run time to a name held elsewhere — could belong to any family,
// so every family of the tree is Dynamic.
func TestExposition_ANameItCannotTellMakesEveryFamilyDynamic(t *testing.T) {
	t.Parallel()
	for name, line := range map[string]string{
		"verb name":           `fmt.Fprintf(w, "%s{tenant=%q} %d\n", n, t, v)`,
		"verb plain":          `fmt.Fprintf(w, "%s %d\n", n, v)`,
		"verb value as %s":    `fmt.Fprintf(w, "%s{tenant=%q} %s\n", n, t, fmtFloat(v))`,
		"verb name and block": `fmt.Fprintf(w, "%s%s %d\n", n, block, v)`,
		"verb with suffix":    `fmt.Fprintf(w, "%s_count{tenant=%q} %d\n", n, t, v)`,
		"bare block":          `io.WriteString(w, name+"{tenant=\""+t+"\"} 1\n")`,
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := writeTree(t, map[string]string{
				"m.go": "package m\n\nfunc write() {\n\tfmt.Fprintf(w, \"# TYPE x_up gauge\\n\")\n\tfmt.Fprintf(w, \"x_up 1\\n\")\n\t" + line + "\n}\n",
			})
			got, err := Exposition(dir)
			if err != nil {
				t.Fatal(err)
			}
			check(t, got, map[string]want{"x_up": {dynamic: true}})
		})
	}
}

// The guard holds per Go package: a package writing series with a verb for
// the name makes its own families Dynamic, not another package's.
func TestExposition_AnUnnamedSeriesTaintsItsOwnPackageOnly(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"a/m.go": "package a\n\nfunc write() {\n\tfmt.Fprintf(w, \"# TYPE a_up gauge\\n\")\n\tfmt.Fprintf(w, \"a_up 1\\n\")\n}\n",
		"b/m.go": "package b\n\nfunc write() {\n\tfmt.Fprintf(w, \"# TYPE b_up gauge\\n\")\n\tfmt.Fprintf(w, \"b_up 1\\n\")\n\tfmt.Fprintf(w, \"%s%s{%s=%q} %s\\n\", p, n, l, k, v)\n}\n",
	})
	got, err := Exposition(dir)
	if err != nil {
		t.Fatal(err)
	}
	check(t, got, map[string]want{"a_up": {labels: []string{}}, "b_up": {dynamic: true}})
}
