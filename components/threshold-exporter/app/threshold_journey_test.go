package main

// docs/adr/threshold-journey.md follows one threshold from the config file to
// the notification and quotes tests/fixtures/threshold-journey/ on the way. This
// test holds the exporter's step: loading that conf.d serves exactly the rows
// of metrics.txt for the threshold the page follows.
// tests/dx/test_threshold_journey.py holds the steps after it.

import (
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/common/expfmt"
)

func TestThresholdJourneyMetrics(t *testing.T) {
	dir := filepath.Join("..", "..", "..", "tests", "fixtures", "threshold-journey")
	fresh, _ := freshMetrics(t)
	m := NewConfigManager(filepath.Join(dir, "conf.d"), WithMetrics(fresh))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	reg := prometheus.NewRegistry()
	reg.MustRegister(NewThresholdCollector(m))
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var out strings.Builder
	for _, mf := range families {
		if _, err := expfmt.MetricFamilyToText(&out, mf); err != nil {
			t.Fatal(err)
		}
	}
	var got []string
	for _, line := range strings.Split(out.String(), "\n") {
		if strings.HasPrefix(line, "user_threshold{") && strings.Contains(line, `metric="connection_usage_percent"`) {
			got = append(got, line)
		}
	}
	sort.Strings(got)
	want, err := os.ReadFile(filepath.Join(dir, "metrics.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if g, w := strings.Join(got, "\n"), strings.TrimSpace(string(want)); g != w {
		t.Errorf("/metrics rows of the threshold differ from metrics.txt\n got:\n%s\nwant:\n%s", g, w)
	}
}
