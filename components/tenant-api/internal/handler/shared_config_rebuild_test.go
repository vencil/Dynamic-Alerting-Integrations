package handler

// The groups / views records are single shared objects: every write rewrites
// EVERY entry, not just the one named in the URL. These tests pin that the
// rewrite is computed from the stored record, read inside the store's
// read-modify-write — not from the in-memory snapshot, which refreshes only
// on a Reload or the next WatchLoop tick.
//
// The scenario is not hypothetical: the record lives in a ConfigMap (#2856),
// and an operator's `kubectl edit` changes it without telling this process.
// A rewrite from the stale snapshot would silently delete that edit.

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/testutil"
	"github.com/vencil/tenant-api/internal/views"
)

const rebuildRBAC = `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read, write, admin]
`

func rebuildRequest(t *testing.T, method, path, id, body string) *http.Request {
	t.Helper()
	req := testutil.ChiRequest(method, path, "id", id, bytes.NewBufferString(body))
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	return req
}

func TestPutGroup_RebuildsFromDiskNotSnapshot(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	testutil.InitGitRepo(t, configDir)
	d := &Deps{State: mustDirState(configDir),
		Writer: gitopstest.NewWriter(configDir, configDir),
		Groups: groups.NewManager(testutil.DirStore(configDir)),
		RBAC:   newRBACManager(t, rebuildRBAC),
	}
	h := wrapWithRBACMiddleware(PutGroup(d).ServeHTTP, d.RBAC, rbac.PermWrite, nil)

	put := func(id string) int {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, rebuildRequest(t, "PUT", "/api/v1/groups/"+id, id,
			`{"label":"`+id+`","members":["t-rebuild"]}`))
		return w.Code
	}

	if code := put("g-a"); code != http.StatusOK {
		t.Fatalf("first group: status = %d, want 200", code)
	}

	// An out-of-band edit adds g-b to the stored record; the snapshot does
	// not know.
	outOfBandEdit(t, d.State, "_groups.yaml", func(cur []byte) ([]byte, error) {
		cfg, err := groups.ParseConfig(cur)
		if err != nil {
			return nil, err
		}
		cfg.Groups["g-b"] = groups.Group{Label: "g-b", Members: []string{}}
		return groups.MarshalConfig(cfg)
	})
	assertGroupIDs(t, configDir, "g-a", "g-b")

	// A later edit to an unrelated group must not resurrect the stale
	// snapshot's view of the world.
	if code := put("g-c"); code != http.StatusOK {
		t.Fatalf("third group: status = %d, want 200", code)
	}
	assertGroupIDs(t, configDir, "g-a", "g-b", "g-c")
}

func TestDeleteGroup_RemovesOnlyItsOwnEntry(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	testutil.InitGitRepo(t, configDir)
	d := &Deps{State: mustDirState(configDir),
		Writer: gitopstest.NewWriter(configDir, configDir),
		Groups: groups.NewManager(testutil.DirStore(configDir)),
		RBAC:   newRBACManager(t, rebuildRBAC),
	}
	put := wrapWithRBACMiddleware(PutGroup(d).ServeHTTP, d.RBAC, rbac.PermWrite, nil)
	del := wrapWithRBACMiddleware(DeleteGroup(d).ServeHTTP, d.RBAC, rbac.PermWrite, nil)

	for _, id := range []string{"g-a", "g-b"} {
		w := httptest.NewRecorder()
		put.ServeHTTP(w, rebuildRequest(t, "PUT", "/api/v1/groups/"+id, id,
			`{"label":"`+id+`","members":["t-rebuild"]}`))
		if w.Code != http.StatusOK {
			t.Fatalf("seed %s: status = %d", id, w.Code)
		}
	}

	w := httptest.NewRecorder()
	del.ServeHTTP(w, rebuildRequest(t, "DELETE", "/api/v1/groups/g-a", "g-a", ""))
	if w.Code != http.StatusOK {
		t.Fatalf("delete: status = %d, want 200: %s", w.Code, w.Body.String())
	}
	assertGroupIDs(t, configDir, "g-b")
}

func TestPutView_RebuildsFromDiskNotSnapshot(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	testutil.InitGitRepo(t, configDir)
	d := &Deps{State: mustDirState(configDir),
		Writer: gitopstest.NewWriter(configDir, configDir),
		Views:  views.NewManager(testutil.DirStore(configDir)),
		RBAC:   newRBACManager(t, rebuildRBAC),
	}
	h := wrapWithRBACMiddleware(PutView(d).ServeHTTP, d.RBAC, rbac.PermWrite, nil)

	put := func(id string) int {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, rebuildRequest(t, "PUT", "/api/v1/views/"+id, id,
			`{"label":"`+id+`","filters":{"tier":"gold"}}`))
		return w.Code
	}

	if code := put("v-a"); code != http.StatusOK {
		t.Fatalf("first view: status = %d, want 200", code)
	}
	outOfBandEdit(t, d.State, "_views.yaml", func(cur []byte) ([]byte, error) {
		cfg, err := views.ParseConfig(cur)
		if err != nil {
			return nil, err
		}
		cfg.Views["v-b"] = views.View{Label: "v-b", Filters: map[string]string{"tier": "gold"}}
		return views.MarshalConfig(cfg)
	})
	if code := put("v-c"); code != http.StatusOK {
		t.Fatalf("third view: status = %d, want 200", code)
	}
	assertViewIDs(t, configDir, "v-a", "v-b", "v-c")
}

func assertGroupIDs(t *testing.T, configDir string, want ...string) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(configDir, "_groups.yaml"))
	if err != nil {
		t.Fatalf("read _groups.yaml: %v", err)
	}
	cfg, err := groups.ParseConfig(raw)
	if err != nil {
		t.Fatalf("parse _groups.yaml: %v", err)
	}
	assertKeySet(t, "_groups.yaml", keysOfGroups(cfg), want)
}

func assertViewIDs(t *testing.T, configDir string, want ...string) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(configDir, "_views.yaml"))
	if err != nil {
		t.Fatalf("read _views.yaml: %v", err)
	}
	cfg, err := views.ParseConfig(raw)
	if err != nil {
		t.Fatalf("parse _views.yaml: %v", err)
	}
	assertKeySet(t, "_views.yaml", keysOfViews(cfg), want)
}

func keysOfGroups(cfg *groups.GroupsConfig) map[string]bool {
	out := make(map[string]bool, len(cfg.Groups))
	for k := range cfg.Groups {
		out[k] = true
	}
	return out
}

func keysOfViews(cfg *views.ViewsConfig) map[string]bool {
	out := make(map[string]bool, len(cfg.Views))
	for k := range cfg.Views {
		out[k] = true
	}
	return out
}

func assertKeySet(t *testing.T, file string, got map[string]bool, want []string) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s holds %d entries %v, want %d %v", file, len(got), got, len(want), want)
	}
	for _, id := range want {
		if !got[id] {
			t.Errorf("%s is missing %q (has %v)", file, id, got)
		}
	}
}

// outOfBandEdit rewrites the stored record, bypassing the handler and its
// manager's snapshot — what `kubectl edit` on the state ConfigMap does.
func outOfBandEdit(t *testing.T, st statestore.Store, key string, edit statestore.Transform) {
	t.Helper()
	if _, err := st.Mutate(context.Background(), key, statestore.Meta{}, edit); err != nil {
		t.Fatal(err)
	}
}
