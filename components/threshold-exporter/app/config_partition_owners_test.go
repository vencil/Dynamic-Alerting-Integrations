package main

// The /metrics half of partition owners: da_partition_owner is served from
// `_partition_owners`, hot-reloaded with the tree — read off a real scrape.

import (
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

// scrapePartitionOwners gathers the collector of m in a pedantic registry (a
// series emitted twice, or a family with two label sets, fails it) and
// returns each da_partition_owner series as
// "tenant|partition_instance|tablespace|partition_tenant", sorted.
func scrapePartitionOwners(t *testing.T, m *ConfigManager) []string {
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
		if mf.GetName() != "da_partition_owner" {
			continue
		}
		for _, metric := range mf.GetMetric() {
			labels := map[string]string{}
			for _, l := range metric.GetLabel() {
				labels[l.GetName()] = l.GetValue()
			}
			if metric.GetGauge().GetValue() != 1 {
				t.Errorf("da_partition_owner %v = %v, want 1", labels, metric.GetGauge().GetValue())
			}
			out = append(out, strings.Join([]string{labels["tenant"], labels["partition_instance"],
				labels["tablespace"], labels["partition_tenant"]}, "|"))
		}
	}
	sort.Strings(out)
	return out
}

func TestPartitionOwnersOnMetrics(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeOverlayTree(t, dir, map[string]string{
		"db-shared.yaml": "tenants:\n  db-shared:\n    _partition_owners:\n" +
			"      - {instance: \"ora:9161\", label: tablespace, value: APP_A, tenant: db-a}\n" +
			"      - {instance: \"ora:9161\", label: tablespace, value: APP_B, tenant: db-b}\n",
		"db-a.yaml": "tenants:\n  db-a: {}\n",
		"db-b.yaml": "tenants:\n  db-b: {}\n",
		// An owner handing a partition to a tenant no file declares serves
		// none of its entries.
		"db-other.yaml": "tenants:\n  db-other:\n    _partition_owners:\n" +
			"      - {instance: \"db2:9161\", label: tablespace, value: X, tenant: db-a}\n" +
			"      - {instance: \"db2:9161\", label: tablespace, value: Y, tenant: db-gone}\n",
	})
	m, _ := newOverlayManager(t, dir)
	want := []string{"db-shared|ora:9161|APP_A|db-a", "db-shared|ora:9161|APP_B|db-b"}
	if got := scrapePartitionOwners(t, m); !reflect.DeepEqual(got, want) {
		t.Errorf("da_partition_owner on /metrics = %v, want %v", got, want)
	}
}

// Hot reload: an edit to the owner's file changes the series, and removing
// the target tenant's file withdraws the owner's whole declaration — its
// partitions go back to the owner, not to nobody.
func TestPartitionOwnersFollowAReload(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeOverlayTree(t, dir, map[string]string{
		"db-a.yaml": "tenants:\n  db-a: {}\n",
		"db-b.yaml": "tenants:\n  db-b: {}\n",
	})
	owner := filepath.Join(dir, "db-shared.yaml")
	writeTestYAML(t, owner, "tenants:\n  db-shared:\n    _partition_owners:\n"+
		"      - {instance: \"ora:9161\", label: tablespace, value: APP_A, tenant: db-a}\n")
	m, _ := newOverlayManager(t, dir)
	requireFlatWatchPath(t, m)
	if got := scrapePartitionOwners(t, m); !reflect.DeepEqual(got, []string{"db-shared|ora:9161|APP_A|db-a"}) {
		t.Fatalf("premise: before the edit = %v", got)
	}

	writeTestYAML(t, owner, "tenants:\n  db-shared:\n    _partition_owners:\n"+
		"      - {instance: \"ora:9161\", label: tablespace, value: APP_A, tenant: db-b}\n")
	if err := watchReload(m); err != nil {
		t.Fatalf("reload: %v", err)
	}
	if got := scrapePartitionOwners(t, m); !reflect.DeepEqual(got, []string{"db-shared|ora:9161|APP_A|db-b"}) {
		t.Errorf("after the owner's edit = %v, want APP_A handed to db-b", got)
	}

	if err := os.Remove(filepath.Join(dir, "db-b.yaml")); err != nil {
		t.Fatal(err)
	}
	if err := watchReload(m); err != nil {
		t.Fatalf("reload: %v", err)
	}
	if got := scrapePartitionOwners(t, m); len(got) != 0 {
		t.Errorf("after db-b's file is removed = %v, want nothing served", got)
	}
}

// ADR-040: `_partition_owners` is not read in a profile — every tenant bound
// to it would hand the same partitions away, each serving rows for an
// instance it may not scrape. A root platform file's `tenants:` entry for
// one tenant is still read.
func TestPartitionOwnersNotReadInAProfile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeOverlayTree(t, dir, map[string]string{
		"_profiles.yaml": "profiles:\n  shared:\n    _partition_owners:\n" +
			"      - {instance: \"ora:9161\", label: tablespace, value: APP, tenant: db-b}\n",
		"_platform.yaml": "tenants:\n  db-p:\n    _partition_owners:\n" +
			"      - {instance: \"db2:50000\", label: tablespace, value: X, tenant: db-b}\n",
		"db-own.yaml": "tenants:\n  db-own:\n    _profile: shared\n",
		"db-c.yaml":   "tenants:\n  db-c:\n    _profile: shared\n",
		"db-b.yaml":   "tenants:\n  db-b: {}\n",
		"db-p.yaml":   "tenants:\n  db-p: {}\n",
	})
	m, _ := newOverlayManager(t, dir)
	want := []string{"db-p|db2:50000|X|db-b"}
	if got := scrapePartitionOwners(t, m); !reflect.DeepEqual(got, want) {
		t.Errorf("da_partition_owner on /metrics = %v, want %v (the profile's entry served by nobody)", got, want)
	}
}
