package handler

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/testutil"
	"github.com/vencil/tenant-api/internal/views"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// #4714: the two bodies that plain encoding/json read as `custom_alerts: []`
// — delete every recipe — with no error. Each is now a 400 naming the
// member, and the tenant file is untouched. So is a body whose text
// encoding/json reads by replacing part of it (#4722).
func TestPutCustomAlerts_OneReadingOfTheBody(t *testing.T) {
	t.Parallel()
	h := cfg.ComputeSourceHash([]byte(caTenantYAML))
	for _, tc := range []struct{ name, body, want string }{
		{"case-only twin", `{"custom_alerts":[{"name":"a"}],"CUSTOM_ALERTS":[]}`,
			`$.CUSTOM_ALERTS: not a field here`},
		{"duplicate name", `{"custom_alerts":[{"name":"a"}],"custom_alerts":[]}`,
			`$.custom_alerts: name given twice`},
		{"duplicate inside a recipe", `{"custom_alerts":[{"name":"a","name":"b"}]}`,
			`$.custom_alerts[0].name: name given twice`},
		// #4722: encoding/json would store U+FFFD in place of each of these.
		{"lone surrogate in a recipe", `{"custom_alerts":[{"name":"a\udc00"}]}`,
			`$: an unpaired surrogate escape \uDC00 at byte 28`},
		{"bytes that are not UTF-8", "{\"custom_alerts\":[{\"name\":\"a\xfe\"}]}",
			`$: not valid UTF-8 (byte 28)`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
			testutil.InitGitRepo(t, dir)
			deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
			path := filepath.Join(dir, "db-a.yaml")
			before := snapshotFile(t, path)

			resp := putCustomAlerts(t, deps, "db-a", h, tc.body, "alice@example.com", []string{"dba"})
			body, _ := readBody(resp)
			var got struct{ Error string }
			_ = json.Unmarshal([]byte(body), &got)
			if resp.StatusCode != http.StatusBadRequest || !strings.HasPrefix(got.Error, "invalid JSON: "+tc.want) {
				t.Fatalf("status %d body %s, want 400 starting %q", resp.StatusCode, body, "invalid JSON: "+tc.want)
			}
			assertFileUnchanged(t, path, before)
		})
	}
}

// #4714 (owner's ruling, Kubernetes' rule): a GET response sent back as the
// PUT body is accepted — its id matches the URL, its created_by is ignored.
func TestPutView_GETResponseRoundTrips(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	setupViewsFile(t, configDir, testViewsYAML)
	testutil.InitGitRepo(t, configDir)
	mgr := views.NewManager(testutil.DirStore(configDir))
	deps := &Deps{State: mustDirState(configDir), Views: mgr, Writer: newTestWriter(configDir)}

	get := httptest.NewRecorder()
	GetView(deps)(get, testutil.ChiRequest("GET", "/api/v1/views/prod-finance", "id", "prod-finance", nil))
	if get.Code != http.StatusOK || !strings.Contains(get.Body.String(), `"created_by":"admin@example.com"`) {
		t.Fatalf("GET: status %d body %s", get.Code, get.Body.String())
	}

	req := testutil.ChiRequest("PUT", "/api/v1/views/prod-finance", "id", "prod-finance",
		bytes.NewBuffer(get.Body.Bytes()))

	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	w := executeWithRBAC(t, PutView(deps).ServeHTTP, req)
	if w.Code != http.StatusOK {
		t.Fatalf("PUT of the GET body: status %d body %s, want 200", w.Code, w.Body.String())
	}
	v, _ := mgr.GetView("prod-finance")
	if v.CreatedBy != "test@example.com" {
		t.Errorf("created_by = %q, want the caller — the body's created_by is not taken", v.CreatedBy)
	}
}

func TestPutView_BodyIDNotTheURLs(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	setupViewsFile(t, configDir, testViewsYAML)
	testutil.InitGitRepo(t, configDir)
	mgr := views.NewManager(testutil.DirStore(configDir))
	deps := &Deps{State: mustDirState(configDir), Views: mgr, Writer: newTestWriter(configDir)}

	body := `{"id":"critical-silent","label":"X","filters":{"tier":"tier-2"}}`
	req := testutil.ChiRequest("PUT", "/api/v1/views/prod-finance", "id", "prod-finance",
		bytes.NewBufferString(body))

	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	w := executeWithRBAC(t, PutView(deps).ServeHTTP, req)
	if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), `$.id: \"critical-silent\" is not the id in the URL`) {
		t.Fatalf("status %d body %s, want 400 naming $.id", w.Code, w.Body.String())
	}
	for id, label := range map[string]string{"prod-finance": "Production Finance", "critical-silent": "Critical + Silent"} {
		if v, _ := mgr.GetView(id); v.Label != label {
			t.Errorf("view %s label = %q, want %q unchanged", id, v.Label, label)
		}
	}
}

func TestPutGroup_GETResponseRoundTrips(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	setupGroupsFile(t, configDir, testGroupsYAML)
	testutil.InitGitRepo(t, configDir)
	mgr := groups.NewManager(testutil.DirStore(configDir))
	deps := &Deps{State: mustDirState(configDir), Groups: mgr, Writer: newTestWriter(configDir), RBAC: permissiveRBACManager(t)}

	greq := testutil.ChiRequest("GET", "/api/v1/groups/production-dba", "id", "production-dba", nil)
	setRequestIdentity(greq, "test@example.com")
	get := executeWithRBAC(t, GetGroup(deps), greq)
	if get.Code != http.StatusOK || !strings.Contains(get.Body.String(), `"id":"production-dba"`) {
		t.Fatalf("GET: status %d body %s", get.Code, get.Body.String())
	}

	put := func(body []byte) *httptest.ResponseRecorder {
		req := testutil.ChiRequest("PUT", "/api/v1/groups/production-dba", "id", "production-dba", bytes.NewBuffer(body))
		req.Header.Set("Content-Type", "application/json")
		setRequestIdentity(req, "test@example.com")
		return executeWithRBAC(t, PutGroup(deps).ServeHTTP, req)
	}
	// #4839: the GET body as it came carries members, which an existing
	// group's PUT refuses; without them, its id and source_hash are accepted.
	if w := put(get.Body.Bytes()); w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), `"field":"members"`) {
		t.Fatalf("PUT of the GET body: status %d body %s, want 400 on members (#4839)", w.Code, w.Body.String())
	}
	var asGot map[string]any
	if err := json.Unmarshal(get.Body.Bytes(), &asGot); err != nil {
		t.Fatal(err)
	}
	delete(asGot, "members")
	body, _ := json.Marshal(asGot)
	if w := put(body); w.Code != http.StatusOK {
		t.Fatalf("PUT of the GET body without members: status %d body %s, want 200", w.Code, w.Body.String())
	}
}

func TestPutGroup_BodyIDNotTheURLs(t *testing.T) {
	t.Parallel()
	configDir := testutil.ConfigDir(t, nil)
	setupGroupsFile(t, configDir, testGroupsYAML)
	testutil.InitGitRepo(t, configDir)
	mgr := groups.NewManager(testutil.DirStore(configDir))
	deps := &Deps{State: mustDirState(configDir), Groups: mgr, Writer: newTestWriter(configDir), RBAC: permissiveRBACManager(t)}

	before, _ := mgr.GetGroup("production-dba")
	body := `{"id":"some-other-group","label":"X","members":["db-a"]}`
	req := testutil.ChiRequest("PUT", "/api/v1/groups/production-dba", "id", "production-dba",
		bytes.NewBufferString(body))

	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	w := executeWithRBAC(t, PutGroup(deps).ServeHTTP, req)
	if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), `$.id: \"some-other-group\" is not the id in the URL`) {
		t.Fatalf("status %d body %s, want 400 naming $.id", w.Code, w.Body.String())
	}
	if after, _ := mgr.GetGroup("production-dba"); after.Label != before.Label {
		t.Errorf("label = %q, want %q unchanged", after.Label, before.Label)
	}
	if _, ok := mgr.GetGroup("some-other-group"); ok {
		t.Error("the body's id created a group")
	}
}
