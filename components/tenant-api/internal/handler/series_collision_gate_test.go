package handler

// Two keys of a tenant that give one /metrics series are refused at the
// write (the generator's key verdict, series_collision), whichever of them
// the write adds, and one of them alone passes. The generator is the fake
// one, answering as `da-guard key-verdict` does for the tree after the write.
// Tenant ids are fixture names (docs/internal/dev-rules.md §2).

import (
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
)

func TestSeriesCollision_TheWriteThatMakesItIsRefused(t *testing.T) {
	t.Parallel()
	const base, crit = "container_cpu", "container_cpu_critical"
	var dir string // set before the first request
	f, _ := generatorDirectFixture(t, func(_ int, req testutil.FakeValidateRequest) (int, any) {
		content, _ := os.ReadFile(filepath.Join(dir, "t-a.yaml"))
		for _, w := range req.Writes {
			if filepath.Base(w.Path) == "t-a.yaml" {
				content = w.Content
			}
		}
		v := testutil.PassVerdict(req, nil)
		if s := string(content); strings.Contains(s, "90:critical") && strings.Contains(s, crit+":") {
			v["key_verdict"] = map[string]any{"status": "complete", "tenants": 1, "seconds": 0.1, "truncated": 0,
				"findings": []map[string]any{{"severity": "error", "kind": "series_collision", "key": base,
					"file": "t-a.yaml", "tenants": []string{"t-a"}, "reason": "same_series", "hint": nil,
					"same_series_as": []string{crit}, "blocks": true}}}
		}
		return 200, v
	})
	dir = f.dir
	before := []byte("tenants:\n  t-a:\n    " + base + ": \"90:critical\"\n")
	path := filepath.Join(f.dir, "t-a.yaml")
	if err := os.WriteFile(path, before, 0o644); err != nil {
		t.Fatal(err)
	}
	f.git(t, "commit", "-qam", "a critical-only threshold")

	refused := func(where, text string) {
		t.Helper()
		if !strings.Contains(text, "key "+base+" in t-a.yaml") || !strings.Contains(text, crit) ||
			!strings.Contains(text, "every tenant") {
			t.Errorf("%s: %q does not name both keys and what fails", where, text)
		}
		if b, _ := os.ReadFile(path); string(b) != string(before) {
			t.Errorf("%s: the refused write changed the file:\n%s", where, b)
		}
	}
	code, res, _ := f.run(t, "", `{"operations":[{"tenant_id":"t-a","patch":{"`+crit+`":"95"}}]}`, false)
	if code == http.StatusOK || len(res) != 1 || res[0].Status != "error" {
		t.Fatalf("batch adding %s: %d %+v", crit, code, res)
	}
	refused("batch", res[0].Message)
	w := putTenantAs(t, f.deps, "t-a", string(before)+"    "+crit+": \"95\"\n", "admins", nil)
	if w.Code != http.StatusBadRequest {
		t.Fatalf("PUT adding %s: %d %s", crit, w.Code, w.Body.String())
	}
	refused("PUT", w.Body.String())

	// One spelling of the critical tier: written.
	if code, res, _ := f.run(t, "", `{"operations":[{"tenant_id":"t-a","patch":{"`+base+`":"80","`+crit+`":"95"}}]}`, false); code != http.StatusOK || res[0].Status != "ok" {
		t.Fatalf("batch rewriting the base beside %s: %d %+v", crit, code, res)
	}
}
