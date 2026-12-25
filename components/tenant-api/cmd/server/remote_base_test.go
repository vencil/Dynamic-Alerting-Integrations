package main

import (
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/handler"
)

// #5106: in PR mode the tree is at the remote base before the server starts,
// and /metrics says since when; direct mode, whose commits the remote does
// not have, is left alone. A lock a killed git left does not stop the former.
func TestPRModeFollowsTheRemoteBase(t *testing.T) {
	t.Setenv("GIT_CONFIG_NOSYSTEM", "1") // a machine-wide git-lfs would stop the sync (#3175)
	remote, dir, author := t.TempDir(), t.TempDir(), t.TempDir()
	runGit(t, "init", "-q", "--bare", "-b", "main", remote)
	merge := func(group string) {
		t.Helper()
		body := "groups:\n  - name: " + group + "\n    tenants: [\"*\"]\n    permissions: [read]\n"
		if err := os.WriteFile(filepath.Join(author, "_rbac.yaml"), []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
		runGit(t, "-C", author, "add", "-A")
		runGit(t, "-C", author, "-c", "user.email=a@a.com", "-c", "user.name=A", "commit", "-qm", group)
		runGit(t, "-C", author, "push", "-q", "origin", "HEAD:main")
	}
	runGit(t, "clone", "-q", remote, author)
	merge("old")
	runGit(t, "clone", "-q", remote, dir)
	merge("merged")
	if err := os.WriteFile(filepath.Join(dir, ".git", "index.lock"), nil, 0o644); err != nil {
		t.Fatal(err)
	}

	load := func(mode string) (*gitops.Writer, string) {
		t.Helper()
		w := gitops.NewWriter(dir, dir)
		w.SetBaseBranch("main")
		mgr, err := settleTreeThenLoadRBAC(w, followsRemoteBase(mode), dir, dir, filepath.Join(dir, "_rbac.yaml"), nil)
		if err != nil {
			t.Fatal(err)
		}
		return w, mgr.Get().Groups[0].Name
	}
	if _, got := load("direct"); got != "old" {
		t.Errorf("direct mode loaded %q, want its own tree's policy", got)
	}
	w, got := load("pr-github")
	if got != "merged" {
		t.Errorf("PR mode loaded %q, want the policy merged on the remote", got)
	}

	stop := make(chan struct{})
	defer close(stop)
	followRemoteBase(w, 10*time.Second, stop) // the shortest interval it takes
	defer handler.SetBaseSyncSource(nil)
	rec := httptest.NewRecorder()
	handler.MetricsHandler(rec, httptest.NewRequest(http.MethodGet, "/metrics", nil))
	want := fmt.Sprintf("\ntenant_api_base_sync_last_success_timestamp_seconds %d\n", w.BaseSynced().Unix())
	if w.BaseSynced().IsZero() || !strings.Contains(rec.Body.String(), want) {
		t.Errorf("/metrics does not serve %q", want)
	}
}

// main calls followRemoteBase, for a PR mode, and that one starts the polls.
func TestMainFollowsTheRemoteBaseInPRModes(t *testing.T) {
	f, err := parser.ParseFile(token.NewFileSet(), "main.go", nil, 0)
	if err != nil {
		t.Fatal(err)
	}
	calls := func(n ast.Node, name string) (found bool) {
		ast.Inspect(n, func(n ast.Node) bool {
			if c, ok := n.(*ast.CallExpr); ok {
				switch fn := c.Fun.(type) {
				case *ast.Ident:
					found = found || fn.Name == name
				case *ast.SelectorExpr:
					found = found || fn.Sel.Name == name
				}
			}
			return true
		})
		return found
	}
	wired, polls := false, false
	ast.Inspect(f, func(n ast.Node) bool {
		if i, ok := n.(*ast.IfStmt); ok && calls(i.Cond, "IsPRMode") && calls(i.Body, "followRemoteBase") {
			wired = true
		}
		if g, ok := n.(*ast.GoStmt); ok && calls(g.Call, "WatchBase") {
			polls = true
		}
		return true
	})
	if !wired || !polls {
		t.Errorf("followRemoteBase called under IsPRMode: %v, WatchBase started: %v; reads would stay at the commit the server started on", wired, polls)
	}
}
