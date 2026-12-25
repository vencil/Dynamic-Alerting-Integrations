// PR-mode base-branch anchoring and in-lock origin fetch plumbing.
//
// Anchoring the serving tree on the base branch, and the in-lock fetch of the
// remote base (TRK-318) that guards against branching a new feature branch
// from a STALE base (writer_pr.go prWrite); base_sync.go brings the serving
// tree up to what was fetched. leavePRBranch is
// the direct writes' side: a serving tree a PR branch was left checked out
// in is put back on base once.

package gitops

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"strings"

	"github.com/vencil/tenant-api/internal/platform"
)

// SetBaseBranch sets the PR-mode base branch the Writer branches from and returns
// to (#638). Wired from the TA_GIT_BASE_BRANCH flag in cmd/server. An empty value
// is ignored so the defaultBaseBranch NewWriter set stands. It is also the branch
// the PRs/MRs target (cmd/server wirePRBackend): there is one base.
func (w *Writer) SetBaseBranch(b string) {
	if b != "" {
		w.baseBranch = b
	}
}

// base returns the configured base branch (defaultBaseBranch unless
// SetBaseBranch named another).
func (w *Writer) base() string {
	return w.baseBranch
}

// checkoutBaseClean force-resets the serving tree to a pristine base branch
// (#638). A plain `git checkout <base>` REFUSES when the working tree is
// dirty, which would wedge EVERY subsequent PR write at the anchoring
// checkout — a global brick, and on a PVC-backed conf.d it survives pod
// restarts (a death-loop). So we first `reset --hard` (drop index + worktree
// changes) then `checkout -f` (switch even past a dirty tree). Safe to
// discard: in PR mode no uncommitted change in the serving tree is ever
// legitimate — the writes commit in a staging worktree (prWrite).
//
// #3175: the move changes the git context — an `includeIf "onbranch:<base>"`
// applies from here on, and the check under the lock ran on whatever branch
// HEAD was on then (a stranded PR branch, an operator's checkout). So the
// driver check runs again on base, as the last step, and every caller
// inherits it. The reset and the checkout above run under the PRE-move
// context (git reads its config when it starts, while HEAD still names the
// old branch), which the caller's earlier check covered.
//
// A refusal here (errors.Is ErrGitDriverConfigured or ErrGitConfigUnreadable
// — the reset and checkout failures never are) means HEAD IS ON BASE, with base's files: the move
// completed. The caller must run no further git on files. The tree is left
// there on purpose, not pointed back at the old branch: on base, the next
// write's check under the lock sees the driver and refuses before any git
// runs; pointed back, that check would pass and every write would repeat
// the move.
func (w *Writer) checkoutBaseClean(base string) error {
	if _, err := w.git(writeAt(w.gitDir), "reset", "--hard", "HEAD"); err != nil {
		return fmt.Errorf("reset to clean state: %w", err)
	}
	if _, err := w.git(writeAt(w.gitDir), "checkout", "-f", base); err != nil {
		return fmt.Errorf("checkout base %q: %w", base, err)
	}
	if err := w.checkGitDriversIn(w.gitDir); err != nil {
		return fmt.Errorf("on base %q: %w", base, err)
	}
	return nil
}

// leavePRBranch is the direct-commit guard (#1723), run by lockTreeOnBase
// until the tree is settled (prBranchSettled) — normally already at startup
// (LeavePRBranch). Caller MUST hold w.mu.
//
// The hazard: a version whose PR-mode writes checked their feature branch
// out in the serving tree left it there when the way back failed. Every
// direct commit after that — special files, the account registry,
// direct-mode tenant writes — would land on that branch and report success,
// and the next PR write's anchoring `checkout -f <base>` would strand those
// commits where no reader looks.
//
// So when HEAD is a branch in the PR namespace (platform.BranchPrefix), it
// returns the tree to base (returnFromPRBranch), and REFUSES THIS WRITE
// EITHER WAY with ErrTreeNotOnBase:
//
//   - Why refuse even after a successful return: the request was prepared
//     before the lock, against the feature branch's tree — the body and base
//     hash the client derived from a GET served off it, a handler's pre-lock
//     reads, the snapshot a group or view handler authorized against.
//     Committing the result onto base could replay the unmerged proposal
//     into it or undo a base-only commit. The retry redoes the whole request
//     on base.
//   - The return fails → see returnFromPRBranch.
//
// Nothing was committed or pushed, so every refusal but a driver on base
// means "retry".
func (w *Writer) leavePRBranch() error {
	moved, err := w.returnFromPRBranch()
	if err != nil || moved == "" {
		return err
	}
	slog.Warn("gitops: worktree was on a PR branch — returned to base, write refused for retry (#1723)",
		"branch", moved, "base", w.base())
	return fmt.Errorf("%w: HEAD was PR branch %q; the tree is back on base %q, but this write was prepared on the branch, so nothing was written — retry",
		ErrTreeNotOnBase, moved, w.base())
}

// returnFromPRBranch returns the serving tree to base when HEAD is a branch
// in the PR namespace, and reports that branch (moved), or "" when HEAD is
// not on one. Either answer without an error settles the tree
// (prBranchSettled). Caller MUST hold w.mu.
//
//   - The return fails → ErrTreeNotOnBase, ALSO wrapping the git error (%w
//     twice), so index.lock contention still reads as ErrWriteOverloaded.
//   - The return succeeds but base's git config names a driver (#3175,
//     checkoutBaseClean's check on base) → that refusal alone
//     (ErrGitDriverConfigured, not ErrTreeNotOnBase: the tree is on base).
//   - The return succeeds but base's git config could not be read to check
//     it (#3226) → that refusal alone (ErrGitConfigUnreadable).
//
// Direct mode commits on whatever branch the operator checked out, so a
// non-PR branch is left alone, and so is a HEAD that symbolic-ref cannot
// name (a detached HEAD, a read that timed out: it tells nothing about the
// branch) — neither settles the tree, so the next direct write asks again.
func (w *Writer) returnFromPRBranch() (moved string, err error) {
	out, err := w.git(readAt(w.gitDir), "symbolic-ref", "--short", "-q", "HEAD")
	if err != nil {
		return "", nil
	}
	branch := strings.TrimSpace(string(out))
	base := w.base()
	if branch == base || !strings.HasPrefix(branch, platform.BranchPrefix) {
		w.prBranchSettled = true
		return "", nil
	}

	if err := w.checkoutBaseClean(base); err != nil {
		if errors.Is(err, ErrGitDriverConfigured) {
			// #3175: the tree is back on base, and base's config names a
			// driver (checkoutBaseClean). Answered as that refusal, not as
			// "retry": a retry would meet the same driver under the lock.
			slog.Error("gitops: worktree was on a PR branch — returned to base, whose git config names a driver; nothing written (#1723, #3175)",
				"branch", branch, "base", base, "error", err)
			return "", err
		}
		if errors.Is(err, ErrGitConfigUnreadable) {
			// #3226: back on base, but its config could not be read to
			// check it: the retry checks the config again under the lock.
			slog.Error("gitops: worktree was on a PR branch — returned to base, but its git config could not be read to check it for drivers; nothing written, retry (#1723, #3175)",
				"branch", branch, "base", base, "error", err)
			return "", err
		}
		slog.Error("gitops: worktree is on a PR branch and returning to base failed — nothing written (#1723)",
			"branch", branch, "base", base, "error", err)
		return "", fmt.Errorf("%w: HEAD is PR branch %q and returning to base %q failed, nothing written: %w",
			ErrTreeNotOnBase, branch, base, err)
	}
	w.prBranchSettled = true
	return branch, nil
}

// resolveFreshBaseRef fetches the remote base under the lock (TRK-318), brings
// the serving tree up to it (advanceBase, #5106), and returns the commit the
// new PR branch is cut from. The caller MUST already be on a clean base
// (anchorOnBase) and MUST hold w.mu.
//
// WHY the fetch is here although WatchBase follows the remote: the timer
// leaves a window, and a PR branched from a base inside it silently rolls back
// a shared file (_defaults.yaml, a platform file) another change just merged.
// Fetching inside the lock, immediately before branching, closes the window
// (ADR-304 §寫入前抓最新).
//
// WHY the branch point is the fetched commit and not the local base: the
// serving tree may refuse to follow (ErrBaseHasLocalCommits) or fail to, and
// neither is this write's concern — it lands on the remote's base. Such a
// failure is logged and shows in BaseSynced.
//
// Failure semantics:
//   - No origin remote (dev/local, unit tests): nothing to be stale against, the
//     local base IS the source of truth → return the local base, no fetch.
//   - Fetch TIMEOUT: forge degradation → return ErrForgeDegraded so the caller
//     releases the lock and the handler returns 503. NEVER proceed on a stale base.
//   - Fetch non-timeout error (the remote has no such branch yet, a transient
//     blip): warn and use the base as last fetched or cloned, else the local one, rather than bricking every write on a flaky
//     remote; the next write fetches again.
func (w *Writer) resolveFreshBaseRef(base string) (string, error) {
	if !w.hasOriginRemote() {
		return base, nil
	}
	sha, err := w.fetchRemoteBase(base)
	if errors.Is(err, ErrForgeDegraded) {
		return "", err
	}
	if err != nil {
		slog.Warn("gitops: base fetch failed — proceeding on the base known so far (TRK-318)", "base", base, "error", err)
		if sha, err := w.refSHA(trackingRef(base)); err == nil {
			return sha, nil
		}
		return base, nil
	}
	if err := w.advanceBase(base, sha); err != nil {
		slog.Error("gitops: the serving tree was not brought up to the remote base — reads may answer old content; this write goes on from the remote base",
			"base", base, "error", err)
	}
	return sha, nil
}

// fetchRemoteBase fetches origin's base branch into trackingRef and returns
// its commit, bounded by the SEPARATE fetchTimeout (TRK-318). A deadline kill
// is the forge-degradation signal: sweep any locks the SIGKILL'd fetch left
// and return ErrForgeDegraded (fail loud). Caller holds w.mu.
func (w *Writer) fetchRemoteBase(base string) (string, error) {
	timeout := w.fetchTimeout
	cmd, ctx, cancel := w.gitCommand(gitOpts{dir: w.gitDir, timeout: timeout},
		"fetch", "--no-tags", "--refmap=", "origin", "+refs/heads/"+base+":"+trackingRef(base))
	defer cancel()
	out, err := cmd.CombinedOutput()
	if err == nil {
		return w.refSHA(trackingRef(base))
	}
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		// SIGKILL'd fetch leaves no signal cleanup; clear stale locks so the
		// released mutex hands the next write a clean repo (mirrors gitErr's #638
		// self-heal). Then fail loud — the caller turns this into a 503.
		w.clearStaleGitLocks()
		slog.Warn("gitops: base fetch timed out — write lock released (TRK-318)",
			"base", base, "timeout", timeout)
		return "", fmt.Errorf("git fetch origin %s timed out after %s: %w", base, timeout, ErrForgeDegraded)
	}
	return "", fmt.Errorf("git fetch origin %s: %w — %s", base, err, strings.TrimSpace(string(out)))
}

// hasOriginRemote reports whether an "origin" remote is configured. Used to skip
// the base fetch in dev/local/unit-test setups that have no forge.
func (w *Writer) hasOriginRemote() bool {
	_, err := w.git(readAt(w.gitDir), "remote", "get-url", "origin")
	return err == nil
}
