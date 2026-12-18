package gitops

import (
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
)

// TestOpenStaging_FailureDeletesTheBranch: once `worktree add -b` has
// created the PR-mode staging branch, every way openStaging can fail must
// delete it again. Only the git-driver refusal used to; a failed reset,
// ls-files or checkout removed the worktree and left the branch behind —
// and WritePRBatch registers its own branch cleanup only after openStaging
// returns a tree, so nothing else deleted it either: one leaked local branch
// per failed batch on a long-lived single replica.
func TestOpenStaging_FailureDeletesTheBranch(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("sh wrapper around git")
	}
	realGit, err := exec.LookPath("git")
	if err != nil {
		t.Skip(err)
	}
	for _, failing := range []string{"reset", "ls-files", "checkout"} {
		t.Run(failing, func(t *testing.T) {
			t.Parallel()
			dir := initRepoOnMain(t)
			// A tracked file, so openStaging reaches the checkout step.
			if err := os.WriteFile(filepath.Join(dir, "tenant.yaml"), []byte(validTenantYAML), 0o644); err != nil {
				t.Fatal(err)
			}
			gitRun(t, dir, "add", "tenant.yaml")
			gitRun(t, dir, "commit", "-m", "tenant")

			w := newTestWriter(dir, dir)
			wtDir, err := w.batchWorktreesDir()
			if err != nil {
				t.Fatalf("batchWorktreesDir: %v", err)
			}
			// Fail `failing` only when it runs inside the staging worktree:
			// the serving repository's own commands go through.
			wrapper := filepath.Join(t.TempDir(), "git")
			script := "#!/bin/sh\n" +
				"inwt=; sub=\n" +
				"for a in \"$@\"; do case \"$a\" in " + wtDir + "/*) inwt=1;; " + failing + ") sub=1;; esac; done\n" +
				"if [ -n \"$inwt\" ] && [ -n \"$sub\" ]; then echo \"injected " + failing + " failure\" >&2; exit 1; fi\n" +
				"exec " + realGit + " \"$@\"\n"
			if err := testutil.WriteExecutable(wrapper, []byte(script), 0o755); err != nil {
				t.Fatal(err)
			}
			w.gitBinary = wrapper

			const branch = "tenant-api/batch/open-staging-failure"
			st, err := w.openStaging("main", branch, false)
			if err == nil {
				w.closeStaging(st)
				t.Fatalf("openStaging succeeded although %s failed in the staging worktree", failing)
			}
			if !strings.Contains(err.Error(), "injected "+failing+" failure") {
				t.Fatalf("openStaging failed for another reason than the injected %s: %v", failing, err)
			}
			if out := gitOut(t, dir, "branch", "--list", branch); strings.TrimSpace(out) != "" {
				t.Errorf("openStaging failed at %s and left the branch %s behind", failing, branch)
			}
			if entries, _ := os.ReadDir(wtDir); len(entries) != 0 {
				t.Errorf("openStaging failed at %s and left a staging worktree in %s", failing, wtDir)
			}
		})
	}
}
