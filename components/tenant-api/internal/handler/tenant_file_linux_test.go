package handler

import (
	"os"
	"path/filepath"
	"syscall"
	"testing"

	"github.com/vencil/tenant-api/internal/confd"
)

// TestReadTenantFile_States: each way a tenant's own file can be found or
// not maps to one state, and problem/usable agree with confd.ReadTenantFile
// on the same file.
func TestReadTenantFile_States(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write("ok.yaml", "tenants:\n  ok: {}\n")
	write("bad.yaml", "tenants: [\n")
	write("twice.yaml", "{}\n")
	write("twice.yml", "{}\n")
	if err := syscall.Mkfifo(filepath.Join(dir, "fifo.yaml"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(dir, "nowhere"), filepath.Join(dir, "dangling.yaml")); err != nil {
		t.Fatal(err)
	}

	cases := []struct {
		id      string
		state   tenantFileState
		problem confd.FileProblem
	}{
		{"ok", tenantFileRead, confd.ProblemNone},
		{"bad", tenantFileRead, confd.ProblemMalformedYAML},
		{"missing", tenantFileAbsent, ""},
		{"twice", tenantFileAmbiguous, ""},
		{"../ok", tenantFileUnresolved, ""},
		{"fifo", tenantFileNotRegular, confd.ProblemNotRegularFile},
		{"dangling", tenantFileGone, confd.ProblemUnreadable},
	}
	for _, c := range cases {
		f := readTenantFile(dir, c.id)
		if f.state != c.state {
			t.Errorf("%s: state %d, want %d (err %v)", c.id, f.state, c.state, f.err)
			continue
		}
		if f.path == "" {
			continue // not resolved: no file to judge
		}
		if got := f.problem(); got != c.problem {
			t.Errorf("%s: problem %q, want %q", c.id, got, c.problem)
		}
		_, want := confd.ReadTenantFile(filepath.Dir(f.path), filepath.Base(f.path))
		if got := f.problem(); got != want {
			t.Errorf("%s: problem %q, confd.ReadTenantFile says %q", c.id, got, want)
		}
		if data, ok := f.usable(); ok != (c.problem == confd.ProblemNone) || ok && len(data) == 0 {
			t.Errorf("%s: usable = %q, %t", c.id, data, ok)
		}
	}
}
