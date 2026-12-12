package main

import (
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/vencil/threshold-exporter/internal/scrape"
)

// The exporter's config metrics (newConfigMetrics, registered by
// MetricsHandler) and the set da-guard served-values registers
// (scrape.NewConfigMetrics through scrape.Register) expose the same metric
// families with the same label sets at startup, before anything is written:
// a series seeded on one side only would make the two registries disagree on
// what a fresh /metrics holds.
func TestConfigMetrics_ExporterAndGuardExposeTheSameSeriesAtStartup(t *testing.T) {
	t.Parallel()
	placeholder := prometheus.NewGauge(prometheus.GaugeOpts{Name: "placeholder_collector"})

	exporter := prometheus.NewRegistry()
	scrape.Register(exporter, placeholder, newConfigMetrics().ConfigMetrics)
	guard := prometheus.NewRegistry()
	scrape.Register(guard, placeholder, scrape.NewConfigMetrics())

	got, want := seriesSet(t, exporter), seriesSet(t, guard)
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("exporter config series:\n%s\nda-guard config series:\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
	// The closed reason sets are among them, at 0.
	for _, name := range []string{
		`da_config_scan_failures_total{reason="` + scrape.ScanFailureReasonEncodedMount + `"}`,
		`da_config_unreadable_files{reason="special_file"}`,
		`da_config_defaults_unusable{reason="` + scrape.DefaultsUnusableReasonUnreadable + `"}`,
	} {
		if !containsString(got, name) {
			t.Errorf("startup series lack %s", name)
		}
	}
}

// seriesSet is every gathered series of reg except the placeholder, as
// `family{label="value",...}`, sorted.
func seriesSet(t *testing.T, reg *prometheus.Registry) []string {
	t.Helper()
	mfs, err := reg.Gather()
	if err != nil {
		t.Fatalf("Gather: %v", err)
	}
	var out []string
	for _, mf := range mfs {
		if mf.GetName() == "placeholder_collector" {
			continue
		}
		for _, m := range mf.GetMetric() {
			out = append(out, mf.GetName()+labelString(m.GetLabel()))
		}
	}
	sort.Strings(out)
	return out
}

func labelString(ls []*dto.LabelPair) string {
	if len(ls) == 0 {
		return ""
	}
	parts := make([]string, len(ls))
	for i, l := range ls {
		parts[i] = l.GetName() + `="` + l.GetValue() + `"`
	}
	return "{" + strings.Join(parts, ",") + "}"
}

func containsString(xs []string, x string) bool {
	for _, s := range xs {
		if s == x {
			return true
		}
	}
	return false
}
