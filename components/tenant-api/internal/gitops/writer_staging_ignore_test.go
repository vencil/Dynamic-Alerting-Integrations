package gitops

// A new tenant file that a .gitignore ABOVE conf.d excludes is refused by
// every write path, as `git add` in the serving worktree refuses it: the
// staging worktree of a PR write and of a batch checks out only conf.d,
// and gets the .gitignore files above it as well (checkoutAncestorIgnores).
// Tenant ids are fixture names (CLAUDE.md #9).

import (
	"context"
	"path/filepath"
	"strings"
	"testing"
)

func TestNewTenantFileIgnoredAboveConfD_IsRefusedByEveryWritePath(t *testing.T) {
	t.Parallel()
	const ignored = "tn-ign-new"
	for _, mode := range append(append([]string{}, allWriteModes...), "WriteBatch") {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			dir := seedTreeRepo(t, map[string]string{
				".gitignore":          "conf.d/tn-ign-*.yaml\n",
				"conf.d/tn-keep.yaml": tenantBody("tn-keep"),
			})
			w := newTestWriter(filepath.Join(dir, "conf.d"), dir)
			head := gitRevParse(t, dir, "HEAD")
			var err error
			if mode == "WriteBatch" {
				body := tenantBody(ignored)
				_, err = w.WriteBatch(context.Background(), []BatchOp{{TenantID: ignored,
					Merge: func([]byte) (string, error) { return body, nil }}}, "op@example.com")
			} else {
				err = writeVia(t, mode, w, ignored)
			}
			if err == nil || !strings.Contains(err.Error(), "conf.d/"+ignored+".yaml is ignored by .gitignore") {
				t.Fatalf("err = %v, want the .gitignore refusal naming conf.d/%s.yaml", err, ignored)
			}
			if got := gitRevParse(t, dir, "HEAD"); got != head {
				t.Errorf("HEAD moved %s → %s", head, got)
			}
			if got := gitOut(t, dir, "ls-remote", "origin", "refs/heads/tenant-api/*"); got != "" {
				t.Errorf("a refused write pushed: %s", got)
			}
		})
	}
}

// The .gitignore files above conf.d do not get in the way of a new tenant
// file they do not exclude, in a PR write and a PR batch.
func TestNewTenantFileNotIgnoredAboveConfD_PRWritesGoThrough(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"WritePR", "WritePRBatch"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			dir := seedTreeRepo(t, map[string]string{
				".gitignore":          "conf.d/tn-ign-*.yaml\n",
				"conf.d/tn-keep.yaml": tenantBody("tn-keep"),
			})
			w := newTestWriter(filepath.Join(dir, "conf.d"), dir)
			if err := writeVia(t, mode, w, "tn-fresh"); err != nil {
				t.Fatalf("err = %v, want a pushed branch", err)
			}
			if got := gitOut(t, dir, "ls-remote", "origin", "refs/heads/tenant-api/*"); got == "" {
				t.Error("no branch pushed")
			}
		})
	}
}
