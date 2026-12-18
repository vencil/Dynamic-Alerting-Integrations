package gitops

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"runtime"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/testutil"
)

// TestReadOnlyGitTimeout_KeepsWriteLocks: a read-only git call that times
// out must not run gitErr's #638 sweep (clearStaleGitLocks). That sweep is
// safe only under w.mu; these reads run outside it — a preview's base
// (JudgePreview holds previewMu only), the startup CheckHEAD, the AccountID
// registry's history read — so a lock present when they time out belongs to
// a concurrent write, and deleting it lets a second git into the index or a
// ref mid-update. Same slow-git seam as TestGitExecTimeout_SelfHealsIndexLock,
// which pins the opposite for a git run under the lock.
func TestReadOnlyGitTimeout_KeepsWriteLocks(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("unix sleep stub; Go tests for this package run in the dev container / Linux CI")
	}
	calls := map[string]func(w *Writer) error{
		"currentHEAD": func(w *Writer) error { _, err := w.currentHEAD(); return err },
		"CheckHEAD":   func(w *Writer) error { return w.CheckHEAD() },
		"HistoricalMaxUint": func(w *Writer) error {
			_, err := w.HistoricalMaxUint(context.Background(), "_account_registry.yaml", "next_account_id")
			return err
		},
	}
	for name, call := range calls {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := initRepoOnMain(t)
			stub := filepath.Join(t.TempDir(), "slowgit.sh")
			if err := testutil.WriteExecutable(stub, []byte("#!/bin/sh\nexec sleep 30\n"), 0o755); err != nil {
				t.Fatalf("write stub: %v", err)
			}
			gitMeta := filepath.Join(dir, ".git")
			refLock := filepath.Join(gitMeta, "refs", "heads", "main.lock")
			locks := []string{filepath.Join(gitMeta, "index.lock"), filepath.Join(gitMeta, "HEAD.lock"), refLock}
			for _, p := range locks {
				if err := os.WriteFile(p, []byte("held by a concurrent write"), 0o644); err != nil {
					t.Fatalf("create %s: %v", p, err)
				}
			}

			w := newTestWriter(dir, dir)
			w.gitBinary = stub
			w.gitTimeout = 200 * time.Millisecond
			w.gitWaitDelay = 500 * time.Millisecond

			if err := call(w); !errors.Is(err, ErrGitTimeout) {
				t.Fatalf("%s with a hung git = %v, want ErrGitTimeout", name, err)
			}
			for _, p := range locks {
				if _, err := os.Stat(p); err != nil {
					t.Errorf("%s timed out and %s is gone (err=%v): a read-only call cleared a write lock it does not hold", name, p, err)
				}
			}
		})
	}
}
