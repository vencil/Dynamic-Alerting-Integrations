package handler

// #4768: PUT /tenants/{id}, POST .../diff and POST .../validate read one
// request one way. planPut reads it for all three — X-DA-Base-Hash, then
// the body as PUT writes it — so the same request gets the same answer from
// each: PUT's status, /diff's status, and /validate's verdict.

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// familyAnswer is what each of the three endpoints answered one request:
// PUT's and /diff's status, /validate's status and verdict.
type familyAnswer struct {
	put, diff, validate int
	valid               bool
	validateCode        string
	diffBody, putBody   string
}

// askFamily sends one request — body, Content-Type, X-DA-Base-Hash lines —
// to the three endpoints, each on a fresh fixture holding file, as role.
func askFamily(t *testing.T, role, file, body, contentType string, baseHash []string) familyAnswer {
	t.Helper()
	serve := func(h http.HandlerFunc, f *orgEnfFixture, perm rbac.Permission, method string) *httptest.ResponseRecorder {
		req := testutil.ChiRequest(method, "/api/v1/tenants/"+orgEnfTenantIn, "id", orgEnfTenantIn, bytes.NewBufferString(body))
		if contentType != "" {
			req.Header.Set("Content-Type", contentType)
		}
		for _, v := range baseHash {
			req.Header.Add(BaseHashHeader, v)
		}
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(h, f.rbacMgr, perm, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
		return w
	}
	var a familyAnswer
	f := wFixture(t, role, file)
	p := serve(PutTenant(f.deps()).ServeHTTP, f, rbac.PermWrite, "PUT")
	a.put, a.putBody = p.Code, p.Body.String()
	f = wFixture(t, role, file)
	d := serve(DiffTenant(f.deps()).ServeHTTP, f, rbac.PermRead, "POST")
	a.diff, a.diffBody = d.Code, d.Body.String()
	f = wFixture(t, role, file)
	v := serve(ValidateTenant(f.deps()).ServeHTTP, f, rbac.PermRead, "POST")
	a.validate = v.Code
	if v.Code == http.StatusOK {
		var resp ValidateResponse
		if err := json.Unmarshal(v.Body.Bytes(), &resp); err != nil {
			t.Fatalf("validate: %v: %s", err, v.Body.String())
		}
		a.valid, a.validateCode = resp.Valid, resp.Code
	}
	return a
}

func TestPutFamily_ReadsTheBodyAsPUT(t *testing.T) {
	t.Parallel()
	block := "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
	flow := `{"tenants": {"` + orgEnfTenantIn + `": {"_silent_mode": "warning"}}}`
	envelope := `{"proposed": "tenants:\n  ` + orgEnfTenantIn + `:\n    _silent_mode: warning\n"}`
	for _, c := range []struct {
		name, body, contentType string
		accepted                bool
	}{
		// A YAML flow mapping starts with '{': /diff read it as a JSON
		// envelope and refused it, PUT wrote it.
		{"flow YAML", flow, "application/yaml", true},
		// Content-Type json: /diff decoded YAML as JSON and refused it.
		{"block YAML labelled json", block, "application/json", true},
		{"block YAML, no Content-Type", block, "", true},
		// The retired envelope is a body PUT refuses (a root key besides
		// tenants), so /diff refuses it too.
		{"envelope", envelope, "application/json", false},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			a := askFamily(t, "writer", gmOwnFile, c.body, c.contentType, []string{cfg.ComputeSourceHash([]byte(gmOwnFile))})
			wantStatus := http.StatusOK
			if !c.accepted {
				wantStatus = http.StatusBadRequest
			}
			if a.put != wantStatus || a.diff != wantStatus || a.validate != http.StatusOK || a.valid != c.accepted {
				t.Errorf("PUT %d, /diff %d, /validate %d valid=%v; want %d, %d, 200 valid=%v (/diff: %s)",
					a.put, a.diff, a.validate, a.valid, wantStatus, wantStatus, c.accepted, a.diffBody)
			}
		})
	}
}

func TestPutFamily_JudgesTheBaseHashAsPUT(t *testing.T) {
	t.Parallel()
	body := "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
	current := cfg.ComputeSourceHash([]byte(gmOwnFile))
	const stale = "0000000000000000"
	for _, c := range []struct {
		name     string
		lines    []string
		status   int  // PUT's and /diff's
		valid    bool // /validate's verdict, when it answers 200
		code     string
		validate int
	}{
		{"current", []string{current}, http.StatusOK, true, "", http.StatusOK},
		// Previews judged no precondition: 200 where PUT said 409.
		{"stale", []string{stale}, http.StatusConflict, false, string(errcode.Conflict), http.StatusOK},
		// Header.Get took the first line: PUT wrote on [current, stale].
		{"current then stale", []string{current, stale}, http.StatusBadRequest, false, "", http.StatusBadRequest},
		{"current then garbage", []string{current, "zz"}, http.StatusBadRequest, false, "", http.StatusBadRequest},
		{"blank", []string{""}, http.StatusBadRequest, false, "", http.StatusBadRequest},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			a := askFamily(t, "writer", gmOwnFile, body, "application/yaml", c.lines)
			if a.put != c.status || a.diff != c.status || a.validate != c.validate {
				t.Fatalf("PUT %d, /diff %d, /validate %d; want %d, %d, %d (/diff: %s)",
					a.put, a.diff, a.validate, c.status, c.status, c.validate, a.diffBody)
			}
			if a.validate == http.StatusOK && (a.valid != c.valid || a.validateCode != c.code) {
				t.Errorf("/validate valid=%v code=%q, want valid=%v code=%q", a.valid, a.validateCode, c.valid, c.code)
			}
			if c.status == http.StatusConflict {
				var m map[string]any
				if err := json.Unmarshal([]byte(a.diffBody), &m); err != nil || m["current_source_hash"] != current {
					t.Errorf("/diff 409 body = %s, want PUT's, with current_source_hash %s", a.diffBody, current)
				}
			}
		})
	}
}

// A caller who may read {id} but not write it gets /diff's masked preview,
// and no source_hash (#1560): a hash it sends is refused with PUT's 403, never
// judged — judging it would confirm a guess of the masked credentials.
func TestPutFamily_MaskedDiffRefusesABaseHash(t *testing.T) {
	t.Parallel()
	body := "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
	without := askFamily(t, "reader", gmOwnFile, body, "application/yaml", nil)
	if without.diff != http.StatusOK {
		t.Fatalf("masked /diff without a base hash = %d, want 200: %s", without.diff, without.diffBody)
	}
	// A source_hash, current or stale: PUT refuses this caller at its first
	// gate, and /diff with the same 403, never comparing it with the file.
	for _, h := range [][]string{{cfg.ComputeSourceHash([]byte(gmOwnFile))}, {"0000000000000000"}} {
		a := askFamily(t, "reader", gmOwnFile, body, "application/yaml", h)
		if a.diff != http.StatusForbidden || a.put != http.StatusForbidden {
			t.Errorf("base hash %q: masked /diff %d, PUT %d; want 403 for both: %s", h, a.diff, a.put, a.diffBody)
		}
	}
	// #4821: a value that is no source_hash, or one on two lines, is refused
	// by the route before any gate, for every caller — it carries no guess
	// of anything, so the 400 confirms nothing.
	for _, h := range [][]string{{"zz"}, {""}, {cfg.ComputeSourceHash([]byte(gmOwnFile)), "0000000000000000"}} {
		if a := askFamily(t, "reader", gmOwnFile, body, "application/yaml", h); a.diff != http.StatusBadRequest {
			t.Errorf("base hash %q: masked /diff %d, want the route's 400: %s", h, a.diff, a.diffBody)
		}
	}
}

// #5106: in PR write-back mode PUT judges the hash on the remote base it cuts
// the branch from, and /diff on the copy GET serves. /validate judges the
// body alone there.
func TestPutFamily_BaseHashInPRMode(t *testing.T) {
	t.Parallel()
	current := cfg.ComputeSourceHash([]byte(snapPlainYAML))
	for _, c := range []struct {
		name, hash string
		status     int
	}{
		{"current", current, http.StatusOK},
		{"stale", "0000000000000000", http.StatusConflict},
		{"none", "", http.StatusConflict},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			ask := func(mk func(*Deps) *BodyRoute) *httptest.ResponseRecorder {
				work, bare := snapshotRepo(t)
				d := &Deps{Writer: gitopstest.NewWriter(work, work), ConfigDir: work, WriteMode: WriteModePRGitHub,
					RBAC: unrestrictedRBAC(t), PRClient: &mockPlatformClient{}, PRTracker: &mockPlatformTracker{}}
				req := testutil.ChiRequest("POST", "/api/v1/tenants/"+snapTenant, "id", snapTenant, bytes.NewBufferString(snapSilentYAML))
				req.Header.Set("X-Forwarded-Email", "op@example.com")
				req.Header.Set("X-Forwarded-Groups", unrestrictedGroup)
				if c.hash != "" {
					req.Header.Set(BaseHashHeader, c.hash)
				}
				w := httptest.NewRecorder()
				wrapWithRBACMiddleware(mk(d).ServeHTTP, d.RBAC, rbac.PermWrite, PathID).ServeHTTP(w, req)
				if w.Code == http.StatusConflict {
					var m map[string]any
					if err := json.Unmarshal(w.Body.Bytes(), &m); err != nil || m["current_source_hash"] != current || m["code"] != string(errcode.Conflict) {
						t.Errorf("409 body = %s, want CONFLICT with current_source_hash %s", w.Body.String(), current)
					}
					if out, err := exec.Command("git", "-C", bare, "branch", "--list", "tenant-api/*").Output(); err != nil || len(out) != 0 {
						t.Errorf("a refused write left branches %q (%v)", out, err)
					}
				}
				return w
			}
			if w := ask(PutTenant); w.Code != c.status {
				t.Errorf("PUT = %d, want %d: %s", w.Code, c.status, w.Body.String())
			}
			if w := ask(DiffTenant); w.Code != c.status {
				t.Errorf("/diff = %d, want %d: %s", w.Code, c.status, w.Body.String())
			}
			if w := ask(ValidateTenant); w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"not_judged":"pr_mode"`) {
				t.Errorf("/validate = %d %s, want 200, not judged", w.Code, w.Body.String())
			}
		})
	}
}

// A stale X-DA-Base-Hash beside another refusal: the previews answer what PUT
// answers, in PUT's order — the git-managed refusal before the precondition,
// the body's own refusals before both, a new tenant's file (none to match)
// as a stale base.
func TestPutFamily_AStaleHashKeepsPUTsOrder(t *testing.T) {
	t.Parallel()
	good := "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
	shared := good + "  other-tenant:\n    _silent_mode: \"warning\"\n"
	for _, c := range []struct {
		name, file, body string
		status           int
		code             string
	}{
		{"git-managed file", shared, good, http.StatusConflict, string(errcode.TenantGitManaged)},
		{"body declares another tenant", gmOwnFile, shared, http.StatusBadRequest, ""},
		{"blank file", "", good, http.StatusConflict, string(errcode.Conflict)},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			a := askFamily(t, "writer", c.file, c.body, "application/yaml", []string{"0000000000000000"})
			if a.put != c.status || a.diff != c.status {
				t.Fatalf("PUT %d, /diff %d; want %d for both (PUT: %s; /diff: %s)", a.put, a.diff, c.status, a.putBody, a.diffBody)
			}
			if c.code != "" {
				for name, b := range map[string]string{"PUT": a.putBody, "/diff": a.diffBody} {
					var m map[string]any
					if err := json.Unmarshal([]byte(b), &m); err != nil || m["code"] != c.code {
						t.Errorf("%s body = %s, want code %s", name, b, c.code)
					}
				}
				if a.validate != http.StatusOK || a.valid || a.validateCode != c.code {
					t.Errorf("/validate %d valid=%v code=%q; want 200 valid=false code=%q", a.validate, a.valid, a.validateCode, c.code)
				}
			} else if a.validate != http.StatusOK || a.valid {
				t.Errorf("/validate %d valid=%v; want 200 valid=false", a.validate, a.valid)
			}
		})
	}
}
