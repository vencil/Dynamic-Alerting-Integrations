package testutil

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"testing"

	"github.com/go-chi/chi/v5"
)

// ConfigDir is a fresh t.TempDir() holding files (name → content, written
// with WriteYAML, so a name may sit below the directory).
func ConfigDir(t testing.TB, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for name, content := range files {
		WriteYAML(t, dir, name, content)
	}
	return dir
}

// InitGitRepo makes dir a git repository whose one commit holds what dir
// holds now.
func InitGitRepo(t testing.TB, dir string) {
	t.Helper()
	cmds := [][]string{
		{"git", "init"},
		{"git", "config", "user.email", "test@test.com"},
		{"git", "config", "user.name", "Test"},
		{"git", "add", "."},
		{"git", "commit", "--allow-empty", "-m", "init"},
	}
	for _, args := range cmds {
		cmd := exec.Command(args[0], args[1:]...)
		cmd.Dir = dir
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("git command %v failed: %v\n%s", args, err, out)
		}
	}
}

// ChiRequest is a request whose chi route context carries one URL parameter
// (paramName = paramValue), as a handler mounted on a `{id}` route sees it.
// A non-empty body is sent as Content-Type: application/json: a JSON route
// refuses a body without it (415); the tenant YAML routes read their body
// whatever it says. A nil body is an empty one.
func ChiRequest(method, path, paramName, paramValue string, body *bytes.Buffer) *http.Request {
	if body == nil {
		body = bytes.NewBuffer(nil)
	}
	req := httptest.NewRequest(method, path, body)
	if body.Len() > 0 {
		req.Header.Set("Content-Type", "application/json")
	}
	rctx := chi.NewRouteContext()
	rctx.URLParams.Add(paramName, paramValue)
	return req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
}
