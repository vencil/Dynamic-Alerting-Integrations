package gitops

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// TestWriterRejectsInvalidTenantID (ADR-035): guardTenantID is the one place
// every tenant write method enforces the tenant-id rule (a DNS-1123 label),
// so a caller that skips the handler's confd.ValidateWritableTenantID still cannot
// write such an id. Each method returns ErrInvalidTenantID and writes nothing.
// Before ADR-035 the writer accepted `Team_A` / `UPPER` (#2341 R8 rule).
func TestWriterRejectsInvalidTenantID(t *testing.T) {
	t.Parallel()
	ctx := context.Background()
	body := func(id string) string { return "tenants:\n  " + id + ":\n    cpu: \"1\"\n" }

	cases := []struct {
		name string
		call func(w *Writer, id string) error
	}{
		{"Put", func(w *Writer, id string) error {
			_, err := w.Put(ctx, PutRequest{TenantID: id, Author: "op@example.com", Body: body(id)})
			return err
		}},
		{"Put/RequireBase", func(w *Writer, id string) error {
			// A non-empty base: an empty one is refused before the guard.
			_, err := w.Put(ctx, PutRequest{TenantID: id, Author: "op@example.com", Body: body(id), BaseHash: "any-base-hash", RequireBase: true})
			return err
		}},
		{"WriteBatch", func(w *Writer, id string) error {
			_, err := w.WriteBatch(ctx, []BatchOp{{TenantID: id, Merge: func([]byte) (string, error) {
				return body(id), nil
			}}}, "op@example.com")
			return err
		}},
		{"PutPR", func(w *Writer, id string) error {
			_, err := w.PutPR(ctx, PutRequest{TenantID: id, Author: "op@example.com", Body: body(id)})
			return err
		}},
		{"WritePRBatch", func(w *Writer, id string) error {
			_, err := w.WritePRBatch(ctx, []PRBatchOp{{TenantID: id, Merge: func([]byte) (string, error) {
				return body(id), nil
			}}}, "op@example.com")
			return err
		}},
		{"DryRunValidate", func(w *Writer, id string) error {
			_, _, err := previewDryRun(ctx, w, id, body(id))
			return err
		}},
		{"DryRunValidateBodyOnly", func(_ *Writer, id string) error {
			_, err := DryRunValidateBodyOnly(id, body(id))
			return err
		}},
	}

	for _, id := range []string{"Team_A", "UPPER", "tenant_1", "-x", strings.Repeat("a", 64)} {
		for _, tc := range cases {
			t.Run(tc.name+"/"+id, func(t *testing.T) {
				t.Parallel()
				dir := t.TempDir()
				if tc.name == "WriteBatch" {
					initGitRepo(t, dir) // it reads HEAD before it judges an op
				}
				w := newTestWriter(dir, dir)
				err := tc.call(w, id)
				if !errors.Is(err, ErrInvalidTenantID) {
					t.Fatalf("%s(%q) error = %v, want ErrInvalidTenantID", tc.name, id, err)
				}
				for _, p := range []string{id + ".yaml", filepath.Join("_federation", id+".yaml")} {
					if _, serr := os.Stat(filepath.Join(dir, p)); serr == nil {
						t.Errorf("%s(%q) wrote %s", tc.name, id, p)
					}
				}
			})
		}
	}
}

// TestGuardTenantID_ReservedFirstAndValidPasses: a reserved id keeps its own
// refusal (ErrReservedTenantID, not the rule's), and a DNS-1123 id passes.
func TestGuardTenantID_ReservedFirstAndValidPasses(t *testing.T) {
	t.Parallel()
	if err := guardTenantID("_rbac"); !errors.Is(err, ErrReservedTenantID) {
		t.Errorf("guardTenantID(_rbac) = %v, want ErrReservedTenantID", err)
	}
	for _, id := range []string{"db-a", "a", "010", strings.Repeat("a", 63)} {
		if err := guardTenantID(id); err != nil {
			t.Errorf("guardTenantID(%q) = %v, want nil", id, err)
		}
	}
}
