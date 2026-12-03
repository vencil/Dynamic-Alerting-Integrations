package gitops

// #4391: the write path refuses a `_partition_owners` entry that hands a
// partition to a tenant the conf.d tree does not declare, or to the owner
// itself, or that declares one partition twice — judged against the whole
// tree, not the body and the root platform files alone.

import (
	"os"
	"path/filepath"
	"testing"
)

func TestValidate_PartitionOwners(t *testing.T) {
	t.Parallel()
	entry := func(tenant, value string) string {
		return "      - {instance: \"ora:9161\", label: tablespace, value: " + value + ", tenant: " + tenant + "}\n"
	}
	body := func(entries string) string { return "tenants:\n  po-owner:\n    _partition_owners:\n" + entries }
	cases := []struct {
		name    string
		body    string
		wantErr string // a substring; "" = accepted
	}{
		{"a tenant another file declares", body(entry("po-a", "A")), ""},
		{"a tenant no file declares", body(entry("po-gone", "A")), "a tenant no conf.d file declares"},
		{"the owner itself", body(entry("po-owner", "A")), "the tenant that declares it"},
		{"one partition to two tenants", body(entry("po-a", "A") + entry("po-b", "A")), "declare the same partition"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			for name, doc := range map[string]string{
				"po-a.yaml": "tenants:\n  po-a: {}\n",
				"po-b.yaml": "tenants:\n  po-b: {}\n",
			} {
				if err := os.WriteFile(filepath.Join(dir, name), []byte(doc), 0o644); err != nil {
					t.Fatal(err)
				}
			}
			errs, _ := validate(dir, "po-owner", filepath.Join(dir, "po-owner.yaml"), c.body)
			if c.wantErr == "" {
				if len(errs) != 0 {
					t.Errorf("refused: %q", errs)
				}
				return
			}
			if countSub(errs, c.wantErr) != 1 {
				t.Errorf("errs = %q, want one containing %q", errs, c.wantErr)
			}
		})
	}
}
