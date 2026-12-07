package handler

// #4623: GET /api/v1/tenants/{id} for a tenant conf.d holds no root file of
// the name of answers what the exporter serves — the git-managed effective
// view (git_managed_reason no_own_file) — instead of 404; it names no file;
// and the write plane is unchanged: a PUT to it is still the #2078 guard's
// 409 TENANT_DECLARED_ELSEWHERE (TestPutTenant_DeclaredElsewhereIsConflict,
// on the same tree).

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
)

func getRecorded(t *testing.T, d *Deps, id string) *httptest.ResponseRecorder {
	t.Helper()
	w := httptest.NewRecorder()
	GetTenant(d)(w, newRequestWithChiParam("GET", "/api/v1/tenants/"+id, "id", id, nil))
	return w
}

func TestGetTenant_NoOwnFileIsTheGitManagedEffectiveView(t *testing.T) {
	t.Parallel()
	dir := seedElsewhereTree(t)
	// Both Deps shapes: the Writer's walk, and the cold walk without one.
	for name, d := range map[string]*Deps{
		"writer": {ConfigDir: dir, Writer: newTestWriter(dir)},
		"cold":   {ConfigDir: dir},
	} {
		t.Run(name, func(t *testing.T) {
			w := getRecorded(t, d, elsewhereTenant)
			if w.Code != http.StatusOK {
				t.Fatalf("status = %d, want 200; body=%s", w.Code, w.Body.String())
			}
			var body map[string]any
			if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
			if body["managed_by"] != "git" || body["git_managed_reason"] != "no_own_file" {
				t.Errorf("managed_by %v, git_managed_reason %v; want git, no_own_file", body["managed_by"], body["git_managed_reason"])
			}
			// The effective view only: nothing read off the file's text.
			for _, k := range []string{"raw_yaml", "source_hash", "custom_alerts"} {
				if _, ok := body[k]; ok {
					t.Errorf("%s present on a no_own_file answer: %s", k, w.Body.String())
				}
			}
			if _, ok := body["resolved_thresholds"].([]any); !ok {
				t.Errorf("resolved_thresholds = %#v, want the exporter's rows (an array)", body["resolved_thresholds"])
			}
			assertNoOtherFileLeak(t, w.Body.String())
			if name == "writer" && body["declared_elsewhere"] != true {
				t.Errorf("declared_elsewhere = %v, want true: only another file declares it", body["declared_elsewhere"])
			}
		})
	}
}

func TestGetTenant_NoOwnFileAnswers(t *testing.T) {
	t.Parallel()
	dir := seedElsewhereTree(t)
	// Declared by no file: 404, as before.
	if w := getRecorded(t, &Deps{ConfigDir: dir}, "nobody-declares"); w.Code != http.StatusNotFound {
		t.Errorf("undeclared: status = %d, want 404; body=%s", w.Code, w.Body.String())
	}
	// Declared by two files, neither its own: /effective's 409, naming
	// neither file.
	second := filepath.Join(dir, "team-two", "again.yaml")
	if err := os.MkdirAll(filepath.Dir(second), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(second, []byte(elsewhereBody()), 0o644); err != nil {
		t.Fatal(err)
	}
	w := getRecorded(t, &Deps{ConfigDir: dir}, elsewhereTenant)
	if w.Code != http.StatusConflict {
		t.Fatalf("declared twice: status = %d, want 409; body=%s", w.Code, w.Body.String())
	}
	var env struct {
		Code string `json:"code"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &env); err != nil {
		t.Fatal(err)
	}
	if env.Code != string(errcode.TenantDeclaredElsewhere) {
		t.Errorf("code = %q, want %q", env.Code, errcode.TenantDeclaredElsewhere)
	}
	assertNoOtherFileLeak(t, w.Body.String())
}
