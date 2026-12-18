// Package testutil provides shared test helpers for the threshold-exporter
// Go module.
//
// tenant-api has its own testutil package: Go's internal/ visibility doesn't
// cross module boundaries, so each module keeps its own copy.
//
// The write helpers replace the "Join + WriteFile + err-check" idiom with
// one line and call t.Helper() so failure line numbers point to the caller.
package testutil

import (
	"os"
	"path/filepath"
	"testing"
)

// WriteYAMLBytes writes content to dir/name with mode 0644 and returns the
// full path, for callers that have the content already as bytes (e.g.
// pre-computed `l0Bytes := []byte(...)`). Calls t.Fatalf on error.
func WriteYAMLBytes(t testing.TB, dir, name string, content []byte) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, content, 0644); err != nil {
		t.Fatalf("WriteYAMLBytes(%q): %v", name, err)
	}
	return path
}

// WriteFileMode writes content to dir/name with an explicit mode, for tests
// that need a specific permission bit (e.g. 0600 for security-sensitive
// fixtures). Most tests should prefer WriteFile / WriteTree (0644).
func WriteFileMode(t testing.TB, dir, name, content string, mode os.FileMode) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte(content), mode); err != nil {
		t.Fatalf("WriteFileMode(%q, %v): %v", name, mode, err)
	}
	return path
}

// WriteFile writes content to an absolute path, creating parent directories
// as needed. Returns the path. Use this when the caller already has a
// pre-computed deep path (e.g. `team-a/sub/tenant-x.yaml`) instead of
// (dir, name) — common in hierarchy / nested-fixture tests.
func WriteFile(t testing.TB, path, content string) string {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		t.Fatalf("WriteFile mkdir %q: %v", filepath.Dir(path), err)
	}
	if err := os.WriteFile(path, []byte(content), 0644); err != nil {
		t.Fatalf("WriteFile(%q): %v", path, err)
	}
	return path
}

// WriteFilePathMode is the mode-explicit + full-path variant. Mkdirs the
// parent. Combines WriteFile (full path + mkdir) with WriteFileMode (custom
// permission). Common in security-sensitive fixtures with nested layout.
func WriteFilePathMode(t testing.TB, path, content string, mode os.FileMode) string {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		t.Fatalf("WriteFilePathMode mkdir %q: %v", filepath.Dir(path), err)
	}
	if err := os.WriteFile(path, []byte(content), mode); err != nil {
		t.Fatalf("WriteFilePathMode(%q, %v): %v", path, mode, err)
	}
	return path
}

// WriteTree renders a literal directory layout under tmp. Keys are
// forward-slash repo-relative paths joined onto tmp; an empty value means
// "create the directory", a non-empty value writes it as a file (parent
// dirs auto-created via WriteFile, mode 0644). Generic — no domain coupling.
// An empty file cannot be written through it: use WriteFile for that.
func WriteTree(t testing.TB, tmp string, files map[string]string) {
	t.Helper()
	for rel, body := range files {
		clean := filepath.Join(tmp, filepath.FromSlash(rel))
		if body == "" {
			if err := os.MkdirAll(clean, 0o755); err != nil {
				t.Fatalf("mkdir %q: %v", clean, err)
			}
			continue
		}
		WriteFile(t, clean, body)
	}
}
