package handler

// DeleteGroup authorizes against the group AS STORED, not the in-memory
// snapshot.
//
// DELETE is the one group operation whose target is the stored object rather
// than something the request supplies, so the member-permission gate and the
// thing being destroyed have to be read from the same bytes. The snapshot is
// not those bytes: groupMgr refreshes only on a write's Reload and on its
// WatchLoop tick (none runs in these tests) — so once the record moves
// underneath it (an out-of-band edit, a concurrent write), it is wrong until
// then.
//
// The middleware here is mounted with PermRead purely to populate the verified
// principal; production mounts DELETE behind the any-tenant write gate
// (cmd/server/routes_table.go).
// This test is about the handler's per-member gate, which is a separate,
// finer-grained check than the route's platform-scope one.

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

// partialWriterRBAC: read everywhere (so the route middleware admits the
// caller and attaches a principal), write on exactly one tenant.
const partialWriterRBAC = `groups:
  - name: readers
    tenants: ["*"]
    permissions: [read]
  - name: owners
    tenants: ["t-owned"]
    permissions: [write]
`

func TestDeleteGroup_AuthorizesStoredMembersNotSnapshot(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	testutil.InitGitRepo(t, configDir)
	path := filepath.Join(configDir, "_groups.yaml")

	writeAndCommit := func(content, msg string) {
		t.Helper()
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
		runGit(t, configDir, "add", "_groups.yaml")
		runGit(t, configDir, "commit", "-m", msg)
	}

	// The snapshot is loaded from a version whose only member the caller owns.
	writeAndCommit("groups:\n  g-x:\n    label: gx\n    members:\n      - t-owned\n", "seed")
	gm := groups.NewManager(testutil.DirStore(configDir))

	// The file then gains a member the caller may NOT write. The snapshot has
	// no way to learn this.
	writeAndCommit("groups:\n  g-x:\n    label: gx\n    members:\n      - t-owned\n      - t-foreign\n", "drift")

	rbacMgr := newRBACManager(t, partialWriterRBAC)
	d := &Deps{State: mustDirState(configDir), Writer: gitopstest.NewWriter(configDir, configDir), Groups: gm, RBAC: rbacMgr}
	h := wrapWithRBACMiddleware(DeleteGroup(d).ServeHTTP, rbacMgr, rbac.PermRead, nil)

	req := testutil.ChiRequest("DELETE", "/api/v1/groups/g-x", "id", "g-x", bytes.NewBuffer(nil))
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "readers,owners")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403 — the stored group holds a member the caller cannot write: %s",
			w.Code, w.Body.String())
	}
	if !strings.Contains(w.Body.String(), "t-foreign") {
		t.Errorf("403 body should name the offending member, got: %s", w.Body.String())
	}

	// And the group must still be there.
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read back: %v", err)
	}
	cfg, err := groups.ParseConfig(raw)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if _, present := cfg.Groups["g-x"]; !present {
		t.Error("the refused delete removed the group anyway")
	}
}

// The control: when the stored member set IS fully writable, the delete goes
// through. Without this, the test above would also pass if the handler simply
// 403'd everything.
func TestDeleteGroup_StoredMembersAllWritableDeletes(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	testutil.InitGitRepo(t, configDir)
	path := filepath.Join(configDir, "_groups.yaml")

	if err := os.WriteFile(path, []byte("groups:\n  g-x:\n    label: gx\n    members:\n      - t-owned\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	runGit(t, configDir, "add", "_groups.yaml")
	runGit(t, configDir, "commit", "-m", "seed")

	rbacMgr := newRBACManager(t, partialWriterRBAC)
	d := &Deps{State: mustDirState(configDir),
		Writer: gitopstest.NewWriter(configDir, configDir),
		Groups: groups.NewManager(testutil.DirStore(configDir)),
		RBAC:   rbacMgr,
	}
	h := wrapWithRBACMiddleware(DeleteGroup(d).ServeHTTP, rbacMgr, rbac.PermRead, nil)

	req := testutil.ChiRequest("DELETE", "/api/v1/groups/g-x", "id", "g-x", bytes.NewBuffer(nil))
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "readers,owners")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200: %s", w.Code, w.Body.String())
	}
	raw, _ := os.ReadFile(path)
	cfg, err := groups.ParseConfig(raw)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if _, present := cfg.Groups["g-x"]; present {
		t.Error("group survived a permitted delete")
	}
}

// #4866: a stored member that names no tenant — the read rule
// (confd.ValidateTenantID) refuses "../x" and "_defaults" — is dropped when
// the record is read, so the owner of the group's one valid member can
// delete it; before, the delete demanded write on those ids too, and nobody
// but a `*` writer could remove the group. A member only the write rule
// refuses is kept and still needs write: TestDeleteGroup_LegacyMemberStillNeedsWrite.
func TestDeleteGroup_InvalidStoredMembersDoNotBlockTheOwner(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, map[string]string{
		"_groups.yaml": "groups:\n  g-x:\n    label: gx\n    members:\n      - t-owned\n      - ../x\n      - _defaults\n      - t-owned\n",
	})

	gm := groups.NewManager(testutil.DirStore(configDir))
	rbacMgr := newRBACManager(t, partialWriterRBAC)
	d := &Deps{State: mustDirState(configDir), Writer: gitopstest.NewWriter(configDir, configDir), Groups: gm, RBAC: rbacMgr}
	h := wrapWithRBACMiddleware(DeleteGroup(d).ServeHTTP, rbacMgr, rbac.PermRead, nil)

	req := testutil.ChiRequest("DELETE", "/api/v1/groups/g-x", "id", "g-x", bytes.NewBuffer(nil))
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "readers,owners")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200 — the only valid member is the caller's: %s", w.Code, w.Body.String())
	}
	data, err := os.ReadFile(filepath.Join(configDir, "_groups.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(data), "g-x") {
		t.Errorf("group still stored after a 200 delete:\n%s", data)
	}
}
