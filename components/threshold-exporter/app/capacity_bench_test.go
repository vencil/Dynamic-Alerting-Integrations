package main

import (
	"fmt"
	"io"
	"log"
	"testing"

	"github.com/jonboulle/clockwork"
	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/internal/testutil"
)

// Capacity benchmarks: the exporter's hot paths at the supported-scale
// target (testutil.CapacitySize; -short runs the small size). Each reports
// the size it ran at as the `tenants` metric.

// BenchmarkCapacity_RootDefaultsEdit is a warm hierarchical reload after an
// edit of the root `_defaults.yaml` that every tenant inherits.
func BenchmarkCapacity_RootDefaultsEdit(b *testing.B) {
	n := testutil.CapacitySize()
	benchDefaultsEditAtSize(b, n, true, "_defaults.yaml", func(schedule int) string {
		return testutil.HierRootDefaults + fmt.Sprintf("  root_alert_schedule: %d\n", schedule)
	})
	b.ReportMetric(float64(n), "tenants")
}

// BenchmarkCapacity_QuietTick is a reload tick over an unchanged, warm tree.
func BenchmarkCapacity_QuietTick(b *testing.B) {
	n := testutil.CapacitySize()
	benchDiffAndReloadHierarchicalNoChangeAtSize(b, n)
	b.ReportMetric(float64(n), "tenants")
}

// BenchmarkCapacity_Scrape is one scrape: scrape.Collector.Collect over the
// loaded tree, every tenant carrying one `_custom_alerts` entry.
func BenchmarkCapacity_Scrape(b *testing.B) {
	n := testutil.CapacitySize()
	dir := b.TempDir()
	if err := testutil.WriteHierarchicalTree(dir, n, testutil.HierTreeOptions{CustomAlerts: true}); err != nil {
		b.Fatal(err)
	}
	mgr := NewConfigManager(dir)
	// The tree's tenants carry a 22:00-06:00 window: the clock is pinned so
	// every run resolves the same values. Logs go through the manager's and
	// the collector's own seams, never the process-global logger.
	mgr.SetClock(clockwork.NewFakeClockAt(fixedNow))
	mgr.SetLogger(log.New(io.Discard, "", 0))
	if err := mgr.fullDirLoad(); err != nil {
		b.Fatal(err)
	}
	c := scrape.NewCollectorWithHooks(mgr, scrape.Hooks{Quiet: true})
	if got := customAlertSeries(b, c); got != n {
		b.Fatalf("custom-alert user_threshold series = %d, want %d (one per tenant)", got, n)
	}

	ch := make(chan prometheus.Metric, 4096)
	done := make(chan int)
	go func() {
		total := 0
		for range ch {
			total++
		}
		done <- total
	}()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		c.Collect(ch)
	}
	b.StopTimer()
	close(ch)
	series := <-done
	b.ReportMetric(float64(series)/float64(b.N), "series/op")
	b.ReportMetric(float64(n), "tenants")
	reportResourceMetrics(b)
}

// customAlertSeries counts the user_threshold{component="custom"} series c
// serves.
func customAlertSeries(b *testing.B, c prometheus.Collector) int {
	b.Helper()
	reg := prometheus.NewRegistry()
	reg.MustRegister(c)
	mfs, err := reg.Gather()
	if err != nil {
		b.Fatalf("gather: %v", err)
	}
	n := 0
	for _, mf := range mfs {
		if mf.GetName() != "user_threshold" {
			continue
		}
		for _, m := range mf.GetMetric() {
			if labelValue(m, "component") == "custom" {
				n++
			}
		}
	}
	return n
}

func labelValue(m *dto.Metric, name string) string {
	for _, lp := range m.GetLabel() {
		if lp.GetName() == name {
			return lp.GetValue()
		}
	}
	return ""
}
