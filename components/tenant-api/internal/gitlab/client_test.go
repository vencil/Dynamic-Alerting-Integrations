package gitlab

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/platform"
)

func TestNewClient(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name    string
		project string
		wantErr bool
	}{
		{"valid path", "group/project", false},
		{"valid id", "12345", false},
		{"empty", "", true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			_, err := NewClient("token", tt.project, "main")
			if (err != nil) != tt.wantErr {
				t.Errorf("NewClient() error = %v, wantErr %v", err, tt.wantErr)
			}
		})
	}
}

func TestNewClientDefaultBranch(t *testing.T) {
	t.Parallel()
	c, err := NewClient("tok", "group/project", "")
	if err != nil {
		t.Fatal(err)
	}
	if c.targetBranch != "main" {
		t.Errorf("expected default branch 'main', got %q", c.targetBranch)
	}
}

func TestProviderName(t *testing.T) {
	t.Parallel()
	c, _ := NewClient("tok", "group/project", "main")
	if c.ProviderName() != "GitLab" {
		t.Errorf("expected 'GitLab', got %q", c.ProviderName())
	}
}

func TestValidateToken(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("PRIVATE-TOKEN") != "good-token" {
			w.WriteHeader(http.StatusUnauthorized)
			fmt.Fprint(w, `{"message":"401 Unauthorized"}`)
			return
		}
		fmt.Fprint(w, `{"id":1,"username":"testuser"}`)
	}))
	defer srv.Close()

	c, _ := NewClient("good-token", "group/project", "main")
	c.SetBaseURL(srv.URL)
	if err := c.ValidateToken(); err != nil {
		t.Errorf("expected valid token, got error: %v", err)
	}

	c2, _ := NewClient("bad-token", "group/project", "main")
	c2.SetBaseURL(srv.URL)
	if err := c2.ValidateToken(); err == nil {
		t.Error("expected error for bad token")
	}
}

func TestCreatePR(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.Contains(r.URL.Path, "/merge_requests") && r.Method == "POST" {
			resp := map[string]interface{}{
				"iid":           42,
				"web_url":       "https://gitlab.com/group/project/-/merge_requests/42",
				"state":         "opened",
				"title":         "[tenant-api] Update db-a-prod",
				"source_branch": "tenant-api/db-a-prod/20260406",
				"created_at":    "2026-04-06T14:00:00Z",
			}
			w.Header().Set("Content-Type", "application/json")
			json.NewEncoder(w).Encode(resp)
			return
		}
		w.WriteHeader(http.StatusNotFound)
	}))
	defer srv.Close()

	c, _ := NewClient("token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	mr, err := c.CreatePR("title", "body", "test-branch", []string{"auto"})
	if err != nil {
		t.Fatalf("CreatePR() error: %v", err)
	}
	if mr.Number != 42 {
		t.Errorf("expected MR !42, got !%d", mr.Number)
	}
	if mr.WebURL != "https://gitlab.com/group/project/-/merge_requests/42" {
		t.Errorf("unexpected URL: %s", mr.WebURL)
	}
	if mr.State != "open" {
		t.Errorf("expected normalized state 'open', got %q", mr.State)
	}
}

// TestCreatePR_Forbidden asserts a 403 from GitLab (token passed
// ValidateToken's /user check but lacks api write scope) surfaces as
// platform.ErrForbidden, with no upstream body leaked into the error.
func TestCreatePR_Forbidden(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusForbidden)
		fmt.Fprint(w, `{"message":"403 Forbidden - insufficient_scope read_api"}`)
	}))
	defer srv.Close()

	c, _ := NewClient("read-only-token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	_, err := c.CreatePR("title", "body", "tenant-api/db-a/ts", nil)
	if err == nil {
		t.Fatal("expected error for 403 response")
	}
	if !errors.Is(err, platform.ErrForbidden) {
		t.Errorf("expected errors.Is(err, ErrForbidden), got %v", err)
	}
	if strings.Contains(err.Error(), "insufficient_scope") {
		t.Errorf("error leaked upstream body: %v", err)
	}
}

func TestNewClient_WaitsForAnUnseenBranch(t *testing.T) {
	t.Parallel()
	c, err := NewClient("token", "group/project", "main")
	if err != nil {
		t.Fatal(err)
	}
	var total time.Duration
	for _, w := range c.staleBranchWaits {
		total += w
	}
	if len(c.staleBranchWaits) != 4 || total != 7500*time.Millisecond {
		t.Errorf("NewClient waits %v (total %v), want 4 waits, 7.5s in total", c.staleBranchWaits, total)
	}
}

// GitLab 19 can refuse a branch pushed a moment ago: its branch list is cached.
func TestCreatePR_AsksAgainWhileTheBranchIsUnseen(t *testing.T) {
	t.Parallel()
	const (
		unseen = `{"message":{"source_branch":["does not exist"]}}`
		opened = `{"iid":7,"state":"opened"}`
	)
	for _, tc := range []struct {
		name    string
		status  int
		body    string
		refused int // answers with status/body before the MR is created
		posts   int
		wantErr bool
	}{
		{"seen on the third try", 400, unseen, 2, 3, false},
		{"seen on the last try", 400, unseen, 3, 4, false},
		{"translated message", 400, `{"message":{"source_branch":["n'existe pas"]}}`, 1, 2, false},
		{"never seen", 400, unseen, 99, 4, true},
		{"target branch missing too", 400, `{"message":{"source_branch":["does not exist"],"target_branch":["does not exist"]}}`, 99, 1, true},
		{"another refusal", 400, `{"message":"labels is invalid"}`, 99, 1, true},
		{"MR exists", 409, `{"message":["Another open merge request already exists"]}`, 99, 1, true},
		{"forge failure", 502, unseen, 99, 1, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			var posts atomic.Int32
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if int(posts.Add(1)) <= tc.refused {
					w.WriteHeader(tc.status)
					fmt.Fprint(w, tc.body)
					return
				}
				w.WriteHeader(http.StatusCreated)
				fmt.Fprint(w, opened)
			}))
			defer srv.Close()

			c, err := NewClient("token", "group/project", "main")
			if err != nil {
				t.Fatal(err)
			}
			c.SetBaseURL(srv.URL)
			c.staleBranchWaits = []time.Duration{0, 0, 0}

			mr, err := c.CreatePR("title", "body", "tenant-api/x/1", nil)
			if (err != nil) != tc.wantErr {
				t.Fatalf("err = %v, want error: %v", err, tc.wantErr)
			}
			if err == nil && mr.Number != 7 {
				t.Errorf("MR number = %d, want 7", mr.Number)
			}
			if err != nil && strings.Contains(err.Error(), "does not exist") {
				t.Errorf("error leaked the upstream body: %v", err)
			}
			if got := int(posts.Load()); got != tc.posts {
				t.Errorf("POSTs = %d, want %d", got, tc.posts)
			}
		})
	}
}

func TestListOpenPRs(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mrs := []map[string]interface{}{
			{
				"iid":           1,
				"web_url":       "https://gitlab.com/g/p/-/merge_requests/1",
				"state":         "opened",
				"title":         "[tenant-api] Update db-a",
				"source_branch": "tenant-api/db-a/20260406",
				"created_at":    "2026-04-06T10:00:00Z",
			},
			{
				"iid":           2,
				"web_url":       "https://gitlab.com/g/p/-/merge_requests/2",
				"state":         "opened",
				"title":         "Manual MR",
				"source_branch": "feature/manual-change",
				"created_at":    "2026-04-06T11:00:00Z",
			},
			{
				"iid":           3,
				"web_url":       "https://gitlab.com/g/p/-/merge_requests/3",
				"state":         "opened",
				"title":         "[tenant-api] Batch",
				"source_branch": "tenant-api/batch/20260406",
				"created_at":    "2026-04-06T12:00:00Z",
			},
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(mrs)
	}))
	defer srv.Close()

	c, _ := NewClient("token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	mrs, err := c.ListOpenPRs()
	if err != nil {
		t.Fatalf("ListOpenPRs() error: %v", err)
	}

	// Should only include tenant-api/* MRs
	if len(mrs) != 2 {
		t.Fatalf("expected 2 tenant-api MRs, got %d", len(mrs))
	}

	if mrs[0].TenantID != "db-a" {
		t.Errorf("expected tenant_id 'db-a', got %q", mrs[0].TenantID)
	}
	if mrs[1].TenantID != "" { // #3123: a batch branch names no tenant
		t.Errorf("batch branch: expected empty tenant_id, got %q", mrs[1].TenantID)
	}
}

func TestListOpenPRs_APIError(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
		fmt.Fprint(w, `{"message":"500 Internal Server Error"}`)
	}))
	defer srv.Close()

	c, _ := NewClient("token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	_, err := c.ListOpenPRs()
	if err == nil {
		t.Error("expected error from API failure")
	}
}

func TestMergeableFromGitLab(t *testing.T) {
	t.Parallel()
	tests := []struct {
		detailed string
		want     platform.MergeableState
	}{
		{"", platform.MergeableUnknown},
		{"mergeable", platform.MergeableOK},
		{"checking", platform.MergeableOK},
		{"ci_still_running", platform.MergeableOK},
		{"not_approved", platform.MergeableOK},
		{"discussions_not_resolved", platform.MergeableOK},
		{"draft_status", platform.MergeableOK},
		{"conflict", platform.MergeableConflict},
		{"broken_status", platform.MergeableConflict},
	}
	for _, tt := range tests {
		t.Run(tt.detailed, func(t *testing.T) {
			if got := mergeableFromGitLab(tt.detailed); got != tt.want {
				t.Errorf("mergeableFromGitLab(%q) = %q, want %q", tt.detailed, got, tt.want)
			}
		})
	}
}

// TestListOpenPRs_CapturesMergeStatus confirms detailed_merge_status from the
// list-MR response is mapped onto PRInfo.Mergeable without an extra request
// (#646). One conflicting MR + one clean MR.
func TestListOpenPRs_CapturesMergeStatus(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mrs := []map[string]interface{}{
			{
				"iid":                   1,
				"web_url":               "https://gitlab.com/g/p/-/merge_requests/1",
				"state":                 "opened",
				"title":                 "[tenant-api] clean",
				"source_branch":         "tenant-api/tenant-clean/20260529",
				"created_at":            "2026-05-29T10:00:00Z",
				"detailed_merge_status": "mergeable",
			},
			{
				"iid":                   2,
				"web_url":               "https://gitlab.com/g/p/-/merge_requests/2",
				"state":                 "opened",
				"title":                 "[tenant-api] conflicted",
				"source_branch":         "tenant-api/tenant-conflict/20260529",
				"created_at":            "2026-05-29T11:00:00Z",
				"detailed_merge_status": "conflict",
			},
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(mrs)
	}))
	defer srv.Close()

	c, _ := NewClient("token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	mrs, err := c.ListOpenPRs()
	if err != nil {
		t.Fatalf("ListOpenPRs() error: %v", err)
	}
	if len(mrs) != 2 {
		t.Fatalf("expected 2 MRs, got %d", len(mrs))
	}
	byTenant := map[string]platform.MergeableState{}
	for _, mr := range mrs {
		byTenant[mr.TenantID] = mr.Mergeable
	}
	if byTenant["tenant-clean"] != platform.MergeableOK {
		t.Errorf("clean MR Mergeable = %q, want %q", byTenant["tenant-clean"], platform.MergeableOK)
	}
	if byTenant["tenant-conflict"] != platform.MergeableConflict {
		t.Errorf("conflict MR Mergeable = %q, want %q", byTenant["tenant-conflict"], platform.MergeableConflict)
	}
}

func TestProjectAPIEncoding(t *testing.T) {
	t.Parallel()
	c, _ := NewClient("token", "group/subgroup/project", "main")
	encoded := c.projectAPI()
	// url.PathEscape encodes / as %2F
	if !strings.Contains(encoded, "%2F") {
		t.Errorf("expected URL-encoded path, got %q", encoded)
	}
}

func TestListOpenPRs_StateNormalization(t *testing.T) {
	t.Parallel()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mrs := []map[string]interface{}{
			{
				"iid":           1,
				"web_url":       "https://gl/1",
				"state":         "opened", // GitLab-specific state
				"title":         "MR1",
				"source_branch": "tenant-api/db-a/20260406",
			},
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(mrs)
	}))
	defer srv.Close()

	c, _ := NewClient("token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	mrs, err := c.ListOpenPRs()
	if err != nil {
		t.Fatalf("ListOpenPRs() error: %v", err)
	}
	if len(mrs) != 1 {
		t.Fatalf("expected 1 MR, got %d", len(mrs))
	}
	// State "opened" should be normalized to "open"
	if mrs[0].State != "open" {
		t.Errorf("expected normalized state 'open', got %q", mrs[0].State)
	}
}

func TestNormalizeState(t *testing.T) {
	t.Parallel()
	tests := []struct {
		input, want string
	}{
		{"opened", "open"},
		{"open", "open"},
		{"closed", "closed"},
		{"merged", "merged"},
		{"", ""},
	}
	for _, tt := range tests {
		if got := normalizeState(tt.input); got != tt.want {
			t.Errorf("normalizeState(%q) = %q, want %q", tt.input, got, tt.want)
		}
	}
}

// TestListOpenPRs_PageLimit pins the pagination safety limit: a project whose
// every page is full (100 MRs) is read for exactly platform.MaxListPages
// pages, and what those pages held is returned.
func TestListOpenPRs_PageLimit(t *testing.T) {
	t.Parallel()
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := int(hits.Add(1))
		mrs := make([]map[string]interface{}, 100)
		for i := range mrs {
			mrs[i] = map[string]interface{}{
				"iid":           n*1000 + i,
				"state":         "opened",
				"source_branch": fmt.Sprintf("tenant-api/t%d-%d/20260406", n, i),
			}
		}
		_ = json.NewEncoder(w).Encode(mrs)
	}))
	defer srv.Close()

	c, _ := NewClient("token", "group/project", "main")
	c.SetBaseURL(srv.URL)

	mrs, err := c.ListOpenPRs()
	if err != nil {
		t.Fatalf("ListOpenPRs: %v", err)
	}
	if got := int(hits.Load()); got != platform.MaxListPages {
		t.Errorf("pages fetched = %d, want platform.MaxListPages (%d)", got, platform.MaxListPages)
	}
	if len(mrs) != platform.MaxListPages*100 {
		t.Errorf("MRs returned = %d, want %d", len(mrs), platform.MaxListPages*100)
	}
}

// TestDoRequest_SendsGitLabAuthHeader pins the header the client's transport
// Auth func sets on every request.
func TestDoRequest_SendsGitLabAuthHeader(t *testing.T) {
	t.Parallel()
	var got http.Header
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.Header.Clone()
		_, _ = w.Write([]byte(`{}`))
	}))
	defer srv.Close()

	c, _ := NewClient("tok-456", "group/project", "main")
	c.SetBaseURL(srv.URL)
	if err := c.ValidateToken(); err != nil {
		t.Fatalf("ValidateToken: %v", err)
	}
	if v := got.Get("PRIVATE-TOKEN"); v != "tok-456" {
		t.Errorf("PRIVATE-TOKEN = %q, want tok-456", v)
	}
	if v := got.Get("Authorization"); v != "" {
		t.Errorf("Authorization = %q, want unset (GitLab authenticates via PRIVATE-TOKEN)", v)
	}
}
