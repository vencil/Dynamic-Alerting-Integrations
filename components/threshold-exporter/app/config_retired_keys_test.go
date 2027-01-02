package main

// da_config_retired_key and its WARN. Observed through the metrics and logger
// seams (freshMetrics + SetMetrics, SetLogger; test-map.md).

import (
	"bytes"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus/testutil"

	"github.com/vencil/threshold-exporter/pkg/config"
)

const retiredKeyAnchor = "write a retired threshold key"

func retiredKeyGauges(t *testing.T, cm *configMetrics) map[string]float64 {
	t.Helper()
	keys := config.RetiredThresholdKeys()
	if len(keys) == 0 {
		t.Fatal("the registry lists no retired key: nothing is tested")
	}
	// The closed set and nothing else: reading below would create a series.
	if got := testutil.CollectAndCount(cm.RetiredKey); got != len(keys) {
		t.Fatalf("da_config_retired_key has %d series, want one per retired key (%d)", got, len(keys))
	}
	out := map[string]float64{}
	for _, k := range keys {
		if v := testutil.ToFloat64(cm.RetiredKey.WithLabelValues(k)); v != 0 {
			out[k] = v
		}
	}
	return out
}

func wantRetired(t *testing.T, when string, got map[string]float64, want ...string) {
	t.Helper()
	if len(got) != len(want) {
		t.Errorf("%s: keys at 1 = %v, want %v", when, got, want)
	}
	for _, k := range want {
		if got[k] != 1 {
			t.Errorf("%s: da_config_retired_key{key=%q} = %v, want 1", when, k, got[k])
		}
	}
}

// TestLoad_DirMode_PublishesRetiredKeys: each layer a file can write a
// threshold in is counted, a reload that leaves those files alone keeps them,
// and the fix drives every key back to 0.
func TestLoad_DirMode_PublishesRetiredKeys(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	sub := filepath.Join(dir, "finance")
	if err := os.Mkdir(sub, 0o755); err != nil {
		t.Fatal(err)
	}
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  mysql_connections: 80\n")
	writeTestYAML(t, filepath.Join(sub, "_defaults.yaml"), "defaults:\n  jvm_gc_pause: 1\n  kafka_request_rate: null\n")
	writeTestYAML(t, filepath.Join(dir, "_profiles.yaml"), "profiles:\n  std:\n    rabbitmq_consumers: 5\n")
	writeTestYAML(t, filepath.Join(dir, "tx.yaml"), "tenants:\n  tx:\n    _profile: std\n    mysql_cpu_critical: \"90\"\n")
	writeTestYAML(t, filepath.Join(sub, "ty.yaml"), "tenants:\n  ty:\n    mysql_threads_running: \"70\"\n")

	fresh, _ := freshMetrics(t)
	wantRetired(t, "before the first commit", retiredKeyGauges(t, fresh))
	var logs bytes.Buffer
	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	m.SetLogger(log.New(&logs, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	all := []string{"mysql_connections", "jvm_gc_pause", "rabbitmq_consumers", "mysql_cpu"}
	wantRetired(t, "after Load", retiredKeyGauges(t, fresh), all...)
	assertLogLineWith(t, logs.String(), retiredKeyAnchor, "WARN: 4 ",
		"_defaults.yaml: defaults.mysql_connections",
		"finance/_defaults.yaml: defaults.jvm_gc_pause",
		"_profiles.yaml: profiles.std.rabbitmq_consumers",
		"tx.yaml: tenants.tx.mysql_cpu_critical",
		"write `mysql_connection_usage_percent` instead",
		// A critical tier is replaced by the critical tier.
		"mysql_cpu_critical: retired threshold key (#", "write `mysql_threads_running_critical` instead")

	writeTestYAML(t, filepath.Join(sub, "ty.yaml"), "tenants:\n  ty:\n    mysql_threads_running: \"71\"\n")
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatalf("diffAndReload: %v", err)
	}
	wantRetired(t, "after an unrelated reload", retiredKeyGauges(t, fresh), all...)

	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  mysql_connection_usage_percent: 80\n")
	writeTestYAML(t, filepath.Join(sub, "_defaults.yaml"), "defaults:\n  jvm_gc_time_percent: 10\n")
	writeTestYAML(t, filepath.Join(dir, "_profiles.yaml"), "profiles:\n  std:\n    mysql_threads_running: 5\n")
	writeTestYAML(t, filepath.Join(dir, "tx.yaml"), "tenants:\n  tx:\n    _profile: std\n")
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatalf("diffAndReload: %v", err)
	}
	wantRetired(t, "after the fix", retiredKeyGauges(t, fresh))
}

// TestLoad_SingleFile_PublishesRetiredKeys: the file as written is what
// counts. A profile's key is named at the profile, not at each tenant it was
// copied into; a tenant that writes the key as well is named too; an expired
// value is still written.
func TestLoad_SingleFile_PublishesRetiredKeys(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "config.yaml")
	writeTestYAML(t, path, "defaults:\n  mysql_threads_running: 80\nprofiles:\n  gold:\n    mysql_cpu: 60\n"+
		"  old:\n    jvm_gc_pause:\n      default: \"1\"\n      expires: \"2020-01-01T00:00:00Z\"\n      reason: test\n"+
		"tenants:\n  t-a:\n    _profile: gold\n  t-b:\n    _profile: gold\n    mysql_cpu: \"90\"\n")
	fresh, _ := freshMetrics(t)
	var logs bytes.Buffer
	m := NewConfigManager(path, WithDebounce(0))
	m.SetMetrics(fresh)
	m.SetLogger(log.New(&logs, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	wantRetired(t, "after Load", retiredKeyGauges(t, fresh), "mysql_cpu", "jvm_gc_pause")
	assertLogLineWith(t, logs.String(), retiredKeyAnchor, "WARN: 3 ",
		"profiles.gold.mysql_cpu", "profiles.old.jvm_gc_pause", "tenants.t-b.mysql_cpu")
	if strings.Contains(logs.String(), "tenants.t-a.mysql_cpu") {
		t.Errorf("a profile's key is named at the tenant it was copied into: %s", logs.String())
	}
}

// TestPublishRetiredKeys_CapsThePlaces: the count is of every entry, the list
// stops at the cap and says there is more.
func TestPublishRetiredKeys_CapsThePlaces(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	for _, n := range []int{maxLoggedScheduledReserved, maxLoggedScheduledReserved + 5} {
		cfg := &ThresholdConfig{Tenants: map[string]map[string]ScheduledValue{}}
		for i := range n {
			cfg.Tenants[fmt.Sprintf("t-%03d", i)] = map[string]ScheduledValue{"mysql_cpu": {Default: "80"}}
		}
		var logs bytes.Buffer
		publishRetiredKeys(fresh, log.New(&logs, "", 0), retiredKeyUsesOf(cfg.AppendRetiredThresholdKeyUses(nil, ""), nil, "", nil))
		got := logs.String()
		if want := fmt.Sprintf("WARN: %d config entries", n); !strings.Contains(got, want) {
			t.Errorf("%d uses: log lacks %q: %s", n, want, got)
		}
		if c := strings.Count(got, `"tenants.t-`); c != maxLoggedScheduledReserved {
			t.Errorf("%d uses: %d places printed, want %d", n, c, maxLoggedScheduledReserved)
		}
		if more := strings.Contains(got, "\" …"); more != (n > maxLoggedScheduledReserved) {
			t.Errorf("%d uses: marked as cut = %v: %s", n, more, got)
		}
		if !strings.Contains(got, "tenants.t-000.mysql_cpu") {
			t.Errorf("%d uses: the first place in order is not printed: %s", n, got)
		}
	}
}
