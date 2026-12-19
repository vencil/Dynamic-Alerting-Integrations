package handler

// #4800: X-DA-Base-Hash has one reading — readBaseHash — for every write
// that takes it: PUT /tenants/{id} and its two previews (optional), and
// custom-alerts (required). The same header gets the same 400 from each.

import (
	"bytes"
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// askCustomAlerts sends one custom-alerts PUT with the given X-DA-Base-Hash
// lines (nil: no header) to a fresh fixture holding gmOwnFile.
func askCustomAlerts(t *testing.T, body string, baseHash []string) *httptest.ResponseRecorder {
	t.Helper()
	f := wFixture(t, "writer", gmOwnFile)
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+orgEnfTenantIn+"/custom-alerts", "id", orgEnfTenantIn, bytes.NewBufferString(body))
	req.Header.Set("Content-Type", "application/json")
	for _, v := range baseHash {
		req.Header.Add(BaseHashHeader, v)
	}
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(PutTenantCustomAlerts(f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, nil).ServeHTTP(w, orgEnfIdentity(req, orgEnfMemberOrg))
	return w
}

func errorText(t *testing.T, body string) string {
	t.Helper()
	var resp ErrorResponse
	if err := json.Unmarshal([]byte(body), &resp); err != nil {
		t.Fatalf("not an error envelope: %v: %s", err, body)
	}
	return resp.Error
}

func TestBaseHash_OneReadingForEveryWrite(t *testing.T) {
	t.Parallel()
	current := cfg.ComputeSourceHash([]byte(gmOwnFile))
	put := "tenants:\n  " + orgEnfTenantIn + ":\n    _silent_mode: \"warning\"\n"
	for _, c := range []struct {
		name  string
		lines []string
	}{
		{"blank", []string{""}},
		{"two lines", []string{current, current}},
		{"not hex", []string{"zz"}},
		// net/http takes spaces and tabs off; these it leaves, and so does
		// the reader (TrimSpace took them off, #4800).
		{"a no-break space after", []string{current + " "}},
		{"an ideographic space before", []string{"　" + current}},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			a := askFamily(t, "writer", gmOwnFile, put, "application/yaml", c.lines)
			ca := askCustomAlerts(t, `{"custom_alerts":[]}`, c.lines)
			if a.put != http.StatusBadRequest || a.diff != http.StatusBadRequest || a.validate != http.StatusBadRequest || ca.Code != http.StatusBadRequest {
				t.Fatalf("PUT %d, /diff %d, /validate %d, custom-alerts %d; want 400 from each (custom-alerts: %s)",
					a.put, a.diff, a.validate, ca.Code, ca.Body.String())
			}
			if p, got := errorText(t, a.putBody), errorText(t, ca.Body.String()); p != got {
				t.Errorf("custom-alerts said %q, PUT said %q: one header, two readings", got, p)
			}
		})
	}
}

func TestBaseHash_CustomAlertsRequiresTheHeader(t *testing.T) {
	t.Parallel()
	current := cfg.ComputeSourceHash([]byte(gmOwnFile))
	for _, c := range []struct {
		name, body string
		lines      []string
		want       string // in the 400's text
	}{
		{"no header", `{"custom_alerts":[]}`, nil, BaseHashHeader + " is required"},
		// The body field it replaced is an unknown field now, even beside
		// a good header — it is never read.
		{"base_hash in the body", `{"custom_alerts":[],"base_hash":"` + current + `"}`, []string{current}, `$.base_hash: not a field here`},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			w := askCustomAlerts(t, c.body, c.lines)
			if w.Code != http.StatusBadRequest || !strings.Contains(errorText(t, w.Body.String()), c.want) {
				t.Errorf("status %d %s, want 400 naming %q", w.Code, w.Body.String(), c.want)
			}
		})
	}
	t.Run("the header alone", func(t *testing.T) {
		t.Parallel()
		if w := askCustomAlerts(t, `{"custom_alerts":[]}`, []string{current}); w.Code != http.StatusOK {
			t.Errorf("status %d %s, want 200", w.Code, w.Body.String())
		}
	})
}

// TestBaseHash_ReadInOneFile: the header is named — by the constant or its
// text — only in tenant_put.go, which holds judgeBaseHash and readBaseHash
// (a route's declaration, body.go, decides which of them judges it).
// A second reader would be a second rule; this finds it, outside tests,
// anywhere in the module.
func TestBaseHash_ReadInOneFile(t *testing.T) {
	t.Parallel()
	root := filepath.Join("..", "..")
	var found []string
	err := filepath.WalkDir(root, func(path string, e fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if e.IsDir() && (e.Name() == "docs" || e.Name() == "testdata") {
			return filepath.SkipDir
		}
		if e.IsDir() || !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
			return nil
		}
		f, perr := parser.ParseFile(token.NewFileSet(), path, nil, parser.SkipObjectResolution)
		if perr != nil {
			return perr
		}
		ast.Inspect(f, func(n ast.Node) bool {
			switch x := n.(type) {
			case *ast.Ident:
				if x.Name == "BaseHashHeader" {
					found = append(found, path)
				}
			case *ast.BasicLit:
				if s, uerr := strconv.Unquote(x.Value); uerr == nil && strings.EqualFold(s, "X-DA-Base-Hash") {
					found = append(found, path)
				}
			}
			return true
		})
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(found) == 0 {
		t.Fatal("found no use of the header at all: the walk is broken")
	}
	for _, p := range found {
		if filepath.Base(p) != "tenant_put.go" || filepath.Base(filepath.Dir(p)) != "handler" {
			t.Errorf("%s names X-DA-Base-Hash; read it through judgeBaseHash / readBaseHash (tenant_put.go), declared on the route (WithBaseHash)", p)
		}
	}
}
