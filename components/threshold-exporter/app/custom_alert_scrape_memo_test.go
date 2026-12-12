package main

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"testing"

	"github.com/jonboulle/clockwork"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/vencil/threshold-exporter/internal/scrape"
)

// The collector keeps its `_custom_alerts` memo across scrapes; an edit of
// the tenant file is served on the first scrape after the reload, never the
// value the memo held before it.
func TestScrapeServesEditedCustomAlertAfterReload(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	tenantFile := filepath.Join(dir, "t.yaml")
	write := func(threshold string) {
		body := "tenants:\n  tx:\n    _custom_alerts:\n" +
			"      - {recipe: threshold, name: q, metric: queue_depth, op: \">\", window: 5m, threshold: \"" + threshold + "\"}\n"
		if err := os.WriteFile(tenantFile, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"), []byte("defaults:\n  cpu: 80\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	write("100:warning")
	m := NewConfigManager(dir, WithDebounce(0))
	t.Cleanup(m.Close)
	fresh, _ := freshMetrics(t)
	m.SetMetrics(fresh)
	m.SetClock(clockwork.NewFakeClockAt(fixedNow))
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	c := scrape.NewCollectorWithHooks(m, scrape.Hooks{Quiet: true})
	served := func() float64 {
		t.Helper()
		reg := prometheus.NewRegistry()
		reg.MustRegister(c)
		mfs, err := reg.Gather()
		if err != nil {
			t.Fatalf("gather: %v", err)
		}
		for _, mf := range mfs {
			if mf.GetName() != "user_threshold" {
				continue
			}
			for _, mt := range mf.GetMetric() {
				if labelValue(mt, "component") == "custom" {
					return mt.GetGauge().GetValue()
				}
			}
		}
		t.Fatal("no custom user_threshold series")
		return 0
	}
	for _, step := range []struct {
		threshold string
		want      float64
	}{{"100:warning", 100}, {"250:warning", 250}, {"100:warning", 100}} {
		write(step.threshold)
		if _, _, err := m.diffAndReload(); err != nil {
			t.Fatalf("reload: %v", err)
		}
		for scrapeN := 0; scrapeN < 2; scrapeN++ {
			if got := served(); got != step.want {
				t.Fatalf("threshold %s, scrape %d: served %v, want %v", step.threshold, scrapeN, got, step.want)
			}
		}
	}
}
