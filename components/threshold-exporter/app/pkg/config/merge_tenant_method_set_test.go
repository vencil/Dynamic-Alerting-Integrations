package config

import (
	"reflect"
	"testing"
)

// TestTenantMergeMethodSet pins what a TenantMerge caller can call. A
// TenantMerge resolves per request, so none of its methods may write the
// resolver's lines to the process log, and its key checks judge the tenant
// layer, not the whole display merge (see TenantMerge). Embedding
// ThresholdConfig would promote every ThresholdConfig method — present and
// future — onto TenantMerge with neither property; so no field is embedded,
// and the exported method set is this list. Adding a method means editing
// the list, after making sure the method resolves without the process log.
func TestTenantMergeMethodSet(t *testing.T) {
	t.Parallel()
	typ := reflect.TypeOf(TenantMerge{})
	for i := 0; i < typ.NumField(); i++ {
		if f := typ.Field(i); f.Anonymous {
			t.Errorf("TenantMerge embeds %s: its methods would be promoted onto TenantMerge", f.Type)
		}
	}
	want := []string{
		"Resolve",
		"ResolveAt",
		"SetKnownTenants",
		"ValidateTenantKeys",
		"ValidateTenantKeysByTenant",
	}
	ptr := reflect.TypeOf(&TenantMerge{})
	got := make([]string, 0, ptr.NumMethod())
	for i := 0; i < ptr.NumMethod(); i++ {
		got = append(got, ptr.Method(i).Name) // sorted by reflect
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("TenantMerge's exported methods = %v, want %v", got, want)
	}
}
