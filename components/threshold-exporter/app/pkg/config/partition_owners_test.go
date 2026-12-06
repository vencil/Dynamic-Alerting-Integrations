package config

// `_partition_owners` (#4391, ADR-040): the reader, the tree judgements and
// what the exporter serves. Tenant names are fixture names.

import (
	"fmt"
	"reflect"
	"strings"
	"testing"
)

const poEntryA = `{instance: "ora:9161", label: tablespace, value: APP_A, tenant: ta}`

// poEntries is a flow list of n entries, each a partition of its own.
func poEntries(n int) string {
	items := make([]string, n)
	for i := range items {
		items[i] = fmt.Sprintf(`{instance: "ora:9161", label: tablespace, value: P%d, tenant: ta}`, i)
	}
	return "[" + strings.Join(items, ", ") + "]"
}

func TestPartitionOwnersOf(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		value   string
		want    []PartitionOwner
		problem string // a substring; "" = read
	}{
		{"one entry", "[" + poEntryA + "]",
			[]PartitionOwner{{Instance: "ora:9161", Label: "tablespace", Value: "APP_A", Tenant: "ta"}}, ""},
		{"block form, in the order written",
			"\n  - instance: ora:9161\n    label: tablespace\n    value: B\n    tenant: tb\n" +
				"  - instance: ora:9161\n    label: tablespace\n    value: A\n    tenant: ta",
			[]PartitionOwner{{"ora:9161", "tablespace", "B", "tb"}, {"ora:9161", "tablespace", "A", "ta"}}, ""},
		{"empty list declares nothing", "[]", nil, ""},
		{"null declares nothing", "null", nil, ""},
		{"a scalar is not a list", "ta", nil, "is not a list"},
		{"a mapping is not a list", poEntryA, nil, "is not a list"},
		{"an entry that is not a mapping", "[ta]", nil, "entry [0] is not a mapping"},
		{"a field missing", `[{instance: x, label: tablespace, value: A}]`, nil, "entry [0] lacks a field"},
		{"an unknown field", `[{instance: x, label: tablespace, value: A, tenant: ta, regex: ".*"}]`, nil,
			"entry [0] has a field other than"},
		{"a number field", `[{instance: x, label: tablespace, value: 5, tenant: ta}]`, nil, "not a non-empty string"},
		{"an empty field", `[{instance: "", label: tablespace, value: A, tenant: ta}]`, nil, "not a non-empty string"},
		{"a label that is not a partition label", `[{instance: x, label: schema, value: A, tenant: ta}]`, nil,
			"entry [0] names a label that is not a partition label"},
		{"a tenant that is not a tenant id", `[{instance: x, label: tablespace, value: A, tenant: "T A"}]`, nil,
			"entry [0] names a tenant that is not a tenant id"},
		{"one partition declared twice, even to the same tenant", "[" + poEntryA + ", " + poEntryA + "]", nil,
			"entries [0] and [1] declare the same partition"},
		{"one partition declared to two tenants",
			"[" + poEntryA + `, {instance: "ora:9161", label: tablespace, value: APP_A, tenant: tb}]`, nil,
			"entries [0] and [1] declare the same partition"},
		{"one entry more than the cap", poEntries(maxPartitionOwnerEntries + 1), nil,
			fmt.Sprintf("it has %d entries, more than the %d", maxPartitionOwnerEntries+1, maxPartitionOwnerEntries)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, problem := partitionOwnersOf(svOf(t, partitionOwnersKey, tc.value))
			if tc.problem == "" {
				if problem != "" || !reflect.DeepEqual(got, tc.want) {
					t.Fatalf("partitionOwnersOf = %v, %q; want %v, read", got, problem, tc.want)
				}
				return
			}
			if !strings.Contains(problem, tc.problem) || got != nil {
				t.Fatalf("partitionOwnersOf = %v, %q; want nothing read and a problem containing %q", got, problem, tc.problem)
			}
		})
	}
}

// The cap itself is read: exactly maxPartitionOwnerEntries entries are all
// read, in the order written.
func TestPartitionOwnersOf_AtTheCap(t *testing.T) {
	t.Parallel()
	got, problem := partitionOwnersOf(svOf(t, partitionOwnersKey, poEntries(maxPartitionOwnerEntries)))
	if problem != "" || len(got) != maxPartitionOwnerEntries || got[len(got)-1].Value != fmt.Sprintf("P%d", maxPartitionOwnerEntries-1) {
		t.Fatalf("partitionOwnersOf at the cap = %d entries, %q; want all %d read", len(got), problem, maxPartitionOwnerEntries)
	}
}

// What the exporter serves, on its own load: a tenant that is not declared,
// or the owner itself, makes the owner's whole value unserved.
func TestResolvePartitionOwners(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name  string
		owner string
		want  []PartitionOwner
	}{
		{"served", "[" + poEntryA + "]", []PartitionOwner{{"ora:9161", "tablespace", "APP_A", "ta"}}},
		{"a tenant no file declares serves none of the value",
			"[" + poEntryA + `, {instance: "ora:9161", label: tablespace, value: APP_Z, tenant: tz}]`, nil},
		{"the owner itself serves none of the value",
			"[" + poEntryA + `, {instance: "ora:9161", label: tablespace, value: SYS, tenant: shared}]`, nil},
		{"a duplicate serves none of the value", "[" + poEntryA + ", " + poEntryA + "]", nil},
		{"more entries than the cap serves none of the value", poEntries(maxPartitionOwnerEntries + 1), nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			writeMergeTree(t, dir, map[string]string{
				"shared.yaml": "tenants:\n  shared:\n    _partition_owners: " + tc.owner + "\n",
				"ta.yaml":     "tenants:\n  ta: {}\n",
			})
			cfg, _, err := LoadDirAt(dir, nil, fixedNow)
			if err != nil {
				t.Fatalf("LoadDirAt: %v", err)
			}
			var got []PartitionOwner
			for _, o := range cfg.ResolvePartitionOwners() {
				if o.Owner != "shared" {
					t.Errorf("served an owner %q that declares nothing", o.Owner)
				}
				got = o.Entries
			}
			if !reflect.DeepEqual(got, tc.want) {
				t.Fatalf("served %v, want %v", got, tc.want)
			}
		})
	}
}

// The write gate (ValidateTenantKeysByTenant, what tenant-api and the
// exporter's load judge) refuses a tenant no file declares and the owner
// itself, judged against every tenant of the tree even on a one-tenant
// layer; WithKnownTenants replaces the tree's tenants for a caller that
// judges one body.
func TestPartitionOwners_WriteGate(t *testing.T) {
	t.Parallel()
	cfgOf := func(owner string) ThresholdConfig {
		return ThresholdConfig{Tenants: map[string]map[string]ScheduledValue{
			"shared": {partitionOwnersKey: svOf(t, partitionOwnersKey, owner)},
			"ta":     {},
		}}
	}
	errsOf := func(c ThresholdConfig) []string { return c.ValidateTenantKeysByTenant().Tenants["shared"].Errors }
	if errs := errsOf(cfgOf("[" + poEntryA + "]")); len(errs) != 0 {
		t.Errorf("a declared tenant is refused: %q", errs)
	}
	unknown := cfgOf(`[{instance: x, label: tablespace, value: A, tenant: tz}]`)
	if errs := errsOf(unknown); len(errs) != 1 || !strings.Contains(errs[0], "a tenant no conf.d file declares") {
		t.Errorf("an undeclared tenant: errors %q", errs)
	}
	if errs := errsOf(unknown.WithKnownTenants([]string{"shared", "tz"})); len(errs) != 0 {
		t.Errorf("WithKnownTenants naming tz still refuses it: %q", errs)
	}
	if errs := errsOf(cfgOf("[" + poEntryA + "]").WithKnownTenants([]string{"shared"})); len(errs) != 1 {
		t.Errorf("WithKnownTenants without ta does not refuse it: %q", errs)
	}
	self := cfgOf(`[{instance: x, label: tablespace, value: A, tenant: shared}]`)
	if errs := errsOf(self); len(errs) != 1 || !strings.Contains(errs[0], "the tenant that declares it") {
		t.Errorf("the owner itself: errors %q", errs)
	}
	dup := cfgOf("[" + poEntryA + ", " + poEntryA + "]")
	if errs := errsOf(dup); len(errs) != 1 || !strings.Contains(errs[0], "declare the same partition") {
		t.Errorf("a duplicate: errors %q", errs)
	}
	over := cfgOf(poEntries(maxPartitionOwnerEntries + 1))
	if errs := errsOf(over); len(errs) != 1 || !strings.Contains(errs[0], "more than the") {
		t.Errorf("more entries than the cap: errors %q", errs)
	}
}

// The shared key verdict's reading (LayerValueProblems, what da-guard
// reports): the tree's tenants decide, in each layer that writes the value,
// and the problem is an error in every layer.
func TestLayerValueProblems_PartitionOwners(t *testing.T) {
	t.Parallel()
	rep := loadForValues(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
		"_platform.yaml": "tenants:\n  tp:\n    _partition_owners: [{instance: x, label: tablespace, value: A, tenant: tz}]\n",
		"ta.yaml":        "tenants:\n  ta: {}\n",
		"tp.yaml":        "tenants:\n  tp: {}\n",
		"shared.yaml":    "tenants:\n  shared:\n    _partition_owners: [" + poEntryA + "]\n",
		"self.yaml":      "tenants:\n  self:\n    _partition_owners: [{instance: x, label: tablespace, value: A, tenant: self}]\n",
	})
	type row struct {
		layerValueRow
		EveryLayer bool
	}
	var got []row
	for _, p := range rep.ValueProblems {
		got = append(got, row{layerValueRow{p.File, p.Layer, p.Owner, p.Key}, p.EveryLayer})
	}
	want := []row{
		{layerValueRow{"_platform.yaml", ValueLayerPlatform, "tp", "_partition_owners"}, true},
		{layerValueRow{"self.yaml", ValueLayerTenant, "self", "_partition_owners"}, true},
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("ValueProblems =\n%+v\nwant\n%+v", got, want)
	}
}
