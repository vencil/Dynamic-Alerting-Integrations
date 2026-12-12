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
		{"case-only twin", `{"custom_alerts":[{"name":"a"}],"base_hash":"` + h + `","CUSTOM_ALERTS":[]}`,
			`$.CUSTOM_ALERTS: not a field of this request`},
		{"duplicate name", `{"custom_alerts":[{"name":"a"}],"base_hash":"` + h + `","custom_alerts":[]}`,
			`$.custom_alerts: name given twice`},
		{"duplicate inside a recipe", `{"custom_alerts":[{"name":"a","name":"b"}],"base_hash":"` + h + `"}`,
			`$.custom_alerts[0].name: name given twice`},
		// #4722: encoding/json would store U+FFFD in place of each of these.
		{"lone surrogate in a recipe", `{"custom_alerts":[{"name":"a\udc00"}],"base_hash":"` + h + `"}`,
			`$: an unpaired surrogate escape \uDC00 at byte 28`},
		{"bytes that are not UTF-8", "{\"custom_alerts\":[{\"name\":\"a\xfe\"}],\"base_hash\":\"" + h + `"}`,
			`$: not valid UTF-8 (byte 28)`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := setupConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
			initGitRepo(t, dir)
			deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
			path := filepath.Join(dir, "db-a.yaml")
			before := snapshotFile(t, path)

			resp := putCustomAlerts(t, deps, "db-a", tc.body, "alice@example.com", []string{"dba"})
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
	configDir := setupConfigDir(t, nil)
	setupViewsFile(t, configDir, testViewsYAML)
	initGitRepo(t, configDir)
	mgr := views.NewDirManager(configDir)
	deps := &Deps{State: mustDirState(configDir), Views: mgr, Writer: newTestWriter(configDir)}

	get := httptest.NewRecorder()
	GetView(deps)(get, newRequestWithChiParam("GET", "/api/v1/views/prod-finance", "id", "prod-finance", nil))
	if get.Code != http.StatusOK || !strings.Contains(get.Body.String(), `"created_by":"admin@example.com"`) {
		t.Fatalf("GET: status %d body %s", get.Code, get.Body.String())
	}

	req := newRequestWithChiParam("PUT", "/api/v1/views/prod-finance", "id", "prod-finance",
		bytes.NewBuffer(get.Body.Bytes()))
	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	w := executeWithRBAC(t, PutView(deps), req)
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
	configDir := setupConfigDir(t, nil)
	setupViewsFile(t, configDir, testViewsYAML)
	initGitRepo(t, configDir)
	mgr := views.NewDirManager(configDir)
	deps := &Deps{State: mustDirState(configDir), Views: mgr, Writer: newTestWriter(configDir)}

	body := `{"id":"critical-silent","label":"X","filters":{"tier":"tier-2"}}`
	req := newRequestWithChiParam("PUT", "/api/v1/views/prod-finance", "id", "prod-finance",
		bytes.NewBufferString(body))
	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	w := executeWithRBAC(t, PutView(deps), req)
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
	configDir := setupConfigDir(t, nil)
	setupGroupsFile(t, configDir, testGroupsYAML)
	initGitRepo(t, configDir)
	mgr := groups.NewDirManager(configDir)
	deps := &Deps{State: mustDirState(configDir), Groups: mgr, Writer: newTestWriter(configDir), RBAC: permissiveRBACManager(t)}

	greq := newRequestWithChiParam("GET", "/api/v1/groups/production-dba", "id", "production-dba", nil)
	setRequestIdentity(greq, "test@example.com")
	get := executeWithRBAC(t, GetGroup(deps), greq)
	if get.Code != http.StatusOK || !strings.Contains(get.Body.String(), `"id":"production-dba"`) {
		t.Fatalf("GET: status %d body %s", get.Code, get.Body.String())
	}

	req := newRequestWithChiParam("PUT", "/api/v1/groups/production-dba", "id", "production-dba",
		bytes.NewBuffer(get.Body.Bytes()))
	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	if w := executeWithRBAC(t, PutGroup(deps), req); w.Code != http.StatusOK {
		t.Fatalf("PUT of the GET body: status %d body %s, want 200", w.Code, w.Body.String())
	}
}

func TestPutGroup_BodyIDNotTheURLs(t *testing.T) {
	t.Parallel()
	configDir := setupConfigDir(t, nil)
	setupGroupsFile(t, configDir, testGroupsYAML)
	initGitRepo(t, configDir)
	mgr := groups.NewDirManager(configDir)
	deps := &Deps{State: mustDirState(configDir), Groups: mgr, Writer: newTestWriter(configDir), RBAC: permissiveRBACManager(t)}

	before, _ := mgr.GetGroup("production-dba")
	body := `{"id":"some-other-group","label":"X","members":["db-a"]}`
	req := newRequestWithChiParam("PUT", "/api/v1/groups/production-dba", "id", "production-dba",
		bytes.NewBufferString(body))
	req.Header.Set("Content-Type", "application/json")
	setRequestIdentity(req, "test@example.com")
	w := executeWithRBAC(t, PutGroup(deps), req)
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
