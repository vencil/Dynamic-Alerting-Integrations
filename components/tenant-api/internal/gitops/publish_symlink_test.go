package gitops

import (
	"os"
	"path/filepath"
	"testing"
)

// A path the commit holds as a symlink (mode 120000) is written into the
// serving worktree as a symlink to the committed target, as `git checkout`
// makes it — not as a regular file holding the target's name — and a later
// commit that holds it as a regular file turns it back into one. Either
// way the serving tree is clean against the commit.
func TestSyncServingPaths_FollowsTheCommittedEntryType(t *testing.T) {
	const rel = "conf.d/tn-a.yaml"
	repo := seedTreeRepo(t, map[string]string{
		"conf.d/shared.yaml": "tenants: {}\n",
		rel:                  "tenants: {}\n",
	})
	w := newTestWriter(filepath.Join(repo, "conf.d"), repo)
	serving := filepath.Join(repo, filepath.FromSlash(rel))

	// Commit the path as a symlink, then put the worktree back to the old
	// regular file: the worktree is behind the commit, as after a crash
	// between the ref update and the file sync.
	if err := os.Remove(serving); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("shared.yaml", serving); err != nil {
		t.Fatal(err)
	}
	gitRun(t, repo, "add", "--", rel)
	gitRun(t, repo, "commit", "-q", "-m", "tn-a becomes a symlink")
	if mode := gitOut(t, repo, "ls-tree", "--format=%(objectmode)", "HEAD", "--", rel); mode != gitSymlinkMode {
		t.Fatalf("fixture: %s is committed with mode %q, want %s", rel, mode, gitSymlinkMode)
	}
	symlinkCommit := gitOut(t, repo, "rev-parse", "HEAD")
	if err := os.Remove(serving); err != nil {
		t.Fatal(err)
	}
	writeRel(t, repo, rel, "tenants: {}\n")

	if err := w.syncServingPaths(symlinkCommit, []string{rel}); err != nil {
		t.Fatalf("syncServingPaths: %v", err)
	}
	fi, err := os.Lstat(serving)
	if err != nil {
		t.Fatal(err)
	}
	if fi.Mode()&os.ModeSymlink == 0 {
		t.Fatalf("%s is %v after the sync, want a symlink", rel, fi.Mode())
	}
	if target, err := os.Readlink(serving); err != nil || target != "shared.yaml" {
		t.Errorf("the symlink points at %q (%v), want the committed target %q", target, err, "shared.yaml")
	}
	if out := gitOut(t, repo, "status", "--porcelain", "--untracked-files=all"); out != "" {
		t.Errorf("the serving tree differs from the commit after the sync:\n%s", out)
	}

	// And back: a commit holding a regular file replaces the symlink.
	if err := os.Remove(serving); err != nil {
		t.Fatal(err)
	}
	writeRel(t, repo, rel, "tenants:\n  tn-a: {}\n")
	gitRun(t, repo, "add", "--", rel)
	gitRun(t, repo, "commit", "-q", "-m", "tn-a is a file again")
	regularCommit := gitOut(t, repo, "rev-parse", "HEAD")
	if err := os.Remove(serving); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("shared.yaml", serving); err != nil {
		t.Fatal(err)
	}

	if err := w.syncServingPaths(regularCommit, []string{rel}); err != nil {
		t.Fatalf("syncServingPaths: %v", err)
	}
	if fi, err := os.Lstat(serving); err != nil || !fi.Mode().IsRegular() {
		t.Fatalf("%s after the second sync: %v, %v; want a regular file", rel, fi, err)
	}
	if got := readRel(t, repo, rel); got != "tenants:\n  tn-a: {}\n" {
		t.Errorf("%s = %q, want the committed bytes", rel, got)
	}
	if got := readRel(t, repo, "conf.d/shared.yaml"); got != "tenants: {}\n" {
		t.Errorf("the old symlink's target was written through: %q", got)
	}
	if out := gitOut(t, repo, "status", "--porcelain", "--untracked-files=all"); out != "" {
		t.Errorf("the serving tree differs from the commit after the second sync:\n%s", out)
	}
}

// A temp symlink writeSymlinkAtomic left behind (the process killed before
// the rename) is removed at startup like a temp file; the file it points
// at is not touched.
func TestPruneAtomicTemps_RemovesLeftoverSymlinkTemps(t *testing.T) {
	t.Parallel()
	repo := seedTreeRepo(t, map[string]string{"conf.d/shared.yaml": "tenants: {}\n"})
	confDir := filepath.Join(repo, "conf.d")
	w := newTestWriter(confDir, repo)
	target := filepath.Join(confDir, "shared.yaml")
	stale, err := createSymlinkTemp(filepath.Join(confDir, "tn-a.yaml"), "shared.yaml")
	if err != nil {
		t.Fatal(err)
	}
	if !symlinkTempName.MatchString(filepath.Base(stale)) || atomicTempName.MatchString(filepath.Base(stale)) {
		t.Fatalf("fixture: %s is not named as only a symlink temp", stale)
	}

	if err := w.PruneAtomicTemps(); err != nil {
		t.Fatalf("PruneAtomicTemps: %v", err)
	}
	if _, err := os.Lstat(stale); !os.IsNotExist(err) {
		t.Errorf("%s is still there (lstat err = %v)", stale, err)
	}
	if b, err := os.ReadFile(target); err != nil || string(b) != "tenants: {}\n" {
		t.Errorf("the symlink's target was touched: %q, %v", b, err)
	}
}

// lsTreeEntry reads mode and object id off the one line ls-tree -z prints;
// anything but a blob entry (a submodule's commit, a tree) is not one it
// can write.
func TestLsTreeEntry(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		in        string
		mode, oid string
		ok        bool
	}{
		{"120000 blob 0123abcd\tconf.d/tn-a.yaml\x00", "120000", "0123abcd", true},
		{"100644 blob 89ef\tconf.d/a b.yaml\x00", "100644", "89ef", true},
		{"160000 commit 0123abcd\tsub\x00", "", "", false},
		{"040000 tree 0123abcd\tdir\x00", "", "", false},
		{"garbage", "", "", false},
	} {
		mode, oid, ok := lsTreeEntry([]byte(tc.in))
		if mode != tc.mode || oid != tc.oid || ok != tc.ok {
			t.Errorf("lsTreeEntry(%q) = (%q, %q, %v), want (%q, %q, %v)", tc.in, mode, oid, ok, tc.mode, tc.oid, tc.ok)
		}
	}
}
