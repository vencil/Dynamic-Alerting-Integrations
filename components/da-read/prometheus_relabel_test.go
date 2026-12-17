package main

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"

	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/model/relabel"
)

func labelsOf(kv ...string) labels.Labels { return labels.FromStrings(kv...) }

// relabelProbe is the target every case below is run on.
var relabelProbe = map[string]string{
	"__address__":                    "10.0.0.1:9104",
	"__meta_kubernetes_namespace":    "db-probe",
	"__meta_kubernetes_pod_name":     "probe-pod",
	"__meta_kubernetes_service_name": "probe-svc",
}

const relabelBase = `scrape_configs:
  - job_name: tenant-exporters
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_namespace]
        action: keep
        regex: db-.+
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
`

func runRelabelCase(t *testing.T, cfg string) relabelResult {
	t.Helper()
	req, err := json.Marshal(relabelRequest{Config: cfg, Target: relabelProbe,
		Metric: "probe_metric", Labels: []string{"namespace", "pod", "job"}})
	if err != nil {
		t.Fatal(err)
	}
	var out, errOut bytes.Buffer
	if rc := run([]string{"prometheus-relabel", "-"}, bytes.NewReader(req), &out, &errOut); rc != exitOK {
		t.Fatalf("rc %d: %s", rc, errOut.String())
	}
	var got struct {
		Documents [][]relabelResult `json:"documents"`
	}
	if err := json.Unmarshal(out.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if len(got.Documents) != 1 || len(got.Documents[0]) != 1 {
		t.Fatalf("want one job: %s", out.String())
	}
	return got.Documents[0][0]
}

// TestRelabelRunsPrometheusOwnSemantics holds the cases the Python model
// got wrong (#4883), and those an outsider's labels decide: each is decided
// by running the relabelling. undecided is the labels an outsider can make
// come out otherwise.
func TestRelabelRunsPrometheusOwnSemantics(t *testing.T) {
	const mrc = "    metric_relabel_configs:\n"
	cases := []struct {
		name, tail         string
		pod, ns, undecided string
	}{
		{"the base copies both", "", "probe-pod", "db-probe", ""},
		{"a templated target_label spelling pod",
			"      - source_labels: [__meta_kubernetes_service_name]\n" +
				"        regex: '(x*).*'\n        target_label: 'p${1}od'\n", "", "db-probe", ""},
		{"a labelmap whose group cannot be pod",
			mrc + "      - action: labelmap\n        regex: 'foo_(bar)'\n", "probe-pod", "db-probe", ""},
		{"a labelmap of any exported name",
			mrc + "      - action: labelmap\n        regex: 'foo_(.+)'\n", "probe-pod", "db-probe", "job,namespace,pod"},
		{"a labelmap of Service labels under a prefix",
			"      - action: labelmap\n        regex: __meta_kubernetes_service_label_app_(.+)\n",
			"probe-pod", "db-probe", "job,namespace,pod"},
		{"a labelmap whose replacement cannot spell them",
			mrc + "      - action: labelmap\n        regex: foo_(.+)\n        replacement: copied_$1\n",
			"probe-pod", "db-probe", ""},
		{"namespace dropped from the samples",
			mrc + "      - action: labeldrop\n        regex: namespace\n", "probe-pod", "", ""},
		// CodeRabbit on #4920: a name the probe is given first is dropped
		// before the step that maps it; another reaches it.
		{"a labelmap after a labeldrop of one of its prefixes",
			mrc + "      - action: labeldrop\n        regex: 'foo_.+'\n" +
				"      - action: labelmap\n        regex: '(foo|bar)_(.+)'\n        replacement: '$2'\n",
			"probe-pod", "db-probe", "job,namespace,pod"},
		// CodeRabbit on #4920: a chain of labelmaps through a name only an
		// earlier step writes.
		{"labelmaps chained through a dropped intermediate name",
			mrc + "      - action: labeldrop\n        regex: 'tmp_.+'\n" +
				"      - action: labelmap\n        regex: 'foo_(.+)'\n        replacement: 'tmp_$1'\n" +
				"      - action: labelmap\n        regex: 'tmp_(.+)'\n",
			"probe-pod", "db-probe", "job,namespace,pod"},
		{"a replace from an exported label",
			mrc + "      - source_labels: [kubernetes_namespace]\n        regex: '(.+)'\n        target_label: namespace\n",
			"probe-pod", "db-probe", "namespace"},
		{"a replace from an exported label the target's copy then overwrites",
			"      - source_labels: [__meta_kubernetes_pod_label_ns]\n        target_label: namespace\n" +
				"      - source_labels: [__meta_kubernetes_namespace]\n        target_label: namespace\n",
			"probe-pod", "db-probe", ""},
		{"an uppercase from a Pod label",
			"      - source_labels: [__meta_kubernetes_pod_label_x]\n        action: uppercase\n        target_label: pod\n",
			"", "db-probe", "pod"},
		{"a replace from two labels one an outsider's",
			"      - source_labels: [__meta_kubernetes_pod_label_x, __meta_kubernetes_namespace]\n" +
				"        target_label: namespace\n", "probe-pod", ";db-probe", "namespace"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			r := runRelabelCase(t, relabelBase+c.tail)
			if r.Problem != nil {
				t.Fatalf("problem: %s", *r.Problem)
			}
			if r.Series["pod"] != c.pod || r.Series["namespace"] != c.ns {
				t.Fatalf("series %v, want pod %q namespace %q", r.Series, c.pod, c.ns)
			}
			if got := strings.Join(r.Undecided, ","); got != c.undecided {
				t.Fatalf("undecided %q, want %q", got, c.undecided)
			}
		})
	}
}

// TestRelabelCopiesAfterAMapOverwriteIt: the Pod's labels mapped before the
// copies — the common kubernetes_sd layout — leave namespace and pod to the
// copies; nothing copies job over a Pod label `job`.
func TestRelabelCopiesAfterAMapOverwriteIt(t *testing.T) {
	cfg := strings.Replace(relabelBase, "        regex: db-.+\n",
		"        regex: db-.+\n      - action: labelmap\n        regex: __meta_kubernetes_pod_label_(.+)\n", 1)
	if got := strings.Join(runRelabelCase(t, cfg).Undecided, ","); got != "job" {
		t.Fatalf("undecided %q", got)
	}
}

// TestRelabelOutsiderReachesThroughWhatAStepReads (blind review of #4920):
// a step is tried on the labels it reads, not only on the one it writes.
func TestRelabelOutsiderReachesThroughWhatAStepReads(t *testing.T) {
	cases := []struct{ name, cfg, undecided string }{
		{"a Pod label mapped onto the copy's intermediate label", `scrape_configs:
  - job_name: tenant-exporters
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_namespace]
        target_label: ns_tmp
      - action: labelmap
        regex: __meta_kubernetes_pod_label_(.+)
      - source_labels: [ns_tmp]
        target_label: namespace
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
`, "job,namespace"},
		{"a Pod label the probe carries, read by a regex its value misses", relabelBase + `      - source_labels: [__meta_kubernetes_pod_label_namespace]
        regex: 'ns-(.+)'
        target_label: namespace
`, "namespace"},
		{"with honor_labels, a copy on the samples from a target label", `scrape_configs:
  - job_name: tenant-exporters
    honor_labels: true
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_namespace]
        target_label: k8s_ns
    metric_relabel_configs:
      - source_labels: [k8s_ns]
        target_label: namespace
`, "job,namespace,pod"},
		{"a Pod label the probe carries, two steps before a regex its value misses", relabelBase + `      - source_labels: [__meta_kubernetes_pod_label_namespace]
        target_label: ns_hint
      - source_labels: [ns_hint]
        regex: 'tenant-(.+)'
        target_label: namespace
`, "namespace"},
		{"namespace from the metric name", relabelBase + `    metric_relabel_configs:
      - source_labels: [__name__]
        regex: 'ns_(.+)_total'
        target_label: namespace
`, "namespace"},
		{"an app-name fallback over two Pod labels", relabelBase + `      - source_labels: [__meta_kubernetes_pod_label_app_kubernetes_io_name, __meta_kubernetes_pod_label_app]
        regex: '(.+);.*|;(.+)'
        replacement: '$1$2'
        target_label: __tmp_app
      - source_labels: [__tmp_app]
        target_label: app
`, ""},
		{"a trusted intermediate label", `scrape_configs:
  - job_name: tenant-exporters
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_namespace]
        target_label: ns_tmp
      - source_labels: [ns_tmp]
        target_label: namespace
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
`, ""},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			probe := map[string]string{}
			for k, v := range relabelProbe {
				probe[k] = v
			}
			probe["__meta_kubernetes_pod_label_namespace"] = "foreign"
			req, _ := json.Marshal(relabelRequest{Config: c.cfg, Target: probe, Metric: "m",
				Labels: []string{"namespace", "pod", "job"}})
			var out, errOut bytes.Buffer
			if rc := run([]string{"prometheus-relabel", "-"}, bytes.NewReader(req), &out, &errOut); rc != exitOK {
				t.Fatalf("rc %d: %s", rc, errOut.String())
			}
			var got struct {
				Documents [][]relabelResult `json:"documents"`
			}
			if err := json.Unmarshal(out.Bytes(), &got); err != nil {
				t.Fatal(err)
			}
			if u := strings.Join(got.Documents[0][0].Undecided, ","); u != c.undecided {
				t.Fatalf("undecided %q, want %q", u, c.undecided)
			}
		})
	}
}

// TestRelabelUndecided: a labelmap whose replacement joins two groups can
// map an exported `x_pod_` onto pod; no name is built, so it is undecided.
func TestRelabelUndecided(t *testing.T) {
	r := runRelabelCase(t, relabelBase+"    metric_relabel_configs:\n      - action: labelmap\n"+
		"        regex: 'x_(.*)_(.*)'\n        replacement: '$1$2'\n")
	if strings.Join(r.Undecided, ",") != "job,namespace,pod" {
		t.Fatalf("undecided %v", r.Undecided)
	}
	r = runRelabelCase(t, relabelBase+"    metric_relabel_configs:\n      - action: labelmap\n"+
		"        regex: 'x_(.*)_(.*)'\n        replacement: 'k_$1$2'\n")
	if len(r.Undecided) != 0 {
		t.Fatalf("k_… cannot spell them: %v", r.Undecided)
	}
}

// TestRelabelIdentityMapsAreNoOutsider: a labelmap of every exported name
// onto itself maps no other name onto a label.
func TestRelabelIdentityMapsAreNoOutsider(t *testing.T) {
	r := runRelabelCase(t, relabelBase+"    metric_relabel_configs:\n      - action: labelmap\n        regex: '(.+)'\n")
	if r.Series["namespace"] != "db-probe" || r.Series["pod"] != "probe-pod" || len(r.Undecided) != 0 {
		t.Fatalf("series %v undecided %v", r.Series, r.Undecided)
	}
}

// TestRelabelHonorLabelsLetsTheExporterWrite (CodeRabbit on #4920): with
// honor_labels an exported `namespace` wins over the target's.
func TestRelabelHonorLabelsLetsTheExporterWrite(t *testing.T) {
	cfg := strings.Replace(relabelBase, "    relabel_configs:\n", "    honor_labels: true\n    relabel_configs:\n", 1)
	r := runRelabelCase(t, cfg)
	if r.Series["namespace"] != "db-probe" || strings.Join(r.Undecided, ",") != "job,namespace,pod" {
		t.Fatalf("series %v undecided %v", r.Series, r.Undecided)
	}
}

// TestRelabelProvenance: a source label rewritten before the copy is what
// the copy reads.
func TestRelabelProvenance(t *testing.T) {
	cfg := strings.Replace(relabelBase, "    relabel_configs:\n",
		"    relabel_configs:\n      - source_labels: [__meta_kubernetes_service_name]\n"+
			"        target_label: __meta_kubernetes_pod_name\n", 1)
	if got := runRelabelCase(t, cfg).Series["pod"]; got != "probe-svc" {
		t.Fatalf("pod %q, want the rewritten source", got)
	}
}

// TestRelabelFiltersAreLeftOut: a keep the probe fails does not hide the
// labels a surviving target carries.
func TestRelabelFiltersAreLeftOut(t *testing.T) {
	cfg := strings.Replace(relabelBase, "regex: db-.+", "regex: never", 1)
	if got := runRelabelCase(t, cfg).Series["namespace"]; got != "db-probe" {
		t.Fatalf("namespace %q", got)
	}
}

// TestRelabelHonorLabels: with honor_labels the sample's own label wins,
// else the target's does and the sample's is kept as exported_<name>.
func TestRelabelHonorLabels(t *testing.T) {
	sample := mergeTarget(labelsOf("__name__", "m", "namespace", "x"),
		labelsOf("namespace", "t", "__address__", "a"), false)
	if sample.Get("namespace") != "t" || sample.Get("exported_namespace") != "x" || sample.Has("__address__") {
		t.Fatalf("merged %v", sample)
	}
	sample = mergeTarget(labelsOf("__name__", "m", "namespace", "x"), labelsOf("namespace", "t"), true)
	if sample.Get("namespace") != "x" {
		t.Fatalf("honoured %v", sample)
	}
}

func TestRelabelRefusesWhatPrometheusRefuses(t *testing.T) {
	req, _ := json.Marshal(relabelRequest{Config: "scrape_configs: [{job_name: a, nope: 1}]",
		Target: relabelProbe, Metric: "m"})
	var out, errOut bytes.Buffer
	if rc := run([]string{"prometheus-relabel", "-"}, bytes.NewReader(req), &out, &errOut); rc != exitCallerErr ||
		!strings.Contains(out.String(), answerRefused) {
		t.Fatalf("rc %d out %q", rc, out.String())
	}
	out.Reset()
	if rc := run([]string{"prometheus-relabel", "-"}, strings.NewReader(`{"config": ""}`), &out, &errOut); rc != exitCallerErr || out.Len() != 0 {
		t.Fatalf("a bad request is no answer: rc %d out %q", rc, out.String())
	}
}

func TestLabelmapWitnesses(t *testing.T) {
	cases := []struct {
		regex, replacement, label, first string
		ok, complete                     bool
	}{
		{"__meta_kubernetes_service_label_(.+)", "$1", "pod", "__meta_kubernetes_service_label_pod", true, true},
		{"foo_(bar)", "$1", "pod", "", false, true},
		{"foo_(.+)", "copied_$1", "pod", "", false, true},
		{"foo_(.+)", "copied_$1", "copied_pod", "foo_pod", true, true},
		{"(?P<n>a|b)_(.+)", "${2}", "pod", "a_pod", true, true},
		{"x_(.+)_y", "$1", "pod", "x_pod_y", true, true},
		{"(.+)", "$1$1", "pod", "", false, false},
		{"foo_(.+)", "${1}${2}", "pod", "foo_pod", true, true}, // $2: no such group, empty
		{"anything", "pod", "pod", "anything", true, true},
		{"a(.*)?", "$1", "pod", "apod", true, true},
		{"x.*_(.+)", "$1", "pod", "x_pod", true, false},
		// only the last time's capture counts
		{"(?:(pod|foo)_){2}", "$1", "pod", "pod_pod_", true, false},
	}
	for _, c := range cases {
		re, err := relabel.NewRegexp(c.regex)
		if err != nil {
			t.Fatal(err)
		}
		cfg := &relabel.Config{Action: relabel.LabelMap, Regex: re, Replacement: c.replacement}
		got, complete := labelmapWitnesses(cfg, c.label)
		first := ""
		if len(got) > 0 {
			first = got[0]
		}
		if (len(got) > 0) != c.ok || first != c.first || complete != c.complete {
			t.Errorf("%s %s → %s: got %q %v, want %q %v", c.regex, c.replacement, c.label, got, complete, c.first, c.complete)
		}
	}
	// Both alternatives are built, so a step that drops one prefix first
	// still meets the other.
	re := relabel.MustNewRegexp("(foo|bar)_(.+)")
	got, complete := labelmapWitnesses(&relabel.Config{Action: relabel.LabelMap, Regex: re, Replacement: "$2"}, "pod")
	if strings.Join(got, ",") != "foo_pod,bar_pod" || !complete {
		t.Errorf("got %q %v", got, complete)
	}
}

func TestParseTemplate(t *testing.T) {
	got := parseTemplate("a$$b${1}c$x_y$")
	want := []templatePart{{literal: "a$b"}, {ref: "1", isRef: true}, {literal: "c"},
		{ref: "x_y", isRef: true}, {literal: "$"}}
	if len(got) != len(want) {
		t.Fatalf("%v", got)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("%d: %v, want %v", i, got[i], want[i])
		}
	}
}
