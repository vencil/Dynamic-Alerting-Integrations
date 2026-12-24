package handler

// #5106: a batch claims every tenant it covers before it opens a PR/MR, so a
// tenant never has two open ones; and a PR/MR the forge refused to open leaves
// no branch on origin.

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/platform"
)

const batchDBA = `{"operations":[{"tenant_id":"db-a","patch":{"_silent_mode":"critical"}}]}`

// realTracker replaces f's fake tracker by the production one, fed by list.
func (f *prFixture) realTracker(list func() []platform.PRInfo) *platform.PollingTracker {
	tr := platform.NewPollingTracker(func() ([]platform.PRInfo, error) { return list(), nil }, "pending-5106", time.Hour)
	f.deps.PRTracker = tr
	return tr
}

// awaitBranchDelete makes t's cleanup wait for the background deletion of a
// refused PR's branch, before the repository's directory goes.
func awaitBranchDelete(t *testing.T) func(error) {
	t.Helper()
	done := make(chan struct{})
	t.Cleanup(func() {
		select {
		case <-done:
		case <-time.After(30 * time.Second):
			t.Error("the refused PR's branch was not deleted")
		}
	})
	return func(error) { close(done) }
}

func originBranches(t *testing.T, r *hookRepo) string {
	t.Helper()
	out, err := exec.Command("git", "-C", r.bare, "branch", "--list", "tenant-api/*").Output()
	if err != nil {
		t.Fatal(err)
	}
	return strings.TrimSpace(string(out))
}

func decodeBatch(t *testing.T, rec *httptest.ResponseRecorder) BatchResponse {
	t.Helper()
	var resp BatchResponse
	if err := json.Unmarshal(rec.Body.Bytes(), &resp); err != nil {
		t.Fatalf("decode: %v; body: %s", err, rec.Body.String())
	}
	return resp
}

// One tenant of the batch has a pending PR: the whole batch is refused, the
// op names the PR, the other one is not applied, and neither tenant stays
// claimed.
func TestBatchTenants_PRMode_PendingPRRefusesTheBatch(t *testing.T) {
	r := newHookRepo(t)
	f := newPRFixture(t, r)
	open := []platform.PRInfo{{Number: 5, WebURL: "https://example.invalid/pr/5", HeadRef: "tenant-api/db-a/1", TenantID: "db-a"}}
	tr := f.realTracker(func() []platform.PRInfo { return open })
	tr.Sync()

	rec := f.batch(t, `{"operations":[{"tenant_id":"db-a","patch":{"_silent_mode":"critical"}},{"tenant_id":"db-b","patch":{"_silent_mode":"critical"}}]}`)
	if rec.Code != http.StatusUnprocessableEntity {
		t.Fatalf("status = %d, want 422; body: %s", rec.Code, rec.Body.String())
	}
	resp := decodeBatch(t, rec)
	if resp.Status != batchStatusRejected || len(resp.Results) != 2 {
		t.Fatalf("response = %+v, want rejected with two results", resp)
	}
	if got := resp.Results[0]; got.Status != "error" || got.Code != errcode.PendingPR || !strings.Contains(got.Message, "#5: https://example.invalid/pr/5") {
		t.Errorf("db-a = %+v, want error PENDING_PR_EXISTS naming PR #5", got)
	}
	if got := resp.Results[1]; got.Status != resultNotApplied || got.Code != "" {
		t.Errorf("db-b = %+v, want not_applied", got)
	}
	if f.prs != 0 || originBranches(t, r) != "" {
		t.Errorf("PRs opened = %d, origin branches = %q; want none", f.prs, originBranches(t, r))
	}
	if blocked := tr.ClaimTenants([]string{"db-b"}); len(blocked) != 0 {
		t.Errorf("db-b is still claimed after the refusal: %v", blocked)
	}
}

// The PR merged since the last sync: the refresh before the refusal lets the
// batch through (#644, as for a PUT).
func TestBatchTenants_PRMode_StalePendingPRIsRefreshed(t *testing.T) {
	f := newPRFixture(t, newHookRepo(t))
	open := []platform.PRInfo{{Number: 5, HeadRef: "tenant-api/db-a/1", TenantID: "db-a"}}
	tr := f.realTracker(func() []platform.PRInfo { return open })
	tr.Sync()
	open = nil

	if rec := f.batch(t, batchDBA); rec.Code != http.StatusOK || f.prs != 1 {
		t.Fatalf("batch = %d %s, PRs opened = %d; want 200 and one PR", rec.Code, rec.Body.String(), f.prs)
	}
}

// Two batches for one tenant: the second is refused while the first is being
// opened, and once it is open; a batch naming one tenant twice does not block
// itself.
func TestBatchTenants_PRMode_SecondBatchRefused(t *testing.T) {
	f := newPRFixture(t, newHookRepo(t))
	f.realTracker(func() []platform.PRInfo {
		return []platform.PRInfo{{Number: 7, HeadRef: platform.BatchBranchPrefix + "1"}}
	})
	var during *httptest.ResponseRecorder
	creating := false
	f.deps.PRClient = &mockPlatformClient{createPRFunc: func(_, _, _ string, _ []string) (*platform.PRInfo, error) {
		if creating { // the nested batch was let through; do not recurse
			return nil, errors.New("a second PR was asked for")
		}
		creating = true
		during = f.batch(t, batchDBA)
		return &platform.PRInfo{Number: 7, WebURL: "https://example.invalid/pr/7", HeadRef: platform.BatchBranchPrefix + "1"}, nil
	}}

	twice := `{"operations":[{"tenant_id":"db-a","patch":{"_silent_mode":"critical"}},{"tenant_id":"db-a","patch":{"mysql_connections":"70"}}]}`
	if rec := f.batch(t, twice); rec.Code != http.StatusOK {
		t.Fatalf("first batch = %d %s, want 200", rec.Code, rec.Body.String())
	}
	for name, rec := range map[string]*httptest.ResponseRecorder{"while creating": during, "once open": f.batch(t, batchDBA)} {
		if rec.Code != http.StatusUnprocessableEntity || !strings.Contains(rec.Body.String(), string(errcode.PendingPR)) {
			t.Errorf("%s: %d %s, want 422 PENDING_PR_EXISTS", name, rec.Code, rec.Body.String())
		}
	}
}

// The forge refuses the PR: its branch goes from origin. When the forge may
// have opened it, the branch stays. Either way the tenant is free again.
func TestPRMode_CreatePRFailure_BranchOnOrigin(t *testing.T) {
	refused := &platform.APIError{Provider: "GitHub", StatusCode: http.StatusForbidden}
	for _, c := range []struct {
		name string
		err  error
		left bool
	}{
		{"refused", refused, false},
		{"circuit open", platform.ErrCircuitOpen, false},
		{"5xx", &platform.APIError{Provider: "GitHub", StatusCode: http.StatusBadGateway}, true},
		{"connection lost", errors.New("http request: EOF"), true},
	} {
		for _, batch := range []bool{false, true} {
			r := newHookRepo(t)
			f := newPRFixture(t, r)
			pushed := false
			deleted := make(chan error, 1)
			f.deps.hooks.afterBranchDelete = func(err error) { deleted <- err }
			f.deps.PRClient = &mockPlatformClient{createPRFunc: func(_, _, _ string, _ []string) (*platform.PRInfo, error) {
				pushed = originBranches(t, r) != ""
				return nil, c.err
			}}
			var rec *httptest.ResponseRecorder
			if batch {
				rec = f.batch(t, batchDBA)
			} else {
				rec = f.put(t, "tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
			}
			if !pushed {
				t.Fatalf("%s batch=%t: no branch was on origin when the PR was asked for; %d %s", c.name, batch, rec.Code, rec.Body.String())
			}
			if rec.Code != http.StatusForbidden && rec.Code != http.StatusServiceUnavailable {
				t.Errorf("%s batch=%t: status %d, want 403 or 503", c.name, batch, rec.Code)
			}
			if !c.left { // the answer does not wait for the deletion
				if err := <-deleted; err != nil {
					t.Errorf("%s batch=%t: delete: %v", c.name, batch, err)
				}
			}
			if left := originBranches(t, r); (left != "") != c.left {
				t.Errorf("%s batch=%t: origin branches = %q, want left=%t", c.name, batch, left, c.left)
			}
			if f.tracker.claimed["db-a"] {
				t.Errorf("%s batch=%t: db-a is still claimed", c.name, batch)
			}
		}
	}
}

// The forge opened the PR but its answer was lost: a retry must not open a
// second one, and is told of the first. Once the forge shows there is none,
// the retry goes through.
func TestPRMode_UnconfirmedPRBlocksARetry(t *testing.T) {
	for _, batch := range []bool{false, true} {
		for _, opened := range []bool{true, false} {
			f := newPRFixture(t, newHookRepo(t))
			var open []platform.PRInfo
			tr := f.realTracker(func() []platform.PRInfo { return open })
			asked := 0
			f.deps.PRClient = &mockPlatformClient{createPRFunc: func(_, _, head string, _ []string) (*platform.PRInfo, error) {
				asked++
				pr := platform.PRInfo{Number: asked, WebURL: "https://example.invalid/pr/x", HeadRef: head, TenantID: platform.TenantIDFromBranch(head)}
				if asked > 1 {
					return &pr, nil
				}
				if opened {
					open = append(open, pr)
				}
				return nil, &platform.APIError{Provider: "GitHub", StatusCode: http.StatusBadGateway}
			}}
			write := func() *httptest.ResponseRecorder {
				if batch {
					return f.batch(t, batchDBA)
				}
				return f.put(t, "tenants:\n  db-a:\n    _silent_mode: \"critical\"\n")
			}
			if rec := write(); rec.Code != http.StatusServiceUnavailable {
				t.Fatalf("batch=%t: first write = %d, want 503", batch, rec.Code)
			}
			if n := len(tr.PendingPRs()); n != 0 {
				t.Errorf("batch=%t: the unconfirmed PR is listed", batch)
			}
			rec := write()
			if !opened {
				if rec.Code != http.StatusOK || asked != 2 {
					t.Errorf("batch=%t, no PR on the forge: retry = %d, PRs asked for = %d; want 200 and 2", batch, rec.Code, asked)
				}
				continue
			}
			if asked != 1 || !strings.Contains(rec.Body.String(), "PENDING_PR_EXISTS") || !strings.Contains(rec.Body.String(), "/pr/x") {
				t.Errorf("batch=%t: PRs asked for = %d, retry = %d %s; want one, and a refusal naming it", batch, asked, rec.Code, rec.Body.String())
			}
		}
	}
}

// A batch PR covering a tenant the caller cannot read is not named in the
// refusal, as in a PUT's 409 (#3123).
func TestPendingPRResults_HidesWhatTheCallerCannotSee(t *testing.T) {
	f := newPRFixture(t, newHookRepo(t))
	tr := f.realTracker(func() []platform.PRInfo { return nil })
	tr.RegisterPR(platform.PRInfo{Number: 5, WebURL: "https://example.invalid/pr/5", HeadRef: platform.BatchBranchPrefix + "1", Tenants: []string{"db-a", "t-hidden"}})
	f.deps.RBAC = newRBACManager(t, `
groups:
  - name: team-a
    tenants: ["db-a"]
    permissions: [read, write]
`)
	res := pendingPRResults(f.deps, principalWithGroups("team-a"), []string{"db-a"}, []string{"db-a"})[0]
	if res.Code != errcode.PendingPR || res.Message != msgPendingPR("db-a") {
		t.Errorf("result = %+v, want PENDING_PR_EXISTS naming no PR", res)
	}
}
