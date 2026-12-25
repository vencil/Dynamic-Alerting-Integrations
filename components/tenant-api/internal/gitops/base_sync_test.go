package gitops

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// baseSyncFixture is a remote, the clone tenant-api serves from, and another
// clone whose pushes stand for merges on the forge.
type baseSyncFixture struct {
	remote, dir, author string
	w                   *Writer
}

func newBaseSyncFixture(t *testing.T) *baseSyncFixture {
	t.Helper()
	f := &baseSyncFixture{remote: initBareRemoteOnMain(t), dir: t.TempDir(), author: t.TempDir()}
	gitClone(t, f.remote, f.author)
	gitRun(t, f.author, "config", "user.email", "a@a.com")
	gitRun(t, f.author, "config", "user.name", "A")
	writeFileInDir(t, f.author, "db-a.yaml", validTenantYAML)
	f.merge(t)
	gitClone(t, f.remote, f.dir)
	gitRun(t, f.dir, "config", "user.email", "t@t.com")
	gitRun(t, f.dir, "config", "user.name", "T")
	f.w = newTestWriter(f.dir, f.dir)
	f.sync(t)
	return f
}

// merge commits everything in author and pushes it to the remote's main.
func (f *baseSyncFixture) merge(t *testing.T, pushArgs ...string) string {
	t.Helper()
	gitRun(t, f.author, "add", "-A")
	gitRun(t, f.author, "commit", "-m", "merged on the forge")
	gitRun(t, f.author, append([]string{"push", "origin", "HEAD:main"}, pushArgs...)...)
	return gitOut(t, f.author, "rev-parse", "HEAD")
}

func (f *baseSyncFixture) sync(t *testing.T) {
	t.Helper()
	if err := f.w.SyncBase(); err != nil {
		t.Fatalf("SyncBase: %v", err)
	}
}

// atRemote asserts the serving tree is a clean checkout of want on main.
func (f *baseSyncFixture) atRemote(t *testing.T, want string) {
	t.Helper()
	if got := gitOut(t, f.dir, "rev-parse", "refs/heads/main"); got != want {
		t.Errorf("local base = %s, want %s", got, want)
	}
	if err := f.w.TreeOnBase(); err != nil {
		t.Errorf("TreeOnBase: %v", err)
	}
	if out := gitOut(t, f.dir, "status", "--porcelain"); out != "" {
		t.Errorf("serving tree not clean: %q", out)
	}
}

func (f *baseSyncFixture) read(t *testing.T, name string) string {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(f.dir, name))
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

const mergedTenantYAML = "tenants:\n  db-a:\n    _silent_mode: \"critical\"\n"

// #5106: a change merged on the forge is what the serving tree reads.
func TestSyncBase_ReadsWhatWasMerged(t *testing.T) {
	f := newBaseSyncFixture(t)
	before := f.w.BaseSynced()
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t)
	released := 0
	f.w.SetOnTreeRelease(func() { released++ })
	f.sync(t)
	if got := f.read(t, "db-a.yaml"); got != mergedTenantYAML {
		t.Errorf("db-a.yaml = %q, want the merged content", got)
	}
	f.atRemote(t, sha)
	if !f.w.BaseSynced().After(before) {
		t.Error("BaseSynced did not move")
	}
	if released != 1 {
		t.Errorf("onTreeRelease fired %d times, want 1: cached snapshots would keep the old tree", released)
	}
}

// A write does not wait for the timer: its own fetch brings the tree up too.
func TestPutPR_BringsTheServingTreeToTheRemoteBase(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t)
	if _, err := f.w.PutPR(context.Background(), PutRequest{TenantID: "db-b", Author: "b@example.com", Body: "tenants:\n  db-b:\n    _silent_mode: \"critical\"\n"}); err != nil {
		t.Fatalf("PutPR: %v", err)
	}
	if got := f.read(t, "db-a.yaml"); got != mergedTenantYAML {
		t.Errorf("db-a.yaml = %q, want the merged content", got)
	}
	f.atRemote(t, sha)
}

// Commits the remote never had are kept: the sync stops and says so, and a
// write goes on from the remote's base.
func TestSyncBase_KeepsLocalCommits(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.dir, "local.yaml", "tenants: {}\n")
	gitRun(t, f.dir, "add", "-A")
	gitRun(t, f.dir, "commit", "-m", "made here")
	local := gitOut(t, f.dir, "rev-parse", "HEAD")
	stamp := f.w.BaseSynced()
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t)

	for range 2 { // the first attempt's fetch must not make the second forget
		if err := f.w.SyncBase(); !errors.Is(err, ErrBaseHasLocalCommits) {
			t.Fatalf("SyncBase = %v, want ErrBaseHasLocalCommits", err)
		}
	}
	res, err := f.w.PutPR(context.Background(), PutRequest{TenantID: "db-b", Author: "b@example.com", Body: "tenants:\n  db-b:\n    _silent_mode: \"critical\"\n"})
	if err != nil {
		t.Fatalf("PutPR: %v", err)
	}
	if got := gitOut(t, f.remote, "rev-parse", res.BranchName+"~1"); got != sha {
		t.Errorf("branch cut from %s, want the remote base %s", got, sha)
	}
	if got := gitOut(t, f.dir, "rev-parse", "HEAD"); got != local {
		t.Errorf("local base moved to %s: the commit made here was dropped", got)
	}
	if f.w.BaseSynced() != stamp {
		t.Error("BaseSynced moved although the tree is not at the remote base")
	}
}

// A rewritten remote branch is followed: every local commit came from it.
func TestSyncBase_FollowsARewrittenRemote(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-c.yaml", "tenants:\n  db-c: {}\n")
	f.merge(t)
	f.sync(t)
	gitRun(t, f.author, "reset", "-q", "--hard", "HEAD~1")
	t.Run("to an older commit", func(t *testing.T) {
		gitRun(t, f.author, "push", "--force", "origin", "HEAD:main")
		f.sync(t)
		f.atRemote(t, gitOut(t, f.author, "rev-parse", "HEAD"))
	})
	t.Run("to another history", func(t *testing.T) {
		gitRun(t, f.author, "checkout", "-q", "--orphan", "again")
		writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
		f.atRemoteAfter(t, f.merge(t, "--force"))
	})
}

func (f *baseSyncFixture) atRemoteAfter(t *testing.T, sha string) {
	t.Helper()
	f.sync(t)
	f.atRemote(t, sha)
}

// Every kind of change git can make to a path arrives as git checks it out.
func TestSyncBase_EveryKindOfPathChange(t *testing.T) {
	f := newBaseSyncFixture(t)
	mk := func(name, content string) {
		t.Helper()
		p := filepath.Join(f.author, name)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	rm := func(name string) {
		t.Helper()
		if err := os.RemoveAll(filepath.Join(f.author, name)); err != nil {
			t.Fatal(err)
		}
	}
	mk("dir-to-file/x.yaml", "a: 1\n")
	mk("file-to-dir", "a: 1\n")
	mk("gone/x.yaml", "a: 1\n")
	mk("run.sh", "#!/bin/sh\n")
	mk("crlf.txt", "one\n")
	f.atRemoteAfter(t, f.merge(t))

	rm("dir-to-file")
	mk("dir-to-file", "a: 2\n")
	rm("file-to-dir")
	mk("file-to-dir/y.yaml", "a: 2\n")
	rm("gone")
	mk("new/deep/[z]\nname.yaml", "a: 2\n")
	mk("run.sh", "#!/bin/sh\necho\n")
	if err := os.Chmod(filepath.Join(f.author, "run.sh"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("db-a.yaml", filepath.Join(f.author, "link.yaml")); err != nil {
		t.Fatal(err)
	}
	f.atRemoteAfter(t, f.merge(t))
	if fi, err := os.Stat(filepath.Join(f.dir, "run.sh")); err != nil || fi.Mode()&0o100 == 0 {
		t.Errorf("run.sh: %v, %v; want it executable", fi, err)
	}
	if got, err := os.Readlink(filepath.Join(f.dir, "link.yaml")); err != nil || got != "db-a.yaml" {
		t.Errorf("link.yaml → %q, %v", got, err)
	}
	if _, err := os.Lstat(filepath.Join(f.dir, "gone")); !errors.Is(err, os.ErrNotExist) {
		t.Errorf("gone/ still there: %v", err)
	}

	// .gitattributes and the file it governs, in one change.
	mk(".gitattributes", "crlf.txt text eol=crlf\n")
	mk("crlf.txt", "one\ntwo\n")
	f.atRemoteAfter(t, f.merge(t))
	if got := f.read(t, "crlf.txt"); got != "one\r\ntwo\r\n" {
		t.Errorf("crlf.txt = %q, want the new attributes' line endings", got)
	}
	mk("crlf.txt", "three\n")
	f.atRemoteAfter(t, f.merge(t))
	if got := f.read(t, "crlf.txt"); got != "three\r\n" {
		t.Errorf("crlf.txt = %q, want CRLF from the swap too", got)
	}
	mk(".gitattributes", "crlf.txt text eol=lf\n")
	mk("crlf.txt", "four\n")
	f.atRemoteAfter(t, f.merge(t))
	if got := f.read(t, "crlf.txt"); got != "four\n" {
		t.Errorf("crlf.txt = %q, want the changed attributes' line endings", got)
	}
}

// A directory that used to be a symlink out of the repository: nothing is
// written through the link.
func TestSyncBase_WritesNothingThroughASymlinkedDirectory(t *testing.T) {
	f := newBaseSyncFixture(t)
	outside := t.TempDir()
	link := filepath.Join(f.author, "sub")
	if err := os.Symlink(outside, link); err != nil {
		t.Fatal(err)
	}
	f.atRemoteAfter(t, f.merge(t))
	if err := os.Remove(link); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(link, 0o755); err != nil {
		t.Fatal(err)
	}
	writeFileInDir(t, link, "x.yaml", "a: 1\n")
	f.atRemoteAfter(t, f.merge(t))
	if left, _ := os.ReadDir(outside); len(left) != 0 {
		t.Errorf("wrote outside the repository: %v", left)
	}
	if got := f.read(t, "sub/x.yaml"); got != "a: 1\n" {
		t.Errorf("sub/x.yaml = %q", got)
	}
}

// Readers take no lock: a file that changes is at every moment whole, old or
// new.
func TestSyncBase_ReadersNeverSeeAMissingOrPartialFile(t *testing.T) {
	f := newBaseSyncFixture(t)
	body := func(c string) string { return strings.Repeat(c, 1<<20) }
	writeFileInDir(t, f.author, "big.yaml", body("a"))
	f.merge(t)
	f.sync(t)

	stop, bad := make(chan struct{}), make(chan string, 1)
	go func() {
		defer close(bad)
		for {
			select {
			case <-stop:
				return
			default:
			}
			b, err := os.ReadFile(filepath.Join(f.dir, "big.yaml"))
			if err != nil {
				bad <- err.Error()
				return
			}
			if len(b) != 1<<20 || bytes.Count(b, b[:1]) != len(b) {
				bad <- "partial file"
				return
			}
		}
	}()
	for i := range 12 {
		writeFileInDir(t, f.author, "big.yaml", body(string(rune('b'+i))))
		if i%3 == 0 { // it decides how other files are written
			writeFileInDir(t, f.author, ".gitattributes", strings.Repeat("#\n", i)+"*.txt text\n")
		}
		f.merge(t)
		f.sync(t)
	}
	close(stop)
	if msg, ok := <-bad; ok {
		t.Errorf("a reader saw: %s", msg)
	}
}

// The poll itself needs no lock, and a sync does not queue behind a write.
func TestSyncBase_DoesNotWaitForAWrite(t *testing.T) {
	f := newBaseSyncFixture(t)
	stamp := f.w.BaseSynced()
	f.w.lockTree()
	f.sync(t)
	if !f.w.BaseSynced().After(stamp) {
		t.Error("nothing new on the remote, but the poll did not count as synced")
	}
	stamp = f.w.BaseSynced()
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t)
	f.sync(t)
	f.w.unlockTree()
	if f.w.BaseSynced() != stamp {
		t.Error("counted as synced although the tree could not be moved")
	}
	f.atRemoteAfter(t, sha)
}

// An unreachable remote is a failure, not a success with nothing new; the
// tree a killed process left is put right all the same.
func TestSyncBase_UnreachableRemote(t *testing.T) {
	f := newBaseSyncFixture(t)
	sha := gitOut(t, f.dir, "rev-parse", "HEAD")
	gitRun(t, f.dir, "remote", "set-url", "origin", filepath.Join(t.TempDir(), "none"))
	writeFileInDir(t, f.dir, "db-a.yaml", "half written")
	w := newTestWriter(f.dir, f.dir)
	if err := w.SyncBase(); err == nil {
		t.Fatal("SyncBase succeeded without a remote")
	}
	if !w.BaseSynced().IsZero() {
		t.Error("BaseSynced is set without a sync")
	}
	f.w = w
	f.atRemote(t, sha)
	if err := w.SyncBase(); err == nil {
		t.Error("the second SyncBase succeeded without a remote")
	}
}

// The remote is rewritten while this process is down, or by a version that
// fetched without following: what the local base has still came from there.
func TestSyncBase_FollowsARewriteItDidNotSee(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-c.yaml", "tenants:\n  db-c: {}\n")
	f.merge(t)
	f.sync(t)
	gitRun(t, f.author, "reset", "-q", "--hard", "HEAD~1")
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t, "--force")
	gitRun(t, f.dir, "fetch", "-q", "--prune", "origin", "main")
	f.w = newTestWriter(f.dir, f.dir)
	f.atRemoteAfter(t, sha)
}

// A write never falls back to another base branch's commit.
func TestPutPR_FallsBackToItsOwnBaseBranch(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	gitRun(t, f.author, "commit", "-am", "prod")
	gitRun(t, f.author, "push", "origin", "HEAD:prod")
	gitRun(t, f.dir, "fetch", "-q", "origin")
	f.sync(t) // main
	gitRun(t, f.dir, "remote", "set-url", "--push", "origin", f.remote)
	gitRun(t, f.dir, "remote", "set-url", "origin", filepath.Join(t.TempDir(), "none"))
	// Commits made here must not ride along either.
	gitRun(t, f.dir, "checkout", "-q", "prod")
	writeFileInDir(t, f.dir, "local.yaml", "tenants: {}\n")
	gitRun(t, f.dir, "add", "-A")
	gitRun(t, f.dir, "commit", "-m", "made here")
	f.w.SetBaseBranch("prod")
	res, err := f.w.PutPR(context.Background(), PutRequest{TenantID: "db-b", Author: "b@example.com", Body: "tenants:\n  db-b:\n    _silent_mode: \"critical\"\n"})
	if err != nil {
		t.Fatalf("PutPR: %v", err)
	}
	if got, want := gitOut(t, f.remote, "rev-parse", res.BranchName+"~1"), gitOut(t, f.remote, "rev-parse", "prod"); got != want {
		t.Errorf("cut from %s, want the remote's prod %s", got, want)
	}
}

// A file git may not replace stops the sync, not the writes: the tree goes
// back to the commit it was at.
func TestSyncBase_ATreeThatCannotMoveStaysWritable(t *testing.T) {
	f := newBaseSyncFixture(t)
	docs := filepath.Join(f.author, "docs")
	if err := os.Mkdir(docs, 0o755); err != nil {
		t.Fatal(err)
	}
	writeFileInDir(t, docs, "readme.md", "old\n")
	f.atRemoteAfter(t, f.merge(t))
	before := gitOut(t, f.dir, "rev-parse", "HEAD")
	freezeDir(t, filepath.Join(f.dir, "docs"))
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	writeFileInDir(t, docs, "readme.md", "new\n")
	f.merge(t)
	if err := f.w.SyncBase(); err == nil {
		t.Fatal("SyncBase succeeded: nothing blocked it, this test proves nothing")
	}
	if got := gitOut(t, f.dir, "rev-parse", "HEAD"); got != before {
		t.Errorf("HEAD = %s, want it back at %s", got, before)
	}
	if got := f.read(t, "db-a.yaml"); got == mergedTenantYAML {
		t.Error("the tree was left half way")
	}
	for i := range 2 {
		id := []string{"db-x", "db-y"}[i]
		if _, err := f.w.PutPR(context.Background(), PutRequest{TenantID: id, Author: "b@example.com", Body: "tenants:\n  " + id + ":\n    _silent_mode: \"critical\"\n"}); err != nil {
			t.Errorf("write %d: %v", i, err)
		}
	}
}

// The renames alone leave every changed file as the new commit has it, also
// when that commit changes or drops the .gitattributes they are written
// under: what they get wrong, git reset unlinks and writes again, and a read
// in between finds no file.
func TestSwapIn_LeavesNothingToTheReset(t *testing.T) {
	f := newBaseSyncFixture(t)
	step := func(attrs, body string) string {
		t.Helper()
		if attrs == "" {
			_ = os.Remove(filepath.Join(f.author, ".gitattributes"))
		} else {
			writeFileInDir(t, f.author, ".gitattributes", attrs)
		}
		writeFileInDir(t, f.author, "n.txt", body)
		return f.merge(t)
	}
	for i, c := range [][2]string{
		{"*.txt text eol=crlf\n", "one\n"},
		{"*.txt text eol=lf\n", "two\n"},
		{"*.txt -text\n", "three\r\n"},
		{"*.txt text\n", "four\n"},
		{"", "five\r\n"}, // the old attributes would turn this into LF
	} {
		from := gitOut(t, f.dir, "rev-parse", "HEAD")
		to := step(c[0], c[1])
		gitRun(t, f.dir, "fetch", "-q", "origin")
		loc, err := f.w.repo()
		if err != nil {
			t.Fatal(err)
		}
		changed, err := f.w.stageChanged(loc, from, to)
		if err != nil {
			t.Fatal(err)
		}
		swapped := changed.swapIn(loc.top)
		changed.drop()
		gitRun(t, f.dir, append([]string{"update-index", "--add", "--remove", "--replace", "--"}, swapped...)...)
		if out := gitOut(t, f.dir, "diff-index", "--name-status", to, "--", "n.txt"); out != "" {
			t.Errorf("step %d: left to the reset: %q", i, out)
		}
		f.sync(t)
	}
}

// A driver that appears with the reset, not with a rename (a file became the
// directory an include reads from), is refused as well.
func TestSyncBase_ChecksTheFinishedTreeForDrivers(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "conf", "x\n")
	f.atRemoteAfter(t, f.merge(t))
	gitRun(t, f.dir, "config", "include.path", "../conf/git.inc")
	if err := os.Remove(filepath.Join(f.author, "conf")); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(f.author, "conf"), 0o755); err != nil {
		t.Fatal(err)
	}
	writeFileInDir(t, filepath.Join(f.author, "conf"), "git.inc", "[filter \"x\"]\n\tclean = cat\n")
	f.merge(t)
	if err := f.w.SyncBase(); !errors.Is(err, ErrGitDriverConfigured) {
		t.Errorf("SyncBase = %v, want ErrGitDriverConfigured", err)
	}
}

// freezeDir makes dir's entries irreplaceable until the test ends: by mode,
// or, for root, who ignores modes, by the immutable attribute.
func freezeDir(t *testing.T, dir string) {
	t.Helper()
	if os.Geteuid() != 0 {
		if err := os.Chmod(dir, 0o555); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = os.Chmod(dir, 0o755) })
		return
	}
	if out, err := exec.Command("chattr", "+i", dir).CombinedOutput(); err != nil {
		t.Skipf("running as root, and chattr +i does not work here: %v %s", err, out)
	}
	t.Cleanup(func() { _ = exec.Command("chattr", "-i", dir).Run() })
}

// A lock a killed git left does not stop a new process for good.
func TestClearStaleGitLocks_LetsTheNextProcessSync(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t)
	for _, lock := range []string{"index.lock", "HEAD.lock", "refs/heads/main.lock"} {
		writeFileInDir(t, filepath.Join(f.dir, ".git"), lock, "")
	}
	f.w = newTestWriter(f.dir, f.dir)
	f.w.ClearStaleGitLocks()
	f.atRemoteAfter(t, sha)
}

func TestWatchBase_Syncs(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	sha := f.merge(t)
	stop, done := make(chan struct{}), make(chan struct{})
	polls := 0
	go func() {
		defer close(done)
		f.w.watchBase(0, stop, func(_, _ time.Duration, err error) (time.Duration, time.Duration) {
			if err != nil {
				t.Errorf("poll %d: %v", polls, err)
			}
			if polls++; polls == 3 {
				close(stop)
				return 0, time.Hour
			}
			return 0, time.Millisecond
		})
	}()
	<-done
	f.atRemote(t, sha)
}

// A process killed after the branch moved and before the files did: the next
// one finishes, although the remote and the local branch already agree.
func TestSyncBase_FinishesAnInterruptedMove(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	writeFileInDir(t, f.author, "db-n.yaml", "tenants:\n  db-n: {}\n")
	sha := f.merge(t)
	gitRun(t, f.dir, "fetch", "-q", "origin", "main")
	gitRun(t, f.dir, "update-ref", "refs/heads/main", sha)
	f.w = newTestWriter(f.dir, f.dir)
	f.atRemoteAfter(t, sha)
	if got := f.read(t, "db-a.yaml"); got != mergedTenantYAML {
		t.Errorf("db-a.yaml = %q", got)
	}
}

// #3175: the config git runs under can come from the tree (an include). A
// merged driver refuses, and keeps refusing, before git runs on a file.
func TestSyncBase_RefusesADriverTheNewTreeBrings(t *testing.T) {
	f := newBaseSyncFixture(t)
	gitRun(t, f.dir, "config", "include.path", "../extra.gitconfig")
	marker := filepath.Join(t.TempDir(), "ran")
	// The attribute first and on its own: it names a driver nothing defines.
	writeFileInDir(t, f.author, ".gitattributes", "*.yaml filter=x\n")
	f.atRemoteAfter(t, f.merge(t))
	writeFileInDir(t, f.author, "extra.gitconfig", "[filter \"x\"]\n\tsmudge = touch "+marker+"; cat\n\tclean = touch "+marker+"; cat\n")
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	f.merge(t)
	for range 2 {
		if err := f.w.SyncBase(); !errors.Is(err, ErrGitDriverConfigured) {
			t.Fatalf("SyncBase = %v, want ErrGitDriverConfigured", err)
		}
	}
	if _, err := os.Stat(marker); err == nil {
		t.Error("the merged filter ran")
	}
}

// The base setting changed to a branch made after the clone.
func TestSyncBase_ABaseTheCloneDoesNotHave(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	gitRun(t, f.author, "commit", "-am", "prod")
	gitRun(t, f.author, "push", "origin", "HEAD:prod")
	f.w = newTestWriter(f.dir, f.dir)
	f.w.SetBaseBranch("prod")
	f.sync(t)
	if err := f.w.TreeOnBase(); err != nil {
		t.Error(err)
	}
	if got := f.read(t, "db-a.yaml"); got != mergedTenantYAML {
		t.Errorf("db-a.yaml = %q, want prod's", got)
	}
}

func TestSyncBase_NoOrigin(t *testing.T) {
	dir := initRepoOnMain(t)
	if err := newTestWriter(dir, dir).SyncBase(); !errors.Is(err, errNoOriginRemote) {
		t.Errorf("SyncBase = %v, want errNoOriginRemote", err)
	}
}

func TestNextBaseSync(t *testing.T) {
	t.Parallel()
	boom := errors.New("x")
	for _, tc := range []struct {
		interval, wait         time.Duration
		err                    error
		wantInterval, wantWait time.Duration
	}{
		{time.Second, 0, nil, 30 * time.Second, 30 * time.Second},
		{30 * time.Second, 30 * time.Second, boom, 30 * time.Second, time.Minute},
		{30 * time.Second, 4 * time.Minute, boom, 30 * time.Second, 5 * time.Minute},
		{30 * time.Second, 5 * time.Minute, nil, 30 * time.Second, 30 * time.Second},
		{10 * time.Minute, 10 * time.Minute, boom, 10 * time.Minute, 10 * time.Minute},
	} {
		i, w := nextBaseSync(tc.interval, tc.wait, tc.err)
		if i != tc.wantInterval || w != tc.wantWait {
			t.Errorf("nextBaseSync(%v, %v, %v) = %v, %v; want %v, %v", tc.interval, tc.wait, tc.err, i, w, tc.wantInterval, tc.wantWait)
		}
	}
}

// A clone's reflog does not name the commit it started at.
func TestSyncBase_FollowsARewriteRightAfterTheClone(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	gitRun(t, f.author, "commit", "-qam", "x", "--amend")
	gitRun(t, f.author, "push", "-q", "--force", "origin", "HEAD:main")
	f.atRemoteAfter(t, gitOut(t, f.author, "rev-parse", "HEAD"))
}

// A sync that fails before or after the files are in place leaves the commit
// it started from, with no file of the other one.
func TestSyncBase_AFailedSyncLeavesTheOldTree(t *testing.T) {
	for name, prepare := range map[string]func(t *testing.T, f *baseSyncFixture){
		// Nothing can be written beside the tree (a full disk).
		"staging": func(t *testing.T, f *baseSyncFixture) {
			loc, err := f.w.repo()
			if err != nil {
				t.Fatal(err)
			}
			scratch := filepath.Join(loc.commonDir, baseSyncSubdir)
			if err := os.MkdirAll(filepath.Join(scratch, "x"), 0o755); err != nil {
				t.Fatal(err)
			}
			writeFileInDir(t, filepath.Join(scratch, "x"), "y", "")
			freezeDir(t, filepath.Join(scratch, "x"))
		},
		// git does not take the new file into the index.
		"index": func(t *testing.T, f *baseSyncFixture) {
			gitRun(t, f.dir, "config", "core.safecrlf", "true")
			writeFileInDir(t, f.author, "n.txt", "crlf\r\n")
			gitRun(t, f.author, "add", "-A")
			writeFileInDir(t, f.author, ".gitattributes", "*.txt text\n")
			gitRun(t, f.author, "add", ".gitattributes")
			gitRun(t, f.author, "commit", "-qm", "crlf blob")
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newBaseSyncFixture(t)
			before := gitOut(t, f.dir, "rev-parse", "HEAD")
			prepare(t, f)
			writeFileInDir(t, f.author, "db-new.yaml", "tenants:\n  db-new: {}\n")
			gitRun(t, f.author, "add", "db-new.yaml")
			gitRun(t, f.author, "commit", "-qm", "new tenant")
			gitRun(t, f.author, "push", "-q", "origin", "HEAD:main")
			if err := f.w.SyncBase(); err == nil {
				t.Fatal("SyncBase succeeded: nothing stopped it, this test proves nothing")
			}
			f.atRemote(t, before)
			if f.w.baseUnsettled.Load() {
				t.Error("baseUnsettled is set on a tree that is where it was")
			}
		})
	}
}

// The base setting names a branch the clone's refspec does not cover.
func TestSyncBase_ASingleBranchCloneChangesItsBase(t *testing.T) {
	f := newBaseSyncFixture(t)
	gitRun(t, f.author, "push", "-q", "origin", "HEAD:prod")
	dir := filepath.Join(t.TempDir(), "c")
	gitRun(t, f.author, "clone", "-q", "--single-branch", "-b", "main", f.remote, dir)
	w := newTestWriter(dir, dir)
	w.SetBaseBranch("prod")
	if err := w.SyncBase(); err != nil {
		t.Fatal(err)
	}
	if err := w.TreeOnBase(); err != nil {
		t.Error(err)
	}
}

// A tree moved to another branch by hand is brought back, not reported synced.
func TestSyncBase_BringsTheTreeBackToTheBaseBranch(t *testing.T) {
	f := newBaseSyncFixture(t)
	gitRun(t, f.dir, "checkout", "-q", "-b", "other")
	f.atRemoteAfter(t, gitOut(t, f.remote, "rev-parse", "main"))
}

// gitDir is a subdirectory or a linked worktree.
func TestClearStaleGitLocks_FindsTheLocksOutsideGitDir(t *testing.T) {
	dir := initRepoOnMain(t)
	sub := filepath.Join(dir, "conf")
	if err := os.Mkdir(sub, 0o755); err != nil {
		t.Fatal(err)
	}
	linked := filepath.Join(t.TempDir(), "wt")
	gitRun(t, dir, "worktree", "add", "-q", "-b", "wt", linked)
	for _, c := range []struct{ gitDir, lock string }{
		{sub, filepath.Join(dir, ".git", "index.lock")},
		{linked, filepath.Join(dir, ".git", "worktrees", "wt", "index.lock")},
		{linked, filepath.Join(dir, ".git", "refs", "heads", "main.lock")},
	} {
		writeFileInDir(t, filepath.Dir(c.lock), filepath.Base(c.lock), "")
		newTestWriter(c.gitDir, c.gitDir).ClearStaleGitLocks()
		if _, err := os.Stat(c.lock); !errors.Is(err, os.ErrNotExist) {
			t.Errorf("%s still there for gitDir %s", c.lock, c.gitDir)
		}
	}
}
