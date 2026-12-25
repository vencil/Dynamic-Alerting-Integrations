package gitops

// PR mode reads the config repo through the serving tree: the base branch
// checked out at gitDir. This file keeps that branch at the remote's
// (ADR-301 §讀取跟著遠端 base): at startup, on a timer (WatchBase), and in every
// PR-mode write right after its fetch (resolveFreshBaseRef). Without it the
// tree stood still from pod start to pod restart, so a GET after a merge
// answered the old value, and a whole-file PUT built on that answer opened a
// PR that undid the merged change (#5106).
//
// Direct mode never comes here: its serving branch holds commits the remote
// does not have, and it pushes none.
//
// Whether a local commit came from the remote is asked of
// refs/remotes/origin/<base> and its reflog: only a fetch, a clone or a push
// moves that ref, so its reflog names everything the remote's base has been
// seen at (fromRemote).

import (
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"os"
	"path"
	"path/filepath"
	"strings"
	"time"
)

// baseSyncSubdir is advanceBase's scratch directory under the common git
// dir: the changed files as git checks them out, before they are renamed
// into the serving tree. Used under w.mu only, emptied before and after.
const baseSyncSubdir = "tenant-api-base-sync"

const (
	// minBaseSyncInterval is the shortest poll of the remote WatchBase makes;
	// anything shorter is taken as defaultBaseSyncInterval, as the PR
	// tracker's poll of the forge is (platform.NewPollingTracker).
	minBaseSyncInterval     = 10 * time.Second
	defaultBaseSyncInterval = 30 * time.Second
	// maxBaseSyncBackoff bounds the wait after repeated failures.
	maxBaseSyncBackoff = 5 * time.Minute
)

// ErrBaseHasLocalCommits marks the refusal to move a local base branch that
// holds commits the remote never had: following the remote would drop them.
// Nothing in PR mode makes such a commit, so they come from somewhere else (a
// volume that ran in direct mode, an operator's shell) and only an operator
// can say what to do with them. Reads stay at the local branch until then;
// writes go on, cut from the remote's base.
var ErrBaseHasLocalCommits = errors.New("the local base branch holds commits the remote does not have")

// errNoOriginRemote: there is no remote to follow.
var errNoOriginRemote = errors.New("the config repository has no origin remote")

// WatchBase keeps the serving tree's base branch at the remote's until
// stopCh is closed (SyncBase every interval; after a failure the wait
// doubles, up to maxBaseSyncBackoff). The first sync is startup's own, so it
// waits one interval before it asks again. PR mode only.
func (w *Writer) WatchBase(interval time.Duration, stopCh <-chan struct{}) {
	w.watchBase(interval, stopCh, nextBaseSync)
}

func (w *Writer) watchBase(interval time.Duration, stopCh <-chan struct{},
	next func(interval, wait time.Duration, err error) (time.Duration, time.Duration)) {
	interval, wait := next(interval, 0, nil)
	for {
		timer := time.NewTimer(wait)
		select {
		case <-stopCh:
			timer.Stop()
			return
		case <-timer.C:
		}
		err := w.SyncBase()
		if interval, wait = next(interval, wait, err); err != nil {
			slog.Error("gitops: the serving tree was not brought up to the remote base — reads may answer old content",
				"base", w.base(), "error", err, "retry_in", wait.String())
		}
	}
}

// nextBaseSync is the interval WatchBase polls at and the wait before its
// next poll, after one that waited for wait and answered err.
func nextBaseSync(interval, wait time.Duration, err error) (time.Duration, time.Duration) {
	if interval < minBaseSyncInterval {
		interval = defaultBaseSyncInterval
	}
	if err == nil {
		return interval, interval
	}
	return interval, min(wait*2, max(interval, maxBaseSyncBackoff))
}

// SyncBase brings the serving tree's base branch to the remote's, if it is
// not there already. The remote is asked with `git ls-remote`, outside the
// writer lock, so a tick that finds nothing new holds up no write; only a
// change (or a tree an earlier attempt left unfinished) takes the lock, after the
// objects have been fetched without it (prefetchBase). A write holding it is
// not waited for: it does the same itself.
//
// A failure leaves the tree on the base branch at some commit the remote
// had, or — baseUnsettled — to be settled by the next call or write.
func (w *Writer) SyncBase() error {
	if !w.hasOriginRemote() {
		return errNoOriginRemote
	}
	base := w.base()
	remote, askErr := w.lsRemoteBase(base)
	unsettled := w.baseUnsettled.Load()
	if !unsettled {
		if askErr != nil {
			return askErr
		}
		if local, err := w.refSHA("refs/heads/" + base); err == nil && local == remote {
			// A tree someone moved to another branch by hand is not at the base.
			head, err := w.git(readAt(w.gitDir), "symbolic-ref", "--short", "-q", "HEAD")
			if err == nil && strings.TrimSpace(string(head)) == base {
				w.noteBaseSynced()
				return nil
			}
		}
	}
	if askErr == nil {
		askErr = w.prefetchBase(base)
	}
	locked, err := w.tryLockTreeRecovered()
	if !locked || err != nil {
		return err
	}
	defer w.unlockTree()
	if err := w.createMissingBase(base); err != nil {
		return err
	}
	if err := w.anchorOnBase(base); err != nil {
		return err
	}
	if askErr != nil {
		return askErr
	}
	sha, err := w.fetchRemoteBase(base)
	if err != nil {
		return err
	}
	return w.advanceBase(base, sha)
}

// BaseSynced reports when the serving tree's base branch was last known to
// be at the remote's: the zero time before the first success.
func (w *Writer) BaseSynced() time.Time {
	ns := w.baseSyncedAt.Load()
	if ns == 0 {
		return time.Time{}
	}
	return time.Unix(0, ns)
}

func (w *Writer) noteBaseSynced() { w.baseSyncedAt.Store(time.Now().UnixNano()) }

// anchorOnBase puts the serving tree on a clean base (checkoutBaseClean) and
// records that it is: PR mode's invariant between writes. Caller holds w.mu.
func (w *Writer) anchorOnBase(base string) error {
	if err := w.checkoutBaseClean(base); err != nil {
		return err
	}
	w.prBranchSettled = true
	w.baseUnsettled.Store(false)
	return nil
}

// createMissingBase makes the local base branch for a repository that has none
// (the setting was changed after the clone), fetching it when the clone does
// not have it either: checkoutBaseClean's checkout makes one by itself only
// where the clone's refspec covers the branch. Caller holds w.mu.
func (w *Writer) createMissingBase(base string) error {
	branch := "refs/heads/" + base
	if _, err := w.refSHA(branch); err == nil {
		return nil
	}
	sha, err := w.refSHA(trackingRef(base))
	if err != nil {
		if sha, err = w.fetchRemoteBase(base); err != nil {
			return err
		}
	}
	_, err = w.git(writeAt(w.gitDir), "update-ref", "-m", "tenant-api: base branch", branch, sha, "")
	return err
}

// trackingRef is the remote base as last fetched.
func trackingRef(base string) string { return "refs/remotes/origin/" + base }

// prefetchBase brings the remote base's objects here without moving any ref,
// so it runs outside w.mu and may take the ordinary git timeout: the fetch
// under the lock then has only the ref left to move, whatever the distance
// (fetchTimeout is a few seconds, and a killed fetch keeps no progress).
// It touches no lock file of a concurrent write, hence readOnly.
func (w *Writer) prefetchBase(base string) error {
	_, err := w.git(gitOpts{dir: w.gitDir, readOnly: true},
		"fetch", "--quiet", "--no-tags", "--refmap=", "--no-write-fetch-head", "--no-auto-maintenance",
		"origin", "refs/heads/"+base)
	return err
}

// lsRemoteBase asks origin for its base branch's commit. It changes nothing
// in the repository, so it runs outside w.mu.
func (w *Writer) lsRemoteBase(base string) (string, error) {
	ref := "refs/heads/" + base
	out, err := w.git(gitOpts{dir: w.gitDir, readOnly: true, out: outStdout, timeout: w.fetchTimeout},
		"ls-remote", "origin", ref)
	if err != nil {
		return "", err
	}
	for _, line := range strings.Split(string(out), "\n") {
		if sha, name, ok := strings.Cut(line, "\t"); ok && name == ref {
			return sha, nil
		}
	}
	return "", fmt.Errorf("origin has no branch %q", base)
}

// refSHA is the commit ref names.
func (w *Writer) refSHA(ref string) (string, error) {
	out, err := w.git(readAt(w.gitDir), "rev-parse", "--verify", "--quiet", ref+"^{commit}")
	return strings.TrimSpace(string(out)), err
}

// advanceBase moves the local base branch, and the serving tree with it, to
// target: the remote base as just fetched. The caller holds w.mu and has the
// tree on a clean base (anchorOnBase).
//
// A branch the remote rewrote (target does not descend from the local one)
// is followed, with a warning naming the old commit; one holding commits the
// remote never had is not (ErrBaseHasLocalCommits).
//
// When the tree cannot be brought to target (a file git may not replace), it
// goes back to where it was: left half way, checkoutBaseClean would fail the
// same way in every later write. A git driver in the new tree (#3175) is the
// exception: git must not touch files under it, and every write refuses
// itself by it anyway.
func (w *Writer) advanceBase(base, target string) error {
	branch := "refs/heads/" + base
	local, err := w.refSHA(branch)
	if err != nil {
		return fmt.Errorf("read the local base %q: %w", base, err)
	}
	if local == target {
		w.noteBaseSynced()
		return nil
	}
	if err := w.mayFollow(base, local, target); err != nil {
		return err
	}
	// From here on the branch and the tree can disagree. A process killed in
	// between starts with baseUnsettled set (NewWriter).
	w.baseUnsettled.Store(true)
	if err := w.moveTree(branch, local, target, false); err != nil {
		if now, rerr := w.refSHA(branch); rerr == nil && now == local {
			w.baseUnsettled.Store(false) // nothing moved
			return err
		}
		if errors.Is(err, ErrGitDriverConfigured) || errors.Is(err, ErrGitConfigUnreadable) {
			return err
		}
		if berr := w.moveTree(branch, target, local, true); berr != nil {
			return fmt.Errorf("%w (and the tree could not be put back: %v)", err, berr)
		}
		w.baseUnsettled.Store(false)
		return err
	}
	w.baseUnsettled.Store(false)
	w.noteBaseSynced()
	slog.Info("gitops: serving tree brought up to the remote base", "base", base, "from", local, "to", target)
	return nil
}

// moveTree moves branch, checked out in the serving tree, from one commit to
// another, and the tree with it.
//
// READERS TAKE NO LOCK, so a changed file must never be missing or half
// written. `reset --hard` alone replaces a file by unlinking it and writing
// it again; the changed files are therefore written beside the tree first
// (stageChanged) and renamed into place (swapIn), and the reset is left with
// what is no file swap: a file that became a directory, submodules. Different
// files can still be seen at different commits while this runs, as during a
// batch (publishBatch). One file is still written in place: a CRLF blob its
// attributes call text, which git itself never sees as up to date.
//
// When the changed files cannot be written (a full disk) nothing is moved,
// unless mustMove: on the way back, where git's in-place write is all that is
// left.
func (w *Writer) moveTree(branch, from, to string, mustMove bool) error {
	loc, err := w.repo()
	if err != nil {
		return fmt.Errorf("locate the serving worktree: %w", err)
	}
	changed, err := w.stageChanged(loc, from, to)
	defer changed.drop()
	if err != nil {
		if !mustMove {
			return fmt.Errorf("prepare the changed files: %w", err)
		}
		slog.Warn("gitops: could not prepare the changed files; git writes them in place, and a read may find one missing", "error", err)
	}
	if _, err := w.git(writeAt(w.gitDir), "update-ref", "-m", "tenant-api: follow origin", branch, to, from); err != nil {
		return fmt.Errorf("move the local base: %w", err)
	}
	swapped := changed.swapIn(loc.top)
	// #3175: an include can name a file inside the tree, so the config git
	// runs under may have just changed. Checked before git reads any of the
	// new files, and again on the finished tree.
	if err := w.checkGitDriversIn(w.gitDir); err != nil {
		return err
	}
	if len(swapped) > 0 {
		// So that the reset finds the swapped files up to date.
		if _, err := w.git(gitOpts{dir: loc.top, stdin: strings.NewReader(strings.Join(swapped, "\x00") + "\x00")},
			"update-index", "-z", "--add", "--remove", "--replace", "--stdin"); err != nil {
			return fmt.Errorf("record the changed files in the index: %w", err)
		}
	}
	if _, err := w.git(writeAt(w.gitDir), "reset", "--hard", "-q", "HEAD"); err != nil {
		return fmt.Errorf("bring the serving tree up to the base: %w", err)
	}
	return w.checkGitDriversIn(w.gitDir)
}

// mayFollow decides whether the local base may leave local for target: only
// when every commit of it came from the remote.
func (w *Writer) mayFollow(base, local, target string) error {
	from, err := w.fromRemote(base, local, target)
	if err != nil {
		return err
	}
	if !from {
		return fmt.Errorf("%w: %s is in no state of the remote's %s seen here — find out who made those commits, get the ones to keep merged on the remote, then drop the local ones with `git reset --hard %s` in the config repository",
			ErrBaseHasLocalCommits, local, base, target)
	}
	if ff, err := w.isAncestor(local, target); err == nil && !ff {
		slog.Warn("gitops: the remote base was rewritten; following it", "old", local, "new", target)
	}
	return nil
}

// fromRemote reports whether every commit of local is in target or in a
// commit the remote's base was at before (the reflog of trackingRef, and what
// its oldest entry moved from: a clone writes no entry for where it started).
func (w *Writer) fromRemote(base, local, target string) (bool, error) {
	seen, err := w.git(readAt(w.gitDir), "reflog", "show", "--format=%H", trackingRef(base), "--")
	if err != nil {
		seen = nil // no reflog: only target speaks for the remote
	}
	in := local + "\n^" + target + "\n"
	shas := strings.Fields(string(seen))
	if first, err := w.refSHA(fmt.Sprintf("%s@{%d}", trackingRef(base), len(shas))); err == nil {
		shas = append(shas, first)
	}
	for _, sha := range shas {
		in += "^" + sha + "\n"
	}
	out, err := w.git(gitOpts{dir: w.gitDir, readOnly: true, out: outStdout, stdin: strings.NewReader(in)},
		"rev-list", "--ignore-missing", "--max-count=1", "--stdin")
	if err != nil {
		return false, err
	}
	return len(strings.TrimSpace(string(out))) == 0, nil
}

// changedFiles is what differs between two commits: the paths the new one
// has, written under files, and the paths it no longer has.
type changedFiles struct {
	scratch, files string
	rels, gone     []string
}

func (c changedFiles) drop() {
	if c.scratch != "" {
		_ = os.RemoveAll(c.scratch)
	}
}

// stageChanged writes the files that differ between from and to — every file
// when a .gitattributes is among them — as to has them, checked out by git in a scratch directory, so with git's own line
// endings, modes and symlinks. The serving tree is not touched. On an error
// rels is empty.
func (w *Writer) stageChanged(loc repoLocs, from, to string) (c changedFiles, err error) {
	out, err := w.git(readAt(w.gitDir), "diff-tree", "-r", "-z", "--name-status", "--no-renames", from, to)
	if err != nil {
		return c, err
	}
	var rels []string
	attributes := false
	fields := strings.Split(string(out), "\x00")
	for i := 0; i+1 < len(fields); i += 2 {
		attributes = attributes || path.Base(fields[i+1]) == ".gitattributes"
		if status, rel := fields[i], fields[i+1]; status == "D" {
			c.gone = append(c.gone, rel)
		} else {
			rels = append(rels, rel)
		}
	}
	if attributes {
		// They decide the line endings of files whose blobs did not change,
		// and git finds those up to date: every file is written again, so
		// that a read sees the bytes a fresh checkout has — the ones a
		// write's X-DA-Base-Hash is compared with.
		all, err := w.git(readAt(w.gitDir), "ls-tree", "-r", "-z", "--name-only", "--full-tree", to)
		if err != nil {
			return c, err
		}
		rels = strings.Split(strings.TrimSuffix(string(all), "\x00"), "\x00")
	}
	if len(rels) == 0 || rels[0] == "" {
		return c, nil
	}
	c.scratch = filepath.Join(loc.commonDir, baseSyncSubdir)
	c.files = filepath.Join(c.scratch, "files")
	if err := os.RemoveAll(c.scratch); err != nil {
		return c, err
	}
	if err := os.MkdirAll(c.files, 0o755); err != nil {
		return c, err
	}
	// The scratch directory is git's worktree here, so what decides how a file
	// is written is to's .gitattributes, not the serving tree's.
	scratchGit := func(stdin string, args ...string) error {
		_, err := w.git(gitOpts{dir: loc.top, stdin: strings.NewReader(stdin),
			env: []string{"GIT_INDEX_FILE=" + filepath.Join(c.scratch, "index"), "GIT_WORK_TREE=" + c.files}}, args...)
		return err
	}
	if err := scratchGit("", "read-tree", to); err != nil {
		return c, err
	}
	if err := scratchGit(strings.Join(rels, "\x00")+"\x00", "checkout-index", "-f", "-z", "--stdin"); err != nil {
		return c, err
	}
	c.rels = rels
	return c, nil
}

// swapIn renames each staged file over the serving one, then removes the
// files that are gone. It returns the paths the index is to be told about,
// the gone ones first: git reads the others under the attributes it finds,
// and a .gitattributes among the gone must not be one of them.
// What it cannot swap (a path whose parent is not a plain directory, a
// directory in the way, a submodule) it skips: the caller's reset does it.
func (c changedFiles) swapIn(top string) []string {
	var swapped, removed []string
	for _, rel := range c.rels {
		src, dst := filepath.Join(c.files, filepath.FromSlash(rel)), filepath.Join(top, filepath.FromSlash(rel))
		if fi, err := os.Lstat(src); err != nil || fi.IsDir() {
			continue
		}
		if !plainDirs(top, path.Dir(rel)) || os.MkdirAll(filepath.Dir(dst), 0o755) != nil {
			continue
		}
		if err := os.Rename(src, dst); err != nil {
			slog.Warn("gitops: could not rename a changed file into the serving tree; left to git reset", "path", rel, "error", err)
			continue
		}
		swapped = append(swapped, rel)
	}
	for _, rel := range c.gone {
		if !plainDirs(top, path.Dir(rel)) {
			continue
		}
		if err := os.Remove(filepath.Join(top, filepath.FromSlash(rel))); err != nil && !errors.Is(err, fs.ErrNotExist) {
			continue
		}
		removed = append(removed, rel)
		// As git does, with the directories this leaves empty.
		for dir := path.Dir(rel); dir != "."; dir = path.Dir(dir) {
			if os.Remove(filepath.Join(top, filepath.FromSlash(dir))) != nil {
				break
			}
		}
	}
	return append(removed, swapped...)
}

// plainDirs reports whether every existing component of rel (slash-separated,
// under top) is a real directory: a symlink there would take the write
// somewhere else, out of the repository included.
func plainDirs(top, rel string) bool {
	if rel == "." {
		return true
	}
	p := top
	for _, c := range strings.Split(rel, "/") {
		p = filepath.Join(p, c)
		fi, err := os.Lstat(p)
		if errors.Is(err, fs.ErrNotExist) {
			return true
		}
		if err != nil || !fi.IsDir() {
			return false
		}
	}
	return true
}
