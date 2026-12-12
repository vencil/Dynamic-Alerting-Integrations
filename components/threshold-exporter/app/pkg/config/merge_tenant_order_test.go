package config

import (
	"fmt"
	"slices"
	"strings"
	"testing"
)

// ValidateTenantKeys lists a multi-tenant body's findings tenant by tenant
// in tenant-id order, the same on every call.
func TestMergeTenantValidateTenantKeysOrdersTenants(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeMergeTree(t, dir, map[string]string{"_defaults.yaml": "defaults:\n  mysql_connections: 80\n"})
	var body strings.Builder
	body.WriteString("tenants:\n")
	var ids []string
	for i := 0; i < 16; i++ {
		id := fmt.Sprintf("t%02d", i)
		ids = append(ids, id)
		fmt.Fprintf(&body, "  %s:\n    mysql_connections: \"abc\"\n", id)
	}
	m := MergeTenantWithRootDefaults(dir, "t00", []byte(body.String()), fixedNow)
	for run := 0; run < 5; run++ {
		var order []string
		for _, e := range m.ValidateTenantKeys().Errors {
			for _, id := range ids {
				if strings.Contains(e, id) {
					order = append(order, id)
				}
			}
		}
		if run == 0 && len(order) != len(ids) {
			t.Fatalf("premise: want one error per tenant, got %q", m.ValidateTenantKeys().Errors)
		}
		if !slices.Equal(order, ids) {
			t.Fatalf("run %d: errors in tenant order %v, want %v", run, order, ids)
		}
	}
}
