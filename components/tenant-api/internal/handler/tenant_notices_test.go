package handler

// A write's advisory notices at the HTTP boundary. A problem in a platform
// file's entry for the tenant must (a) never block a write to the tenant, and
// (b) reach its author on every surface: PUT 200 (direct + PR mode)
// `warnings`, batch per-op `warnings`, POST /validate `notices` (with
// `warnings`/`valid` staying blocking-only), and GET /{id}
// `validation_notices` (with `validation_warnings` staying errors-only).

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const (
	noticeDefaultsYAML = "defaults:\n  container_cpu: 80\n  mysql_threads_running: 80\n"
	// noticePlatformYAML gives db-a a value whose expiry no reader can read:
	// the platform's to fix, so a notice for db-a's writes.
	noticePlatformYAML = "tenants:\n  db-a:\n    mysql_threads_running:\n      default: \"75\"\n      expires: \"not-a-date\"\n"
	noticeBody         = "tenants:\n  db-a:\n    container_cpu: \"70\"\n"
)

// assertPlatformFileNotice: one of notices names the platform file and what
// is wrong in it, and none reads as a blocking error.
func assertPlatformFileNotice(t *testing.T, notices []string) {
	t.Helper()
	joined := strings.Join(notices, "; ")
	if !strings.Contains(joined, "_platform.yaml") || !strings.Contains(joined, "not-a-date") {
		t.Errorf("want a notice naming _platform.yaml and its value, got: %v", notices)
	}
	for _, n := range notices {
		if strings.HasPrefix(strings.TrimSpace(n), "ERROR:") {
			t.Errorf("notice must not start with 'ERROR:', got: %q", n)
		}
	}
}

// TestPutTenant_Notices_DirectMode200CarriesWarnings is the end-to-end
// direct-write proof: body committed to disk → 200 with the notice in
// `warnings`.
func TestPutTenant_Notices_DirectMode200CarriesWarnings(t *testing.T) {
	configDir := testutil.ConfigDir(t, map[string]string{"_defaults.yaml": noticeDefaultsYAML, "_platform.yaml": noticePlatformYAML})
	testutil.InitGitRepo(t, configDir)
	gw := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, writeTestRBACYAML)

	h := PutTenant(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	body := bytes.NewBufferString(noticeBody)
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	writeTestIdentity(req)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("PutTenant() status = %d, want 200 (the notice must NOT block); body: %s",
			w.Code, w.Body.String())
	}
	var resp PutTenantResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Status != "ok" {
		t.Errorf("status = %q, want ok", resp.Status)
	}
	assertPlatformFileNotice(t, resp.Warnings)
	// The write really landed — 200-with-warnings is a SUCCESS signal.
	if _, err := os.Stat(filepath.Join(configDir, "db-a.yaml")); err != nil {
		t.Errorf("200 response but no file on disk: %v", err)
	}
}

// TestPutTenant_Notices_PRMode200CarriesWarnings covers the PR-mode 200
// (pending_review): PRWriteResult.Notices must reach the response `warnings`.
func TestPutTenant_Notices_PRMode200CarriesWarnings(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	testutil.WriteYAML(t, configDir, "_defaults.yaml", noticeDefaultsYAML)
	testutil.WriteYAML(t, configDir, "_platform.yaml", noticePlatformYAML)
	// Committed: a PR-mode write is judged on the base it branches from, as
	// git holds it (#2972), like a PR-mode batch (#2900).
	runGit(t, configDir, "add", "-A")
	runGit(t, configDir, "commit", "-q", "-m", "seed")
	writer := newTestWriter(configDir)

	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			return &platform.PRInfo{Number: 7, WebURL: "https://gh/7", State: "open", Title: title, HeadRef: headBranch}, nil
		},
	}
	rbacMgr := newRBACManager(t, writeTestRBACYAML)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: &mockPlatformTracker{}, RBAC: rbacMgr})
	body := bytes.NewBufferString(noticeBody)
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	// Routed through the RBAC middleware so the feature-branch git commit gets
	// a non-empty author identity (same discipline as the direct-mode test).
	writeTestIdentity(req)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("PR-mode PUT status = %d, want 200; body: %s", w.Code, w.Body.String())
	}
	var resp PutTenantResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Status != "pending_review" {
		t.Errorf("status = %q, want pending_review", resp.Status)
	}
	assertPlatformFileNotice(t, resp.Warnings)
}

// TestBatchTenants_Notices_PerOpWarnings covers the direct batch
// path: the succeeding op's BatchResult carries its own warnings list.
func TestBatchTenants_Notices_PerOpWarnings(t *testing.T) {
	configDir := testutil.ConfigDir(t, map[string]string{"_defaults.yaml": noticeDefaultsYAML, "_platform.yaml": noticePlatformYAML})
	testutil.InitGitRepo(t, configDir)
	gw := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, writeTestRBACYAML)

	h := batchRoute(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	reqBody, _ := json.Marshal(BatchRequest{Operations: []BatchOperation{
		{TenantID: "db-a", Patch: map[string]string{"container_cpu": "70"}},
		{TenantID: "db-b", Patch: map[string]string{"container_cpu": "75"}},
	}})
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", bytes.NewBuffer(reqBody))
	req.Header.Set("Content-Type", "application/json")
	writeTestIdentity(req)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h, rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("batchRoute() status = %d, body: %s", w.Code, w.Body.String())
	}
	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	byTenant := map[string]BatchResult{}
	for _, r := range resp.Results {
		byTenant[r.TenantID] = r
	}
	dep := byTenant["db-a"]
	if dep.Status != "ok" {
		t.Fatalf("the op must succeed, got: %+v", dep)
	}
	assertPlatformFileNotice(t, dep.Warnings)
	// The clean sibling carries NO warnings — the signal is per-tenant, not
	// smeared across the whole batch.
	if clean := byTenant["db-b"]; clean.Status != "ok" || len(clean.Warnings) != 0 {
		t.Errorf("clean op result = %+v, want ok with no warnings", clean)
	}
}

// TestBatchTenants_PRModeAllNoOp_200CarriesWarnings: an
// all-no-op PR-mode batch (idempotent patch / client retry) returns the clean
// "no changes" 200 — and that 200 still carries the notices the per-op merges
// collected, as a direct batch keeps them on its no-op ops.
func TestBatchTenants_PRModeAllNoOp_200CarriesWarnings(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	testutil.WriteYAML(t, configDir, "_defaults.yaml", noticeDefaultsYAML)
	testutil.WriteYAML(t, configDir, "_platform.yaml", noticePlatformYAML)

	// Fixed-point seed: commit the EXACT bytes mergePatchYAML produces for
	// this patch, so replaying the same patch is byte-identical (a true no-op).
	patch := map[string]string{"container_cpu": "70"}
	seed, err := mergePatchYAML([]byte(noticeBody), "db-a", patch, nil, nil)
	if err != nil {
		t.Fatalf("build fixed-point seed: %v", err)
	}
	testutil.WriteYAML(t, configDir, "db-a.yaml", seed)
	// Committed: a PR-mode batch is judged on the base it branches from
	// (#2900, a staging worktree).
	runGit(t, configDir, "add", "-A")
	runGit(t, configDir, "commit", "-q", "-m", "seed")
	writer := newTestWriter(configDir)

	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			t.Error("an all-no-op batch must never open a PR/MR")
			return &platform.PRInfo{Number: 1, WebURL: "https://gh/1", State: "open"}, nil
		},
	}
	rbacMgr := newRBACManager(t, writeTestRBACYAML)
	h := batchRoute(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: &mockPlatformTracker{}, RBAC: rbacMgr})

	reqBody, _ := json.Marshal(BatchRequest{Operations: []BatchOperation{{TenantID: "db-a", Patch: patch}}})
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", bytes.NewBuffer(reqBody))
	req.Header.Set("Content-Type", "application/json")
	writeTestIdentity(req)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h, rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("all-no-op PR-mode batch status = %d, want 200; body: %s", w.Code, w.Body.String())
	}
	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Status != "completed" || resp.PRURL != "" {
		t.Errorf("want the clean no-changes completion (no PR), got status=%q pr_url=%q", resp.Status, resp.PRURL)
	}
	if !strings.Contains(resp.Message, "No changes") {
		t.Errorf("message should state no changes were applied, got: %q", resp.Message)
	}
	assertPlatformFileNotice(t, resp.Warnings)
}

// TestValidateTenant_Notices_ChannelSplit locks the /validate three-field
// contract: `valid` and `warnings` see ONLY the blocking set; the advisory
// rides `notices` — for a body with a blocking problem beside the platform
// file's, the two channels must not bleed into each other.
func TestValidateTenant_Notices_ChannelSplit(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, map[string]string{"_defaults.yaml": noticeDefaultsYAML, "_platform.yaml": noticePlatformYAML})
	h := ValidateTenant(newTestDeps(configDir))

	// Case 1: a clean body → valid, no warnings, notices present.
	body := bytes.NewBufferString(noticeBody)
	req := testutil.ChiRequest("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", body)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	if w.Code != http.StatusOK {
		t.Fatalf("validate status = %d, body: %s", w.Code, w.Body.String())
	}
	var resp ValidateResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if !resp.Valid {
		t.Errorf("the body must stay VALID (verdict gates on blocking set only), warnings: %v", resp.Warnings)
	}
	if len(resp.Warnings) != 0 {
		t.Errorf("warnings must stay blocking-only (empty here), got: %v", resp.Warnings)
	}
	assertPlatformFileNotice(t, resp.Notices)

	// Case 2: an unknown profile → invalid; the profile is in
	// warnings, the platform file's notice stays in notices (no channel bleed). (An
	// unknown key is the shared key verdict's since ADR-205 §11, which this
	// endpoint does not ask.)
	body = bytes.NewBufferString(noticeBody + "    _profile: not_a_real_profile\n")
	req = testutil.ChiRequest("POST", "/api/v1/tenants/db-a/validate", "id", "db-a", body)
	w = httptest.NewRecorder()
	h.ServeHTTP(w, req)
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Valid {
		t.Error("an unknown profile must still invalidate the body")
	}
	joined := strings.Join(resp.Warnings, "; ")
	if !strings.Contains(joined, "not_a_real_profile") {
		t.Errorf("warnings must carry the blocking unknown-profile entry, got: %v", resp.Warnings)
	}
	if strings.Contains(joined, "_platform.yaml") {
		t.Errorf("the platform file's notice must NOT ride the blocking warnings channel, got: %v", resp.Warnings)
	}
	assertPlatformFileNotice(t, resp.Notices)
}

// TestGetTenant_Notices_Field locks the GET split: a clean file beside
// a platform file's problem reports validation_notices and an EMPTY
// validation_warnings (errors-only).
func TestGetTenant_Notices_Field(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, map[string]string{
		"_defaults.yaml": noticeDefaultsYAML,
		"_platform.yaml": noticePlatformYAML,
		"db-a.yaml":      noticeBody,
	})

	h := GetTenant(newTestDeps(configDir))
	req := testutil.ChiRequest("GET", "/api/v1/tenants/db-a", "id", "db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("GetTenant() status = %d, body: %s", w.Code, w.Body.String())
	}
	var detail TenantDetail
	if err := json.Unmarshal(w.Body.Bytes(), &detail); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if len(detail.Warnings) != 0 {
		t.Errorf("validation_warnings must stay Errors-only (empty here), got: %v", detail.Warnings)
	}
	assertPlatformFileNotice(t, detail.Notices)
}

// TestPutCustomAlerts_Notices_200CarriesWarnings covers the portal's
// only tenant-file write path (PUT .../custom-alerts): saving recipes
// succeeds AND surfaces the notice in the response `warnings`.
func TestPutCustomAlerts_Notices_200CarriesWarnings(t *testing.T) {
	configDir := testutil.ConfigDir(t, map[string]string{
		"_defaults.yaml": noticeDefaultsYAML,
		"_platform.yaml": noticePlatformYAML,
		"db-a.yaml":      noticeBody,
	})

	testutil.InitGitRepo(t, configDir)
	gw := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, writeTestRBACYAML)

	h := PutTenantCustomAlerts(&Deps{Writer: gw, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModeDirect})
	payload := map[string]any{
		"custom_alerts": []map[string]any{{
			"recipe": "threshold", "name": "q", "metric": "qd",
			"op": ">", "window": "5m", "threshold": "1:warning",
		}},
	}
	raw, _ := json.Marshal(payload)
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a/custom-alerts", "id", "db-a", bytes.NewBuffer(raw))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set(BaseHashHeader, cfg.ComputeSourceHash([]byte(noticeBody)))
	writeTestIdentity(req)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("PutTenantCustomAlerts() status = %d, want 200; body: %s", w.Code, w.Body.String())
	}
	var resp PartialWriteResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	assertPlatformFileNotice(t, resp.Warnings)
}
