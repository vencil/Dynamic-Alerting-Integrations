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
// got wrong (#4883): each is decided by running the relabelling.
func TestRelabelRunsPrometheusOwnSemantics(t *testing.T) {
	cases := []struct {
		name, tail string
		pod, ns    string
	}{
		{"the base copies both", "", "probe-pod", "db-probe"},
		{"a templated target_label spelling pod",
			"      - source_labels: [__meta_kubernetes_service_name]\n" +
				"        regex: '(x*).*'\n        target_label: 'p${1}od'\n", "", "db-probe"},
		{"a labelmap whose group cannot be pod",
			"    metric_relabel_configs:\n      - action: labelmap\n        regex: 'foo_(bar)'\n",
			"probe-pod", "db-probe"},
		{"a labelmap of any exported name",
			"    metric_relabel_configs:\n      - action: labelmap\n        regex: 'foo_(.+)'\n",
			relabelForeignValue, relabelForeignValue},
		{"a labelmap of Service labels under a prefix",
			"      - action: labelmap\n        regex: __meta_kubernetes_service_label_app_(.+)\n",
			relabelForeignValue, relabelForeignValue},
		{"a labelmap whose replacement cannot spell them",
			"    metric_relabel_configs:\n      - action: labelmap\n        regex: foo_(.+)\n" +
				"        replacement: copied_$1\n", "probe-pod", "db-probe"},
		{"namespace dropped from the samples",
			"    metric_relabel_configs:\n      - action: labeldrop\n        regex: namespace\n",
			"probe-pod", ""},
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

// TestRelabelHonorLabelsIsNotProbedByIdentityMaps: a labelmap of every
// exported name onto itself builds no probe, so with honor_labels the
// verdict does not depend on it.
func TestRelabelHonorLabelsIsNotProbedByIdentityMaps(t *testing.T) {
	cfg := strings.Replace(relabelBase, "    relabel_configs:\n", "    honor_labels: true\n    relabel_configs:\n", 1)
	r := runRelabelCase(t, cfg+"    metric_relabel_configs:\n      - action: labelmap\n        regex: '(.+)'\n")
	if r.Series["namespace"] != "db-probe" || r.Series["pod"] != "probe-pod" {
		t.Fatalf("series %v", r.Series)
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

func TestLabelmapWitness(t *testing.T) {
	cases := []struct {
		regex, replacement, label, want string
		ok                              bool
	}{
		{"__meta_kubernetes_service_label_(.+)", "$1", "pod", "__meta_kubernetes_service_label_pod", true},
		{"foo_(bar)", "$1", "pod", "", false},
		{"foo_(.+)", "copied_$1", "pod", "", false},
		{"foo_(.+)", "copied_$1", "copied_pod", "foo_pod", true},
		{"(?P<n>a|b)_(.+)", "${2}", "pod", "a_pod", true},
		{"x_(.+)_y", "$1", "pod", "x_pod_y", true},
		{"(.+)", "$1$1", "pod", "", false},
		{"foo_(.+)", "${1}${2}", "pod", "foo_pod", true}, // $2: no such group, empty
		{"anything", "pod", "pod", "anything", true},
		{"a(.*)?", "$1", "pod", "apod", true},
	}
	for _, c := range cases {
		re, err := relabel.NewRegexp(c.regex)
		if err != nil {
			t.Fatal(err)
		}
		cfg := &relabel.Config{Action: relabel.LabelMap, Regex: re, Replacement: c.replacement}
		got, ok := labelmapWitness(cfg, c.label)
		if ok != c.ok || got != c.want {
			t.Errorf("%s %s → %s: got %q %v, want %q %v", c.regex, c.replacement, c.label, got, ok, c.want, c.ok)
		}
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
