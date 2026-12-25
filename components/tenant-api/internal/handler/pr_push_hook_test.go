package handler

// The PR-mode writes cut, commit and push their branch in a staging
// worktree; the serving tree never leaves base, so nothing that happens
// around the push can strand it there (the retired BASE_RESTORE_FAILED 500).
//
// The fault is structural and seam-free: a pre-push git hook creates the
// serving tree's .git/index.lock and exits 0, so the push succeeds and any
// later git command on the serving tree's index fails on the held lock —
// which a write that went back to base after the push would meet.

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

// repoWithLockingPrePush builds a git repo on main with the given committed
// files, an origin bare remote, and a pre-push hook that leaves
// .git/index.lock behind. It returns the repo path.
func repoWithLockingPrePush(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for name, content := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	remote := t.TempDir()
	hooks := t.TempDir()
	lockPath := filepath.Join(dir, ".git", "index.lock")
	hook := "#!/bin/sh\n: > '" + lockPath + "'\nexit 0\n"
	if err := testutil.WriteExecutable(filepath.Join(hooks, "pre-push"), []byte(hook), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Remove(lockPath) })
	run := func(args ...string) {
		t.Helper()
		if out, err := exec.Command("git", args...).CombinedOutput(); err != nil {
			t.Skipf("git %v: %v\n%s", args, err, out)
		}
	}
	run("init", "--bare", remote)
	for _, args := range [][]string{
		{"init"}, {"config", "user.email", "t@t.com"}, {"config", "user.name", "T"},
		// Local hooksPath beats any global one, so the hook runs wherever the test does.
		{"config", "core.hooksPath", hooks},
		{"add", "-A"}, {"commit", "--allow-empty", "-m", "seed"}, {"branch", "-M", "main"},
		{"remote", "add", "origin", remote},
	} {
		run(append([]string{"-C", dir}, args...)...)
	}
	return dir
}

// assertServingOnMain checks the serving tree is on main and clean.
func assertServingOnMain(t *testing.T, dir string) {
	t.Helper()
	if head, err := exec.Command("git", "-C", dir, "symbolic-ref", "--short", "HEAD").Output(); err != nil || strings.TrimSpace(string(head)) != "main" {
		t.Errorf("serving HEAD = %q (err %v), want main", head, err)
	}
	if st, _ := exec.Command("git", "-C", dir, "status", "--porcelain").Output(); len(st) != 0 {
		t.Errorf("serving tree not clean:\n%s", st)
	}
}

// PUT in PR mode: the hook's index lock breaks nothing — 200 with a PR/MR
// opened, and the serving tree on main. (A write that checked its branch out
// in the serving tree failed its way back on that lock: 500
// BASE_RESTORE_FAILED with the branch already pushed.)
func TestPutTenant_PRMode_PushHookCannotStrandTheServingTree(t *testing.T) {
	t.Parallel()
	dir := repoWithLockingPrePush(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})
	prCreated := false
	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, head string, labels []string) (*platform.PRInfo, error) {
			prCreated = true
			return &platform.PRInfo{Number: 1, State: "open"}, nil
		},
	}
	rbacMgr := adminRBAC(t)
	h := afterGET(PutTenant, &Deps{Writer: newTestWriter(dir), WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: &mockPlatformTracker{}, RBAC: rbacMgr})
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a",
		bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n"))

	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	rec := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(rec, req)

	if rec.Code != http.StatusOK || !prCreated {
		t.Fatalf("status = %d, PR created = %v; want 200 and a PR; body: %s", rec.Code, prCreated, rec.Body.String())
	}
	assertServingOnMain(t, dir)
}

// The batch likewise: it succeeds, and the serving tree is on main.
func TestBatchTenants_PRMode_PushHookCannotStrandTheServingTree(t *testing.T) {
	t.Parallel()
	dir := repoWithLockingPrePush(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n  mysql_threads_running: 90\n",
		"db-a.yaml":      existingTenantYAML,
	})
	rbacMgr := adminRBAC(t)
	prCreated := false
	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, head string, labels []string) (*platform.PRInfo, error) {
			prCreated = true
			return &platform.PRInfo{Number: 7, State: "open"}, nil
		},
	}
	h := batchRoute(&Deps{
		Writer: newTestWriter(dir), ConfigDir: dir, RBAC: rbacMgr,
		WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: &mockPlatformTracker{},
	})
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch",
		bytes.NewBufferString(`{"operations":[{"tenant_id":"db-a","patch":{"_silent_mode":"warning"}}]}`))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	rec := httptest.NewRecorder()
	rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.Middleware(rbac.PermRead, nil)(h)).ServeHTTP(rec, req)

	if rec.Code != http.StatusOK || !prCreated {
		t.Fatalf("status = %d, PR created = %v; want 200 and a PR; body: %s", rec.Code, prCreated, rec.Body.String())
	}
	assertServingOnMain(t, dir)
}
