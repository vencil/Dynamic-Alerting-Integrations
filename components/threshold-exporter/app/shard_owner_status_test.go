package main

import (
	"bytes"
	"log"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

// The status file the shard-owner init container writes is one
// non-negative integer; anything else (missing, empty, signed, padded,
// two numbers) reads as -1, logged.
func TestShardOwnerGauge_ReadsTheStatusFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	const rs = "threshold-exporter-5d7db765dd"
	cases := []struct {
		name, content string
		write         bool
		want          float64
		wantRS        string
	}{
		{"owned", "0 " + rs + "\n", true, 0, rs},
		{"two unowned", "2 " + rs + "\n", true, 2, rs},
		{"no newline", "3 " + rs, true, 3, rs},
		{"missing", "", false, shardOwnerStatusUnreadable, ""},
		{"empty", "", true, shardOwnerStatusUnreadable, ""},
		{"no replicaset", "2\n", true, shardOwnerStatusUnreadable, ""},
		{"empty replicaset", "2 \n", true, shardOwnerStatusUnreadable, ""},
		{"negative", "-2 " + rs + "\n", true, shardOwnerStatusUnreadable, ""},
		{"signed", "+2 " + rs + "\n", true, shardOwnerStatusUnreadable, ""},
		{"padded", " 2 " + rs + "\n", true, shardOwnerStatusUnreadable, ""},
		{"leading zero", "02 " + rs + "\n", true, shardOwnerStatusUnreadable, ""},
		{"two lines", "1 " + rs + "\n2 " + rs + "\n", true, shardOwnerStatusUnreadable, ""},
		{"three fields", "1 " + rs + " x\n", true, shardOwnerStatusUnreadable, ""},
		{"word", "ok " + rs + "\n", true, shardOwnerStatusUnreadable, ""},
	}
	for _, c := range cases {
		p := filepath.Join(dir, strings.ReplaceAll(c.name, " ", "-"))
		if c.write {
			if err := os.WriteFile(p, []byte(c.content), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		var logs bytes.Buffer
		g := newShardOwnerGauge(p, log.New(&logs, "", 0))
		reg := prometheus.NewRegistry()
		reg.MustRegister(g)
		mfs, err := reg.Gather()
		if err != nil || len(mfs) != 1 || len(mfs[0].GetMetric()) != 1 {
			t.Fatalf("%s: gathered %v (%v), want one series", c.name, mfs, err)
		}
		m := mfs[0].GetMetric()[0]
		if got := m.GetGauge().GetValue(); got != c.want {
			t.Errorf("%s: gauge %v, want %v", c.name, got, c.want)
		}
		if l := m.GetLabel(); len(l) != 1 || l[0].GetName() != "replicaset" || l[0].GetValue() != c.wantRS {
			t.Errorf("%s: labels %v, want replicaset=%q", c.name, l, c.wantRS)
		}
		if warned := strings.Contains(logs.String(), "WARN: shard-owner status"); warned != (c.want == shardOwnerStatusUnreadable) {
			t.Errorf("%s: warned=%v, log %q", c.name, warned, logs.String())
		}
	}
}

// /metrics serves the gauge only when the collector was given it.
func TestShardOwnerGauge_ServedOnlyWhenGiven(t *testing.T) {
	t.Parallel()
	p := filepath.Join(t.TempDir(), "status")
	if err := os.WriteFile(p, []byte("1 threshold-exporter-abc\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	mgr := NewConfigManager(t.TempDir())
	for _, given := range []bool{false, true} {
		c := NewThresholdCollector(mgr)
		if given {
			c.WithRuntime(newShardOwnerGauge(p, log.New(&bytes.Buffer{}, "", 0)))
		}
		rec := httptest.NewRecorder()
		c.MetricsHandler().ServeHTTP(rec, httptest.NewRequest("GET", "/metrics", nil))
		served := strings.Contains(rec.Body.String(), "\n"+shardOwnerUnownedMetric+`{replicaset="threshold-exporter-abc"} 1`+"\n")
		if served != given {
			t.Errorf("given=%v: served=%v", given, served)
		}
	}
}
