package handler

// ADR-027 §7 — 403 harness for the write-plane
// org-scope gates in the handler package (sites #1-#5, #10, #11; the
// federation sites #6-#9 live in federation/org_write_enforce_test.go).
//
// Fixture shape (every test):
//   - ONE org-scoped RBAC rule (`org-scope: org`, tenants ["*"], full perms)
//     loaded through rbac.NewManager — the PRODUCTION path, so the fixture
//     passes validateConfig (org claim key declared via claim headers) and
//     the middleware resolves the caller's X-Auth-Request-Org header into
//     the principal claim the rule keys off.
//   - The org axis is fail-closed (ADR-027 §7: always enforced).
//   - A REAL tenantorg manager labeling orgEnfTenantIn with the caller's org
//     and orgEnfTenantOut with a different org.
//   - A git-backed gitops.Writer and a counted state store: a denied request
//     must not merely answer 403 / per-item error — written() pins that NO
//     commit and no state write happened (the forgot-to-return safety net).
//
// Caller rows: the "member" caller carries the org that the target tenant is
// labeled with; the "outsider" carries a different org. Outsider → 403 (or
// per-item error) + zero writes; member → non-403.
//
// "*"-semantics pins (invariant I6) live at the bottom: the org axis must
// NOT change platform-scope ("*") gates or non-tenant-data writes — the org
// axis narrows per-tenant write grants only.
//
// ⚠️ WHAT A GREEN RUN OF THIS FAMILY DOES NOT MEAN (#1710). "The family passes"
// is not "every gate is pinned". Site #10 has TWO org gates — pre-state
// (planPut's gatePre) and post-state (its gatePost) — and org membership lives in the
// admin-only `_tenant_orgs.yaml`, which no request body can move, so both gates
// receive the SAME org input and answer identically. Measured: short-circuit
// either one ALONE and this whole family still exits 0; only removing BOTH
// turns it red. The rows below therefore observe that PutTenant authorizes on
// the org axis, not WHICH gate does it — and so not where in the handler it
// runs. TestOrgWriteEnforce_PutTenant_GateRunsBeforeHeaderParsing is the row
// that pins the pre-state gate specifically; before it existed, deleting that
// gate was invisible here. When adding a gate to a site that already has one,
// check whether the new row can tell them apart, or it pins neither.

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/async"
	"github.com/vencil/tenant-api/internal/configwatcher"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/tenantorg"
	"github.com/vencil/tenant-api/internal/testutil"
	"github.com/vencil/tenant-api/internal/views"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const (
	orgEnfClaimHeader = "X-Auth-Request-Org"
	orgEnfGroup       = "org-enf-writers"
	orgEnfTenantIn    = "tenant-org-in"  // labeled with the member caller's org
	orgEnfTenantOut   = "tenant-org-out" // labeled with a different org
	orgEnfMemberOrg   = "ORG-ALPHA"
	orgEnfOutsiderOrg = "ORG-BETA"
)

const orgEnfRBACYAML = `groups:
  - name: ` + orgEnfGroup + `
    tenants: ["*"]
    permissions: [read, write, admin]
    org-scope: org
`

// orgEnfFixture bundles the org-scope harness pieces.
type orgEnfFixture struct {
	configDir string
	writer    *gitops.Writer
	state     statestore.Store // #2856: groups/views writes; counted with the commits
	rbacMgr   *rbac.Manager
	tenantOrg *tenantorg.Manager
	// stateWrites counts the state store's writes; base is main's commit
	// the commits written() counts start after.
	stateWrites atomic.Int32
	base        string
}

// written is the number of writes since the fixture was built: commits on
// main (a direct write or a batch is one; a PR-mode write commits on its own
// branch, not main) plus state store writes.
func (f *orgEnfFixture) written(t *testing.T) int32 {
	t.Helper()
	return commitsSince(t, f.configDir, f.base) + f.stateWrites.Load()
}

// commitsSince counts the commits on dir's main branch after base.
func commitsSince(t *testing.T, dir, base string) int32 {
	t.Helper()
	n, err := strconv.Atoi(strings.TrimSpace(gitOut(t, dir, "rev-list", "--count", base+"..main")))
	if err != nil {
		t.Fatal(err)
	}
	return int32(n)
}

// newOrgEnfFixture builds the harness. files seeds configDir (may be nil);
// the dir is git-initialized (branch main) so both direct commits and
// PR-mode branch writes succeed for the ALLOWED rows.
func newOrgEnfFixture(t *testing.T, files map[string]string) *orgEnfFixture {
	t.Helper()
	// The same mapping as f.tenantOrg below, also on disk: a PR-mode write
	// re-reads it from the tree its branch is cut from (#2857).
	seeded := map[string]string{"_tenant_orgs.yaml": "tenant_orgs:\n" +
		"  " + orgEnfTenantIn + ": [" + orgEnfMemberOrg + "]\n" +
		"  " + orgEnfTenantOut + ": [" + orgEnfOutsiderOrg + "]\n"}
	for k, v := range files {
		seeded[k] = v
	}
	configDir := testutil.ConfigDir(t, seeded)
	testutil.InitGitRepo(t, configDir)
	// testutil.InitGitRepo leaves the repo on the init default branch; PR-mode writes
	// check out base "main" — normalize (same as initGitConfigDir).
	cmd := exec.Command("git", "-C", configDir, "branch", "-M", "main")
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("git branch -M main: %v\n%s", err, out)
	}
	addBareOrigin(t, configDir) // a PR-mode write's push must succeed (#1724)

	f := &orgEnfFixture{configDir: configDir}
	f.writer = newTestWriter(configDir)
	f.base = strings.TrimSpace(gitOut(t, configDir, "rev-parse", "main"))
	st, err := statestore.NewDir(configDir)
	if err != nil {
		t.Fatal(err)
	}
	f.state = countingStore{Store: st, writes: &f.stateWrites}

	f.rbacMgr = newRBACManagerWithClaims(t, orgEnfRBACYAML,
		map[string]string{"org": orgEnfClaimHeader})

	f.tenantOrg = &tenantorg.Manager{Watcher: configwatcher.NewStatic("tenantorg", &tenantorg.Config{TenantOrgs: map[string][]string{
		orgEnfTenantIn:  {orgEnfMemberOrg},
		orgEnfTenantOut: {orgEnfOutsiderOrg},
	}})}
	return f
}

func (f *orgEnfFixture) deps() *Deps {
	return &Deps{
		ConfigDir: f.configDir,
		State:     f.state,
		Writer:    f.writer,
		RBAC:      f.rbacMgr,
		TenantOrg: f.tenantOrg,
		Groups:    groups.NewManager(testutil.DirStore(f.configDir)),
		Views:     views.NewManager(testutil.DirStore(f.configDir)),
		WriteMode: WriteModeDirect,
	}
}

// shareOut puts orgEnfTenantOut in the member caller's organization: in the
// loaded mapping and in the committed `_tenant_orgs.yaml`, which a PR-mode
// write reads again on the base its branch is cut from (#2857).
func (f *orgEnfFixture) shareOut(t *testing.T) {
	t.Helper()
	f.tenantOrg.Override(&tenantorg.Config{TenantOrgs: map[string][]string{
		orgEnfTenantIn: {orgEnfMemberOrg}, orgEnfTenantOut: {orgEnfMemberOrg}}})
	if err := os.WriteFile(filepath.Join(f.configDir, "_tenant_orgs.yaml"), []byte("tenant_orgs:\n"+
		"  "+orgEnfTenantIn+": ["+orgEnfMemberOrg+"]\n"+
		"  "+orgEnfTenantOut+": ["+orgEnfMemberOrg+"]\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	runGit(t, f.configDir, "add", "_tenant_orgs.yaml")
	runGit(t, f.configDir, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "share out")
	f.base = strings.TrimSpace(gitOut(t, f.configDir, "rev-parse", "main"))
}

// orgEnfIdentity stamps the org-scoped caller identity onto a request.
// callerOrg selects the row: orgEnfMemberOrg / orgEnfOutsiderOrg.
func orgEnfIdentity(req *http.Request, callerOrg string) *http.Request {
	req.Header.Set("X-Forwarded-Email", "org-caller@example.com")
	req.Header.Set("X-Forwarded-Groups", orgEnfGroup)
	req.Header.Set(orgEnfClaimHeader, callerOrg)
	return req
}

// ── Site #10: PutTenant (direct write mode) ────────────────────────────────

func TestOrgWriteEnforce_PutTenant_Direct(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name      string
		callerOrg string
		wantDeny  bool
	}{
		{"outsider_denied_403_no_write", orgEnfOutsiderOrg, true},
		{"member_allowed", orgEnfMemberOrg, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newOrgEnfFixture(t, nil)
			body := bytes.NewBufferString("tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"critical\"\n")
			req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, body)
			req = orgEnfIdentity(req, tc.callerOrg)
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(PutTenant(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

			if tc.wantDeny {
				if w.Code != http.StatusForbidden {
					t.Fatalf("outsider: status = %d, want 403; body=%s", w.Code, w.Body.String())
				}
				if n := f.written(t); n != 0 {
					t.Errorf("outsider: writer committed %d time(s), want 0 (denied request must not write)", n)
				}
			} else {
				if w.Code != http.StatusOK {
					t.Fatalf("member: status = %d, want 200; body=%s", w.Code, w.Body.String())
				}
				if n := f.written(t); n != 1 {
					t.Errorf("member: writer commits = %d, want 1", n)
				}
			}
		})
	}
}

// PR mode: the top-of-handler gate must fire BEFORE any PR machinery — a
// denied caller must not even claim the tenant (no side effect, no probe).
func TestOrgWriteEnforce_PutTenant_PRModeDeniedBeforeClaim(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, nil)
	tracker := &mockPlatformTracker{}
	client := &mockPlatformClient{}
	d := f.deps()
	d.WriteMode = WriteModePRGitHub
	d.PRClient = client
	d.PRTracker = tracker

	body := bytes.NewBufferString("tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, body)
	req = orgEnfIdentity(req, orgEnfOutsiderOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(PutTenant(d).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403; body=%s", w.Code, w.Body.String())
	}
	if len(tracker.claimed) != 0 || len(tracker.prs) != 0 {
		t.Errorf("denied PR-mode request touched the tracker: claimed=%v prs=%v", tracker.claimed, tracker.prs)
	}
	if n := f.written(t); n != 0 {
		t.Errorf("denied PR-mode request committed %d time(s), want 0", n)
	}
}

// tenant_put.go states an ORDERING property, not just an authorization one:
// the gate sits at the top of the handler "BEFORE the body is read, so a denied
// caller triggers no side effect on either write path (direct commit or PR
// mode) and learns nothing from policy-violation details". Nothing pinned that
// (#1710): the two rows above assert only "403 + zero commits", and the handler
// has TWO org gates — pre-state (:81) and post-state (:109) — that receive the
// SAME org input, because org membership lives in the admin-only
// `_tenant_orgs.yaml` and cannot be moved by the body. Measured: short-circuit
// either one alone and the whole TestOrgWriteEnforce family still passes
// (rc=0); only removing BOTH turns it red. So the family observes that PutTenant
// authorizes on the org axis, but not WHICH gate does it — and therefore not
// where in the handler it runs.
//
// What that ordering buys is real: a caller with no write permission learns
// nothing about the tenant before the gate. #4821: the route judges the
// request's own shape — X-DA-Base-Hash's format, the body's size — before any
// gate, the same for every caller and every tenant, so a malformed header is
// a 400 to anyone. The probe therefore sends a well-formed, stale hash: past
// the route, the pre-state gate must answer it with 403 before the hash is
// compared with the file (a 409 that would describe the tenant's file).
//
// The message assertion is what makes this pin the PRE-state gate specifically:
// a bare 403 is also what rbac.writeForbidden (the middleware, org-blind) and
// requireOrgWriteProposedAt (the post-state gate) produce. Only RequireOrgWrite
// appends this suffix.
func TestOrgWriteEnforce_PutTenant_GateRunsBeforeHeaderParsing(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, nil)

	body := bytes.NewBufferString("tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"critical\"\n")
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, body)
	req = orgEnfIdentity(req, orgEnfOutsiderOrg)
	req.Header.Set(BaseHashHeader, "0000000000000000")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(PutTenant(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403 — authorization must precede judging %s against the file; body=%s",
			w.Code, BaseHashHeader, w.Body.String())
	}
	code, errText := decodeEnvelope(t, w)
	if code != string(errcode.Forbidden) {
		t.Errorf("code = %q, want %q", code, errcode.Forbidden)
	}
	if want := "(permission and organization-scope checks, ADR-027)"; !strings.Contains(errText, want) {
		t.Errorf("error = %q, want it to contain %q — that suffix is what separates the\n"+
			"pre-state gate from the middleware and the post-state gate", errText, want)
	}
	if n := f.written(t); n != 0 {
		t.Errorf("denied request committed %d time(s), want 0", n)
	}
}

// ── Site #11: PutTenantCustomAlerts ────────────────────────────────────────

func TestOrgWriteEnforce_PutCustomAlerts(t *testing.T) {
	t.Parallel()

	// A well-formed request (#4821: the route judges its shape first, for
	// every caller), so what answers is the handler's gate: an outsider's 403,
	// or, for the member, what follows it (this fixture has no tenant file: 404).
	do := func(t *testing.T, f *orgEnfFixture, d *Deps, callerOrg string) *httptest.ResponseRecorder {
		t.Helper()
		body := bytes.NewBufferString(`{"custom_alerts":[]}`)
		req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn+"/custom-alerts", "id", orgEnfTenantIn, body)
		req.Header.Set(BaseHashHeader, "0000000000000000")
		req = orgEnfIdentity(req, callerOrg)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(PutTenantCustomAlerts(d).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)
		return w
	}

	t.Run("outsider_denied_403", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, nil)
		w := do(t, f, f.deps(), orgEnfOutsiderOrg)
		if w.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403; body=%s", w.Code, w.Body.String())
		}
		if n := f.written(t); n != 0 {
			t.Errorf("denied request committed %d time(s), want 0", n)
		}
	})

	// Authorization must come BEFORE feature availability: in PR mode an
	// outsider gets 403, NOT the 501 — write-mode is not probeable by an
	// unauthorized caller.
	t.Run("outsider_pr_mode_403_not_501", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, nil)
		d := f.deps()
		d.WriteMode = WriteModePRGitHub
		w := do(t, f, d, orgEnfOutsiderOrg)
		if w.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403 (authz precedes the PR-mode 501); body=%s", w.Code, w.Body.String())
		}
	})

	// Member passes the gate; the missing tenant file is then a 404 —
	// deterministically NOT 403, proving the org gate admitted the caller.
	t.Run("member_passes_gate", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, nil)
		w := do(t, f, f.deps(), orgEnfMemberOrg)
		if w.Code == http.StatusForbidden {
			t.Fatalf("member denied: status = 403; body=%s", w.Body.String())
		}
		if w.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404 (no tenant file, past the org gate); body=%s", w.Code, w.Body.String())
		}
	})
}

// ── Sites #3/#4: BatchTenants (sync / async / PR-mode pre-validation) ─────

// orgEnfBatchBody: one op on the member-org tenant, one on the other-org
// tenant — a single caller (member org) must see a per-item split.
func orgEnfBatchBody(t *testing.T) *bytes.Buffer {
	t.Helper()
	reqBody, err := json.Marshal(BatchRequest{Operations: []BatchOperation{
		{TenantID: orgEnfTenantIn, Patch: map[string]string{"_silent_mode": "warning"}},
		{TenantID: orgEnfTenantOut, Patch: map[string]string{"_silent_mode": "warning"}},
	}})
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	return bytes.NewBuffer(reqBody)
}

func orgEnfCheckBatchResults(t *testing.T, results []BatchResult) {
	t.Helper()
	if len(results) != 2 {
		t.Fatalf("results = %d, want 2: %+v", len(results), results)
	}
	byTenant := map[string]BatchResult{}
	for _, r := range results {
		byTenant[r.TenantID] = r
	}
	// #2900: the other-org op is refused and rejects the batch, so the
	// member-org op is not written either.
	if got := byTenant[orgEnfTenantIn]; got.Status != resultNotApplied {
		t.Errorf("member-org tenant result = %+v, want not_applied", got)
	}
	out := byTenant[orgEnfTenantOut]
	if out.Status != "error" || !strings.Contains(out.Message, "insufficient permissions") || out.Code != errcode.Forbidden {
		t.Errorf("other-org tenant result = %+v, want the per-item permissions error, code %s (#3226)", out, errcode.Forbidden)
	}
}

func TestOrgWriteEnforce_BatchTenants_Sync(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, nil)
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", orgEnfBatchBody(t))
	req.Header.Set("Content-Type", "application/json")
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(batchRoute(f.deps()), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)

	if w.Code != http.StatusUnprocessableEntity {
		t.Fatalf("status = %d, want 422; body=%s", w.Code, w.Body.String())
	}
	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	orgEnfCheckBatchResults(t, resp.Results)
	if n := f.written(t); n != 0 {
		t.Errorf("writer commits = %d, want 0 (the batch is rejected whole)", n)
	}
}

func TestOrgWriteEnforce_BatchTenants_Async(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, nil)
	taskMgr := async.NewManager(2)
	defer taskMgr.Close()
	d := f.deps()
	d.Tasks = taskMgr

	req := httptest.NewRequest("POST", "/api/v1/tenants/batch?async=true", orgEnfBatchBody(t))
	req.Header.Set("Content-Type", "application/json")
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(batchRoute(d), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)

	if w.Code != http.StatusAccepted {
		t.Fatalf("status = %d, want 202; body=%s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	taskID, _ := resp["task_id"].(string)
	if taskID == "" {
		t.Fatal("task_id empty in async response")
	}

	final := pollUntilTerminal(t, taskMgr, taskID, 5*time.Second)
	results := make([]BatchResult, 0, len(final.Results))
	for _, r := range final.Results {
		results = append(results, BatchResult{TenantID: r.TenantID, Status: r.Status, Message: r.Message, Code: r.Code})
	}
	orgEnfCheckBatchResults(t, results)
	if n := f.written(t); n != 0 {
		t.Errorf("writer commits = %d, want 0 (the batch is rejected whole)", n)
	}
}

// Site #4 (spec §6 T7, handler half): the async batch path must resolve each
// tenant's org list at EXECUTION time, not at submit time. A single-worker
// pool held by a blocker lets us hot-reload _tenant_orgs.yaml AFTER the HTTP
// request returned 202 but BEFORE the queued batch task runs. The tenant is
// labeled with a DIFFERENT org at submit (member would be denied) and
// relabeled to the member's org before execution — the op must end AUTHORIZED,
// which is only possible if the closure reads the live tenantorg manager in
// the loop. The stale-orgs mutant (pre-resolving orgs into the closure before
// Submit) captures the submit-time mapping and stays denied → this test fails
// it. The rbac-half sibling (TestAllowedInOrg_TenantorgSnapshotSwap) proves
// AllowedInOrg itself holds no snapshot state.
func TestOrgWriteEnforce_BatchTenants_Async_ResolvesOrgsAtExecutionTime(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, nil)
	// Single worker + a blocker task pin execution until we release it. The
	// batch task queues behind the blocker (workCh is FIFO), so the reload
	// below is guaranteed to land before the batch closure runs.
	taskMgr := async.NewManager(1)
	defer taskMgr.Close()
	release := make(chan struct{})
	taskMgr.Submit("blocker", "", func(ctx context.Context) ([]async.TaskResult, error) {
		<-release
		return nil, nil
	})

	// Submit-time mapping: target tenant is in a DIFFERENT org → member denied.
	f.tenantOrg.Override(&tenantorg.Config{TenantOrgs: map[string][]string{
		orgEnfTenantIn: {orgEnfOutsiderOrg},
	}})

	body, err := json.Marshal(BatchRequest{Operations: []BatchOperation{
		{TenantID: orgEnfTenantIn, Patch: map[string]string{"_silent_mode": "warning"}},
	}})
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	d := f.deps()
	d.Tasks = taskMgr
	req := httptest.NewRequest("POST", "/api/v1/tenants/batch?async=true", bytes.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(batchRoute(d), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
	if w.Code != http.StatusAccepted {
		t.Fatalf("status = %d, want 202; body=%s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	taskID, _ := resp["task_id"].(string)
	if taskID == "" {
		t.Fatal("task_id empty in async response")
	}

	// Hot-reload AFTER submit, BEFORE execution: relabel to the member's org,
	// then release the worker so the batch task runs against the NEW mapping.
	f.tenantOrg.Override(&tenantorg.Config{TenantOrgs: map[string][]string{
		orgEnfTenantIn: {orgEnfMemberOrg},
	}})
	close(release)

	final := pollUntilTerminal(t, taskMgr, taskID, 5*time.Second)
	if len(final.Results) != 1 || final.Results[0].Status == "error" {
		t.Fatalf("execution-time resolution failed: op must be authorized after the reload, got %+v", final.Results)
	}
	if n := f.written(t); n != 1 {
		t.Errorf("writer commits = %d, want exactly 1 (op authorized at execution time)", n)
	}
}

// PR-mode pre-validation (site #3): the inline OrgAllowed check must refuse
// the denied op BEFORE any branch is written; since #2900 that rejects the
// batch, so no PR is opened at all.
func TestOrgWriteEnforce_BatchTenants_PRModePrevalidation(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, nil)
	var prTenants string
	client := &mockPlatformClient{
		createPRFunc: func(title, body, headBranch string, labels []string) (*platform.PRInfo, error) {
			prTenants = body
			return &platform.PRInfo{Number: 5, WebURL: "https://gh/5", State: "open", HeadRef: headBranch}, nil
		},
	}
	d := f.deps()
	d.WriteMode = WriteModePRGitHub
	d.PRClient = client
	d.PRTracker = &mockPlatformTracker{}

	req := httptest.NewRequest("POST", "/api/v1/tenants/batch", orgEnfBatchBody(t))
	req.Header.Set("Content-Type", "application/json")
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(batchRoute(d), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)

	if w.Code != http.StatusUnprocessableEntity {
		t.Fatalf("status = %d, want 422; body=%s", w.Code, w.Body.String())
	}
	var resp BatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	orgEnfCheckBatchResults(t, resp.Results)
	if prTenants != "" {
		t.Errorf("a rejected batch opened a PR: %q", prTenants)
	}
}

// ── Sites #1/#2: PutGroup / DeleteGroup member funnel ──────────────────────

func TestOrgWriteEnforce_PutGroup(t *testing.T) {
	t.Parallel()
	t.Run("outsider_member_denied_403_no_write", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, nil)
		body := bytes.NewBufferString(`{"label":"G","members":["` + orgEnfTenantOut + `"]}`)
		req := testutil.ChiRequest("PUT", "/api/v1/groups/g1", "id", "g1", body)
		req = orgEnfIdentity(req, orgEnfMemberOrg)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(PutGroup(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, req)

		if w.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403; body=%s", w.Code, w.Body.String())
		}
		if !strings.Contains(w.Body.String(), orgEnfTenantOut) {
			t.Errorf("403 body should list the forbidden member id: %s", w.Body.String())
		}
		if n := f.written(t); n != 0 {
			t.Errorf("denied request committed %d time(s), want 0", n)
		}
	})
	t.Run("member_tenants_allowed", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, nil)
		body := bytes.NewBufferString(`{"label":"G","members":["` + orgEnfTenantIn + `"]}`)
		req := testutil.ChiRequest("PUT", "/api/v1/groups/g1", "id", "g1", body)
		req = orgEnfIdentity(req, orgEnfMemberOrg)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(PutGroup(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, req)

		if w.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200; body=%s", w.Code, w.Body.String())
		}
		if n := f.written(t); n != 1 {
			t.Errorf("writer commits = %d, want 1", n)
		}
	})
}

const orgEnfGroupsYAML = `groups:
  g-out:
    label: OtherOrg
    members: [` + orgEnfTenantOut + `]
  g-in:
    label: MemberOrg
    members: [` + orgEnfTenantIn + `]
`

func TestOrgWriteEnforce_DeleteGroup(t *testing.T) {
	t.Parallel()
	// g-out's only member is other-org, so GET /groups/g-out is a 404 for this
	// caller. DELETE answers the same 404 (#1531): the 403 it used to give
	// confirmed the group the read plane hides and named its member.
	t.Run("outsider_only_group_is_404_no_write", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, map[string]string{"_groups.yaml": orgEnfGroupsYAML})
		req := testutil.ChiRequest("DELETE", "/api/v1/groups/g-out", "id", "g-out", nil)
		req = orgEnfIdentity(req, orgEnfMemberOrg)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(DeleteGroup(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, req)

		if w.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404; body=%s", w.Code, w.Body.String())
		}
		if strings.Contains(w.Body.String(), orgEnfTenantOut) {
			t.Errorf("404 body names the hidden member: %s", w.Body.String())
		}
		if n := f.written(t); n != 0 {
			t.Errorf("denied request committed %d time(s), want 0", n)
		}
	})
	t.Run("member_group_allowed", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, map[string]string{"_groups.yaml": orgEnfGroupsYAML})
		req := testutil.ChiRequest("DELETE", "/api/v1/groups/g-in", "id", "g-in", nil)
		req = orgEnfIdentity(req, orgEnfMemberOrg)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(DeleteGroup(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, req)

		if w.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200; body=%s", w.Code, w.Body.String())
		}
		if n := f.written(t); n != 1 {
			t.Errorf("writer commits = %d, want 1", n)
		}
	})
}

// ── Site #5: GroupBatch member loop ────────────────────────────────────────

const orgEnfMixedGroupYAML = `groups:
  g-mixed:
    label: Mixed
    members: [` + orgEnfTenantIn + `, ` + orgEnfTenantOut + `]
`

// orgEnfGroupMemberFiles is groupsYAML plus a tenant file for each g-mixed
// member: a group batch skips a member that does not exist (#2882), so the
// members must be on disk for the batch to reach its permission checks.
func orgEnfGroupMemberFiles(groupsYAML string) map[string]string {
	files := map[string]string{"_groups.yaml": groupsYAML}
	for _, id := range []string{orgEnfTenantIn, orgEnfTenantOut} {
		files[id+".yaml"] = "tenants:\n  " + id + ": {}\n"
	}
	return files
}

func TestOrgWriteEnforce_GroupBatch_Sync(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, orgEnfGroupMemberFiles(orgEnfMixedGroupYAML))
	body := bytes.NewBufferString(`{"patch":{"_silent_mode":"warning"}}`)
	req := testutil.ChiRequest("POST", "/api/v1/groups/g-mixed/batch", "id", "g-mixed", body)
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(groupBatchRoute(f.deps()), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)

	if w.Code != http.StatusUnprocessableEntity {
		t.Fatalf("status = %d, want 422; body=%s", w.Code, w.Body.String())
	}
	var resp GroupBatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	// The other-org member is still refused — and since #2900 that rejects
	// the batch, so nothing is committed — but it does not appear in the
	// response (#1530): GET /groups/g-mixed hides it,
	// and this endpoint runs over the stored member list rather than ids the
	// caller sent. This used to pin its per-item error via
	// orgEnfCheckBatchResults — a backward-compat pin from the org-enforce
	// rollout, not a decision to disclose the member. The summary counts only
	// what is shown, or it would disclose the member as a number.
	orgEnfCheckGroupBatchVisible(t, resp.Results, resp.Summary)
	if n := f.written(t); n != 0 {
		t.Errorf("writer commits = %d, want 0 (the batch is rejected whole)", n)
	}
}

// orgEnfCheckGroupBatchVisible: a group batch over g-mixed, seen by the
// member-org caller, shows only the member-org tenant — in results AND summary.
// The hidden member's refusal rejected the batch (#2900), so the visible one
// is not applied.
func orgEnfCheckGroupBatchVisible(t *testing.T, results []BatchResult, summary string) {
	t.Helper()
	if len(results) != 1 || results[0].TenantID != orgEnfTenantIn || results[0].Status != resultNotApplied {
		t.Errorf("results = %+v, want only %s not_applied", results, orgEnfTenantIn)
	}
	if summary != "1 not applied" {
		t.Errorf("summary = %q, want %q (it must not count the hidden member)", summary, "1 not applied")
	}
}

// ── Invariant I6: enforce must NOT change "*"-scope / non-tenant surfaces ──

// The tenant LIST route gate is the platform "*" read check — org-blind by
// design. Under enforce, an org-scoped-only caller still reaches the list
// (200); per-tenant visibility inside is ScopeAllowed's org filter.
func TestOrgWriteEnforce_StarSemantics_ListEndpoint(t *testing.T) {
	t.Parallel()
	tenantYAML := "tenants:\n  %s:\n    _silent_mode: \"critical\"\n"
	f := newOrgEnfFixture(t, map[string]string{
		orgEnfTenantIn + ".yaml":  strings.ReplaceAll(tenantYAML, "%s", orgEnfTenantIn),
		orgEnfTenantOut + ".yaml": strings.ReplaceAll(tenantYAML, "%s", orgEnfTenantOut),
	})
	req := httptest.NewRequest("GET", "/api/v1/tenants", nil)
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(ListTenants(f.deps()), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("org-scoped caller must pass the \"*\" list route gate under enforce: status = %d; body=%s",
			w.Code, w.Body.String())
	}
	if !strings.Contains(w.Body.String(), orgEnfTenantIn) {
		t.Errorf("member-org tenant missing from list: %s", w.Body.String())
	}
	if strings.Contains(w.Body.String(), orgEnfTenantOut) {
		t.Errorf("other-org tenant visible in enforce mode list: %s", w.Body.String())
	}
}

// Site #5 async: GroupBatch's async path funnels through the same
// executeBatchOps as the sync path (#2339), so the
// per-member org gate must hold after the HTTP request has returned. Mirrors
// the sync GroupBatch pin plus the async submit/poll cycle.
func TestOrgWriteEnforce_GroupBatch_Async(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, orgEnfGroupMemberFiles(orgEnfMixedGroupYAML))
	taskMgr := async.NewManager(2)
	defer taskMgr.Close()
	d := f.deps()
	d.Tasks = taskMgr

	body := bytes.NewBufferString(`{"patch":{"_silent_mode":"warning"}}`)
	req := testutil.ChiRequest("POST", "/api/v1/groups/g-mixed/batch?async=true", "id", "g-mixed", body)
	req = orgEnfIdentity(req, orgEnfMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(groupBatchRoute(d), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)

	if w.Code != http.StatusAccepted {
		t.Fatalf("status = %d, want 202; body=%s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	taskID, _ := resp["task_id"].(string)
	if taskID == "" {
		t.Fatal("task_id empty in async response")
	}

	final := pollUntilTerminal(t, taskMgr, taskID, 5*time.Second)
	results := make([]BatchResult, 0, len(final.Results))
	for _, r := range final.Results {
		results = append(results, BatchResult{TenantID: r.TenantID, Status: r.Status, Message: r.Message, Code: r.Code})
	}
	// The task manager keeps every result (both members, as executed)...
	orgEnfCheckBatchResults(t, results)
	if n := f.written(t); n != 0 {
		t.Errorf("writer commits = %d, want 0 (the batch is rejected whole)", n)
	}

	// ...but GET /tasks/{id} shows this caller only what the sync response
	// shows — results AND summary (#1530). Before the fix the results were
	// filtered here while the summary still said "1 succeeded, 1 failed".
	greq := testutil.ChiRequest("GET", "/api/v1/tasks/"+taskID, "id", taskID, nil)
	greq = orgEnfIdentity(greq, orgEnfMemberOrg)
	gw := httptest.NewRecorder()
	wrapWithRBACMiddleware(GetTask(d), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(gw, greq)
	if gw.Code != http.StatusOK {
		t.Fatalf("GET task status = %d, want 200; body=%s", gw.Code, gw.Body.String())
	}
	var polled async.Task
	if err := json.Unmarshal(gw.Body.Bytes(), &polled); err != nil {
		t.Fatalf("unmarshal task: %v", err)
	}
	visible := make([]BatchResult, 0, len(polled.Results))
	for _, r := range polled.Results {
		visible = append(visible, BatchResult{TenantID: r.TenantID, Status: r.Status, Message: r.Message})
	}
	orgEnfCheckGroupBatchVisible(t, visible, polled.Summary)
}

// Saved views are NOT tenant data, but they are not exempt from the org axis
// either: an org-scoped "*" rule may neither write nor read them (#3160). TestViewsBar_OrgScopedStarRefused
// (views_bar_test.go) pins it; it replaced the I6 pin that used to live here
// (TestOrgWriteEnforce_StarSemantics_ViewsWriteUnchanged), which asserted the
// opposite.

// #3039 (#1530): a file can declare several tenants, and validation reads the
// whole file. A message about a tenant the caller may not read names neither
// the tenant nor its keys: it says only "another place in the file" (the
// details go to the log). A tenant the caller may read is named. The rule is
// tenantNamesFor, the one describePath and disclosedFindings use.
//
// #3064: such a file is git-managed, so the only answer still built on it is
// GET's effective view (its validation fields) — which keeps the rule. Every
// write to it, and the dry-run, is refused with TENANT_GIT_MANAGED before any
// validation, whatever the caller may read, and the refusal names nothing of
// the other tenant (wantGitManaged rows).
func TestValidationMessagesNameOnlyReadableTenants(t *testing.T) {
	t.Parallel()
	const flat = "tenants:\n" +
		"  " + orgEnfTenantIn + ":\n    _silent_mode: \"critical\"\n" +
		"  " + orgEnfTenantOut + ":\n    _silent_mode: secret_mode_b\n    mysql_threads_running:\n      default: \"1\"\n      expires: secret_expiry_b\n    mysql_cpu: \"3\"\n"
	// What a PUT of the caller's own section would send (API-shaped).
	const own = "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
	// The bad expires is an error, the bad silent mode a value notice on GET,
	// mysql_cpu a renamed-key notice. (An unread key is the shared key
	// verdict's, which GET does not ask for: ADR-038 decision 11.)
	hidden := []string{orgEnfTenantOut, "secret_mode_b", "secret_expiry_b", "mysql_cpu"}
	files := map[string]string{
		"_defaults.yaml":         "defaults:\n  mysql_threads_running: 5\n",
		orgEnfTenantIn + ".yaml": flat,
	}
	batchBody := func(t *testing.T) *bytes.Buffer {
		b, err := json.Marshal(BatchRequest{Operations: []BatchOperation{
			{TenantID: orgEnfTenantIn, Patch: map[string]string{"_silent_mode": "warning"}}}})
		if err != nil {
			t.Fatal(err)
		}
		return bytes.NewBuffer(b)
	}
	calls := []struct {
		name string
		call func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder
		code int
		// wantGitManaged: refused as git-managed (#3064), for every caller.
		wantGitManaged bool
	}{
		{"batch PATCH", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			req := httptest.NewRequest("POST", "/api/v1/tenants/batch", batchBody(t))
			req.Header.Set("Content-Type", "application/json")
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(batchRoute(f.deps()), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusUnprocessableEntity, true},
		{"PUT", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, bytes.NewBufferString(own))
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(PutTenant(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusConflict, true},
		{"custom alerts", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			b, err := json.Marshal(PutCustomAlertsRequest{CustomAlerts: []map[string]any{}})
			if err != nil {
				t.Fatal(err)
			}
			req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn+"/custom-alerts", "id", orgEnfTenantIn, bytes.NewBuffer(b))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set(BaseHashHeader, cfg.ComputeSourceHash([]byte(flat)))
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(PutTenantCustomAlerts(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusConflict, true},
		{"dry-run", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			req := testutil.ChiRequest("POST", "/api/v1/tenants/"+orgEnfTenantIn+"/validate", "id", orgEnfTenantIn, bytes.NewBufferString(own))
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(ValidateTenant(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusOK, true},
		{"GET", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			req := testutil.ChiRequest("GET", "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, nil)
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(GetTenant(f.deps()), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusOK, false},
	}
	for _, c := range calls {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			f := newOrgEnfFixture(t, files)
			for _, readable := range []bool{false, true} {
				if readable {
					f.tenantOrg.Override(&tenantorg.Config{TenantOrgs: map[string][]string{
						orgEnfTenantIn: {orgEnfMemberOrg}, orgEnfTenantOut: {orgEnfMemberOrg}}})
				}
				w := c.call(t, f)
				body := w.Body.String()
				if w.Code != c.code {
					t.Fatalf("readable=%v: status %d, want %d: %s", readable, w.Code, c.code, body)
				}
				if n := f.written(t); n != 0 {
					t.Errorf("writer commits = %d, want 0", n)
				}
				if c.wantGitManaged {
					if !strings.Contains(body, string(errcode.TenantGitManaged)) {
						t.Errorf("readable=%v: want %s: %s", readable, errcode.TenantGitManaged, body)
					}
					for _, h := range hidden {
						if strings.Contains(body, h) {
							t.Errorf("readable=%v: the refusal names %q: %s", readable, h, body)
						}
					}
					continue
				}
				// GET: only the validation fields are built on the file.
				var d TenantDetail
				if err := json.Unmarshal(w.Body.Bytes(), &d); err != nil {
					t.Fatalf("unmarshal: %v: %s", err, body)
				}
				msgs := strings.Join(append(append([]string(nil), d.Warnings...), d.Notices...), "\n")
				if !readable {
					if !strings.Contains(msgs, "another place in the file") {
						t.Fatalf("want the other tenant said to be another place: %s", msgs)
					}
					for _, h := range hidden {
						if strings.Contains(body, h) {
							t.Errorf("the answer names %q, which only a reader of %s may see: %s", h, orgEnfTenantOut, body)
						}
					}
					continue
				}
				// Must fire: once the caller may read the other tenant, its
				// messages are named in full.
				if strings.Contains(msgs, "another place in the file") {
					t.Errorf("readable: still said to be another place: %s", msgs)
				}
				for _, h := range hidden {
					if !strings.Contains(msgs, h) {
						t.Errorf("readable: the answer does not name %q: %s", h, msgs)
					}
				}
			}
		})
	}
}

// #3039, the two PR-mode paths. #3064: both refuse the git-managed tenant on
// the fresh base before anything is validated, for every caller, naming
// nothing of the other tenant; no branch is cut.
func TestValidationMessagesNameOnlyReadableTenants_PRMode(t *testing.T) {
	t.Parallel()
	const flat = "tenants:\n" +
		"  " + orgEnfTenantIn + ":\n    _silent_mode: \"critical\"\n" +
		"  " + orgEnfTenantOut + ":\n    secret_key_b: \"1\"\n    d: |-\n\n      a\n"
	prDeps := func(f *orgEnfFixture) *Deps {
		d := f.deps()
		d.WriteMode = WriteModePRGitHub
		d.PRClient = &mockPlatformClient{}
		d.PRTracker = &mockPlatformTracker{}
		return d
	}
	for _, c := range []struct {
		name string
		call func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder
		code int
	}{
		{"PUT", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			body := "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
			req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, bytes.NewBufferString(body))
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(PutTenant(prDeps(f)).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusConflict},
		{"batch PATCH", func(t *testing.T, f *orgEnfFixture) *httptest.ResponseRecorder {
			b, err := json.Marshal(BatchRequest{Operations: []BatchOperation{
				{TenantID: orgEnfTenantIn, Patch: map[string]string{"_silent_mode": "warning"}}}})
			if err != nil {
				t.Fatal(err)
			}
			req := httptest.NewRequest("POST", "/api/v1/tenants/batch", bytes.NewBuffer(b))
			req.Header.Set("Content-Type", "application/json")
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(batchRoute(prDeps(f)), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
			return w
		}, http.StatusUnprocessableEntity},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			f := newOrgEnfFixture(t, map[string]string{orgEnfTenantIn + ".yaml": flat})
			for _, readable := range []bool{false, true} {
				if readable {
					f.shareOut(t)
				}
				w := c.call(t, f)
				body := w.Body.String()
				if w.Code != c.code || !strings.Contains(body, string(errcode.TenantGitManaged)) {
					t.Fatalf("readable=%v: status %d (want %d %s): %s", readable, w.Code, c.code, errcode.TenantGitManaged, body)
				}
				for _, h := range []string{orgEnfTenantOut, "secret_key_b"} {
					if strings.Contains(body, h) {
						t.Errorf("readable=%v: the refusal names %q: %s", readable, h, body)
					}
				}
				if n := f.written(t); n != 0 {
					t.Errorf("writer commits = %d, want 0", n)
				}
				if br := foreignPRBranchFile(t, f); br != "" {
					t.Errorf("a PR branch carries the write:\n%s", br)
				}
			}
		})
	}
}

// #3039: an async batch's results are stored in the task manager and served
// to whoever polls the task, not only to the submitter — so they name no
// other tenant even when the submitter may read it (executeBatchOps,
// batchResultsStored). #3064: on a shared file the op is refused as
// git-managed, synchronously and asynchronously alike, naming nothing of the
// other tenant either way.
func TestValidationMessagesAsyncBatchNamesNoOtherTenant(t *testing.T) {
	t.Parallel()
	const flat = "tenants:\n" +
		"  " + orgEnfTenantIn + ":\n    _silent_mode: \"critical\"\n" +
		"  " + orgEnfTenantOut + ":\n    secret_key_b: \"1\"\n"
	f := newOrgEnfFixture(t, map[string]string{orgEnfTenantIn + ".yaml": flat})
	// The submitter may read the other tenant.
	f.tenantOrg.Override(&tenantorg.Config{TenantOrgs: map[string][]string{
		orgEnfTenantIn: {orgEnfMemberOrg}, orgEnfTenantOut: {orgEnfMemberOrg}}})
	taskMgr := async.NewManager(2)
	defer taskMgr.Close()
	d := f.deps()
	d.Tasks = taskMgr
	submit := func(t *testing.T, target string) *httptest.ResponseRecorder {
		b, err := json.Marshal(BatchRequest{Operations: []BatchOperation{
			{TenantID: orgEnfTenantIn, Patch: map[string]string{"_silent_mode": "warning"}}}})
		if err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequest("POST", target, bytes.NewBuffer(b))
		req.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(batchRoute(d), f.rbacMgr, rbac.PermRead, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
		return w
	}
	check := func(what, got string) {
		t.Helper()
		if !strings.Contains(got, string(errcode.TenantGitManaged)) {
			t.Errorf("%s: want %s: %s", what, errcode.TenantGitManaged, got)
		}
		for _, h := range []string{orgEnfTenantOut, "secret_key_b"} {
			if strings.Contains(got, h) {
				t.Errorf("%s names %q: %s", what, h, got)
			}
		}
	}

	check("sync answer", submit(t, "/api/v1/tenants/batch").Body.String())

	w := submit(t, "/api/v1/tenants/batch?async=true")
	if w.Code != http.StatusAccepted {
		t.Fatalf("status = %d, want 202; body=%s", w.Code, w.Body.String())
	}
	var resp map[string]interface{}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	taskID, _ := resp["task_id"].(string)
	if taskID == "" {
		t.Fatal("task_id empty in async response")
	}
	final := pollUntilTerminal(t, taskMgr, taskID, 5*time.Second)
	raw, err := json.Marshal(final)
	if err != nil {
		t.Fatal(err)
	}
	check("stored results", string(raw))
	if n := f.written(t); n != 0 {
		t.Errorf("writer commits = %d, want 0", n)
	}
}

// countingStore counts the Mutate calls of Store that wrote a record.
type countingStore struct {
	statestore.Store
	writes *atomic.Int32
}

func (s countingStore) Mutate(ctx context.Context, key string, m statestore.Meta, t statestore.Transform) (bool, error) {
	changed, err := s.Store.Mutate(ctx, key, m, t)
	if changed {
		s.writes.Add(1)
	}
	return changed, err
}
