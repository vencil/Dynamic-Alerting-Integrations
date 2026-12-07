package orphan_test

// Cross-caller parity, whatever state a tenant's file is in.
//
// #4609: the FLEET planes — the empty-fleet guards (account.FleetSizeOf),
// the AccountID backfill (handler.Tenants) and the orphan detector — read
// the tenant set threshold-exporter itself loads: their ids must equal the
// tenants the exporter's own load serves, and a file that holds no served
// tenant must still be NAMED (TenantSet.Unread / Empty), never dropped —
// #1680's complaint, a broken file making its tenant vanish, in its new
// form.
//
// #1680: the NAME planes — GET /api/v1/tenants and the write-plane resolver —
// address a tenant by its root file's name (they share confd.ListTenantFiles)
// and must agree with each other: the list reports a broken file as a
// degraded row instead of dropping it, and the resolver still finds it, so it
// can be repaired. They are not the fleet set (a file may declare several
// tenants, sit in a subdirectory, or declare none); see #4609.
//
// It lives in an external test package so it can import handler (which
// imports orphan); the two unexported orphan scans are reached through
// export_test.go.

import (
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"reflect"
	"slices"
	"sort"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/orphan"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const parityTenant = "acme"

func sortedKeys(m map[string]struct{}) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func uniqSorted(in []string) []string {
	set := map[string]struct{}{}
	for _, s := range in {
		set[s] = struct{}{}
	}
	return sortedKeys(set)
}

// listViaHTTP runs GET /api/v1/tenants through the real handler (behind the
// list route's read gate) as a caller granted read on every tenant — with no
// rules nothing is visible (ADR-027 §7: there is no open mode).
func listViaHTTP(t *testing.T, configDir string) []string {
	t.Helper()
	mgr := rbac.NewForTest(&rbac.RBACConfig{Groups: []rbac.GroupRule{{
		Name: "readers", Tenants: []string{"*"}, Permissions: []rbac.Permission{rbac.PermRead},
	}}})
	w := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/api/v1/tenants", nil)
	req.Header.Set("X-Forwarded-Email", "reader@example.com")
	req.Header.Set("X-Forwarded-Groups", "readers")
	rbac.ResolveIdentity(mgr.HeaderResolver())(mgr.Middleware(rbac.PermRead, nil)(handler.ListTenants(&handler.Deps{ConfigDir: configDir, RBAC: mgr}))).ServeHTTP(w, req)
	if w.Code != http.StatusOK {
		t.Fatalf("GET /api/v1/tenants status = %d, body=%s", w.Code, w.Body.String())
	}
	var rows []handler.TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &rows); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	ids := make([]string, 0, len(rows))
	for _, r := range rows {
		ids = append(ids, r.ID)
	}
	return uniqSorted(ids)
}

// resolvedSet is the write-plane resolver's (matchTenantFiles') answer: the
// id resolves to a file, or is ambiguous — either way the plane counts it.
func resolvedSet(t *testing.T, dir string) []string {
	t.Helper()
	_, err := confd.ResolveTenantFile(dir, parityTenant)
	switch {
	case err == nil, errors.Is(err, confd.ErrAmbiguousTenantFile):
		return []string{parityTenant}
	case errors.Is(err, confd.ErrTenantFileNotFound):
		return []string{}
	default:
		t.Fatalf("ResolveTenantFile(%q): %v", dir, err)
		return nil
	}
}

// exporterServes is the oracle: the tenants threshold-exporter's own load of
// dir serves.
func exporterServes(t *testing.T, dir string) []string {
	t.Helper()
	c, _, err := cfg.LoadDirReportAt(dir, log.New(io.Discard, "", 0), time.Now())
	if err != nil {
		// No file at all (or none loadable) is an empty tree to the exporter.
		return []string{}
	}
	ids := []string{}
	for id := range c.Tenants {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}

func TestConfdEnumeratorsAgreeOnTenantIDSet(t *testing.T) {
	t.Parallel()
	for _, state := range testutil.ConfdFileStates {
		t.Run(string(state), func(t *testing.T) {
			t.Parallel()
			configDir := t.TempDir()
			if !testutil.BuildConfdEntry(t, configDir, parityTenant, state) {
				t.Skipf("state %q cannot be built in this process (euid 0 ignores permission bits)", state)
			}

			// --- the fleet planes: the exporter's set, nothing dropped ---
			served := exporterServes(t, configDir)
			set, err := handler.Tenants(&handler.Deps{ConfigDir: configDir})
			if err != nil {
				t.Fatalf("handler.Tenants: %v", err)
			}
			known, unread, _, err := orphan.KnownTenants(func() (cfg.TenantSet, error) { return confd.ScanTenants(configDir) }, nil)
			if err != nil {
				t.Fatalf("orphan.knownTenants: %v", err)
			}
			n, err := account.FleetSizeOf(func() (cfg.TenantSet, error) { return confd.ScanTenants(configDir) })()
			if err != nil {
				t.Fatalf("account.FleetSizeOf: %v", err)
			}
			if !reflect.DeepEqual(set.IDs, served) {
				t.Errorf("backfill's tenants = %v, the exporter serves %v", set.IDs, served)
			}
			if !reflect.DeepEqual(unread, set.Unread) {
				t.Errorf("orphan detector unread = %v, want %v", unread, set.Unread)
			}
			for _, id := range served {
				if _, ok := known[id]; !ok {
					t.Errorf("orphan detector does not know %s, which the exporter serves", id)
				}
			}
			if want := len(set.IDs) + len(set.Unread) + len(set.Empty); n != want {
				t.Errorf("FleetSizeOf = %d, want %d", n, want)
			}
			// What the detector itself does with it: the tenant is known, or
			// its file is unread (and the pass gives no verdict).
			_, isKnown := known[parityTenant]
			if guarded := isKnown || slices.Contains(unread, parityTenant+".yaml"); guarded != (state != testutil.ConfdRealDir) {
				t.Errorf("orphan detector: tenant %s known or its file unread = %v, want %v (known %v, unread %v)",
					parityTenant, guarded, state != testutil.ConfdRealDir, sortedKeys(known), unread)
			}
			named := append(append([]string{}, set.Unread...), set.Empty...)
			counted := len(served) == 1 || slices.Contains(named, parityTenant+".yaml")
			if wantCounted := state != testutil.ConfdRealDir; counted != wantCounted {
				t.Errorf("tenant %s served or named = %v, want %v (ids %v, unread %v, empty %v)",
					parityTenant, counted, wantCounted, set.IDs, set.Unread, set.Empty)
			}

			// --- the name planes: they agree with each other ---
			want := []string{parityTenant}
			if state == testutil.ConfdRealDir {
				want = []string{} // a directory is not a tenant file on any plane
			}
			got := map[string][]string{
				"handler GET /api/v1/tenants":      listViaHTTP(t, configDir),
				"confd.ResolveTenantFile (conf.d)": resolvedSet(t, configDir),
			}
			for caller, ids := range got {
				if !reflect.DeepEqual(ids, want) {
					t.Errorf("%s = %v, want %v", caller, ids, want)
				}
			}
		})
	}
}
