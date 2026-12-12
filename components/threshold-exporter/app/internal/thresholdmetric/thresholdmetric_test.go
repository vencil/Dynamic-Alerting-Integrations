package thresholdmetric

// ⚠️ These tests swap the process-global logger (the collector's WARN goes
// there), so they do not run in parallel and reset it to the log package's
// defaults afterwards — an idempotent reset, per docs/internal/test-map.md.

import (
	"bytes"
	"fmt"
	"log"
	"os"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/vencil/threshold-exporter/pkg/config"
)

func captureLog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	log.SetOutput(&buf)
	t.Cleanup(func() {
		log.SetOutput(os.Stderr)
		log.SetFlags(log.LstdFlags)
	})
	return &buf
}

// rows: one the collector keeps and one it drops (`__` is a reserved label).
func rows() []config.ResolvedThreshold {
	return []config.ResolvedThreshold{
		{Tenant: "tenant-a", Component: "mysql", Metric: "connections", Severity: "warning", Value: 80},
		{Tenant: "tenant-a", Component: "mysql", Metric: "connections", Severity: "warning", Value: 5,
			CustomLabels: map[string]string{"__x": "y"}},
	}
}

func drain(ch chan prometheus.Metric) int {
	n := 0
	for len(ch) > 0 {
		<-ch
		n++
	}
	return n
}

func TestEmit_WithoutReport_LogsTheDroppedRow(t *testing.T) {
	buf := captureLog(t)
	ch := make(chan prometheus.Metric, 4)
	Emit(ch, rows(), nil)
	if n := drain(ch); n != 1 {
		t.Errorf("sent %d metrics, want 1", n)
	}
	if !strings.Contains(buf.String(), "WARN: failed to create user_threshold metric") {
		t.Errorf("the exporter path must log the dropped row; log = %q", buf.String())
	}
}

func TestEmit_WithReport_ReportsInsteadOfLogging(t *testing.T) {
	buf := captureLog(t)
	ch := make(chan prometheus.Metric, 4)
	var errs []error
	var kept int
	Emit(ch, rows(), func(i int, m prometheus.Metric, err error) {
		if err != nil {
			errs = append(errs, err)
		} else if m != nil {
			kept++
		}
	})
	if n := drain(ch); n != 1 || kept != 1 || len(errs) != 1 {
		t.Errorf("sent %d, reported kept %d, dropped %d; want 1, 1, 1", n, kept, len(errs))
	}
	if buf.Len() != 0 {
		t.Errorf("with a report nothing goes to the process log; log = %q", buf.String())
	}
}

// Rows sharing a label-name set share one Desc; each row still gets the
// metric (or the error) a Desc of its own gives. Rows of every shape:
// plain, custom labels in two orders of one set, a regex label, a set whose
// names run together differently, and two invalid sets.
func TestEmit_SharedDescMatchesADescPerRow(t *testing.T) {
	in := []config.ResolvedThreshold{
		{Tenant: "a", Component: "c", Metric: "m", Severity: "warning", Value: 1},
		{Tenant: "b", Component: "c", Metric: "m", Severity: "critical", Value: 2},
		{Tenant: "a", Component: "c", Metric: "m", Severity: "warning", Value: 3, CustomLabels: map[string]string{"q": "x", "r": "y"}},
		{Tenant: "b", Component: "c", Metric: "m", Severity: "warning", Value: 4, CustomLabels: map[string]string{"r": "z", "q": "w"}},
		{Tenant: "a", Component: "c", Metric: "m", Severity: "warning", Value: 5, RegexLabels: map[string]string{"q": "x.*"}},
		{Tenant: "a", Component: "c", Metric: "m", Severity: "warning", Value: 6, CustomLabels: map[string]string{"qr": "x"}},
		{Tenant: "a", Component: "c", Metric: "m", Severity: "warning", Value: 7, CustomLabels: map[string]string{"__x": "y"}},
		{Tenant: "b", Component: "c", Metric: "m", Severity: "warning", Value: 8, CustomLabels: map[string]string{"__x": "z"}},
		{Tenant: "a", Component: "c", Metric: "m", Severity: "warning", Value: 9, CustomLabels: map[string]string{"__y": "y", "q": "x"}},
	}
	describe := func(m prometheus.Metric, err error) string {
		if err != nil {
			return "error: " + err.Error()
		}
		return m.Desc().String() + " " + fmt.Sprint(metricOf(t, m))
	}
	var got []string
	ch := make(chan prometheus.Metric, len(in))
	Emit(ch, in, func(i int, m prometheus.Metric, err error) { got = append(got, describe(m, err)) })
	for i, r := range in {
		// The reference: a Desc built for this row alone.
		single := make(chan prometheus.Metric, 1)
		var want string
		Emit(single, []config.ResolvedThreshold{r}, func(_ int, m prometheus.Metric, err error) { want = describe(m, err) })
		if got[i] != want {
			t.Errorf("row %d: %s\nwant %s", i, got[i], want)
		}
	}
	valid := 0
	for _, g := range got {
		if !strings.HasPrefix(g, "error: ") {
			valid++
		}
	}
	if n := drain(ch); n != valid || valid == len(in) {
		t.Errorf("sent %d metrics for %d valid rows of %d; the fixture needs a dropped row", n, valid, len(in))
	}
}

func metricOf(t *testing.T, m prometheus.Metric) *dto.Metric {
	t.Helper()
	var out dto.Metric
	if err := m.Write(&out); err != nil {
		t.Fatal(err)
	}
	return &out
}
