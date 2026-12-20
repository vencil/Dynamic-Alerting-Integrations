package gitops

// #1070: writeFileAtomic's temp files that a killed process leaves behind
// are removed at startup (PruneAtomicTemps) — exactly those, nothing else.
//
// Tenant ids are fixture names (docs/internal/dev-rules.md §2).

import (
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
)

// staleTempRepo is a repository whose top level holds conf.d (nested) and a
// split's out dir beside it, as a direct write's serving worktree does.
func staleTempRepo(t *testing.T) (top, confDir string) {
	t.Helper()
	top = t.TempDir()
	confDir = filepath.Join(top, "conf.d")
	for _, d := range []string{filepath.Join(confDir, "team-a"), filepath.Join(top, "rendered")} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	files := map[string]string{
		filepath.Join(confDir, "team-a", "tn-stale.yaml"): "tenants: {}\n",
		// A committed file whose name merely looks like a temp: the
		// repository's, never removed.
		filepath.Join(confDir, "tn-tracked.yaml.42.tmp"): "committed\n",
	}
	for p, body := range files {
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, args := range [][]string{
		{"init", "-q", "-b", "main"},
		{"config", "user.email", "t@t.com"},
		{"config", "user.name", "T"},
		{"add", "."},
		{"commit", "-q", "-m", "seed"},
	} {
		if out, err := exec.Command("git", append([]string{"-C", top}, args...)...).CombinedOutput(); err != nil {
			t.Skipf("git %v unavailable: %v\n%s", args, err, out)
		}
	}
	return top, confDir
}

// leaveTemp creates the temp writeFileAtomic would create for target, as a
// kill before the rename leaves it, and returns its path.
func leaveTemp(t *testing.T, target string) string {
	t.Helper()
	f, err := createAtomicTemp(target)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := f.WriteString("half a write"); err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
	return f.Name()
}

func writeKeep(t *testing.T, p string) {
	t.Helper()
	if err := os.WriteFile(p, []byte("keep"), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestPruneAtomicTemps_RemovesOnlyLeftoverTemps(t *testing.T) {
	t.Parallel()
	top, confDir := staleTempRepo(t)
	w := newTestWriter(confDir, confDir)
	marker, err := w.publishMarkerPath()
	if err != nil {
		t.Fatal(err)
	}
	gitDir := filepath.Dir(marker)

	// What kills mid-write leave: a tenant file's temp in a nested conf.d
	// directory, one for a tenant file not yet created, a split shard's
	// beside conf.d, and the publish marker's in the git dir.
	stale := []string{
		leaveTemp(t, filepath.Join(confDir, "team-a", "tn-stale.yaml")),
		leaveTemp(t, filepath.Join(confDir, "tn-new.yaml")),
		leaveTemp(t, filepath.Join(top, "rendered", "shard-0.yaml")),
		leaveTemp(t, marker),
	}

	// Not ours: near-misses of the name, a temp-shaped name inside .git
	// that is not the marker's, a directory and a symlink with a matching
	// name, and the committed look-alike.
	keepFiles := []string{
		filepath.Join(confDir, "notes.tmp"),
		filepath.Join(confDir, ".7.tmp"),
		filepath.Join(confDir, "tn-x.yaml.12a.tmp"),
		filepath.Join(confDir, "tn-x.yaml.12.tmp.bak"),
		filepath.Join(gitDir, "ORIG_HEAD.12.tmp"),
		filepath.Join(gitDir, publishMarkerName+".x.12.tmp"),
	}
	for _, p := range keepFiles {
		writeKeep(t, p)
	}
	matchingDir := filepath.Join(confDir, "tn-dir.yaml.5.tmp")
	if err := os.Mkdir(matchingDir, 0o755); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(confDir, "tn-link.yaml.6.tmp")
	if err := os.Symlink(filepath.Join(confDir, "team-a", "tn-stale.yaml"), link); err != nil {
		t.Fatal(err)
	}
	markerLink := filepath.Join(gitDir, publishMarkerName+".9.tmp")
	if err := os.Symlink(filepath.Join(gitDir, "HEAD"), markerLink); err != nil {
		t.Fatal(err)
	}
	tracked := filepath.Join(confDir, "tn-tracked.yaml.42.tmp")

	if err := w.PruneAtomicTemps(); err != nil {
		t.Fatalf("PruneAtomicTemps: %v", err)
	}
	for _, p := range stale {
		if _, err := os.Lstat(p); !os.IsNotExist(err) {
			t.Errorf("%s is still there (lstat err = %v)", p, err)
		}
	}
	for _, p := range keepFiles {
		if b, err := os.ReadFile(p); err != nil || string(b) != "keep" {
			t.Errorf("%s was touched: %q, %v", p, b, err)
		}
	}
	if fi, err := os.Lstat(matchingDir); err != nil || !fi.IsDir() {
		t.Errorf("a directory with a matching name was removed: %v", err)
	}
	if fi, err := os.Lstat(link); err != nil || fi.Mode()&os.ModeSymlink == 0 {
		t.Errorf("a symlink with a matching name was removed: %v", err)
	}
	if fi, err := os.Lstat(markerLink); err != nil || fi.Mode()&os.ModeSymlink == 0 {
		t.Errorf("a symlink with the marker temp's name was removed: %v", err)
	}
	if b, err := os.ReadFile(tracked); err != nil || string(b) != "committed\n" {
		t.Errorf("a committed file with a temp-shaped name was removed: %q, %v", b, err)
	}
	// Nothing the repository tracks changed.
	if out := gitT(t, top, "status", "--porcelain", "--untracked-files=no"); out != "" {
		t.Errorf("the tree is dirty after the prune:\n%s", out)
	}
}

// A nested repository (a submodule's work tree, say) is another
// repository's: neither its .git nor its work tree is entered — the
// superproject's ls-files does not list a file committed there, so a
// temp-shaped one would otherwise read as untracked. Both forms of .git:
// a directory and a submodule's gitfile.
func TestPruneAtomicTemps_DoesNotEnterNestedRepositories(t *testing.T) {
	t.Parallel()
	for name, gitfile := range map[string]bool{"git dir": false, "gitfile": true} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			top, confDir := staleTempRepo(t)
			sub := filepath.Join(top, "vendor", "sub")
			if err := os.MkdirAll(sub, 0o755); err != nil {
				t.Fatal(err)
			}
			var keep []string
			if gitfile {
				writeKeep(t, filepath.Join(sub, ".git"))
			} else {
				if err := os.Mkdir(filepath.Join(sub, ".git"), 0o755); err != nil {
					t.Fatal(err)
				}
				keep = append(keep, filepath.Join(sub, ".git", "index.3.tmp"))
			}
			keep = append(keep, filepath.Join(sub, "f.yaml.1.tmp"))
			for _, p := range keep {
				writeKeep(t, p)
			}
			if err := newTestWriter(confDir, confDir).PruneAtomicTemps(); err != nil {
				t.Fatalf("PruneAtomicTemps: %v", err)
			}
			for _, p := range keep {
				if b, err := os.ReadFile(p); err != nil || string(b) != "keep" {
					t.Errorf("%s in a nested repository was touched: %q, %v", p, b, err)
				}
			}
		})
	}
}

// Without a repository git cannot say what it tracks: nothing is removed,
// and the failure is reported for the startup log.
// Not parallel: t.Setenv.
func TestPruneAtomicTemps_NoRepositoryRemovesNothing(t *testing.T) {
	dir := t.TempDir()
	p := leaveTemp(t, filepath.Join(dir, "tn-stale.yaml"))
	t.Setenv("GIT_CEILING_DIRECTORIES", filepath.Dir(dir))
	if err := newTestWriter(dir, dir).PruneAtomicTemps(); err == nil {
		t.Error("PruneAtomicTemps outside a repository returned nil, want the failure to locate it")
	}
	if _, err := os.Stat(p); err != nil {
		t.Errorf("a temp outside any repository was removed: %v", err)
	}
}

// When git cannot say which candidates it tracks, none of them is removed:
// a committed look-alike must never be deleted on a guess.
func TestPruneAtomicTemps_TrackedQueryFailsRemovesNothing(t *testing.T) {
	t.Parallel()
	_, confDir := staleTempRepo(t)
	p := leaveTemp(t, filepath.Join(confDir, "team-a", "tn-stale.yaml"))
	realGit, err := exec.LookPath("git")
	if err != nil {
		t.Skip(err)
	}
	wrapper := filepath.Join(t.TempDir(), "git")
	script := "#!/bin/sh\nfor a in \"$@\"; do [ \"$a\" = ls-files ] && exit 1; done\nexec " + realGit + " \"$@\"\n"
	if err := testutil.WriteExecutable(wrapper, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	w := newTestWriter(confDir, confDir)
	w.gitBinary = wrapper
	if err := w.PruneAtomicTemps(); err == nil {
		t.Error("PruneAtomicTemps returned nil although ls-files failed")
	}
	if _, err := os.Stat(p); err != nil {
		t.Errorf("a temp was removed although git could not say what it tracks: %v", err)
	}
}
