package handler

// #4682: editing one part of a tenant's file is not refused for a line break
// the file already holds in another; PUT of the whole file is.

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

func TestPutTenantRouting_KeepsALineBreakAlreadyInTheFile(t *testing.T) {
	t.Parallel()
	const old = "tenants:\n  t-a:\n    _metadata:\n      owner: |\n        ops\n    _routing_profile: team-a\n"
	f := &aonFixture{dir: seedGitTree(t, map[string]string{"_defaults.yaml": caDefaults, "t-a.yaml": old})}
	f.deps = &Deps{State: mustDirState(f.dir), Writer: newTestWriter(f.dir), ConfigDir: f.dir,
		RBAC: newRBACManager(t, routingRBAC), WriteMode: WriteModeDirect}
	withFakeGenerator(t, f)
	hash := cfg.ComputeSourceHash([]byte(old))

	put := testutil.ChiRequest("PUT", "/api/v1/tenants/t-a", "id", "t-a",
		bytes.NewBufferString(strings.Replace(old, "team-a", "team-b", 1)))
	put.Header.Set("X-Forwarded-Email", "alice@example.com")
	put.Header.Set("X-Forwarded-Groups", "admins")
	put.Header.Set(BaseHashHeader, hash)
	whole := httptest.NewRecorder()
	wrapWithRBACMiddleware(PutTenant(f.deps).ServeHTTP, f.deps.RBAC, rbac.PermWrite, PathID).ServeHTTP(whole, put)
	if body := whole.Body.String(); whole.Code != http.StatusBadRequest || !strings.Contains(body, "_metadata.owner: its value holds U+000A") {
		t.Errorf("whole file: %d %s, want 400 naming _metadata.owner", whole.Code, body)
	}

	w := putRouting(t, f.deps, "t-a", hash, `{"profile":"team-b","routing":null}`, "admins")
	if w.Code != http.StatusOK {
		t.Fatalf("routing alone: %d %s, want 200", w.Code, w.Body.String())
	}
	got, err := os.ReadFile(filepath.Join(f.dir, "t-a.yaml"))
	if err != nil || !strings.Contains(string(got), "team-b") || !strings.Contains(string(got), "owner: |") {
		t.Errorf("file = %q (%v), want the new profile and the owner kept", got, err)
	}
}
