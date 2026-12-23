package federation

// Test helpers of the federation handlers. The fixtures with no handler or
// rbac type in them (ConfigDir, InitGitRepo, ChiRequest) are testutil's, shared
// with internal/handler; the rbac ones stay per package because testutil
// cannot import rbac (rbac's own tests import testutil).

import (
	"context"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"sync"
	"testing"

	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/rbac/rbactest"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/testutil"
)

// tenantConfigDir is a conf.d holding a minimal file for each id: since #4601
// a federation token is issued only for a tenant that exists.
func tenantConfigDir(t *testing.T, ids ...string) string {
	t.Helper()
	return testutil.ConfigDir(t, tenantFiles(ids...))
}

// tenantFiles is tenantConfigDir's file map, for helpers that take one.
func tenantFiles(ids ...string) map[string]string {
	files := make(map[string]string, len(ids))
	for _, id := range ids {
		files[id+".yaml"] = "tenants:\n  " + id + ": {}\n"
	}
	return files
}

// newDirState is a directory state store over dir: tests that wrote the old
// conf.d state files there find the records where they always were.
func newDirState(t *testing.T, dir string) statestore.Store {
	t.Helper()
	s, err := statestore.NewDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

// newTestWriter is the Writer a federation handler test wires: a real one
// on configDir, as cmd/server wires every Deps.
func newTestWriter(configDir string) *gitops.Writer {
	return gitopstest.NewWriter(configDir, "")
}

// newTestDeps is the Deps a federation handler test starts from: conf.d at
// dir and a real Writer on it (the handler package's newTestDeps; Deps
// cannot be built in a package both test packages import).
func newTestDeps(dir string) *handler.Deps {
	return &handler.Deps{ConfigDir: dir, Writer: newTestWriter(dir)}
}

func newRBACManager(t *testing.T, yaml string) *rbac.Manager {
	t.Helper()
	if yaml == "" {
		mgr, err := rbac.NewManager("", nil)
		if err != nil {
			t.Fatalf("rbac.NewManager: %v", err)
		}
		return mgr
	}
	_, rbacFile := testutil.MkTempYAML(t, "_rbac.yaml", yaml)
	mgr, err := rbac.NewManager(rbacFile, nil)
	if err != nil {
		t.Fatalf("rbac.NewManager: %v", err)
	}
	return mgr
}

// listTokensRoute is ListFederationTokens behind the query its route
// declares (cmd/server routes_table.go): the handler reads QueryValues(r), which
// only WithQuery fills.
func listTokensRoute(d *handler.Deps) http.HandlerFunc {
	return handler.WithQuery(ListTokensQuery, ListFederationTokens(d)).ServeHTTP
}

func wrapWithRBACMiddleware(handler http.Handler, mgr *rbac.Manager, perm rbac.Permission, tenantIDFn func(*http.Request) string) http.Handler {
	return rbac.ResolveIdentity(rbactest.Identity(mgr))(mgr.Middleware(perm, tenantIDFn)(handler))
}

// setRequestIdentity wraps a request through the RBAC middleware to set context identity.
// This simulates what oauth2-proxy + RBAC middleware would do in production.
func setRequestIdentity(req *http.Request, email string) *http.Request {
	req.Header.Set("X-Forwarded-Email", email)
	req.Header.Set("X-Forwarded-Groups", "platform-admins")
	return req
}

// executeWithRBAC runs handler behind the identity-only RBAC middleware
// (MiddlewareAuthenticated: no grant required), so the request's identity
// reaches the handler's own authorization; there is no open mode to lean on
// (ADR-305 §7).
func executeWithRBAC(t *testing.T, handler http.Handler, req *http.Request) *httptest.ResponseRecorder {
	t.Helper()
	mgr := newRBACManager(t, "")
	wrapped := rbac.ResolveIdentity(rbac.HeaderResolver{})(mgr.MiddlewareAuthenticated()(handler))
	w := httptest.NewRecorder()
	wrapped.ServeHTTP(w, req)
	return w
}

// federationSubsetPath is the path a NEW subset for tenantID gets — the
// default `<id>.yaml` spelling inside the _federation/ directory the
// production resolver scans. Tests plant fixtures through it so the
// directory and the default name are derived from the same confd helpers
// production uses, rather than hand-copied. It is a test helper since
// #1698: production no longer joins a fixed name on the read side — it
// resolves the tenant's actual file (confd.ResolveTenantFile) — so a file
// planted here is exactly what the reader picks for an addressable id.
// For an unaddressable id it is simply the join a predicate-less reader
// would have opened, which is what the sink-guard tests need.
// federationSubsetPath is where a directory state store over stateDir keeps
// tenantID's subset record (#2856: a record, no longer conf.d/_federation/).
func federationSubsetPath(stateDir, tenantID string) string {
	return filepath.Join(stateDir, statestore.SubsetKey(tenantID))
}

// recordingState wraps a Store and records every write's audit notes, so a
// test can see what a write recorded (the --force bypass reason rides there,
// #2856; it used to be a commit trailer).
type recordingState struct {
	statestore.Store
	mu  sync.Mutex
	log []string
}

func (r *recordingState) Mutate(ctx context.Context, key string, m statestore.Meta, t statestore.Transform) (bool, error) {
	r.mu.Lock()
	r.log = append(r.log, m.Notes...)
	r.mu.Unlock()
	return r.Store.Mutate(ctx, key, m, t)
}

func (r *recordingState) notes() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]string(nil), r.log...)
}

// asHandlerFunc is a handler constructor that declares its body
// (*handler.BodyRoute) as the http.HandlerFunc constructor a table holds.
func asHandlerFunc(f func(*handler.Deps) *handler.BodyRoute) func(*handler.Deps) http.HandlerFunc {
	return func(d *handler.Deps) http.HandlerFunc { return f(d).ServeHTTP }
}

// whitelisted reports whether metric is in m's current whitelist snapshot.
func whitelisted(m *fedpolicy.Manager, metric string) bool {
	for _, e := range m.Get().Whitelist {
		if e.Metric == metric {
			return true
		}
	}
	return false
}
