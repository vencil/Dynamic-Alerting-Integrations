package gitops

import (
	"fmt"
	"io/fs"
	"log/slog"
	"os"
	"path/filepath"
	"strings"

	"github.com/vencil/threshold-exporter/pkg/confdname"
)

// lockTree / unlockTree bracket every section that may change the conf.d
// tree: the single-writer lock (w.mu), plus the onTreeRelease callback on the
// way out (#1988 D1).
//
// ⛔ WHY ON RELEASE AND NOT ON COMMIT. A commit is published only after a
// successful write, but the tree changes earlier and more often than that: a
// PR-mode write anchors the serving tree on base (checkoutBaseClean) without
// publishing anything, and a direct write whose commit fails (or hits
// ErrConflict) has already replaced the file. A reader that caches what
// it derived from the tree must drop that cache whenever ANY of these
// sections ends — success, error or panic unwind alike — which a deferred
// unlockTree gives for free.
//
// ⛔ AFTER THE UNLOCK, NOT UNDER IT. The callback takes its reader's own lock;
// calling it while still holding w.mu would order the two locks opposite to a
// reader that holds its lock and then tries the tree lock.
func (w *Writer) lockTree() { w.mu.Lock() }

func (w *Writer) unlockTree() {
	w.mu.Unlock()
	if w.onTreeRelease != nil {
		w.onTreeRelease()
	}
}

// lockTreeOnBase is lockTree for a direct-commit write (#1723): it takes the
// writer lock and, until the serving tree has been found off the PR branch
// namespace once (prBranchSettled), runs leavePRBranch before the caller
// reads anything from the tree. On error the lock is already released and
// the caller returns the error as is; on nil the caller holds the lock and
// must defer unlockTree.
//
// ⛔ It must come BEFORE the first read of the tree, not merely before the
// commit. Every read a direct write makes under the lock — which file the
// tenant resolves to, the declared-elsewhere scan, validation's root defaults,
// the base-hash comparison, a batch op's merge base — answers for whatever
// branch is checked out.
//
// The PR-mode writes do not use it: they anchor on base themselves
// (checkoutBaseClean) as their first step under the lock.
func (w *Writer) lockTreeOnBase() error {
	if err := w.lockTreeRecovered(); err != nil {
		return err
	}
	if !w.prBranchSettled {
		if err := w.leavePRBranch(); err != nil {
			w.unlockTree()
			return err
		}
	}
	return nil
}

// LeavePRBranch puts a serving tree that is on a branch in the PR namespace
// back on base, once, at startup (#1723): a version whose PR-mode writes
// checked their feature branch out in the serving tree could leave it there
// when the way back failed. Call it before serving, after
// RecoverBatchPublish. It answers nil when the tree is not on such a branch
// or is back on base; any error leaves the check to the first direct write
// (lockTreeOnBase), which refuses itself with it.
func (w *Writer) LeavePRBranch() error {
	w.lockTree()
	defer w.unlockTree()
	if w.prBranchSettled {
		return nil
	}
	moved, err := w.returnFromPRBranch()
	if err != nil {
		return err
	}
	if moved != "" {
		slog.Warn("gitops: worktree was on a PR branch at startup — returned to base (#1723)",
			"branch", moved, "base", w.base())
	}
	return nil
}

// lockTreeRecovered is lockTree followed by RecoverBatchPublish (#2900,
// #3173): a publish the marker records as unfinished — a batch interrupted
// between the branch update and the worktree update, or a write whose
// outcome was unknown — is settled before this write reads anything. On
// error the lock is already released.
//
// #3175: before the recovery, the git config is checked again for a filter, diff
// or merge driver (CheckGitDrivers) — the first thing every write does
// under the lock, before any git command of it can run one. Startup
// checked it already; this catches a driver added since (an init container
// or a sidecar editing .git/config, a replaced global config). It checks
// the context HEAD is in now; a write that then moves HEAD to base checks
// again there (checkoutBaseClean).
func (w *Writer) lockTreeRecovered() error {
	w.lockTree()
	if err := w.settleLockedTree(); err != nil {
		w.unlockTree()
		return err
	}
	return nil
}

// settleLockedTree is the two steps of lockTreeRecovered after the lock.
func (w *Writer) settleLockedTree() error {
	if err := w.CheckGitDrivers(); err != nil {
		return err
	}
	return w.RecoverBatchPublish()
}

// tryLockTreeRecovered is lockTreeRecovered that does not wait: locked is
// false when a write section holds the lock. Only locked with a nil error
// means the caller holds the lock and must defer unlockTree.
func (w *Writer) tryLockTreeRecovered() (locked bool, err error) {
	if !w.mu.TryLock() {
		return false, nil
	}
	if err := w.settleLockedTree(); err != nil {
		w.unlockTree()
		return true, err
	}
	return true, nil
}

// SetOnTreeRelease registers fn to run after every write section releases
// the writer lock, whether the write succeeded or not (see lockTree). Set it
// once at startup, before the server serves.
func (w *Writer) SetOnTreeRelease(fn func()) {
	w.onTreeRelease = fn
}

// TryWithTreeLock runs fn while holding the writer lock and reports true, or
// — when a write section holds the lock — does nothing and reports false. It
// never waits: a reader that must answer promptly cannot queue behind a git
// push that may run until the git timeout.
//
// What it guarantees is only that fn does not run DURING a write section. It
// does not guarantee the tree fn sees is the base branch: a PR branch may be
// checked out in it (an operator's checkout, or one an older version's PR
// write left behind; see TreeOnBase). fn may call TreeOnBase and nothing else on
// the Writer.
func (w *Writer) TryWithTreeLock(fn func()) bool {
	if !w.mu.TryLock() {
		return false
	}
	defer w.mu.Unlock()
	fn()
	return true
}

// TreeOnBase reports nil when the git worktree is checked out on the base
// branch with no change the conf.d loader would read, ErrTreeNotOnBase
// (wrapped with what was found) otherwise. It is the PR-mode invariant
// between writes; direct mode commits on whatever branch the tree is on and
// has no such invariant. Call it under the tree lock (inside
// TryWithTreeLock); it only reads, so it is also harmless outside it.
//
// What counts as a change: any tracked modification, and an untracked OR
// gitignored file the loader would read (confdname.IsScannedPath relative to
// configDir — a gitignored *.yaml in conf.d is still read by the loader).
// Other files — a crashed writeFileAtomic's hidden temp file, anything
// outside conf.d — do not change what the loader builds.
//
// Paths: git reports them relative to the repository TOPLEVEL, which need
// not be gitDir, and configDir may be reached through a symlink; both sides
// are resolved (rev-parse --show-toplevel, EvalSymlinks) before comparing.
//
// ⛔ READ-ONLY, INCLUDING LOCKS. Every git call here runs with
// --no-optional-locks and NEVER clears a lock on failure (gitOpts.readOnly): this is
// a reader, it took no lock, and a lock present in .git belongs to someone
// else. #638's stale-lock sweep is for the writer's own killed commands only.
func (w *Writer) TreeOnBase() error {
	// #3175: the status below would run a clean filter the config names.
	if err := w.CheckGitDrivers(); err != nil {
		return fmt.Errorf("%w: %w", ErrTreeNotOnBase, err)
	}
	out, err := w.git(readAt(w.gitDir), "symbolic-ref", "--short", "-q", "HEAD")
	if err != nil { // detached HEAD exits non-zero, as does a timeout
		return fmt.Errorf("%w: %v", ErrTreeNotOnBase, err)
	}
	if branch := strings.TrimSpace(string(out)); branch != w.base() {
		return fmt.Errorf("%w: HEAD is %q, base is %q", ErrTreeNotOnBase, branch, w.base())
	}
	loc, err := w.repo()
	if err != nil {
		return fmt.Errorf("%w: %v", ErrTreeNotOnBase, err)
	}
	top, err := filepath.EvalSymlinks(loc.top)
	if err != nil {
		return fmt.Errorf("%w: toplevel: %v", ErrTreeNotOnBase, err)
	}
	confAbs, err := filepath.Abs(w.configDir)
	if err == nil {
		confAbs, err = filepath.EvalSymlinks(confAbs)
	}
	if err != nil {
		return fmt.Errorf("%w: config dir: %v", ErrTreeNotOnBase, err)
	}
	out, err = w.git(readAt(top), "status", "--porcelain", "-z", "--untracked-files=all", "--ignored=matching")
	if err != nil {
		return fmt.Errorf("%w: %v", ErrTreeNotOnBase, err)
	}
	for _, entry := range strings.Split(string(out), "\x00") {
		if len(entry) < 4 {
			continue // empty tail
		}
		code, path := entry[:2], entry[3:]
		if code != "??" && code != "!!" {
			return fmt.Errorf("%w: uncommitted change to %s", ErrTreeNotOnBase, path)
		}
		if rel, ok := loaderReads(confAbs, filepath.Join(top, filepath.FromSlash(path))); ok {
			return fmt.Errorf("%w: untracked config file %s", ErrTreeNotOnBase, rel)
		}
	}
	return nil
}

// loaderReads reports whether the conf.d loader rooted at confAbs would read
// abs, or — for a directory entry, which is how git reports an ignored
// directory — any file under it; rel is that file relative to confAbs.
func loaderReads(confAbs, abs string) (string, bool) {
	rel, err := filepath.Rel(confAbs, abs)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		// Outside conf.d — unless conf.d is INSIDE this (directory) entry.
		if inner, ierr := filepath.Rel(abs, confAbs); ierr != nil || strings.HasPrefix(inner, "..") {
			return "", false
		}
		rel = "."
	}
	fi, err := os.Stat(abs)
	if err != nil || !fi.IsDir() {
		return rel, rel != "." && confdname.IsScannedPath(rel)
	}
	var found string
	_ = filepath.WalkDir(abs, func(p string, d fs.DirEntry, werr error) error {
		if werr != nil || d.IsDir() || found != "" {
			return nil
		}
		if r, rerr := filepath.Rel(confAbs, p); rerr == nil && !strings.HasPrefix(r, "..") && confdname.IsScannedPath(r) {
			found = r
			return fs.SkipAll
		}
		return nil
	})
	return found, found != ""
}
