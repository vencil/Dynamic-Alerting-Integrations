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
// #1680: the write-plane resolver addresses a tenant by its root file's name,
// and GET /api/v1/tenants lists every root tenant file by that name: the
// list reports a broken file as a degraded row instead of dropping it, and
// the resolver still finds it, so it can be repaired.
//
// #4623: the list ALSO holds every tenant the exporter serves (a file may
// declare several tenants, sit in a subdirectory, or be named for another
// id), and GET answers each of them — TestListAndGetHoldTheExportersTenants.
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
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"sort"
	"testing"
	"time"

	"github.com/go-chi/chi/v5"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/orphan"
	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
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
	mgr := rbac.NewCandidate(&rbac.RBACConfig{Groups: []rbac.GroupRule{{
		Name: "readers", Tenants: []string{"*"}, Permissions: []rbac.Permission{rbac.PermRead},
	}}})
	w := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/api/v1/tenants", nil)
	req.Header.Set("X-Forwarded-Email", "reader@example.com")
	req.Header.Set("X-Forwarded-Groups", "readers")
	rbac.ResolveIdentity(rbac.HeaderResolver{})(mgr.Middleware(rbac.PermRead, nil)(handler.ListTenants(&handler.Deps{ConfigDir: configDir, Writer: gitopstest.NewWriter(configDir, ""), RBAC: mgr}))).ServeHTTP(w, req)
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
			set, err := handler.Tenants(&handler.Deps{ConfigDir: configDir, Writer: gitopstest.NewWriter(configDir, "")})
			if err != nil {
				t.Fatalf("handler.Tenants: %v", err)
			}
			known, unread, err := orphan.KnownTenants(func() (cfg.TenantSet, error) { return confd.ScanTenants(configDir) })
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
			// #4633: the detector knows exactly what the exporter serves.
			if got := sortedKeys(known); !reflect.DeepEqual(got, served) && (len(got) != 0 || len(served) != 0) {
				t.Errorf("orphan detector knows %v, the exporter serves %v", got, served)
			}
			if want := len(set.IDs) + len(set.Unread) + len(set.Empty); n != want {
				t.Errorf("FleetSizeOf = %d, want %d", n, want)
			}
			// What the detector itself does with it: the tenant is known, or
			// its file is unread (and the pass gives no verdict). A file that
			// declares nothing guards nothing (#4633): the exporter serves no
			// tenant from it, so its tenant's artifacts are judged.
			_, isKnown := known[parityTenant]
			wantGuarded := state != testutil.ConfdRealDir && state != testutil.ConfdEmptyFile
			if guarded := isKnown || slices.Contains(unread, parityTenant+".yaml"); guarded != wantGuarded {
				t.Errorf("orphan detector: tenant %s known or its file unread = %v, want %v (known %v, unread %v)",
					parityTenant, guarded, wantGuarded, sortedKeys(known), unread)
			}
			named := append(append([]string{}, set.Unread...), set.Empty...)
			counted := len(served) == 1 || slices.Contains(named, parityTenant+".yaml")
			if wantCounted := state != testutil.ConfdRealDir; counted != wantCounted {
				t.Errorf("tenant %s served or named = %v, want %v (ids %v, unread %v, empty %v)",
					parityTenant, counted, wantCounted, set.IDs, set.Unread, set.Empty)
			}

			// --- the root names: the list and the resolver agree ---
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

func writeTree(t *testing.T, dir string, files map[string]string) {
	t.Helper()
	for rel, body := range files {
		p := filepath.Join(dir, filepath.FromSlash(rel))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

// TestListAndGetHoldTheExportersTenants pins #4623 on a tree where the root
// names and the exporter's tenant set differ in every way they can: GET
// /api/v1/tenants lists every tenant the exporter serves AND every root
// tenant file (by its name, a broken one included); GET /api/v1/tenants/{id}
// answers 200 for each served tenant — git-managed no_own_file for one with
// no root file of its name.
func TestListAndGetHoldTheExportersTenants(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTree(t, dir, map[string]string{
		"alpha.yaml":       "tenants:\n  alpha:\n    cpu: \"70\"\n",
		"team-a-pair.yaml": "tenants:\n  pa:\n    cpu: \"70\"\n  pb:\n    cpu: \"71\"\n",
		"mismatch.yaml":    "tenants:\n  other:\n    cpu: \"70\"\n",
		"sub/deep.yaml":    "tenants:\n  deep:\n    cpu: \"70\"\n",
		"broken.yaml":      "tenants: [\n",
		"empty.yaml":       "",
	})
	served := exporterServes(t, dir)
	if want := []string{"alpha", "deep", "other", "pa", "pb"}; !reflect.DeepEqual(served, want) {
		t.Fatalf("precondition: the exporter serves %v, want %v", served, want)
	}
	files, err := confd.ListTenantFiles(dir)
	if err != nil {
		t.Fatal(err)
	}
	list := listViaHTTP(t, dir)
	for _, id := range served {
		if !slices.Contains(list, id) {
			t.Errorf("GET /api/v1/tenants = %v lacks %s, which the exporter serves", list, id)
		}
	}
	for _, f := range files {
		if !slices.Contains(list, f.ID) {
			t.Errorf("GET /api/v1/tenants = %v lacks %s, the root file %s (the resolver addresses it)", list, f.ID, f.Name)
		}
	}
	r := chi.NewRouter()
	r.With(handler.AcceptPathID(handler.TenantRead)).Get("/api/v1/tenants/{id}", handler.GetTenant(&handler.Deps{ConfigDir: dir, Writer: gitopstest.NewWriter(dir, "")}))
	for _, id := range served {
		w := httptest.NewRecorder()
		r.ServeHTTP(w, httptest.NewRequest(http.MethodGet, "/api/v1/tenants/"+id, nil))
		if w.Code != http.StatusOK {
			t.Errorf("GET /api/v1/tenants/%s = %d %s; want 200 for a tenant the exporter serves", id, w.Code, w.Body.String())
			continue
		}
		var body struct {
			ManagedBy string `json:"managed_by"`
			Reason    string `json:"git_managed_reason"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
			t.Fatal(err)
		}
		ownFile := id == "alpha"
		if ownFile != (body.Reason != "no_own_file") {
			t.Errorf("GET /api/v1/tenants/%s: managed_by %q, git_managed_reason %q; no_own_file iff no root file is named for it",
				id, body.ManagedBy, body.Reason)
		}
	}
}
