package main

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/vencil/tenant-api/internal/gitops"
)

// #4967: --rbac may name a file tracked in the serving tree. When that tree
// was left on a PR branch, startup returns it to base BEFORE loading the
// policy, so the first request is judged by the base branch's _rbac.yaml —
// not the stranded branch's, which would stay in force until the first
// watcher poll.
func TestSettleTreeThenLoadRBAC_LoadsBasePolicyNotStrandedBranch(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	rbacFile := filepath.Join(dir, "_rbac.yaml")
	write := func(body string) {
		t.Helper()
		if err := os.WriteFile(rbacFile, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("groups:\n  - name: base-group\n    tenants: [\"*\"]\n    permissions: [read]\n")
	for _, args := range [][]string{
		{"init", "-q"}, {"config", "user.email", "t@t.com"}, {"config", "user.name", "T"},
		{"add", "."}, {"commit", "-qm", "seed"}, {"branch", "-M", "main"},
		{"checkout", "-q", "-b", "tenant-api/t9/20260101-000000-0000"},
	} {
		runGit(t, append([]string{"-C", dir}, args...)...)
	}
	write("groups:\n  - name: stranded-group\n    tenants: [\"*\"]\n    permissions: [read, write]\n")
	runGit(t, "-C", dir, "commit", "-qam", "stranded proposal")

	w := gitops.NewWriter(dir, dir)
	w.SetBaseBranch("main")
	mgr, err := settleTreeThenLoadRBAC(w, false, dir, dir, rbacFile, nil)
	if err != nil {
		t.Fatalf("settleTreeThenLoadRBAC: %v", err)
	}
	groups := mgr.Get().Groups
	if len(groups) != 1 || groups[0].Name != "base-group" {
		t.Fatalf("loaded groups = %+v, want the base branch's base-group: the policy was read before the tree left the PR branch", groups)
	}
}
