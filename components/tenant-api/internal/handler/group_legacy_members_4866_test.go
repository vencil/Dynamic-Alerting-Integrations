package handler

// #4866: a stored member the write rule refuses but the read rule accepts —
// an existing tenant outside the id grammar (ADR-202: `Team_A`) or the
// reserved `batch` — is a real tenant. Reading the record keeps it, so the
// group stays visible to its readers and DELETE of the group still demands
// write on it; and the member route that removes one takes any id a read
// accepts, so an operator with write on that tenant can take it out. Adding
// one stays refused.

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"

	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

const legacyTenant = "Team_A"

// "owners" write t-owned only; "readers" read everything; "legacy" write the
// two legacy members.
const legacy4866RBAC = `groups:
  - name: readers
    tenants: ["*"]
    permissions: [read]
  - name: owners
    tenants: ["t-owned"]
    permissions: [read, write]
  - name: legacy
    tenants: ["` + legacyTenant + `", "` + platform.BatchTenantID + `"]
    permissions: [read, write]
  - name: legacy-readers
    tenants: ["` + legacyTenant + `"]
    permissions: [read]
`

var legacy4866Groups = "groups:\n  g-legacy:\n    label: Legacy\n    members: [t-owned, " +
	legacyTenant + ", " + platform.BatchTenantID + "]\n"

type legacy4866Fixture struct {
	dir    string
	deps   *Deps
	rbac   *rbac.Manager
	router *chi.Mux
}

// newLegacy4866Fixture mounts the member routes with the kinds
// cmd/server/routes_table.go declares (TestEveryPathParamIsDeclaredOnce pins them
// there): PUT adds under TenantWrite, DELETE removes under TenantRead.
func newLegacy4866Fixture(t *testing.T) legacy4866Fixture {
	t.Helper()
	dir := testutil.ConfigDir(t, nil)
	setupGroupsFile(t, dir, legacy4866Groups)
	rb := newRBACManager(t, legacy4866RBAC)
	d := &Deps{State: mustDirState(dir), Groups: groups.NewManager(testutil.DirStore(dir)), RBAC: rb}
	r := chi.NewRouter()
	r.Use(rbac.ResolveIdentity(rbac.HeaderResolver{}), rb.MiddlewareAuthenticated())
	r.With(AcceptPathID(Group)).Method(http.MethodGet, "/api/v1/groups/{id}", GetGroup(d))
	r.With(AcceptPathID(Group)).Method(http.MethodDelete, "/api/v1/groups/{id}", DeleteGroup(d))
	r.With(AcceptPathID(Group), AcceptPathParam("tenant", TenantWrite)).
		Method(http.MethodPut, "/api/v1/groups/{id}/members/{tenant}", PutGroupMember(d))
	r.With(AcceptPathID(Group), AcceptPathParam("tenant", TenantRead)).
		Method(http.MethodDelete, "/api/v1/groups/{id}/members/{tenant}", DeleteGroupMember(d))
	return legacy4866Fixture{dir: dir, deps: d, rbac: rb, router: r}
}

func (f legacy4866Fixture) do(method, path, callerGroups string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, nil)
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", callerGroups)
	w := httptest.NewRecorder()
	f.router.ServeHTTP(w, req)
	return w
}

func (f legacy4866Fixture) members(t *testing.T) []string {
	t.Helper()
	return storedGroupMembers(t, f.dir, "g-legacy")
}

// The adversarial probe: the caller writes t-owned and only reads Team_A.
// Before members were cleaned on read this DELETE was 403 (write lacking on
// Team_A); cleaning with the write rule dropped Team_A and made it 200. With
// the read rule it is 403 again, naming Team_A, and the group stays.
func TestDeleteGroup_LegacyMemberStillNeedsWrite(t *testing.T) {
	t.Parallel()
	f := newLegacy4866Fixture(t)
	w := f.do(http.MethodDelete, "/api/v1/groups/g-legacy", "readers,owners")
	if w.Code != http.StatusForbidden || !strings.Contains(w.Body.String(), legacyTenant) {
		t.Fatalf("status %d body %s, want 403 naming %s — the stored member is a real tenant the caller cannot write",
			w.Code, w.Body.String(), legacyTenant)
	}
	if got := f.members(t); len(got) != 3 {
		t.Errorf("stored members %v after a refused delete, want all three kept", got)
	}
}

// A reader of the legacy tenant alone still sees the group, and it lists the
// legacy member.
func TestGetGroup_LegacyMemberKeepsTheGroupVisible(t *testing.T) {
	t.Parallel()
	f := newLegacy4866Fixture(t)
	w := f.do(http.MethodGet, "/api/v1/groups/g-legacy", "legacy-readers")
	if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), legacyTenant) {
		t.Fatalf("status %d body %s, want 200 listing %s", w.Code, w.Body.String(), legacyTenant)
	}
}

func TestDeleteGroupMember_LegacyID(t *testing.T) {
	t.Parallel()

	t.Run("a caller with write on the legacy tenant removes it", func(t *testing.T) {
		t.Parallel()
		f := newLegacy4866Fixture(t)
		for _, id := range []string{legacyTenant, platform.BatchTenantID} {
			if w := f.do(http.MethodDelete, "/api/v1/groups/g-legacy/members/"+id, "legacy"); w.Code != http.StatusOK {
				t.Fatalf("DELETE member %s: status %d body %s, want 200", id, w.Code, w.Body.String())
			}
		}
		if got := f.members(t); !slices.Equal(got, []string{"t-owned"}) {
			t.Errorf("stored members %v, want [t-owned]", got)
		}
	})

	t.Run("a caller without write on it is 403 and nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newLegacy4866Fixture(t)
		w := f.do(http.MethodDelete, "/api/v1/groups/g-legacy/members/"+legacyTenant, "readers,owners")
		if w.Code != http.StatusForbidden || !strings.Contains(w.Body.String(), legacyTenant) {
			t.Fatalf("status %d body %s, want 403 naming %s", w.Code, w.Body.String(), legacyTenant)
		}
		if got := f.members(t); len(got) != 3 {
			t.Errorf("stored members %v, want all three kept", got)
		}
	})

	t.Run("an id the read rule refuses is 400 before the handler", func(t *testing.T) {
		t.Parallel()
		f := newLegacy4866Fixture(t)
		for id, msg := range map[string]string{
			"..%2Fx":      "path separators",
			"%2E%2E":      "must not contain '..'",
			"_defaults":   "reserved control file",
			"%5Fdefaults": "reserved control file",
		} {
			w := f.do(http.MethodDelete, "/api/v1/groups/g-legacy/members/"+id, "legacy,owners")
			if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "path parameter {tenant}: ") || !strings.Contains(w.Body.String(), msg) {
				t.Errorf("DELETE member %s: status %d body %s, want 400 %q", id, w.Code, w.Body.String(), msg)
			}
		}
		if got := f.members(t); len(got) != 3 {
			t.Errorf("stored members %v, want all three kept", got)
		}
	})
}

// Adding a member keeps the write rule: the legacy id is a 400 even for a
// caller with write on it.
func TestPutGroupMember_LegacyIDRefused(t *testing.T) {
	t.Parallel()
	f := newLegacy4866Fixture(t)
	if w := f.do(http.MethodDelete, "/api/v1/groups/g-legacy/members/"+legacyTenant, "legacy"); w.Code != http.StatusOK {
		t.Fatalf("setup: DELETE member: %d %s", w.Code, w.Body.String())
	}
	for id, msg := range map[string]string{legacyTenant: "is not valid", platform.BatchTenantID: "is reserved"} {
		w := f.do(http.MethodPut, "/api/v1/groups/g-legacy/members/"+id, "legacy")
		if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), msg) {
			t.Errorf("PUT member %s: status %d body %s, want 400 %q", id, w.Code, w.Body.String(), msg)
		}
	}
	if got := f.members(t); slices.Contains(got, legacyTenant) {
		t.Errorf("stored members %v: the refused add wrote %s back", got, legacyTenant)
	}
}

// storedGroupMembers is the group's members as the record on disk holds them,
// read the way every reader reads it (groups.ParseConfig).
func storedGroupMembers(t *testing.T, dir, group string) []string {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(dir, "_groups.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	cfg, err := groups.ParseConfig(raw)
	if err != nil {
		t.Fatal(err)
	}
	return cfg.Groups[group].Members
}
