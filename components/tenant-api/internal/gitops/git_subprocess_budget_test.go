package gitops

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
)

// gitSubprocessCeiling is how many git processes each write path may start,
// measured on a repository without a remote (no fetch/push). The numbers only
// go down: lower one in the PR that makes a path start fewer, never raise one
// to make a change pass — a new git call on a write path is paid on every
// write, under the writer lock (#4967 W0-3; the reduction is W4 G-D1/G-D2).
var gitSubprocessCeiling = map[string]int{
	"Put/create":           17,
	"Put/update":           15,
	"WriteBatch/3 tenants": 29,
}

// TestGitSubprocessBudget runs each write path once against a counting git
// wrapper and fails when it starts more git processes than its ceiling.
func TestGitSubprocessBudget(t *testing.T) {
	t.Parallel()
	if runtime.GOOS == "windows" {
		t.Skip("sh wrapper around git")
	}
	realGit, err := exec.LookPath("git")
	if err != nil {
		t.Skip(err)
	}
	dir := initRepoOnMain(t)
	w := newTestWriter(dir, dir)
	logFile := filepath.Join(t.TempDir(), "git.log")
	wrapper := filepath.Join(t.TempDir(), "git")
	script := "#!/bin/sh\necho x >> '" + logFile + "'\nexec '" + realGit + "' \"$@\"\n"
	if err := testutil.WriteExecutable(wrapper, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	w.gitBinary = wrapper
	// The repository's locations are asked once per Writer, on first use
	// (repo); ask before counting so each path is measured as every later
	// write pays it.
	if _, err := w.repo(); err != nil {
		t.Fatal(err)
	}

	count := func(name string, run func() error) {
		t.Helper()
		if err := os.Remove(logFile); err != nil && !os.IsNotExist(err) {
			t.Fatal(err)
		}
		if err := run(); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		b, err := os.ReadFile(logFile)
		if err != nil {
			t.Fatalf("%s started no git process: %v", name, err)
		}
		got := strings.Count(string(b), "x\n")
		ceiling, ok := gitSubprocessCeiling[name]
		if !ok {
			t.Fatalf("%s has no ceiling in gitSubprocessCeiling", name)
		}
		t.Logf("%s: %d git processes (ceiling %d)", name, got, ceiling)
		if got > ceiling {
			t.Errorf("%s started %d git processes, more than its ceiling %d: a new git call on a write path runs on every write, under the writer lock", name, got, ceiling)
		}
		if got < ceiling {
			t.Errorf("%s started %d git processes, fewer than its ceiling %d: lower gitSubprocessCeiling[%q] to %d (the ceiling only goes down)", name, got, ceiling, name, got)
		}
	}
	ctx := context.Background()
	// Put is what PUT calls (with its RBAC re-check as the
	// TreeCheck, which reads no git); a check that passes stands in for it.
	pass := func(string) error { return nil }
	count("Put/create", func() error {
		_, err := w.Put(ctx, onDisk(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "critical"), Check: pass}))
		return err
	})
	count("Put/update", func() error {
		_, err := w.Put(ctx, onDisk(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "warning"), Check: pass}))
		return err
	})
	count("WriteBatch/3 tenants", func() error {
		_, err := w.WriteBatch(ctx, []BatchOp{
			setOp("t1", silentBody("t1", "critical")),
			setOp("t2", silentBody("t2", "critical")),
			setOp("t3", silentBody("t3", "critical")),
		}, "op@example.com")
		return err
	})
}
