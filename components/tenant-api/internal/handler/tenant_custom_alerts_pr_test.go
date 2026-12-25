package handler

import (
	"bytes"
	"encoding/json"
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
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// PUT …/custom-alerts in PR write-back mode (#5106): the flow of
// PUT /tenants/{id} (putTenantPR) with the recipes merged into the file.

const caPRBody = `{"custom_alerts":[{"recipe":"threshold","name":"queue_high","metric":"queue_depth","threshold":"1000","window":"5m"}]}`

func putRecipes(t *testing.T, d *Deps, tenantID, hash, group string) *httptest.ResponseRecorder {
	t.Helper()
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+tenantID+"/custom-alerts", "id", tenantID, bytes.NewBufferString(caPRBody))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", group)
	req.Header.Set(BaseHashHeader, hash)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(PutTenantCustomAlerts(d).ServeHTTP, d.RBAC, rbac.PermWrite, PathID).ServeHTTP(w, req)
	return w
}

func TestPutCustomAlerts_PRModeOpensAPR(t *testing.T) {
	t.Parallel()
	local := map[string]string{"_defaults.yaml": caDefaults, "db-a.yaml": caTenantYAML}
	f := newStaleFixture(t, local, nil)
	f.deps.RBAC = newRBACManager(t, caWriteRBAC)
	var title, head string
	f.deps.PRClient = &mockPlatformClient{providerName: "github",
		createPRFunc: func(ti, _, h string, _ []string) (*platform.PRInfo, error) {
			title, head = ti, h
			return &platform.PRInfo{Number: 9, WebURL: "https://example/pr/9", State: "open"}, nil
		}}
	path := filepath.Join(f.dir, "db-a.yaml")
	before := snapshotFile(t, path)
	hash := cfg.ComputeSourceHash(before)

	w := putRecipes(t, f.deps, "db-a", hash, "dba")
	if w.Code != http.StatusOK {
		t.Fatalf("status %d: %s", w.Code, w.Body.String())
	}
	var got PutCustomAlertsResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if got.Status != "pending_review" || got.PRURL != "https://example/pr/9" || got.PRNumber != 9 || got.TenantID != "db-a" || got.Message == "" {
		t.Errorf("answer = %+v", got)
	}
	// Nothing is written yet: the hash for the next edit is the one sent.
	if got.SourceHash != hash {
		t.Errorf("source_hash = %q, want the unchanged %q", got.SourceHash, hash)
	}
	if !strings.Contains(title, "db-a custom alerts") {
		t.Errorf("PR title = %q", title)
	}
	assertFileUnchanged(t, path, before)
	out, err := exec.Command("git", "-C", f.bare, "show", head+":db-a.yaml").CombinedOutput()
	if err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	for _, want := range []string{"queue_high", "# owner: payments-team", `mysql_connections: "70"`} {
		if !strings.Contains(string(out), want) {
			t.Errorf("the PR's file lacks %q:\n%s", want, out)
		}
	}

	// #5106: the recipes the base already has open no second PR.
	runGit(t, f.bare, "update-ref", "refs/heads/main", "refs/heads/"+head)
	runGit(t, f.dir, "pull", "-q", "origin", "main")
	f.deps.PRTracker = &mockPlatformTracker{}
	head = ""
	w = putRecipes(t, f.deps, "db-a", cfg.ComputeSourceHash(snapshotFile(t, path)), "dba")
	if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"no_changes"`) || head != "" {
		t.Errorf("unchanged recipes: status %d, PR head %q: %s", w.Code, head, w.Body.String())
	}
}

// The base branch, not this server's copy, is what the hash is judged on.
func TestPutCustomAlerts_PRModeJudgesTheHashOnTheFreshBase(t *testing.T) {
	t.Parallel()
	moved := strings.Replace(caTenantYAML, `"70"`, `"75"`, 1)
	f := newStaleFixture(t, map[string]string{"_defaults.yaml": caDefaults, "db-a.yaml": caTenantYAML}, map[string]string{"db-a.yaml": moved})
	f.deps.RBAC = newRBACManager(t, caWriteRBAC)
	w := putRecipes(t, f.deps, "db-a", cfg.ComputeSourceHash([]byte(caTenantYAML)), "dba")
	var got map[string]any
	_ = json.Unmarshal(w.Body.Bytes(), &got)
	if w.Code != http.StatusConflict || got["code"] != "CONFLICT" ||
		got["current_source_hash"] != cfg.ComputeSourceHash([]byte(moved)) || f.prOpened {
		t.Errorf("status %d, PR opened %v: %s; want 409 CONFLICT with the base's hash", w.Code, f.prOpened, w.Body.String())
	}
}

// A tenant the base has moved out of the caller's scope is refused there,
// before the hash is judged.
func TestPutCustomAlerts_PRModeJudgesTheScopeOnTheFreshBase(t *testing.T) {
	t.Parallel()
	f := newStaleFixture(t, map[string]string{"_defaults.yaml": freshScopeDefaults, "_profiles.yaml": freshScopeProfiles, "db-a.yaml": freshScopeProduction},
		map[string]string{"db-a.yaml": freshScopeDev})
	f.deps.RBAC = newRBACManager(t, postStateRBAC)
	w := putRecipes(t, f.deps, "db-a", cfg.ComputeSourceHash([]byte(freshScopeProduction)), "admins")
	if w.Code != http.StatusForbidden || strings.Contains(w.Body.String(), "current_source_hash") || f.prOpened {
		t.Errorf("status %d, PR opened %v: %s; want 403 without a hash", w.Code, f.prOpened, w.Body.String())
	}
}

func TestPutCustomAlerts_PRModePendingPR(t *testing.T) {
	t.Parallel()
	f := newStaleFixture(t, map[string]string{"_defaults.yaml": caDefaults, "db-a.yaml": caTenantYAML}, nil)
	f.deps.RBAC = newRBACManager(t, caWriteRBAC)
	hash := cfg.ComputeSourceHash([]byte(caTenantYAML))
	if w := putRecipes(t, f.deps, "db-a", hash, "dba"); w.Code != http.StatusOK {
		t.Fatalf("first: %d %s", w.Code, w.Body.String())
	}
	f.prOpened = false
	w := putRecipes(t, f.deps, "db-a", hash, "dba")
	if w.Code != http.StatusConflict || !strings.Contains(w.Body.String(), "PENDING_PR_EXISTS") ||
		!strings.Contains(w.Body.String(), "https://example/pr/9") || f.prOpened {
		t.Errorf("status %d, PR opened %v: %s; want 409 PENDING_PR_EXISTS with the PR", w.Code, f.prOpened, w.Body.String())
	}
}

// #2972: an uncommitted entry in this server's directory blocks no PR-mode
// write; the base branch is the tree judged.
func TestPutCustomAlerts_PRModeIgnoresUncommittedEntries(t *testing.T) {
	t.Parallel()
	f := newStaleFixture(t, map[string]string{"_defaults.yaml": caDefaults, "db-a.yaml": caTenantYAML}, nil)
	f.deps.RBAC = newRBACManager(t, caWriteRBAC)
	if err := os.Symlink("nowhere", filepath.Join(f.dir, "zz.yaml")); err != nil {
		t.Fatal(err)
	}
	if w := putRecipes(t, f.deps, "db-a", cfg.ComputeSourceHash([]byte(caTenantYAML)), "dba"); w.Code != http.StatusOK || !f.prOpened {
		t.Errorf("status %d, PR opened %v: %s; want 200 and a PR", w.Code, f.prOpened, w.Body.String())
	}
}
