package main

import (
	"bytes"
	"io"
	"log"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/testutil"
)

// Capacity benchmarks: whole subcommands, in process, over the synthetic
// tree the exporter's capacity benchmarks use (every tenant with one
// `_custom_alerts` entry), at testutil.CapacitySize. Each reports the size it
// ran at as the `tenants` metric.

func BenchmarkCapacity_KeyVerdict(b *testing.B) {
	benchCapacitySubcommand(b, keyVerdictCmd)
}

func BenchmarkCapacity_ServedValues(b *testing.B) {
	benchCapacitySubcommand(b, servedValuesCmd)
}

func benchCapacitySubcommand(b *testing.B, cmd string) {
	b.Helper()
	n := testutil.CapacitySize()
	dir := b.TempDir()
	if err := testutil.WriteHierarchicalTree(dir, n, testutil.HierTreeOptions{CustomAlerts: true}); err != nil {
		b.Fatal(err)
	}
	// The resolvers log through the process-global logger; benchmarks run
	// sequentially, so discarding it here races with nothing.
	orig := log.Writer()
	log.SetOutput(io.Discard)
	b.Cleanup(func() { log.SetOutput(orig) })

	args := []string{cmd, "--config-dir", dir, "--at", fixedNow.Format(time.RFC3339)}
	var stderr bytes.Buffer
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		stderr.Reset()
		if code := run(args, io.Discard, &stderr); code != exitOK {
			b.Fatalf("%s: exit %d, stderr=%q", cmd, code, stderr.String())
		}
	}
	b.StopTimer()
	b.ReportMetric(float64(n), "tenants")
}
