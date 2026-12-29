package main

// The /metrics half of `clusters:` (ADR-401): da_expected_cluster, read off a
// real scrape and reloaded with the tree.

import (
	"reflect"
	"sort"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

func scrapeExpectedClusters(t *testing.T, m *ConfigManager) []string {
	t.Helper()
	reg := prometheus.NewPedanticRegistry()
	if err := reg.Register(NewThresholdCollector(m)); err != nil {
		t.Fatalf("register: %v", err)
	}
	mfs, err := reg.Gather()
	if err != nil {
		t.Fatalf("Gather: %v", err)
	}
	var out []string
	for _, mf := range mfs {
		if mf.GetName() != "da_expected_cluster" {
			continue
		}
		for _, metric := range mf.GetMetric() {
			for _, l := range metric.GetLabel() {
				out = append(out, l.GetName()+"="+l.GetValue())
			}
		}
	}
	sort.Strings(out)
	return out
}

func TestExpectedClustersOnMetrics(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	const carrier = "defaults:\n  mysql_connections: 80\n"
	writeOverlayTree(t, dir, map[string]string{
		// A repeat must not become a duplicate series, which would fail the scrape.
		"_defaults.yaml": carrier + "clusters: [west, east, east, 'a b']\n",
		// Neither a tenant file nor a subdirectory adds one.
		"shop.yaml":           "clusters: [mine]\ntenants:\n  shop: {}\n",
		"team/_defaults.yaml": "clusters: [sub]\n",
		"team/pay.yaml":       "tenants:\n  pay: {}\n",
	})
	m, _ := newOverlayManager(t, dir)
	if got, want := scrapeExpectedClusters(t, m), []string{"expected_cluster=east", "expected_cluster=west"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	writeOverlayTree(t, dir, map[string]string{"_defaults.yaml": carrier + "clusters: [east]\n"})
	if err := m.Load(); err != nil {
		t.Fatalf("reload: %v", err)
	}
	if got, want := scrapeExpectedClusters(t, m), []string{"expected_cluster=east"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after west is removed: got %v, want %v", got, want)
	}
}
