package main

// The /metrics half of namespace_tenants (ADR-402): da_tenant_namespace,
// read off a real scrape and reloaded with the tree.

import (
	"reflect"
	"sort"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

func scrapeTenantNamespaces(t *testing.T, m *ConfigManager) []string {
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
		if mf.GetName() != "da_tenant_namespace" {
			continue
		}
		for _, metric := range mf.GetMetric() {
			labels := map[string]string{}
			for _, l := range metric.GetLabel() {
				labels[l.GetName()] = l.GetValue()
			}
			out = append(out, labels["tenant"]+"|"+labels["tenant_namespace"])
		}
	}
	sort.Strings(out)
	return out
}

func TestTenantNamespacesOnMetrics(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	const carrier = "defaults:\n  mysql_connections: 80\n"
	writeOverlayTree(t, dir, map[string]string{
		"_defaults.yaml": carrier + "namespace_tenants:\n  shop-read: shop\n  shop-write: shop\n",
		"shop.yaml":      "tenants:\n  shop: {}\n",
		// A tenant file claiming a namespace is not read.
		"evil.yaml": "namespace_tenants:\n  shop-read: evil\ntenants:\n  evil: {}\n",
	})
	m := NewConfigManager(dir)
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	if got, want := scrapeTenantNamespaces(t, m), []string{"evil|evil", "shop|shop-read", "shop|shop-write"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	writeOverlayTree(t, dir, map[string]string{"_defaults.yaml": carrier})
	if err := m.Load(); err != nil {
		t.Fatalf("reload: %v", err)
	}
	if got, want := scrapeTenantNamespaces(t, m), []string{"evil|evil", "shop|shop"}; !reflect.DeepEqual(got, want) {
		t.Errorf("after the entries are removed: got %v, want %v", got, want)
	}
}
