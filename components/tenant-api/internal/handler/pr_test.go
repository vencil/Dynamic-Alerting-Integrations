package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	gh "github.com/vencil/tenant-api/internal/github"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

// adminRBAC returns an RBAC manager whose "admins" group has write on all
// tenants — paired with the X-Forwarded-Email/Groups headers below so the
// middleware injects an operator identity (PutPR's git commit author).
func adminRBAC(t *testing.T) *rbac.Manager {
	return newRBACManager(t, `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read, write, admin]
`)
}

// initGitConfigDir creates a temp dir that is a git repo with one commit and
// an empty bare origin, so Writer.PutPR can create a feature branch,
// commit and push it (a failed push fails the write, #1724) — the
// PR-creation step is exercised via the mock platform client.
func initGitConfigDir(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	for _, args := range [][]string{
		{"init"},
		{"config", "user.email", "test@test.com"},
		{"config", "user.name", "Test"},
		{"commit", "--allow-empty", "-m", "initial"},
		{"branch", "-M", "main"}, // #638: PutPR now checks out the base ("main") branch
	} {
		cmd := exec.Command("git", append([]string{"-C", dir}, args...)...)
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Skipf("git command %v failed: %v\n%s", args, err, string(out))
		}
	}
	addBareOrigin(t, dir)
	return dir
}

// --- PR List Handler tests (GET /api/v1/prs) ---

// cleanupForgeMetricsRegistries schedules a reset of platform's two
// process-global metrics registries (breaker states + conflict counts).
//
// WHY this is needed: building a real gh.Client registers a circuit breaker,
// and driving a tracker Sync() records a conflict count — both into
// package-level maps in internal/platform that nothing ever clears. `go test
// -count=N` re-runs the package in ONE process, so iteration 1 leaves those
// maps populated and iterations 2..N fail TestMetricsHandler_Golden's
// preconditions, which require a fresh-process
// empty state. PR CI runs -count=1 and cannot see this; the nightly
// -race -count=10 job is what fails (#1213).
//
// Do not delete these calls as noise — without them the golden test is red 9
// runs out of 10.
func cleanupForgeMetricsRegistries(t *testing.T) {
	t.Helper()
	t.Cleanup(platform.ResetMetricsRegistriesForTest)
}

func newTestTracker(t *testing.T, prs []platform.PRInfo) *platform.PollingTracker {
	t.Helper()
	cleanupForgeMetricsRegistries(t)
	apiPRs := make([]map[string]interface{}, len(prs))
	for i, pr := range prs {
		apiPRs[i] = map[string]interface{}{
			"number":     pr.Number,
			"html_url":   pr.WebURL,
			"state":      pr.State,
			"title":      pr.Title,
			"head":       map[string]string{"ref": pr.HeadRef},
			"created_at": pr.CreatedAt,
		}
	}

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(apiPRs)
	}))
	t.Cleanup(srv.Close)

	c, _ := gh.NewClient("token", "owner/repo", "main")
	c.SetBaseURL(srv.URL)

	tracker := platform.NewPollingTracker(c.ListOpenPRs, "github", 1<<30) // very long interval, we sync manually
	return tracker
}

func TestListPRs_Empty(t *testing.T) {
	t.Parallel()
	tracker := newTestTracker(t, []platform.PRInfo{})

	h := asUnrestrictedOn(t, listPRsRoute, &Deps{PRTracker: tracker})
	req := httptest.NewRequest("GET", "/api/v1/prs", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want %d", w.Code, http.StatusOK)
	}

	var resp PRListResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Count != 0 {
		t.Errorf("count = %d, want 0", resp.Count)
	}
}

func TestListPRs_WithPRs(t *testing.T) {
	t.Parallel()
	tracker := newTestTracker(t, []platform.PRInfo{
		{Number: 1, WebURL: "https://gh/1", State: "open", Title: "PR1", HeadRef: "tenant-api/db-a/20260406"},
		{Number: 2, WebURL: "https://gh/2", State: "open", Title: "PR2", HeadRef: "tenant-api/db-b/20260406"},
	})

	h := asUnrestrictedOn(t, listPRsRoute, &Deps{PRTracker: tracker})
	req := httptest.NewRequest("GET", "/api/v1/prs", nil)
	w := httptest.NewRecorder()
	h(w, req)

	var resp PRListResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	// The tracker has not synced (a test syncs explicitly), so the PRs it
	// was built with are not listed yet.
	if resp.Count != 0 {
		t.Errorf("count = %d, want 0 before the tracker syncs", resp.Count)
	}
}

func TestListPRs_WithRegisteredPR(t *testing.T) {
	t.Parallel()
	tracker := newTestTracker(t, []platform.PRInfo{})

	// Manually register a PR
	tracker.RegisterPR(platform.PRInfo{
		Number:   42,
		WebURL:   "https://github.com/owner/repo/pull/42",
		State:    "open",
		TenantID: "db-a",
		HeadRef:  "tenant-api/db-a/20260406",
	})

	h := asUnrestrictedOn(t, listPRsRoute, &Deps{PRTracker: tracker})
	req := httptest.NewRequest("GET", "/api/v1/prs", nil)
	w := httptest.NewRecorder()
	h(w, req)

	var resp PRListResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	if resp.Count != 1 {
		t.Fatalf("count = %d, want 1", resp.Count)
	}
	if resp.PendingPRs[0].Number != 42 {
		t.Errorf("PR number = %d, want 42", resp.PendingPRs[0].Number)
	}
}

func TestListPRs_FilterByTenant(t *testing.T) {
	t.Parallel()
	tracker := newTestTracker(t, []platform.PRInfo{})

	tracker.RegisterPR(platform.PRInfo{
		Number: 1, WebURL: "https://gh/1", State: "open", TenantID: "db-a",
	})
	tracker.RegisterPR(platform.PRInfo{
		Number: 2, WebURL: "https://gh/2", State: "open", TenantID: "db-b",
	})

	h := asUnrestrictedOn(t, listPRsRoute, &Deps{PRTracker: tracker})

	// Filter for db-a only
	req := httptest.NewRequest("GET", "/api/v1/prs?tenant=db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	var resp PRListResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	if resp.Count != 1 {
		t.Fatalf("count = %d, want 1", resp.Count)
	}
	if resp.PendingPRs[0].TenantID != "db-a" {
		t.Errorf("tenant_id = %q, want 'db-a'", resp.PendingPRs[0].TenantID)
	}
}

func TestListPRs_FilterByNonexistentTenant(t *testing.T) {
	t.Parallel()
	tracker := newTestTracker(t, []platform.PRInfo{})
	tracker.RegisterPR(platform.PRInfo{
		Number: 1, WebURL: "https://gh/1", State: "open", TenantID: "db-a",
	})

	h := asUnrestrictedOn(t, listPRsRoute, &Deps{PRTracker: tracker})
	req := httptest.NewRequest("GET", "/api/v1/prs?tenant=nonexistent", nil)
	w := httptest.NewRecorder()
	h(w, req)

	var resp PRListResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	if resp.Count != 0 {
		t.Errorf("count = %d, want 0 for nonexistent tenant", resp.Count)
	}
}

// --- PutTenant PR mode tests ---

func TestPutTenant_DirectMode(t *testing.T) {
	t.Parallel()
	// In direct mode the PR fields are nil: the write commits to the repo.
	configDir := seedGitTree(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	rb := adminRBAC(t)
	d := &Deps{ConfigDir: configDir, Writer: newTestWriter(configDir), RBAC: rb, WriteMode: WriteModeDirect}
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(afterGET(PutTenant, d).ServeHTTP, rb, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", w.Code, w.Body.String())
	}
	got, err := os.ReadFile(filepath.Join(configDir, "db-a.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(got), "critical") {
		t.Errorf("db-a.yaml after the direct write:\n%s\nwant the new _silent_mode", got)
	}
}

func TestPutTenant_PRMode_PendingPRConflict(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	writer := newTestWriter(configDir)

	// Mock GitHub server returns pull request 99 — required since #644: the 409 path
	// now force-refreshes the tracker via the forge before returning, so the
	// mock must confirm the PR is still open (else refresh clears the cache,
	// 409 turns into a write that proceeds).
	ghSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `[{"number":99,"html_url":"https://github.com/owner/repo/pull/99","state":"open","head":{"ref":"tenant-api/db-a/20260406"}}]`)
	}))
	defer ghSrv.Close()

	cleanupForgeMetricsRegistries(t)
	ghClient, _ := gh.NewClient("token", "owner/repo", "main")
	ghClient.SetBaseURL(ghSrv.URL)

	tracker := platform.NewPollingTracker(ghClient.ListOpenPRs, "github", 1<<30)
	// Register an existing pending PR for db-a
	tracker.RegisterPR(platform.PRInfo{
		Number:   99,
		WebURL:   "https://github.com/owner/repo/pull/99",
		State:    "open",
		TenantID: "db-a",
		HeadRef:  "tenant-api/db-a/20260406",
	})

	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: ghClient, PRTracker: tracker})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusConflict {
		t.Fatalf("expected 409 Conflict, got %d: %s", w.Code, w.Body.String())
	}

	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	if resp["error"] != "pending_pr_exists" {
		t.Errorf("error = %q, want 'pending_pr_exists'", resp["error"])
	}
	if resp["existing_pr_url"] != "https://github.com/owner/repo/pull/99" {
		t.Errorf("existing_pr_url = %q", resp["existing_pr_url"])
	}
	// #3272: the three fields PENDING_PR_EXISTS declares all reach the client
	// (MarshalJSON sends only declared ones).
	if resp["pr_number"] != 99.0 {
		t.Errorf("pr_number = %v, want 99", resp["pr_number"])
	}
	if m, _ := resp["message"].(string); !strings.Contains(m, "db-a") {
		t.Errorf("message = %v, want the advice naming the tenant", resp["message"])
	}
}

func TestPutTenant_PRMode_InvalidTenantID(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	writer := newTestWriter(configDir)

	ghSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, `[]`)
	}))
	defer ghSrv.Close()

	cleanupForgeMetricsRegistries(t)
	ghClient, _ := gh.NewClient("token", "owner/repo", "main")
	ghClient.SetBaseURL(ghSrv.URL)
	tracker := platform.NewPollingTracker(ghClient.ListOpenPRs, "github", 1<<30)

	h := AcceptPathID(TenantWrite)(PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: ghClient, PRTracker: tracker})).ServeHTTP
	body := bytes.NewBufferString("content")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/../etc/passwd", "id", "../etc/passwd", body)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("expected 400 for path traversal, got %d", w.Code)
	}
}

// --- PutTenant GitLab MR mode tests ---

func TestPutTenant_GitLabMode_PendingMRConflict(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	writer := newTestWriter(configDir)

	// Mock server returns the PR — required since #644 (see PendingPRConflict above).
	// Using GitHub-shape JSON because we wrap with gh.Client per the comment below.
	glSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `[{"number":42,"html_url":"https://gitlab.com/group/project/-/merge_requests/42","state":"open","head":{"ref":"tenant-api/db-a/20260406"}}]`)
	}))
	defer glSrv.Close()

	// Use GitHub client as concrete tracker (both implement platform.Tracker)
	cleanupForgeMetricsRegistries(t)
	ghClient, _ := gh.NewClient("token", "owner/repo", "main")
	ghClient.SetBaseURL(glSrv.URL)
	tracker := platform.NewPollingTracker(ghClient.ListOpenPRs, "github", 1<<30)

	// Register an existing pending MR for db-a
	tracker.RegisterPR(platform.PRInfo{
		Number:   42,
		WebURL:   "https://gitlab.com/group/project/-/merge_requests/42",
		State:    "opened",
		TenantID: "db-a",
		HeadRef:  "tenant-api/db-a/20260406",
	})

	// Use pr-gitlab write mode with the tracker
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitLab, PRClient: ghClient, PRTracker: tracker})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	if w.Code != http.StatusConflict {
		t.Fatalf("expected 409 Conflict for GitLab mode, got %d: %s", w.Code, w.Body.String())
	}

	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	if resp["error"] != "pending_pr_exists" {
		t.Errorf("error = %q, want 'pending_pr_exists'", resp["error"])
	}
}

// --- mockPlatformClient implements platform.Client for testing happy paths ---

type mockPlatformClient struct {
	providerName string
	createPRFunc func(title, body, headBranch string, labels []string) (*platform.PRInfo, error)
}

func (m *mockPlatformClient) CreatePR(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
	if m.createPRFunc != nil {
		return m.createPRFunc(title, body, headBranch, labels)
	}
	return &platform.PRInfo{
		Number:  42,
		WebURL:  "https://github.com/owner/repo/pull/42",
		State:   "open",
		Title:   title,
		HeadRef: headBranch,
	}, nil
}
func (m *mockPlatformClient) ProviderName() string {
	if m.providerName != "" {
		return m.providerName
	}
	return "mock"
}

// --- mockPlatformTracker implements platform.Tracker for testing ---

type mockPlatformTracker struct {
	prs     []platform.PRInfo
	claimed map[string]bool
	// refreshFn (optional) is invoked by RefreshNow — tests use it to simulate a
	// real forge sync that clears (or doesn't clear) the cache for #644 scenarios.
	refreshFn    func()
	refreshCalls atomic.Int32 // atomic for forward-safety vs concurrent tests
}

func (m *mockPlatformTracker) WatchLoop(stopCh <-chan struct{}) {}
func (m *mockPlatformTracker) PendingPRs() []platform.PRInfo    { return m.prs }
func (m *mockPlatformTracker) PendingPRForTenant(tenantID string) (platform.PRInfo, bool) {
	for _, pr := range m.prs {
		if pr.TenantID == tenantID {
			return pr, true
		}
	}
	return platform.PRInfo{}, false
}
func (m *mockPlatformTracker) HasPendingPR(tenantID string) bool {
	_, ok := m.PendingPRForTenant(tenantID)
	return ok
}
func (m *mockPlatformTracker) ClaimTenants(ids []string) (blocked []string) {
	for _, id := range ids {
		if m.HasPendingPR(id) || m.claimed[id] {
			blocked = append(blocked, id)
		}
	}
	if len(blocked) > 0 {
		return blocked
	}
	if m.claimed == nil {
		m.claimed = make(map[string]bool)
	}
	for _, id := range ids {
		m.claimed[id] = true
	}
	return nil
}
func (m *mockPlatformTracker) ReleaseClaims(ids []string) {
	for _, id := range ids {
		delete(m.claimed, id)
	}
}
func (m *mockPlatformTracker) RegisterPR(pr platform.PRInfo) {
	delete(m.claimed, pr.TenantID)
	m.prs = append(m.prs, pr)
}
func (m *mockPlatformTracker) LastSyncTime() time.Time { return time.Now() }
func (m *mockPlatformTracker) RefreshNow(ctx context.Context) {
	m.refreshCalls.Add(1)
	if m.refreshFn != nil {
		m.refreshFn()
	}
}

// --- PutTenant in PR mode takes the PR write path ---

func TestPutTenant_PRMode_TakesThePRPath(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	writer := newTestWriter(configDir)

	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			return &platform.PRInfo{
				Number:  42,
				WebURL:  "https://github.com/owner/repo/pull/42",
				State:   "open",
				Title:   title,
				HeadRef: headBranch,
			}, nil
		},
	}
	mockTracker := &mockPlatformTracker{}

	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	assertPRWritePath(t, w)
}

// assertPRWritePath asserts a PUT over a conf.d that is no git repository
// took the PR write path: that path fails at git with the withheld
// INTERNAL_ERROR (msgInternal), where the direct path answers msgWriteFailed.
func assertPRWritePath(t *testing.T, w *httptest.ResponseRecorder) {
	t.Helper()
	if w.Code != http.StatusInternalServerError || !strings.Contains(w.Body.String(), `"error":"`+msgInternal+`"`) {
		t.Errorf("status %d body %s; want the PR write path's withheld 500", w.Code, w.Body.String())
	}
}

// --- PutTenant in GitLab MR mode takes the PR write path ---

func TestPutTenant_GitLabMode_TakesThePRPath(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, map[string]string{
		"db-a.yaml": "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
	})

	writer := newTestWriter(configDir)

	mockClient := &mockPlatformClient{providerName: "gitlab"}
	mockTracker := &mockPlatformTracker{}

	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitLab, PRClient: mockClient, PRTracker: mockTracker})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)

	assertPRWritePath(t, w)
}

// --- Batch PR mode tests ---

func TestBatchTenants_PRMode_AllInvalid(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	writer := newTestWriter(configDir)
	rbacMgr := newRBACManager(t, "")

	mockClient := &mockPlatformClient{providerName: "github"}
	mockTracker := &mockPlatformTracker{}

	h := batchRoute(&Deps{Writer: writer, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker})

	batchReq := `{"operations":[{"tenant_id":"../etc/passwd","patch":{"_silent_mode":"warning"}}]}`
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", strings.NewReader(batchReq))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "test@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	h(w, req)

	// #2900: a refused op rejects the batch — 422 with per-op results.
	if w.Code != http.StatusUnprocessableEntity {
		t.Fatalf("expected 422 (with error results), got %d: %s", w.Code, w.Body.String())
	}

	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}

	if resp.Status != batchStatusRejected || statuses(resp.Results) != "error" {
		t.Errorf("response = %+v, want rejected with one error result", resp)
	}
	if resp.Message != msgBatchRejected {
		t.Errorf("message = %q, want %q", resp.Message, msgBatchRejected)
	}
}

func TestBatchTenants_PRMode_PendingPRRegistered(t *testing.T) {
	t.Parallel()
	// Verify that after batch PR, the tracker has entries for all tenants
	mockTracker := &mockPlatformTracker{}

	// Simulate: batch PR completed and registered 2 tenants
	mockTracker.RegisterPR(platform.PRInfo{
		Number: 43, WebURL: "https://github.com/org/repo/pull/43", State: "open", TenantID: "db-a",
	})
	mockTracker.RegisterPR(platform.PRInfo{
		Number: 43, WebURL: "https://github.com/org/repo/pull/43", State: "open", TenantID: "db-b",
	})

	if !mockTracker.HasPendingPR("db-a") {
		t.Error("expected pending PR for db-a after batch registration")
	}
	if !mockTracker.HasPendingPR("db-b") {
		t.Error("expected pending PR for db-b after batch registration")
	}
	if mockTracker.HasPendingPR("db-c") {
		t.Error("expected no pending PR for db-c")
	}

	prs := mockTracker.PendingPRs()
	if len(prs) != 2 {
		t.Errorf("pending PRs count = %d, want 2", len(prs))
	}
}

// TestBatchTenants_PRMode_ForgeForbidden is the batch-path mirror of
// TestPutTenant_PRMode_ForgeForbidden: a forge 403 at PR-creation time (read-
// scoped token) must map to a clean HTTP 403 with errcode.ForgeForbidden, never a generic
// 503. Regression guard for the unified writeForgeCreateError dispatch — before
// it, the batch path was missing the ErrForbidden branch and leaked a 503,
// inconsistent with the single-write path's documented "permission → 403" contract.
func TestBatchTenants_PRMode_ForgeForbidden(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)
	rbacMgr := adminRBAC(t)

	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			return nil, platform.ErrForbidden
		},
	}
	mockTracker := &mockPlatformTracker{}

	h := batchRoute(&Deps{Writer: writer, ConfigDir: configDir, RBAC: rbacMgr, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker, hooks: depsHooks{afterBranchDelete: awaitBranchDelete(t)}})

	batchReq := `{"operations":[{"tenant_id":"db-a","patch":{"_silent_mode":"warning"}}]}`
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", strings.NewReader(batchReq))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	// Mirror production wiring (main.go): route-level middleware checks read +
	// populates the identity context; per-op write is enforced inside the handler.
	rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.Middleware(rbac.PermRead, nil)(h)).ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Fatalf("expected 403, got %d: %s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}
	if resp["code"] != string(errcode.ForgeForbidden) {
		t.Errorf("code = %v, want %q", resp["code"], errcode.ForgeForbidden)
	}
	msg, _ := resp["error"].(string)
	if !strings.Contains(msg, "insufficient") || strings.Contains(msg, "APIError") {
		t.Errorf("error message not clean: %q", msg)
	}
}

// --- WriteMode constants tests ---

func TestWriteModeConstants(t *testing.T) {
	t.Parallel()
	if WriteModeDirect != "direct" {
		t.Errorf("WriteModeDirect = %q, want 'direct'", WriteModeDirect)
	}
	if WriteModePRGitHub != "pr-github" {
		t.Errorf("WriteModePRGitHub = %q, want 'pr-github'", WriteModePRGitHub)
	}
	if WriteModePRGitLab != "pr-gitlab" {
		t.Errorf("WriteModePRGitLab = %q, want 'pr-gitlab'", WriteModePRGitLab)
	}
}

func TestIsPRMode(t *testing.T) {
	t.Parallel()
	tests := []struct {
		mode WriteMode
		want bool
	}{
		{WriteModeDirect, false},
		{WriteModePRGitHub, true},
		{WriteMode("pr"), false}, // the retired alias (#1594) is not a PR mode
		{WriteModePRGitLab, true},
		{WriteMode("unknown"), false},
	}
	for _, tt := range tests {
		t.Run(string(tt.mode), func(t *testing.T) {
			if got := tt.mode.IsPRMode(); got != tt.want {
				t.Errorf("WriteMode(%q).IsPRMode() = %v, want %v", tt.mode, got, tt.want)
			}
		})
	}
}

// TestPutTenant_PRMode_ForgeForbidden asserts a forge 403 at PR-creation time
// (read-scoped token) maps to a clean HTTP 403, not a 500 — so da-portal can
// surface a permission error rather than a generic failure (issue #615 gap 2,
// external-review DoD "permission → 403, never 500").
func TestPutTenant_PRMode_ForgeForbidden(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)

	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			return nil, platform.ErrForbidden
		},
	}
	mockTracker := &mockPlatformTracker{}

	rbacMgr := adminRBAC(t)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker, hooks: depsHooks{afterBranchDelete: awaitBranchDelete(t)}, RBAC: rbacMgr})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Fatalf("expected 403, got %d: %s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body=%s", err, w.Body.String())
	}
	if resp["code"] != string(errcode.ForgeForbidden) {
		t.Errorf("code = %v, want %q", resp["code"], errcode.ForgeForbidden)
	}
	// The clean message must not leak an internal stack / upstream body.
	msg, _ := resp["error"].(string)
	if !strings.Contains(msg, "insufficient") || strings.Contains(msg, "APIError") {
		t.Errorf("error message not clean: %q", msg)
	}

	// Claim must be released on failure so a fixed-token retry isn't blocked.
	if len(mockTracker.ClaimTenants([]string{"db-a"})) != 0 {
		t.Error("claim should be released after a failed PR creation")
	}
}

// TestPutTenant_PRMode_MalformedYAMLReturns400 is the #795 F1 guard: in PR mode a
// malformed/invalid tenant body is a CLIENT error → HTTP 400 (matching the
// direct-write path), not a 500. Before the fix PutPR's validation failure was
// mapped to 500 by the PR handler. The body declares the wrong tenant section so
// validate() fails (gitops.ErrValidation) before any forge call.
func TestPutTenant_PRMode_MalformedYAMLReturns400(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)
	rbacMgr := adminRBAC(t)
	mockClient := &mockPlatformClient{providerName: "github"}
	mockTracker := &mockPlatformTracker{}

	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker, RBAC: rbacMgr})
	// tenants.db-a is absent → validate() returns "must contain tenants.db-a".
	body := bytes.NewBufferString("tenants:\n  other-tenant:\n    _silent_mode: \"warning\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Fatalf("malformed PR-mode body: status = %d, want 400; body=%s", w.Code, w.Body.String())
	}
	// Claim released on the client-error exit so a corrected retry isn't blocked.
	if len(mockTracker.ClaimTenants([]string{"db-a"})) != 0 {
		t.Error("claim should be released after a validation-failed PR write")
	}
}

// TestPutTenant_PRMode_GenericForgeErrorNoLeak is the #795 F2 guard: a generic
// (non-forbidden, non-circuit) forge creation error maps to a fixed 503 message;
// the underlying error text is NOT echoed in the response body.
func TestPutTenant_PRMode_GenericForgeErrorNoLeak(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)
	rbacMgr := adminRBAC(t)
	const secret = "super-secret-internal-detail-/repos/o/r"
	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			return nil, fmt.Errorf("%s", secret)
		},
	}
	mockTracker := &mockPlatformTracker{}

	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker, RBAC: rbacMgr})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusServiceUnavailable {
		t.Fatalf("generic forge error: status = %d, want 503; body=%s", w.Code, w.Body.String())
	}
	if strings.Contains(w.Body.String(), secret) {
		t.Errorf("503 body leaked internal error detail: %s", w.Body.String())
	}
}

// TestPutTenant_PRMode_RateLimited403MapsTo503 is the TRK-319 end-to-end guard:
// a forge 403 that is a SECONDARY RATE LIMIT (not a permission error) must NOT
// map to a clean HTTP 403 (which would tell the operator "fix your token" for a
// transient back-off) — it must fall through to a retryable 503. Mirrors
// TestPutTenant_PRMode_ForgeForbidden but with the RateLimited flag set, proving
// APIError.Is excludes it from ErrForbidden all the way out to the HTTP status.
func TestPutTenant_PRMode_RateLimited403MapsTo503(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)

	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			return nil, &platform.APIError{
				Provider: "GitHub", Method: "POST", Path: "/repos/o/r/pulls",
				StatusCode: http.StatusForbidden, RateLimited: true, RetryAfter: 60 * time.Second,
			}
		},
	}
	mockTracker := &mockPlatformTracker{}

	rbacMgr := adminRBAC(t)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mockTracker, hooks: depsHooks{afterBranchDelete: awaitBranchDelete(t)}, RBAC: rbacMgr})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusServiceUnavailable {
		t.Fatalf("rate-limited 403 should map to 503, got %d: %s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("expected JSON response, unmarshal failed: %v; body=%s", err, w.Body.String())
	}
	if resp["code"] == string(errcode.Forbidden) {
		t.Errorf("code = %v, want a non-FORBIDDEN code (rate-limit is degradation, not a permission error)", resp["code"])
	}
	// Claim released so a post-back-off retry isn't blocked.
	if len(mockTracker.ClaimTenants([]string{"db-a"})) != 0 {
		t.Error("claim should be released after a rate-limited PR creation")
	}
}

// TestPutTenant_PRMode_ConcurrentSameTenant is the end-to-end TOCTOU
// assertion: two concurrent PUTs for the same tenant must create exactly one
// PR (the second gets 409), even though both pass the optimistic fast-path.
// Uses a real (mutex-backed) tracker; the mock tracker is not concurrency-safe
// by design. Run with -race.
func TestPutTenant_PRMode_ConcurrentSameTenant(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)

	var createCalls atomic.Int32
	mockClient := &mockPlatformClient{
		providerName: "github",
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			n := createCalls.Add(1)
			return &platform.PRInfo{
				Number: int(100 + n), WebURL: "https://github.com/o/r/pull/1", State: "open", HeadRef: headBranch,
			}, nil
		},
	}
	// Real tracker (thread-safe). Long interval + no WatchLoop → no polling.
	cleanupForgeMetricsRegistries(t)
	ghClient, _ := gh.NewClient("token", "owner/repo", "main")
	tracker := platform.NewPollingTracker(ghClient.ListOpenPRs, "github", 1<<30)

	rbacMgr := adminRBAC(t)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: tracker, RBAC: rbacMgr})
	wrapped := wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID)

	const n = 8
	codes := make([]int, n)
	var wg sync.WaitGroup
	start := make(chan struct{})
	wg.Add(n)
	for i := 0; i < n; i++ {
		go func(idx int) {
			defer wg.Done()
			body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
			req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
			req.Header.Set("X-Forwarded-Email", "alice@example.com")
			req.Header.Set("X-Forwarded-Groups", "admins")
			w := httptest.NewRecorder()
			<-start
			wrapped.ServeHTTP(w, req)
			codes[idx] = w.Code
		}(i)
	}
	close(start)
	wg.Wait()

	if got := createCalls.Load(); got != 1 {
		t.Errorf("CreatePR called %d times, want exactly 1 (dedup race)", got)
	}
	var ok, conflict int
	for _, c := range codes {
		switch c {
		case http.StatusOK:
			ok++
		case http.StatusConflict:
			conflict++
		default:
			t.Errorf("unexpected status %d", c)
		}
	}
	if ok != 1 {
		t.Errorf("expected exactly 1 success, got %d (codes=%v)", ok, codes)
	}
	if conflict != n-1 {
		t.Errorf("expected %d conflicts, got %d (codes=%v)", n-1, conflict, codes)
	}
}

// TestPutTenant_PRMode_RefreshClearsStaleCache is the #644 happy path: byTenant
// thinks a PR is open (the polling-staleness window after a merge), but a forced
// refresh on the 409 path drops the stale entry, ClaimTenants retry succeeds, and
// the write proceeds. Asserts the response is NOT 409 + the refresh was called
// exactly once.
func TestPutTenant_PRMode_RefreshClearsStaleCache(t *testing.T) {
	t.Parallel()
	configDir := initGitConfigDir(t)
	writer := newTestWriter(configDir)

	mt := &mockPlatformTracker{
		prs: []platform.PRInfo{{Number: 99, TenantID: "db-a", State: "open", WebURL: "https://x/99"}},
	}
	mt.refreshFn = func() { mt.prs = nil } // forge says no open PR anymore

	mockClient := &mockPlatformClient{providerName: "github"}
	rbacMgr := adminRBAC(t)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mt, RBAC: rbacMgr})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code == http.StatusConflict {
		t.Fatalf("expected refresh to clear stale cache → no 409; got 409: %s", w.Body.String())
	}
	if got := mt.refreshCalls.Load(); got != 1 {
		t.Errorf("refreshCalls = %d, want 1 (cache-stale path must refresh once)", got)
	}
}

// TestPutTenant_PRMode_RefreshKeepsRealPending: byTenant has an entry, refresh
// confirms it's really still open (refreshFn no-op), retry fails, 409 returned.
// Asserts refreshCalls=1 (we DID try) — the 409 is correct, not a missed refresh.
func TestPutTenant_PRMode_RefreshKeepsRealPending(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	writer := newTestWriter(configDir)

	mt := &mockPlatformTracker{
		prs:       []platform.PRInfo{{Number: 99, TenantID: "db-a", State: "open", WebURL: "https://x/99"}},
		refreshFn: func() {}, // forge confirms PR is still really open
	}
	mockClient := &mockPlatformClient{providerName: "github"}
	rbacMgr := adminRBAC(t)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mt, RBAC: rbacMgr})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusConflict {
		t.Fatalf("expected 409 (PR really still open), got %d: %s", w.Code, w.Body.String())
	}
	if got := mt.refreshCalls.Load(); got != 1 {
		t.Errorf("refreshCalls = %d, want 1 (HasPendingPR=true → must attempt refresh once)", got)
	}
}

// TestPutTenant_PRMode_InFlightClaimNoRefresh: ClaimTenants fails because of an
// in-flight CLAIM (HasPendingPR is false — there's no cached PR, just another
// request mid-creation). Refresh would not help and is NOT called → 409 directly.
func TestPutTenant_PRMode_InFlightClaimNoRefresh(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	writer := newTestWriter(configDir)

	mt := &mockPlatformTracker{
		claimed: map[string]bool{"db-a": true}, // in-flight claim, byTenant empty
	}
	mockClient := &mockPlatformClient{providerName: "github"}
	rbacMgr := adminRBAC(t)
	h := PutTenant(&Deps{Writer: writer, WriteMode: WriteModePRGitHub, PRClient: mockClient, PRTracker: mt, RBAC: rbacMgr})
	body := bytes.NewBufferString("tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/db-a", "id", "db-a", body)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusConflict {
		t.Fatalf("expected 409 (in-flight claim), got %d", w.Code)
	}
	if got := mt.refreshCalls.Load(); got != 0 {
		t.Errorf("refreshCalls = %d, want 0 (in-flight only → no cache to refresh)", got)
	}
}
