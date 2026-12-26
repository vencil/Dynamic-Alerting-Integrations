package handler

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const routingSecretURL = "https://hooks.example.com/T0/very-secret"

const routingTenantYAML = `# owner: payments-team
tenants:
  t-a:
    mysql_connections: "70"  # baseline
    _routing_profile: team-a
    _routing:
      receiver: {type: webhook, url: "` + routingSecretURL + `"}
      group_wait: 30s
`

const routingRBAC = `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read, write]
  - name: viewers
    tenants: ["*"]
    permissions: [read]
`

// newRoutingFixture is a direct-mode server whose tree holds t-a with a
// routing, and the fake generator it asks.
func newRoutingFixture(t *testing.T) (*aonFixture, *testutil.FakeGenerator) {
	t.Helper()
	f := &aonFixture{dir: seedGitTree(t, map[string]string{
		"_defaults.yaml": caDefaults, "t-a.yaml": routingTenantYAML,
		"t-i.yaml":    "tenants:\n  t-i:\n    _routing: {receiver: {type: slack, api_url: &u https://h.example.com/very-secret, title: *u}}\n",
		"t-s.yaml":    "tenants:\n  t-s: {}\n  t-s2: {}\n",
		"shared.yaml": "tenants:\n  t-g:\n    _routing: disable\n  t-h: {}\n",
	})}
	f.deps = &Deps{State: mustDirState(f.dir), Writer: newTestWriter(f.dir), ConfigDir: f.dir,
		RBAC: newRBACManager(t, routingRBAC), WriteMode: WriteModeDirect}
	return f, withFakeGenerator(t, f)
}

func getRouting(t *testing.T, d *Deps, tenantID, group string) (*httptest.ResponseRecorder, TenantRouting) {
	t.Helper()
	req := testutil.ChiRequest("GET", "/api/v1/tenants/"+tenantID+"/routing", "id", tenantID, nil)
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", group)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(GetTenantRouting(d), d.RBAC, rbac.PermRead, PathID).ServeHTTP(w, req)
	var got TenantRouting
	if w.Code == http.StatusOK {
		if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
			t.Fatal(err)
		}
	}
	return w, got
}

func putRouting(t *testing.T, d *Deps, tenantID, hash, body, group string) *httptest.ResponseRecorder {
	t.Helper()
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+tenantID+"/routing", "id", tenantID, bytes.NewBufferString(body))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "alice@example.com")
	req.Header.Set("X-Forwarded-Groups", group)
	req.Header.Set(BaseHashHeader, hash)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(PutTenantRouting(d).ServeHTTP, d.RBAC, rbac.PermWrite, PathID).ServeHTTP(w, req)
	return w
}

// putRoutingOnTA is the generator gate matrix's routing write (gatePaths).
func putRoutingOnTA(t *testing.T, f *aonFixture) (int, []BatchResult) {
	w := putRouting(t, f.deps, "t-a", cfg.ComputeSourceHash([]byte(aonTree()["t-a.yaml"])),
		`{"profile":null,"routing":{"group_wait":"45s"}}`, "admins")
	f.lastBody = w.Body.String()
	return w.Code, nil
}

func TestGetTenantRouting(t *testing.T) {
	t.Parallel()
	f, fake := newRoutingFixture(t)
	var asked testutil.FakeValidateRequest
	fake.SetValidate(func(_ int, req testutil.FakeValidateRequest) (int, any) {
		asked = req
		return 200, map[string]any{"result": "explained", "explained": map[string]any{
			"final": map[string]any{"group_wait": "30s"}, "inherited": map[string]any{"group_wait": "10s"},
			"profiles": []any{map[string]any{"name": "team-a", "inherited": map[string]any{"group_wait": "20s"}}}}}
	})

	w, got := getRouting(t, f.deps, "t-a", "admins")
	if w.Code != http.StatusOK {
		t.Fatalf("status %d: %s", w.Code, w.Body.String())
	}
	if asked.Explain != "t-a" || len(asked.Writes) != 0 || asked.Render {
		t.Errorf("asked the generator %+v", asked)
	}
	if got.SourceHash != cfg.ComputeSourceHash([]byte(routingTenantYAML)) || got.Masked || got.ManagedBy != "api" ||
		got.Profile == nil || *got.Profile != "team-a" {
		t.Errorf("answer = %+v", got)
	}
	if e := got.Effective; e == nil || e.Final["group_wait"] != "30s" || e.Inherited["group_wait"] != "10s" ||
		len(e.Profiles) != 1 || e.Profiles[0].Name != "team-a" || e.Profiles[0].Inherited["group_wait"] != "20s" {
		t.Errorf("effective = %+v", got.Effective)
	}
	if !strings.Contains(w.Body.String(), `"url":{"kept":"/receiver/url"}`) || strings.Contains(w.Body.String(), "very-secret") {
		t.Errorf("a writer is shown: %s", w.Body.String())
	}

	// A caller who may not write: the placeholder, and no hash to guess with.
	w, got = getRouting(t, f.deps, "t-a", "viewers")
	if w.Code != http.StatusOK || !got.Masked || got.SourceHash != "" ||
		strings.Contains(w.Body.String(), "very-secret") || strings.Contains(w.Body.String(), "kept") {
		t.Errorf("a reader is shown %d: %s", w.Code, w.Body.String())
	}

	// A git-managed tenant: the generator's view only.
	w, got = getRouting(t, f.deps, "t-g", "admins")
	if w.Code != http.StatusOK || got.ManagedBy != "git" || got.GitManagedReason == "" || got.SourceHash != "" ||
		got.Routing != nil || got.Effective == nil {
		t.Errorf("git-managed: %d %s", w.Code, w.Body.String())
	}
	// So is a routing written with an alias, which may show a credential.
	for _, group := range []string{"admins", "viewers"} {
		w, got = getRouting(t, f.deps, "t-i", group)
		if w.Code != http.StatusOK || got.GitManagedReason != "yaml_indirection" || got.SourceHash != "" || got.Routing != nil ||
			strings.Contains(w.Body.String(), "very-secret") {
			t.Errorf("an aliased routing (%s): %d %s", group, w.Code, w.Body.String())
		}
	}
	if w, _ = getRouting(t, f.deps, "t-none", "admins"); w.Code != http.StatusNotFound {
		t.Errorf("no such tenant: %d %s", w.Code, w.Body.String())
	}
}

// An image that predates `explain` refuses the field as malformed: that is
// the container too old (503), not a fault of the request.
func TestGetTenantRouting_GeneratorTooOld(t *testing.T) {
	t.Parallel()
	f, fake := newRoutingFixture(t)
	fake.SetValidate(func(int, testutil.FakeValidateRequest) (int, any) {
		return 400, map[string]any{"error": "BAD_REQUEST"}
	})
	fake.SetStatus(func() (int, any) {
		return 200, map[string]any{"policy": map[string]any{"configured": false, "available": true},
			"tool_fault": nil, "ready": true, "capabilities": []string{"render"}}
	})
	w, _ := getRouting(t, f.deps, "t-a", "admins")
	if w.Code != http.StatusServiceUnavailable || !strings.Contains(w.Body.String(), "generator_too_old") {
		t.Errorf("status %d: %s", w.Code, w.Body.String())
	}
}

func TestPutTenantRouting(t *testing.T) {
	t.Parallel()
	f, _ := newRoutingFixture(t)
	path := filepath.Join(f.dir, "t-a.yaml")
	hash := cfg.ComputeSourceHash([]byte(routingTenantYAML))

	for name, tc := range map[string]struct {
		hash, body, group string
		status            int
		want              string
	}{
		"a reader":          {hash, `{"profile":null,"routing":null}`, "viewers", 403, ""},
		"a stale hash":      {"0123456789abcdef", `{"profile":null,"routing":null}`, "admins", 409, `"current_source_hash":"` + hash},
		"a field left out":  {hash, `{"profile":null}`, "admins", 400, "routing"},
		"a marker of none":  {hash, `{"profile":null,"routing":{"receiver":{"url":{"kept":"/x/url"}}}}`, "admins", 400, "_routing.receiver.url"},
		"the placeholder":   {hash, `{"profile":null,"routing":{"receiver":{"url":"<masked: write permission required>"}}}`, "admins", 400, "INVALID_BODY"},
		"git-managed":       {hash, `{"profile":null,"routing":null}`, "admins", 409, "TENANT_GIT_MANAGED"},
		"an alias":          {cfg.ComputeSourceHash(snapshotFile(t, filepath.Join(f.dir, "t-i.yaml"))), `{"profile":null,"routing":null}`, "admins", 409, "yaml_indirection"},
		"an unknown tenant": {hash, `{"profile":null,"routing":null}`, "admins", 404, ""},
	} {
		tenant := map[string]string{"git-managed": "t-s", "an alias": "t-i", "an unknown tenant": "t-none"}[name]
		if tenant == "" {
			tenant = "t-a"
		}
		if w := putRouting(t, f.deps, tenant, tc.hash, tc.body, tc.group); w.Code != tc.status || !strings.Contains(w.Body.String(), tc.want) {
			t.Errorf("%s: status %d: %s", name, w.Code, w.Body.String())
		}
	}
	assertFileUnchanged(t, path, []byte(routingTenantYAML))

	w := putRouting(t, f.deps, "t-a", hash,
		`{"profile":"team-b","routing":{"receiver":{"type":"webhook","url":{"kept":"/receiver/url"}},"group_wait":"45s"}}`, "admins")
	var got PartialWriteResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil || w.Code != http.StatusOK || got.Status != "success" {
		t.Fatalf("status %d: %s", w.Code, w.Body.String())
	}
	want := strings.NewReplacer("  # baseline", " # baseline", "_routing_profile: team-a", `_routing_profile: "team-b"`,
		"group_wait: 30s", `group_wait: "45s"`).Replace(routingTenantYAML)
	after := snapshotFile(t, path)
	if string(after) != want || got.SourceHash != cfg.ComputeSourceHash(after) {
		t.Errorf("the file is now:\n%s", after)
	}
}
