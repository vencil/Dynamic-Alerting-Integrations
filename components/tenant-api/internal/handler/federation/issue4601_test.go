package federation

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/testutil"
)

// #4601: a federation token names a tenant that exists in conf.d. Before,
// issuance checked only the id's shape and the caller's admin grant, so a
// "team-a-*" admin could mint for any "team-a-<anything>": each made-up name
// was a fresh per-tenant rate-limit bucket at the gateway (#4593) and, for a
// logs token, a fresh AccountID committed to the registry.

const prefixAdminRBAC = `groups:
  - name: team-a-admins
    tenants: ["team-a-*"]
    permissions: [read, write, admin]
`

// noWriteRegistry fails the test if the account registry is written at all.
type noWriteRegistry struct{ t *testing.T }

func (n noWriteRegistry) Mutate(_ context.Context, _ string, _ statestore.Meta, _ statestore.Transform) (bool, error) {
	n.t.Errorf("account registry written for a tenant that does not exist")
	return false, nil
}

func issue4601Mint(t *testing.T, d *handler.Deps, rbacMgr *rbac.Manager, group, body string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest("POST", "/api/v1/federation/tokens", bytes.NewBufferString(body))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "ops@example.com")
	req.Header.Set("X-Forwarded-Groups", group)
	w := httptest.NewRecorder()
	// identity only: the handler's own per-tenant admin bar decides, as on the route.
	rbac.ResolveIdentity(rbac.HeaderResolver{})(rbacMgr.MiddlewareAuthenticated()(CreateFederationToken(d))).ServeHTTP(w, req)
	return w
}

func TestIssue4601_NoTokenForATenantThatDoesNotExist(t *testing.T) {
	t.Parallel()
	for _, capability := range []string{"metrics", "logs"} {
		t.Run(capability, func(t *testing.T) {
			t.Parallel()
			rbacMgr := newRBACManager(t, prefixAdminRBAC)
			fed := newTestFederation(t)
			confDir := testutil.ConfigDir(t, map[string]string{"team-a-one.yaml": "tenants:\n  team-a-one: {}\n"})
			d := &handler.Deps{
				ConfigDir: confDir, Writer: newTestWriter(confDir),
				RBAC:       rbacMgr,
				Federation: fed,
				Accounts:   account.NewAllocator(noWriteRegistry{t}, nil),
			}
			w := issue4601Mint(t, d, rbacMgr, "team-a-admins",
				`{"tenant_id":"team-a-zzz","capability":"`+capability+`"}`)
			if w.Code != http.StatusNotFound || !strings.Contains(w.Body.String(), "tenant not found: team-a-zzz") {
				t.Fatalf("mint for an absent tenant = %d %s, want 404 tenant not found", w.Code, w.Body.String())
			}
			if recs, err := fed.List("team-a-zzz"); err != nil || len(recs) != 0 {
				t.Errorf("token store holds %d record(s) for the absent tenant (err %v)", len(recs), err)
			}
		})
	}
}

// Control: the same caller still mints for a tenant that exists.
func TestIssue4601_TokenForAnExistingTenant(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, prefixAdminRBAC)
	confDir := testutil.ConfigDir(t, map[string]string{"team-a-one.yaml": "tenants:\n  team-a-one: {}\n"})
	d := &handler.Deps{
		ConfigDir: confDir, Writer: newTestWriter(confDir),
		RBAC:       rbacMgr,
		Federation: newTestFederation(t),
	}
	if w := issue4601Mint(t, d, rbacMgr, "team-a-admins", `{"tenant_id":"team-a-one"}`); w.Code != http.StatusCreated {
		t.Fatalf("mint for an existing tenant = %d %s, want 201", w.Code, w.Body.String())
	}
}

// The existence check runs after the admin bar: a caller without admin gets
// the same refusal for a tenant that exists and one that does not (no
// existence oracle, as TestAnyTenantGate_FederationTokensNoOracle pins for GET).
func TestIssue4601_RefusalDoesNotRevealExistence(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, prefixAdminRBAC)
	confDir := testutil.ConfigDir(t, map[string]string{"team-b-one.yaml": "tenants:\n  team-b-one: {}\n"})
	d := &handler.Deps{
		ConfigDir: confDir, Writer: newTestWriter(confDir),
		RBAC:       rbacMgr,
		Federation: newTestFederation(t),
	}
	existing := issue4601Mint(t, d, rbacMgr, "team-a-admins", `{"tenant_id":"team-b-one"}`)
	absent := issue4601Mint(t, d, rbacMgr, "team-a-admins", `{"tenant_id":"team-b-two"}`)
	if existing.Code != http.StatusForbidden || absent.Code != http.StatusForbidden {
		t.Fatalf("outside the grant: %d / %d, want 403 / 403", existing.Code, absent.Code)
	}
	a := strings.ReplaceAll(existing.Body.String(), "team-b-one", "X")
	b := strings.ReplaceAll(absent.Body.String(), "team-b-two", "X")
	if a != b {
		t.Errorf("refusal differs between an existing and an absent tenant:\n %s\n %s", a, b)
	}
}

// "Exists" is the exporter's view (its walker): a tenant in a subdirectory
// and one declared in a file that declares several are served, so they get
// tokens; a tenant two files declare is refused like /effective refuses it.
// Both Deps shapes answer alike: a plain one and the logs-federation one.
func TestIssue4601_ExistsAsTheExporterSeesIt(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"team-a/prod/team-a-nested.yaml": "tenants:\n  team-a-nested: {}\n",
		"team-a-pair.yaml":               "tenants:\n  team-a-two: {}\n  team-a-three: {}\n",
		"team-a-dup.yaml":                "tenants:\n  team-a-dup: {}\n",
		"team-a/team-a-dup.yaml":         "tenants:\n  team-a-dup: {}\n",
	}
	want := map[string]int{
		"team-a-nested": http.StatusCreated,
		"team-a-two":    http.StatusCreated,
		"team-a-three":  http.StatusCreated,
		"team-a-pair":   http.StatusNotFound, // a file name is not a tenant
		"team-a-dup":    http.StatusConflict,
	}
	for _, logsDeps := range []bool{false, true} {
		rbacMgr := newRBACManager(t, prefixAdminRBAC)
		var d *handler.Deps
		if logsDeps {
			d, _ = newLogsFederationDeps(t, prefixAdminRBAC, files)
			d.RBAC = rbacMgr
		} else {
			confDir := testutil.ConfigDir(t, files)
			d = &handler.Deps{ConfigDir: confDir, Writer: newTestWriter(confDir), RBAC: rbacMgr, Federation: newTestFederation(t)}
		}
		for id, code := range want {
			w := issue4601Mint(t, d, rbacMgr, "team-a-admins", `{"tenant_id":"`+id+`"}`)
			if w.Code != code {
				t.Errorf("logs deps=%v %s: status %d %s, want %d", logsDeps, id, w.Code, w.Body.String(), code)
			}
		}
	}
}

// A conf.d that cannot be walked is a 500, not a 404 or a token: a walk
// failure must not read as "absent", nor fall through to issuance.
func TestIssue4601_UnwalkableConfDIsNotAnAnswer(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, prefixAdminRBAC)
	fed := newTestFederation(t)
	confDir := filepath.Join(t.TempDir(), "missing")
	d := &handler.Deps{
		ConfigDir: confDir, Writer: newTestWriter(confDir),
		RBAC:       rbacMgr,
		Federation: fed,
	}
	w := issue4601Mint(t, d, rbacMgr, "team-a-admins", `{"tenant_id":"team-a-one"}`)
	if w.Code != http.StatusInternalServerError {
		t.Fatalf("mint over an unwalkable conf.d = %d %s, want 500", w.Code, w.Body.String())
	}
	if recs, err := fed.List("team-a-one"); err != nil || len(recs) != 0 {
		t.Errorf("token store holds %d record(s) after a failed walk (err %v)", len(recs), err)
	}
}
