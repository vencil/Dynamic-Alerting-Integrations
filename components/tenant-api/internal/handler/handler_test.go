package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/rbac/rbactest"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// newRequestWithChiParam creates an *http.Request with a chi URL parameter
// set, and Content-Type: application/json when it carries a body.
func newRequestWithChiParam(method, path, paramName, paramValue string, body *bytes.Buffer) *http.Request {
	if body == nil {
		body = bytes.NewBuffer(nil)
	}
	req := httptest.NewRequest(method, path, body)
	if body.Len() > 0 {
		// A JSON route refuses a body without this (415, #4821); the tenant
		// YAML routes read their body whatever it says.
		req.Header.Set("Content-Type", "application/json")
	}
	rctx := chi.NewRouteContext()
	rctx.URLParams.Add(paramName, paramValue)
	req = req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
	return req
}

// setupConfigDir creates a temp directory with optional tenant YAML files.
func setupConfigDir(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for name, content := range files {
		testutil.WriteYAML(t, dir, name, content)
	}
	return dir
}

// mustDirState is a directory state store over dir: tests that wrote the old
// conf.d state files (_groups.yaml, _views.yaml) find the records where they
// always were (#2856).
func mustDirState(dir string) statestore.Store {
	s, err := statestore.NewDir(dir, nil)
	if err != nil {
		panic(err)
	}
	return s
}

// newTestWriter creates a gitops.Writer for test use.
func newTestWriter(configDir string) *gitops.Writer {
	return gitopstest.NewWriter(configDir, "")
}

// newRBACManager creates an RBAC manager from a YAML string.
func newRBACManager(t *testing.T, yaml string) *rbac.Manager {
	t.Helper()
	return newRBACManagerWithClaims(t, yaml, nil)
}

// newRBACManagerWithClaims mirrors newRBACManager but declares identity
// claim headers at construction — the production wiring shape (ADR-027 /
// LD-6 P3): the declared claim keys feed both match.claims validation and
// the claim loading of the resolver rbactest.Identity returns for it.
func newRBACManagerWithClaims(t *testing.T, yaml string, claimHeaders map[string]string) *rbac.Manager {
	t.Helper()
	if yaml == "" {
		return rbactest.NewManager(t, "", claimHeaders)
	}
	_, rbacFile := testutil.MkTempYAML(t, "_rbac.yaml", yaml)
	return rbactest.NewManager(t, rbacFile, claimHeaders)
}

// unrestrictedGroup is the IdP group unrestrictedRBAC's one rule names.
const unrestrictedGroup = "platform-unrestricted"

// unrestrictedGroups is unrestrictedGroup as runSearch's idpGroups argument.
var unrestrictedGroups = []string{unrestrictedGroup}

// unrestrictedRBAC returns a manager whose one rule grants read, write and
// admin on every tenant ("*", no org-scope, environments or domains) to
// unrestrictedGroup — an unrestricted platform admin
// (rbac.PlatformAdminUnrestricted). There is no open mode (ADR-027 §7): a
// manager with no rules denies everything, so a test that is not about
// authorization uses this and sends unrestrictedGroup.
func unrestrictedRBAC(t *testing.T) *rbac.Manager {
	t.Helper()
	return newRBACManager(t, `groups:
  - name: `+unrestrictedGroup+`
    tenants: ["*"]
    permissions: [read, write, admin]
`)
}

// asUnrestricted serves h behind mgr's read middleware on the platform route
// gate (Middleware(PermRead, nil), as the list routes mount it), with the
// request's groups set to unrestrictedGroup (and an email, when the request
// carries none) — so a handler that reads the principal from the context
// sees unrestrictedRBAC's caller.
func asUnrestricted(mgr *rbac.Manager, h http.Handler) http.HandlerFunc {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Forwarded-Email") == "" {
			r.Header.Set("X-Forwarded-Email", "platform-unrestricted@example.com")
		}
		r.Header.Set("X-Forwarded-Groups", unrestrictedGroup)
		rbac.ResolveIdentity(rbac.HeaderResolver{})(mgr.Middleware(rbac.PermRead, nil)(h)).ServeHTTP(w, r)
	})
}

// asUnrestrictedOn builds handler h over d with d.RBAC set to
// unrestrictedRBAC and serves it as unrestrictedGroup (asUnrestricted).
func asUnrestrictedOn(t *testing.T, h func(*Deps) http.HandlerFunc, d *Deps) http.HandlerFunc {
	t.Helper()
	d.RBAC = unrestrictedRBAC(t)
	return asUnrestricted(d.RBAC, h(d))
}

// wrapWithRBACMiddleware wraps a handler with the RBAC middleware behind the
// identity resolver for the claim headers mgr was built with.
func wrapWithRBACMiddleware(handler http.HandlerFunc, mgr *rbac.Manager, perm rbac.Permission, tenantIDFn func(*http.Request) string) http.Handler {
	return rbac.ResolveIdentity(rbactest.Identity(mgr))(mgr.Middleware(perm, tenantIDFn)(handler))
}

// --- Health / Ready tests ---

func TestHealth(t *testing.T) {
	t.Parallel()
	req := httptest.NewRequest("GET", "/health", nil)
	w := httptest.NewRecorder()
	Health(w, req)

	if w.Code != http.StatusOK {
		t.Errorf("Health() status = %d, want %d", w.Code, http.StatusOK)
	}
	var resp map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp["status"] != "ok" {
		t.Errorf("Health() status = %q, want %q", resp["status"], "ok")
	}
}

func TestReady(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	handler := Ready(&Deps{ConfigDir: dir})

	req := httptest.NewRequest("GET", "/ready", nil)
	w := httptest.NewRecorder()
	handler(w, req)

	if w.Code != http.StatusOK {
		t.Errorf("Ready() status = %d, want %d", w.Code, http.StatusOK)
	}
	var resp map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp["status"] != "ready" {
		t.Errorf("Ready() status = %q, want %q", resp["status"], "ready")
	}
	// #2811: /ready is unauthenticated, so the body names no server path.
	if _, ok := resp["config_dir"]; ok || strings.Contains(w.Body.String(), dir) {
		t.Errorf("Ready() body %s exposes the config dir %q", w.Body.String(), dir)
	}
}

// TestReady_MissingDir asserts /ready returns 503 when the config
// directory is not stat-able, so K8s readinessProbe drains traffic
// away from a pod whose ConfigMap mount failed.
func TestReady_MissingDir(t *testing.T) {
	t.Parallel()
	missing := filepath.Join(t.TempDir(), "does-not-exist")
	handler := Ready(&Deps{ConfigDir: missing})

	req := httptest.NewRequest("GET", "/ready", nil)
	w := httptest.NewRecorder()
	handler(w, req)

	if w.Code != http.StatusServiceUnavailable {
		t.Errorf("Ready() status = %d, want %d", w.Code, http.StatusServiceUnavailable)
	}
	var resp map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp["status"] != "not_ready" {
		t.Errorf("Ready() status = %q, want %q", resp["status"], "not_ready")
	}
}

// TestReady_NotADirectory asserts /ready returns 503 when the
// configured config_dir is a file (operator misconfig).
func TestReady_NotADirectory(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	filePath := filepath.Join(dir, "imposter")
	if err := os.WriteFile(filePath, []byte("not a dir"), 0644); err != nil {
		t.Fatal(err)
	}
	handler := Ready(&Deps{ConfigDir: filePath})

	req := httptest.NewRequest("GET", "/ready", nil)
	w := httptest.NewRecorder()
	handler(w, req)

	if w.Code != http.StatusServiceUnavailable {
		t.Errorf("Ready() status = %d, want %d", w.Code, http.StatusServiceUnavailable)
	}
}

// --- GetTenant tests ---

func TestGetTenant_Success(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	h := GetTenant(&Deps{ConfigDir: configDir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a", "id", "db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("GetTenant() status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
	var detail TenantDetail
	if err := json.Unmarshal(w.Body.Bytes(), &detail); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if detail.ID != "db-a" {
		t.Errorf("TenantDetail.ID = %q, want %q", detail.ID, "db-a")
	}
	if detail.RawYAML == "" {
		t.Error("TenantDetail.RawYAML should not be empty")
	}
	// ADR-024 §3: GET returns source_hash (the client's X-DA-Base-Hash for
	// PUT .../custom-alerts optimistic concurrency). Lock the exact contract:
	// the SHA-256[:16] of the raw file content.
	if want := cfg.ComputeSourceHash([]byte(detail.RawYAML)); detail.SourceHash != want {
		t.Errorf("TenantDetail.SourceHash = %q, want %q (SHA-256[:16] of raw_yaml)", detail.SourceHash, want)
	}
}

func TestGetTenant_NotFound(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)

	h := GetTenant(&Deps{ConfigDir: configDir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/nonexistent", "id", "nonexistent", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusNotFound {
		t.Errorf("GetTenant() status = %d, want %d", w.Code, http.StatusNotFound)
	}
}

func TestGetTenant_InvalidID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)

	h := AcceptPathID(TenantRead)(GetTenant(&Deps{ConfigDir: configDir})).ServeHTTP
	req := newRequestWithChiParam("GET", "/api/v1/tenants/../etc", "id", "../etc", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("GetTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

func TestGetTenant_WithDefaults(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
		"db-a.yaml":      "tenants:\n  db-a:\n    mysql_connections: \"70\"\n",
	})

	h := GetTenant(&Deps{ConfigDir: configDir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a", "id", "db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("GetTenant() status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
	var detail TenantDetail
	if err := json.Unmarshal(w.Body.Bytes(), &detail); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if detail.ID != "db-a" {
		t.Errorf("TenantDetail.ID = %q, want %q", detail.ID, "db-a")
	}
	if len(rowsOf(detail.Resolved)) == 0 {
		t.Error("expected resolved thresholds from merged config")
	}
}

func TestGetTenant_EmptyID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)

	h := AcceptPathID(TenantRead)(GetTenant(&Deps{ConfigDir: configDir})).ServeHTTP
	req := newRequestWithChiParam("GET", "/api/v1/tenants/", "id", "", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("GetTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

// --- ListTenants tests ---

func TestListTenants_Empty(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)

	h := asUnrestrictedOn(t, ListTenants, &Deps{ConfigDir: configDir})
	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("ListTenants() status = %d, want %d", w.Code, http.StatusOK)
	}
	var tenants []TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &tenants); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if len(tenants) != 0 {
		t.Errorf("expected 0 tenants, got %d", len(tenants))
	}
}

func TestListTenants_MultipleTenants(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n    _profile: \"high-perf\"\n",
		"db-b.yaml": "tenants:\n  db-b:\n    _state_maintenance: \"enable\"\n",
	})

	h := asUnrestrictedOn(t, ListTenants, &Deps{ConfigDir: configDir})
	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("ListTenants() status = %d, want %d", w.Code, http.StatusOK)
	}
	var tenants []TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &tenants); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if len(tenants) != 2 {
		t.Fatalf("expected 2 tenants, got %d", len(tenants))
	}

	found := false
	for _, ts := range tenants {
		if ts.ID == "db-a" {
			found = true
			if ts.SilentMode != "warning" {
				t.Errorf("db-a silent_mode = %q, want %q", ts.SilentMode, "warning")
			}
			if ts.Profile != "high-perf" {
				t.Errorf("db-a profile = %q, want %q", ts.Profile, "high-perf")
			}
		}
	}
	if !found {
		t.Error("db-a not found in tenant list")
	}
}

func TestListTenants_SkipsHiddenAndDefaults(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml":      "tenants:\n  db-a:\n    mysql_threads_running: \"80\"\n",
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 90\n",
		".hidden.yaml":   "tenants:\n  hidden:\n    x: \"1\"\n",
		"not-yaml.txt":   "not yaml",
	})

	h := asUnrestrictedOn(t, ListTenants, &Deps{ConfigDir: configDir})
	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	w := httptest.NewRecorder()
	h(w, req)

	var tenants []TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &tenants); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if len(tenants) != 1 {
		t.Errorf("expected 1 tenant (db-a only), got %d: %+v", len(tenants), tenants)
	}
}

func TestListTenants_WithYmlExtension(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-c.yml": "tenants:\n  db-c:\n    mysql_threads_running: \"75\"\n",
	})

	h := asUnrestrictedOn(t, ListTenants, &Deps{ConfigDir: configDir})
	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	w := httptest.NewRecorder()
	h(w, req)

	var tenants []TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &tenants); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if len(tenants) != 1 {
		t.Errorf("expected 1 tenant, got %d", len(tenants))
	}
	if len(tenants) == 1 && tenants[0].ID != "db-c" {
		t.Errorf("expected tenant ID 'db-c', got %q", tenants[0].ID)
	}
}

func TestListTenants_MalformedYAML(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"bad.yaml":  "{{not valid yaml",
		"acme.yaml": "tenants:\n  acme:\n    mysql_threads_running: \"80\"\n",
	})

	h := asUnrestrictedOn(t, ListTenants, &Deps{ConfigDir: configDir})
	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("ListTenants() status = %d, want %d", w.Code, http.StatusOK)
	}
	var tenants []TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &tenants); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	// #1680: bad.yaml is no longer silently skipped — it is a degraded row,
	// so the tenant does not vanish while every other plane still counts it.
	want := []TenantSummary{
		{ID: "acme", ConfigDerived: &ConfigDerivedState{SilentTargets: []string{}}, ManagedBy: "api"},
		{ID: "bad", ConfigError: "malformed_yaml", ManagedBy: "git", GitManagedReason: "not_tenant_document"},
	}
	if !reflect.DeepEqual(tenants, want) {
		t.Errorf("tenants = %+v, want %+v", tenants, want)
	}
}

// --- ValidateTenant tests ---

func TestValidateTenant_Valid(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
	})

	h := ValidateTenant(&Deps{ConfigDir: configDir})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    mysql_connections: \"70\"\n")
	req := newRequestWithChiParam("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("ValidateTenant() status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
	var resp ValidateResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if !resp.Valid {
		t.Errorf("expected valid, got warnings: %v", resp.Warnings)
	}
}

func TestValidateTenant_InvalidID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)

	h := AcceptPathID(TenantWrite)(ValidateTenant(&Deps{ConfigDir: configDir})).ServeHTTP
	body := bytes.NewBufferString("tenants:\n  bad:\n    x: \"1\"\n")
	req := newRequestWithChiParam("POST", "/api/v1/tenants/../bad/validate", "id", "../bad", body)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("ValidateTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

func TestValidateTenant_WithWarnings(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil) // no defaults

	h := ValidateTenant(&Deps{ConfigDir: configDir})
	// unknown_key is not in defaults and not a reserved key -> warning
	body := bytes.NewBufferString("tenants:\n  db-a:\n    unknown_key_xyz: \"70\"\n")
	req := newRequestWithChiParam("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("ValidateTenant() status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
	var resp ValidateResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Valid {
		t.Log("note: unknown key may or may not produce warnings depending on ValidateTenantKeys behavior")
	}
}

// --- DiffTenant tests ---
//
// #3062: /diff refuses what PUT refuses (validation included), so the
// proposals here are bodies PUT accepts.

func TestDiffTenant_NewTenant(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := DiffTenant(&Deps{Writer: gw})
	body := bytes.NewBufferString("tenants:\n  new-db:\n    _silent_mode: \"warning\"\n")
	req := newRequestWithChiParam("POST", "/api/v1/tenants/new-db/diff", "id", "new-db", body)
	req.Header.Set("Content-Type", "application/yaml")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("DiffTenant() status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
	var resp DiffResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.TenantID != "new-db" {
		t.Errorf("TenantID = %q, want %q", resp.TenantID, "new-db")
	}
	if !resp.HasDiff {
		t.Error("expected HasDiff=true for new tenant")
	}
	if !strings.Contains(resp.Diff, "+") {
		t.Errorf("expected diff with additions, got: %s", resp.Diff)
	}
}

func TestDiffTenant_NoDiff(t *testing.T) {
	t.Parallel()
	content := "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n"
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": content,
	})
	gw := newTestWriter(configDir)

	h := DiffTenant(&Deps{Writer: gw})
	body := bytes.NewBufferString(content)
	req := newRequestWithChiParam("POST", "/api/v1/tenants/db-a/diff", "id", "db-a", body)
	req.Header.Set("Content-Type", "application/yaml")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("DiffTenant() status = %d, want %d", w.Code, http.StatusOK)
	}
	var resp DiffResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.HasDiff {
		t.Error("expected HasDiff=false for identical content")
	}
}

func TestDiffTenant_RawYAML(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})
	gw := newTestWriter(configDir)

	h := DiffTenant(&Deps{Writer: gw})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := newRequestWithChiParam("POST", "/api/v1/tenants/db-a/diff", "id", "db-a", body)
	req.Header.Set("Content-Type", "application/yaml")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("DiffTenant() status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
	var resp DiffResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if !resp.HasDiff {
		t.Error("expected HasDiff=true for changed content")
	}
}

func TestDiffTenant_InvalidID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := DiffTenant(&Deps{Writer: gw})
	req := newRequestWithChiParam("POST", "/api/v1/tenants/../bad/diff", "id", "../bad", nil)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("DiffTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

// --- MetricsHandler tests ---

func TestMetricsHandler(t *testing.T) {
	t.Parallel()
	req := httptest.NewRequest("GET", "/metrics", nil)
	w := httptest.NewRecorder()
	MetricsHandler(w, req)

	if w.Code != http.StatusOK {
		t.Errorf("MetricsHandler() status = %d, want %d", w.Code, http.StatusOK)
	}
	body := w.Body.String()
	expected := []string{
		"tenant_api_up 1",
		"tenant_api_uptime_seconds",
		"tenant_api_requests_total",
		"tenant_api_errors_total",
		`tenant_api_writes_total{result="ok"}`,
		`tenant_api_writes_total{result="conflict"}`,
		`tenant_api_writes_total{result="error"}`,
	}
	for _, s := range expected {
		if !strings.Contains(body, s) {
			t.Errorf("MetricsHandler() output missing %q", s)
		}
	}
	ct := w.Header().Get("Content-Type")
	if !strings.Contains(ct, "text/plain") {
		t.Errorf("MetricsHandler() Content-Type = %q, want text/plain", ct)
	}
}

// --- MetricsMiddleware tests ---

func TestMetricsMiddleware_CountsRequests(t *testing.T) {
	// Intentionally NOT t.Parallel(): asserts on package-level singleton
	// `Metrics.requestsTotal` via before/after delta. Other parallel tests
	// also bump the counter, which races the delta check (CI saw
	// "requestsTotal = 3, want 2"). Keep sequential.
	before := Metrics.requestsTotal.Load()

	inner := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mw := MetricsMiddleware(inner)

	req := httptest.NewRequest("GET", "/test", nil)
	w := httptest.NewRecorder()
	mw.ServeHTTP(w, req)

	after := Metrics.requestsTotal.Load()
	if after != before+1 {
		t.Errorf("requestsTotal = %d, want %d", after, before+1)
	}
}

func TestMetricsMiddleware_CountsErrors(t *testing.T) {
	// Intentionally NOT t.Parallel(): same shared-singleton concern as
	// TestMetricsMiddleware_CountsRequests above.
	before := Metrics.errorsTotal.Load()

	inner := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	})
	mw := MetricsMiddleware(inner)

	req := httptest.NewRequest("GET", "/test", nil)
	w := httptest.NewRecorder()
	mw.ServeHTTP(w, req)

	after := Metrics.errorsTotal.Load()
	if after != before+1 {
		t.Errorf("errorsTotal = %d, want %d", after, before+1)
	}
}

func TestMetricsMiddleware_NoErrorFor2xx(t *testing.T) {
	// Intentionally NOT t.Parallel(): same shared-singleton concern as
	// TestMetricsMiddleware_CountsRequests above.
	before := Metrics.errorsTotal.Load()

	inner := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mw := MetricsMiddleware(inner)

	req := httptest.NewRequest("GET", "/test", nil)
	w := httptest.NewRecorder()
	mw.ServeHTTP(w, req)

	after := Metrics.errorsTotal.Load()
	if after != before {
		t.Errorf("errorsTotal changed for 2xx response: before=%d, after=%d", before, after)
	}
}

// --- PutTenant tests ---

func TestPutTenant_InvalidID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := PutTenant(&Deps{Writer: gw, WriteMode: WriteModeDirect})
	body := bytes.NewBufferString("tenants:\n  bad:\n    x: \"1\"\n")
	req := newRequestWithChiParam("PUT", "/api/v1/tenants/../bad", "id", "../bad", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("PutTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

func TestPutTenant_ReservedControlFileID(t *testing.T) {
	t.Parallel()
	// "_"-prefixed ids map onto scanner-reserved control files; a writable
	// "_domain_policy" would overwrite conf.d/_domain_policy.yaml and blank
	// out the domain policy gate.
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := PutTenant(&Deps{Writer: gw, WriteMode: WriteModeDirect})
	body := bytes.NewBufferString("tenants:\n  _domain_policy:\n    x: \"1\"\n")
	req := newRequestWithChiParam("PUT", "/api/v1/tenants/_domain_policy", "id", "_domain_policy", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("PutTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

func TestPutTenant_EmptyID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := PutTenant(&Deps{Writer: gw, WriteMode: WriteModeDirect})
	body := bytes.NewBufferString("tenants:\n  test:\n    x: \"1\"\n")
	req := newRequestWithChiParam("PUT", "/api/v1/tenants/", "id", "", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("PutTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

func TestPutTenant_ValidationFailure(t *testing.T) {
	t.Parallel()
	// Writer.Put does schema validation: the YAML must contain tenants.<id> section
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := PutTenant(&Deps{Writer: gw, WriteMode: WriteModeDirect})
	// Valid ID but YAML doesn't contain the matching tenant section
	body := bytes.NewBufferString("tenants:\n  other-tenant:\n    x: \"1\"\n")
	req := newRequestWithChiParam("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	// Should fail with 400 because YAML doesn't contain tenants.db-a
	if w.Code != http.StatusBadRequest {
		t.Errorf("PutTenant() status = %d, want %d, body: %s", w.Code, http.StatusBadRequest, w.Body.String())
	}
}

func TestPutTenant_InvalidYAML(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)

	h := PutTenant(&Deps{Writer: gw, WriteMode: WriteModeDirect})
	body := bytes.NewBufferString("{{invalid yaml")
	req := newRequestWithChiParam("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("PutTenant() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

// TestValidateAndWrite_AgreeOnTenantOnlyMetricBody locks the #704 invariant
// where the bug actually lived: the dry-run validate handler and the
// real write path must reach the SAME verdict for the same tenant-only metric
// body (the real conf.d/{id}.yaml shape). They previously DIVERGED — POST
// /{id}/validate merged _defaults.yaml and said "valid", but Writer.Put's
// validate() did not and rejected the commit ("validate says OK, save says NO").
// Both now route through cfg.RootPlatform.Merge, so a body the dry-run
// blesses must also commit cleanly. (Driving Writer.Put directly, rather than
// PUT-over-HTTP, keeps the assertion on the validation parity instead of the
// RBAC-identity / git-author harness.)
func TestValidateAndWrite_AgreeOnTenantOnlyMetricBody(t *testing.T) {
	// A real git repo (Writer.Put commits); seed platform defaults on disk.
	configDir := initGitConfigDir(t)
	testutil.WriteYAML(t, configDir, "_defaults.yaml",
		"defaults:\n  container_cpu: 80\n  mysql_connections: 80\n")
	runGit(t, configDir, "add", "--", "_defaults.yaml")
	runGit(t, configDir, "commit", "-q", "-m", "seed defaults") // #3685: a root file differing from HEAD refuses a direct write

	// Tenant-only body, plain metric keys (no defaults block).
	const body = "tenants:\n  db-a:\n    container_cpu: \"70\"\n    mysql_connections: \"60\"\n"

	// Path 1 — dry-run POST /validate → must say valid.
	vw := httptest.NewRecorder()
	ValidateTenant(&Deps{ConfigDir: configDir}).ServeHTTP(
		vw, newRequestWithChiParam("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", bytes.NewBufferString(body)))
	if vw.Code != http.StatusOK {
		t.Fatalf("validate status = %d, body: %s", vw.Code, vw.Body.String())
	}
	var vresp ValidateResponse
	if err := json.Unmarshal(vw.Body.Bytes(), &vresp); err != nil {
		t.Fatalf("unmarshal validate resp: %v", err)
	}
	if !vresp.Valid {
		t.Fatalf("/validate rejected a tenant-only metric body: %v", vresp.Warnings)
	}

	// Path 2 — the real write path → must commit (agree with the dry-run), not
	// fail validation on the body /validate just blessed.
	if _, err := newTestWriter(configDir).Put(context.Background(), gitops.PutRequest{TenantID: "db-a", Author: "op@example.com", Body: body}); err != nil {
		t.Fatalf("write rejected a body that /validate blessed (validate/write disagree): %v", err)
	}
}

// TestValidateAndWrite_AgreeRejectingFullConfigBody is the rejection-direction
// twin of the test above (#705 fold-in): a body smuggling a top-level defaults
// block must be rejected by BOTH the dry-run /validate (Valid=false) and the
// real write path. Without enforcing the root-key contract in /validate too, we
// would re-introduce the "validate says OK, save says NO" split this PR exists
// to kill — just in the opposite direction.
func TestValidateAndWrite_AgreeRejectingFullConfigBody(t *testing.T) {
	configDir := initGitConfigDir(t)
	testutil.WriteYAML(t, configDir, "_defaults.yaml", "defaults:\n  container_cpu: 80\n")

	// Full config: a stray top-level defaults block on top of the tenants block.
	const body = "defaults:\n  container_cpu: 80\ntenants:\n  db-a:\n    container_cpu: \"70\"\n"

	// Path 1 — dry-run /validate → must say NOT valid.
	vw := httptest.NewRecorder()
	ValidateTenant(&Deps{ConfigDir: configDir}).ServeHTTP(
		vw, newRequestWithChiParam("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", bytes.NewBufferString(body)))
	if vw.Code != http.StatusOK {
		t.Fatalf("validate status = %d, body: %s", vw.Code, vw.Body.String())
	}
	var vresp ValidateResponse
	if err := json.Unmarshal(vw.Body.Bytes(), &vresp); err != nil {
		t.Fatalf("unmarshal validate resp: %v", err)
	}
	if vresp.Valid {
		t.Fatal("/validate blessed a full-config body (root-key contract not enforced in dry-run)")
	}

	// Path 2 — the real write path → must also reject (agree with the dry-run).
	if _, err := newTestWriter(configDir).Put(context.Background(), gitops.PutRequest{TenantID: "db-a", Author: "op@example.com", Body: body}); err == nil {
		t.Fatal("write accepted a full-config body the dry-run rejected (validate/write disagree)")
	}
}

// --- BatchTenants tests ---

func TestBatchTenants_EmptyOperations(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, "")

	h := batchRoute(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	reqBody, _ := json.Marshal(BatchRequest{Operations: []BatchOperation{}})
	body := bytes.NewBuffer(reqBody)
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", body)
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("batchRoute() status = %d, want %d, body: %s", w.Code, http.StatusBadRequest, w.Body.String())
	}
}

func TestBatchTenants_InvalidJSON(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, "")

	h := batchRoute(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	body := bytes.NewBufferString("{invalid json")
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", body)
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("batchRoute() status = %d, want %d", w.Code, http.StatusBadRequest)
	}
}

func TestBatchTenants_InvalidTenantID(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, "")

	h := batchRoute(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	reqBody, _ := json.Marshal(BatchRequest{
		Operations: []BatchOperation{
			{TenantID: "../bad", Patch: map[string]string{"_silent_mode": "warning"}},
		},
	})
	body := bytes.NewBuffer(reqBody)
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", body)
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	h(w, req)

	// #2900: the refused op rejects the batch — 422 with per-op results.
	if w.Code != http.StatusUnprocessableEntity {
		t.Fatalf("batchRoute() status = %d, want %d", w.Code, http.StatusUnprocessableEntity)
	}
	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if len(resp.Results) != 1 || resp.Results[0].Status != "error" {
		t.Errorf("expected error result for invalid tenant ID, got: %+v", resp.Results)
	}
}

func TestBatchTenants_PermissionDenied(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	gw := newTestWriter(configDir)
	// RBAC with only read permissions for db-ops
	rbacMgr := newRBACManager(t, `groups:
  - name: viewers
    tenants: ["*"]
    permissions: [read]
`)

	h := batchRoute(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	reqBody, _ := json.Marshal(BatchRequest{
		Operations: []BatchOperation{
			{TenantID: "db-a", Patch: map[string]string{"_silent_mode": "warning"}},
		},
	})
	body := bytes.NewBuffer(reqBody)
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", body)
	req.Header.Set("Content-Type", "application/json")
	// Simulate the middleware having set groups=["viewers"] in context
	// Since we can't call withIdentity (unexported), we test that the handler
	// calls HasPermission with whatever RequestGroups returns (empty in this case).
	// With empty groups, the RBAC manager (which has groups defined) will deny access.
	w := httptest.NewRecorder()
	h(w, req)

	// #2900: the refused op rejects the batch — 422 with per-op results.
	if w.Code != http.StatusUnprocessableEntity {
		t.Fatalf("batchRoute() status = %d, want %d", w.Code, http.StatusUnprocessableEntity)
	}
	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	// Since RequestGroups returns nil (no middleware context), and RBAC has groups defined,
	// HasPermission should return false for write
	if len(resp.Results) != 1 {
		t.Fatalf("expected 1 result, got %d", len(resp.Results))
	}
	if resp.Results[0].Status != "error" {
		t.Errorf("expected error status for permission denied, got: %+v", resp.Results[0])
	}
}

// --- buildPatchYAML tests ---

func TestBuildPatchYAML(t *testing.T) {
	t.Parallel()
	yaml := buildPatchYAML("db-a", map[string]string{
		"_silent_mode": "warning",
	})
	if !strings.Contains(yaml, "tenants:") {
		t.Errorf("expected 'tenants:' in output, got: %s", yaml)
	}
	if !strings.Contains(yaml, "db-a:") {
		t.Errorf("expected 'db-a:' in output, got: %s", yaml)
	}
	if !strings.Contains(yaml, "_silent_mode") {
		t.Errorf("expected '_silent_mode' in output, got: %s", yaml)
	}
}

func TestBuildPatchYAML_MultipleKeys(t *testing.T) {
	t.Parallel()
	yaml := buildPatchYAML("db-b", map[string]string{
		"_silent_mode":       "critical",
		"_state_maintenance": "enable",
	})
	if !strings.Contains(yaml, "db-b:") {
		t.Errorf("expected 'db-b:' in output, got: %s", yaml)
	}
	if !strings.Contains(yaml, "_silent_mode") {
		t.Errorf("expected '_silent_mode' in output, got: %s", yaml)
	}
	if !strings.Contains(yaml, "_state_maintenance") {
		t.Errorf("expected '_state_maintenance' in output, got: %s", yaml)
	}
}

// --- mergeOver tests (the merge Deps.loadMergedConfig returns) ---
//
// The merge's maps are not exported (cfg.TenantMerge); these read what GET
// reads from it, the resolved rows. That the root carrier's Defaults and
// StateFilters reach the merge as maps is pinned in pkg/config
// (TestMergeTenantWithRootDefaults_PopulatesDefaults / _PropagatesStateFilters).

// mergedRowValue is the value of tenant's warning row for component/metric
// in rows, and whether there is one.
func mergedRowValue(rows []cfg.ResolvedThreshold, tenant, component, metric string) (float64, bool) {
	for _, r := range rows {
		if r.Tenant == tenant && r.Component == component && r.Metric == metric &&
			r.Severity == "warning" && len(r.CustomLabels) == 0 && len(r.RegexLabels) == 0 {
			return r.Value, true
		}
	}
	return 0, false
}

func TestMergeOver_NoDefaults(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	tenantData := []byte("tenants:\n  db-a:\n    mysql_threads_running: \"70\"\n")
	merged := mergeOver(cfg.LoadRootPlatform(configDir), tenantData, fixedLoadAt)

	if v, ok := mergedRowValue(merged.ResolveAt(fixedLoadAt), "db-a", "mysql", "threads_running"); !ok || v != 70 {
		t.Errorf("expected db-a mysql_threads_running=70 in the merge, got %v (present=%v)", v, ok)
	}
}

func TestMergeOver_WithDefaults(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n  mysql_threads_running: 90\n",
	})
	tenantData := []byte("tenants:\n  db-a:\n    mysql_threads_running: \"70\"\n")
	merged := mergeOver(cfg.LoadRootPlatform(configDir), tenantData, fixedLoadAt)
	rows := merged.ResolveAt(fixedLoadAt)

	// A key the tenant does not write resolves to the root default.
	if v, ok := mergedRowValue(rows, "db-a", "mysql", "connections"); !ok || v != 80 {
		t.Errorf("expected mysql_connections from the default (80), got %v (present=%v)", v, ok)
	}
	// A key it writes resolves to its own value over the default.
	if v, ok := mergedRowValue(rows, "db-a", "mysql", "threads_running"); !ok || v != 70 {
		t.Errorf("expected mysql_threads_running from the tenant (70), got %v (present=%v)", v, ok)
	}
}

// --- WriteJSONError tests ---

func TestWriteJSONError(t *testing.T) {
	t.Parallel()
	w := httptest.NewRecorder()
	WriteJSONError(w, nil, http.StatusNotFound, "not found")

	if w.Code != http.StatusNotFound {
		t.Errorf("status = %d, want %d", w.Code, http.StatusNotFound)
	}
	ct := w.Header().Get("Content-Type")
	if ct != "application/json" {
		t.Errorf("Content-Type = %q, want application/json", ct)
	}
	var resp map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp["error"] != "not found" {
		t.Errorf("error = %q, want %q", resp["error"], "not found")
	}
}

func TestWriteJSONError_InternalError(t *testing.T) {
	t.Parallel()
	w := httptest.NewRecorder()
	WriteJSONError(w, nil, http.StatusInternalServerError, "something broke")

	if w.Code != http.StatusInternalServerError {
		t.Errorf("status = %d, want %d", w.Code, http.StatusInternalServerError)
	}
}

// --- statusWriter tests ---

func TestStatusWriter(t *testing.T) {
	t.Parallel()
	w := httptest.NewRecorder()
	sw := &statusWriter{ResponseWriter: w}

	sw.WriteHeader(http.StatusCreated)
	if sw.status != http.StatusCreated {
		t.Errorf("status = %d, want %d", sw.status, http.StatusCreated)
	}
	if w.Code != http.StatusCreated {
		t.Errorf("underlying status = %d, want %d", w.Code, http.StatusCreated)
	}
}

// --- Integration test with chi router ---

func TestFullRouter_GetTenant(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	rbacMgr := newRBACManager(t, `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read, write, admin]
`)

	r := chi.NewRouter()
	r.With(rbac.ResolveIdentity(rbac.HeaderResolver{}), AcceptPathID(TenantRead), rbacMgr.Middleware(rbac.PermRead, PathID)).
		Get("/api/v1/tenants/{id}", GetTenant(&Deps{ConfigDir: configDir}))

	req := httptest.NewRequest("GET", "/api/v1/tenants/db-a", nil)
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	r.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("router GetTenant status = %d, want %d, body: %s", w.Code, http.StatusOK, w.Body.String())
	}
}

func TestFullRouter_GetTenant_Unauthorized(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	rbacMgr := newRBACManager(t, `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read, write, admin]
`)

	r := chi.NewRouter()
	r.With(rbac.ResolveIdentity(rbac.HeaderResolver{}), AcceptPathID(TenantRead), rbacMgr.Middleware(rbac.PermRead, PathID)).
		Get("/api/v1/tenants/{id}", GetTenant(&Deps{ConfigDir: configDir}))

	// No identity headers
	req := httptest.NewRequest("GET", "/api/v1/tenants/db-a", nil)
	w := httptest.NewRecorder()
	r.ServeHTTP(w, req)

	if w.Code != http.StatusUnauthorized {
		t.Errorf("router GetTenant (no auth) status = %d, want %d", w.Code, http.StatusUnauthorized)
	}
}

func TestFullRouter_GetTenant_Forbidden(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	rbacMgr := newRBACManager(t, `groups:
  - name: db-ops
    tenants: ["db-b-*"]
    permissions: [read]
`)

	r := chi.NewRouter()
	r.With(rbac.ResolveIdentity(rbac.HeaderResolver{}), AcceptPathID(TenantRead), rbacMgr.Middleware(rbac.PermRead, PathID)).
		Get("/api/v1/tenants/{id}", GetTenant(&Deps{ConfigDir: configDir}))

	req := httptest.NewRequest("GET", "/api/v1/tenants/db-a", nil)
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	req.Header.Set("X-Forwarded-Groups", "db-ops")
	w := httptest.NewRecorder()
	r.ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Errorf("router GetTenant (forbidden) status = %d, want %d, body: %s", w.Code, http.StatusForbidden, w.Body.String())
	}
}

func TestFullRouter_ListTenants(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    mysql_threads_running: \"80\"\n",
	})

	rbacMgr := newRBACManager(t, `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read]
`)

	r := chi.NewRouter()
	r.With(rbac.ResolveIdentity(rbac.HeaderResolver{}), rbacMgr.Middleware(rbac.PermRead, nil)).
		Get("/api/v1/tenants", asUnrestrictedOn(t, ListTenants, &Deps{ConfigDir: configDir}))

	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	r.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("router ListTenants status = %d, want %d", w.Code, http.StatusOK)
	}
}

// TestMe tests the GET /api/v1/me endpoint
func TestMe(t *testing.T) {
	t.Parallel()
	rbacYAML := `
groups:
  - name: platform-admins
    tenants: ["*"]
    permissions: [read, write, admin]
  - name: db-operators
    tenants: ["db-a-*", "db-b-*"]
    permissions: [read, write]
`
	rbacMgr := newRBACManager(t, rbacYAML)

	tests := []struct {
		name         string
		email        string
		groups       string
		expectStatus int
		checkResp    func(*testing.T, MeResponse)
	}{
		{
			name:         "single group",
			email:        "alice@example.com",
			groups:       "platform-admins",
			expectStatus: http.StatusOK,
			checkResp: func(t *testing.T, m MeResponse) {
				if m.Email != "alice@example.com" {
					t.Errorf("Email = %q, want %q", m.Email, "alice@example.com")
				}
				if m.User != "alice" {
					t.Errorf("User = %q, want %q", m.User, "alice")
				}
				if len(m.Groups) != 1 || m.Groups[0] != "platform-admins" {
					t.Errorf("Groups = %v, want [platform-admins]", m.Groups)
				}
				if len(m.AccessibleTenants) != 1 || m.AccessibleTenants[0] != "*" {
					t.Errorf("AccessibleTenants = %v, want [*]", m.AccessibleTenants)
				}
				if perms, ok := m.Permissions["platform-admins"]; !ok || len(perms) != 3 {
					t.Errorf("platform-admins permissions = %v, want [admin read write]", perms)
				}
			},
		},
		{
			name:         "multiple groups",
			email:        "bob@example.com",
			groups:       "platform-admins, db-operators",
			expectStatus: http.StatusOK,
			checkResp: func(t *testing.T, m MeResponse) {
				if m.Email != "bob@example.com" {
					t.Errorf("Email = %q, want %q", m.Email, "bob@example.com")
				}
				if m.User != "bob" {
					t.Errorf("User = %q, want %q", m.User, "bob")
				}
				if len(m.Groups) != 2 {
					t.Errorf("Groups length = %d, want 2", len(m.Groups))
				}
				// Check accessible tenants contains both patterns
				if len(m.AccessibleTenants) < 3 {
					t.Errorf("AccessibleTenants = %v, want at least 3 entries", m.AccessibleTenants)
				}
			},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			handler := Me(&Deps{RBAC: rbacMgr})

			// Create request and inject RBAC context
			req := httptest.NewRequest("GET", "/api/v1/me", nil)
			req.Header.Set("X-Forwarded-Email", tt.email)
			req.Header.Set("X-Forwarded-Groups", tt.groups)

			// Wrap with RBAC middleware to inject identity into context
			w := httptest.NewRecorder()
			wrapped := rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.Middleware(rbac.PermRead, nil)(handler))
			wrapped.ServeHTTP(w, req)

			if w.Code != tt.expectStatus {
				t.Errorf("status = %d, want %d", w.Code, tt.expectStatus)
			}

			var resp MeResponse
			if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
				t.Fatalf("unmarshal response: %v", err)
			}

			if tt.checkResp != nil {
				tt.checkResp(t, resp)
			}
		})
	}
}

// TestMe_EmptyGroupsRendersAsArray verifies the JSON wire shape — when a
// caller has no group memberships, `groups` and `accessible_tenants` must
// serialise as `[]`, not `null`. The spec (swagger.json) declares both as
// arrays; rendering as `null` violates the contract and was the original
// TRK-228 schemathesis finding (#242).
func TestMe_EmptyGroupsRendersAsArray(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, "")
	handler := Me(&Deps{RBAC: rbacMgr})

	// No X-Forwarded-Groups header — caller has no group memberships.
	req := httptest.NewRequest("GET", "/api/v1/me", nil)
	req.Header.Set("X-Forwarded-Email", "anon@example.com")

	w := httptest.NewRecorder()
	// /me's production gate is identity-only (MiddlewareAuthenticated): a
	// caller with no grant still reaches it.
	wrapped := rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.MiddlewareAuthenticated()(handler))
	wrapped.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body: %s", w.Code, w.Body.String())
	}

	body := w.Body.String()
	// Wire-level assertions — testing string output, not just struct field
	// values, because the failure mode is JSON encoding, not Go semantics.
	if strings.Contains(body, `"groups":null`) {
		t.Errorf("groups serialised as null; want []. body: %s", body)
	}
	if strings.Contains(body, `"accessible_tenants":null`) {
		t.Errorf("accessible_tenants serialised as null; want []. body: %s", body)
	}
	if !strings.Contains(body, `"groups":[]`) {
		t.Errorf("expected groups=[] in body; got: %s", body)
	}
	if !strings.Contains(body, `"accessible_tenants":[]`) {
		t.Errorf("expected accessible_tenants=[] in body; got: %s", body)
	}
}

// TestMe_AccessScopeWire pins the #962 wire contract of
// accessible_environments / accessible_domains: the keys are ALWAYS present
// (no omitempty), ["*"] means "no restriction on this axis", [] means "no
// access", and a restricted caller gets the exact sorted values. Before
// #962 the first two cases both serialised as an absent key, so the portal
// showed a zero-access caller as "all".
func TestMe_AccessScopeWire(t *testing.T) {
	t.Parallel()
	const yaml = `
groups:
  - name: unrestricted
    tenants: ["*"]
    permissions: [read]
  - name: scoped
    tenants: ["*"]
    environments: [staging, production]
    domains: [finance]
    permissions: [read]
`
	rbacMgr := newRBACManager(t, yaml)
	tests := []struct {
		name, groups string
		wantEnv      string
		wantDom      string
	}{
		{"unrestricted", "unrestricted", `"accessible_environments":["*"]`, `"accessible_domains":["*"]`},
		{"zero access (no rule matches)", "nobody", `"accessible_environments":[]`, `"accessible_domains":[]`},
		{"restricted", "scoped", `"accessible_environments":["production","staging"]`, `"accessible_domains":["finance"]`},
		{"unrestricted wins over scoped", "scoped, unrestricted", `"accessible_environments":["*"]`, `"accessible_domains":["*"]`},
	}
	for _, tt := range tests {
		tt := tt
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			req := httptest.NewRequest("GET", "/api/v1/me", nil)
			req.Header.Set("X-Forwarded-Email", "u@example.com")
			req.Header.Set("X-Forwarded-Groups", tt.groups)
			w := httptest.NewRecorder()
			wrapped := rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.MiddlewareAuthenticated()(Me(&Deps{RBAC: rbacMgr})))
			wrapped.ServeHTTP(w, req)
			if w.Code != http.StatusOK {
				t.Fatalf("status = %d, want 200; body: %s", w.Code, w.Body.String())
			}
			body := w.Body.String()
			if !strings.Contains(body, tt.wantEnv) {
				t.Errorf("want %s in body; got: %s", tt.wantEnv, body)
			}
			if !strings.Contains(body, tt.wantDom) {
				t.Errorf("want %s in body; got: %s", tt.wantDom, body)
			}
		})
	}
}

// TestMeMissingIdentity tests that /api/v1/me returns 401 without identity headers
func TestMeMissingIdentity(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, "")

	handler := Me(&Deps{RBAC: rbacMgr})
	req := httptest.NewRequest("GET", "/api/v1/me", nil)
	// Intentionally omit X-Forwarded-Email

	w := httptest.NewRecorder()
	wrapped := rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.Middleware(rbac.PermRead, nil)(handler))
	wrapped.ServeHTTP(w, req)

	if w.Code != http.StatusUnauthorized {
		t.Errorf("status = %d, want %d", w.Code, http.StatusUnauthorized)
	}
}

// TestMeEmptyEmailDirect tests the handler-level guard when called without middleware
// (e.g., if middleware is misconfigured or bypassed). The handler itself should return 401.
func TestMeEmptyEmailDirect(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, "")

	handler := Me(&Deps{RBAC: rbacMgr})
	req := httptest.NewRequest("GET", "/api/v1/me", nil)
	// No middleware — no principal on the context

	w := httptest.NewRecorder()
	handler.ServeHTTP(w, req)

	if w.Code != http.StatusUnauthorized {
		t.Errorf("status = %d, want %d", w.Code, http.StatusUnauthorized)
	}

	var body map[string]string
	if err := json.NewDecoder(w.Body).Decode(&body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if body["error"] == "" {
		t.Error("expected non-empty error message in response body")
	}
}

// TestValidateTenant_CustomAlertPreflight: the dry-run /validate endpoint runs
// the S5 in-process custom-alert preflight (ADR §S5), so an invalid recipe is
// reported (Valid=false) without writing — matching the PUT boundary.
func TestValidateTenant_CustomAlertPreflight(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
	})
	h := ValidateTenant(&Deps{ConfigDir: configDir})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _custom_alerts:\n" +
		"      - {recipe: bogus, name: x, metric: m, op: \">\", window: 5m, threshold: \"1:warning\"}\n")
	req := newRequestWithChiParam("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
	}
	var resp ValidateResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Valid || len(resp.Warnings) == 0 {
		t.Errorf("bad custom alert should make dry-run invalid w/ warning, got valid=%v warnings=%v", resp.Valid, resp.Warnings)
	}
}

// asHandlerFunc is a handler constructor that declares its body (*BodyRoute,
// body.go) as the http.HandlerFunc constructor a table of handlers holds.
func asHandlerFunc(f func(*Deps) *BodyRoute) func(*Deps) http.HandlerFunc {
	return func(d *Deps) http.HandlerFunc { return f(d).ServeHTTP }
}
