package handler

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// #4302: GET /api/v1/tenants/{id} computes resolved_thresholds with the
// root-only merge (cfg.MergeTenantOverRootPlatform): the root defaults
// carrier, the root platform files and profiles — NOT the `_defaults.yaml`
// of a subdirectory. /metrics walks the chain from the conf.d root down to
// the directory of the tenant's file. The two agree only because tenant-api
// never merges a tenant file that is not in the conf.d root
// (confd.ResolveTenantFile lists the root alone), and the chain of a root
// tenant file is the root carrier alone.
//
// This test pins that invariant on a tree where the nested layer is live:
// every tenant /metrics serves either gets no value from GET (404, or the
// root file is a shell: declared_elsewhere: true with no rows), or gets
// exactly /metrics' rows. If tenant-api ever
// starts reading tenant files below the root, a nested tenant reaches the
// root-only merge and this goes red — then the merge must take the
// exporter's chain (pkg/config hierarchy.go), not stay root-only.
func TestGetTenant_ResolvedMatchesExporterOnANestedTree(t *testing.T) {
	t.Parallel()
	dir := seedNestedTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  pg_connections: 80\n",
		// A root tenant beside a subtree whose carrier writes another value:
		// the subtree's layer must not reach it on either side.
		"root-t.yaml":           "tenants:\n  root-t:\n    redis_memory: \"60\"\n",
		"team/_defaults.yaml":   "defaults:\n  pg_connections: 70\n",
		"team/nested-t.yaml":    "tenants:\n  nested-t:\n    redis_memory: \"60\"\n",
		"shell-t.yaml":          "tenants: {}\n",
		"team/shell-owner.yaml": "tenants:\n  shell-t:\n    redis_memory: \"60\"\n",
	})
	oracle, _, err := cfg.LoadDirAt(dir, nil, fixedLoadAt)
	if err != nil {
		t.Fatalf("LoadDirAt: %v", err)
	}
	now := time.Now()
	metrics := map[string][]string{}
	for _, r := range oracle.ResolveAt(now) {
		metrics[r.Tenant] = append(metrics[r.Tenant], resolvedRowKey(r))
	}
	// The nested layer is live: /metrics serves the subtree's value to the
	// tenants below it, so a GET that served them root-only would differ.
	for _, tid := range []string{"nested-t", "shell-t"} {
		if !containsRow(metrics[tid], "pg_connections", 70) {
			t.Fatalf("precondition: /metrics rows of %s lack the subtree's pg_connections 70: %v", tid, metrics[tid])
		}
	}

	d := &Deps{ConfigDir: dir, Writer: newTestWriter(dir)}
	compared := map[string]bool{}
	for _, tid := range []string{"root-t", "nested-t", "shell-t"} {
		w := httptest.NewRecorder()
		GetTenant(d)(w, newRequestWithChiParam("GET", "/api/v1/tenants/"+tid, "id", tid, nil))
		if w.Code != http.StatusOK {
			continue
		}
		var body struct {
			Resolved          []cfg.ResolvedThreshold `json:"resolved_thresholds"`
			DeclaredElsewhere *bool                   `json:"declared_elsewhere"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
			t.Fatalf("GET %s: decode: %v\n%s", tid, err, w.Body.String())
		}
		// The shell answer: the root file declares nothing for the id, so GET
		// merges nothing and says another file declares it. Any value GET
		// does give must be /metrics' — declared_elsewhere or not.
		if body.DeclaredElsewhere != nil && *body.DeclaredElsewhere && len(body.Resolved) == 0 {
			continue
		}
		var got []string
		for _, r := range body.Resolved {
			got = append(got, resolvedRowKey(r))
		}
		want := metrics[tid]
		sort.Strings(got)
		sort.Strings(want)
		if strings.Join(got, "\n") != strings.Join(want, "\n") {
			t.Errorf("GET %s resolved_thresholds differ from /metrics (#4302: a tenant file below the conf.d root "+
				"reached the root-only merge)\n got: %v\nwant: %v", tid, got, want)
		}
		compared[tid] = true
	}
	// Not vacuous: the root tenant is the one GET does answer.
	if !compared["root-t"] {
		t.Fatalf("GET root-t was not compared with /metrics")
	}
}

func resolvedRowKey(r cfg.ResolvedThreshold) string {
	var labels []string
	for k, v := range r.CustomLabels {
		labels = append(labels, k+"="+v)
	}
	for k, v := range r.RegexLabels {
		labels = append(labels, k+"=~"+v)
	}
	sort.Strings(labels)
	return fmt.Sprintf("%s_%s{%s}=%g/%s", r.Component, r.Metric, strings.Join(labels, ","), r.Value, r.Severity)
}

func containsRow(rows []string, metric string, value float64) bool {
	for _, r := range rows {
		name, rest, _ := strings.Cut(r, "{")
		if (name == metric || strings.HasSuffix(name, "_"+metric)) && strings.Contains(rest, fmt.Sprintf("}=%g/", value)) {
			return true
		}
	}
	return false
}

// seedNestedTree writes files (names may have a directory part) into a fresh
// conf.d. No git: GET reads the directory only, and a git step that could not
// run would skip — and so hide — this test.
func seedNestedTree(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for name, content := range files {
		p := filepath.Join(dir, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}
