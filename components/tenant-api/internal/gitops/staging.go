package gitops

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// batchWorktreesSubdir is where staging worktrees live, under the repository's
// common git dir: git manages them there, and nothing that reads the serving
// worktree walks into .git.
const batchWorktreesSubdir = "batch-worktrees"

// batchWorktreesDir returns <git-common-dir>/batch-worktrees, absolute.
func (w *Writer) batchWorktreesDir() (string, error) {
	loc, err := w.repo()
	if err != nil {
		return "", fmt.Errorf("locate git dir: %w", err)
	}
	return filepath.Join(loc.commonDir, batchWorktreesSubdir), nil
}

// confRel returns configDir relative to the repository's top level, as git
// paths in a staging worktree name it ("." when conf.d is the top level).
func (w *Writer) confRel() (string, error) {
	_, rel, err := w.confTopRel()
	return rel, err
}

// confTopRel is confRel that also returns the top level it is relative to
// (symlinks resolved): a command given rel as a pathspec runs there.
func (w *Writer) confTopRel() (top, rel string, err error) {
	loc, err := w.repo()
	if err != nil {
		return "", "", fmt.Errorf("locate repository top level: %w", err)
	}
	top, err = filepath.EvalSymlinks(loc.top)
	if err != nil {
		return "", "", fmt.Errorf("repository top level: %w", err)
	}
	conf, err := filepath.Abs(w.configDir)
	if err == nil {
		conf, err = filepath.EvalSymlinks(conf)
	}
	if err != nil {
		return "", "", fmt.Errorf("config dir: %w", err)
	}
	rel, err = filepath.Rel(top, conf)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		return "", "", fmt.Errorf("config dir is not inside the git repository")
	}
	return top, rel, nil
}

// stagingTree is one batch's worktree.
type stagingTree struct {
	root      string // the worktree
	mirror    bool   // direct mode: conf.d is a copy of the serving one (openStaging)
	configDir string // root/<conf.d relative to the top level>
	rel       string
	prior     *cfg.TreeScan // the staging tree's own walk prior
	changed   map[string][]string
	order     []string // changed paths relative to root, first-written order
	// targets: every op's resolved tenant file, conf.d-relative (confRelKey)
	// → its tenant — the files the batch replaces, which the #2939
	// whole-tree verdict (judgeTree, in applyBatch) judges as targets.
	targets map[string]string
	// validated: the bytes the generator judged, by path in order
	// (validateStaging); commitStaging commits only those bytes. Required
	// for a commit (#1535): nil only while nothing changed.
	validated map[string][]byte
	// rendered (#4570): the generator's split of the judged tree
	// (validateStaging), committed with the batch; nil: none.
	rendered *RenderedSplit
	// message is the commit message (commitStaging); "" is
	// batchCommitMessage(changed). A PR-mode single write sets its own.
	message string
	// renderedRels: the top-level-relative paths committing rendered
	// changed (commitStaging) — published with st.order (publishBatch).
	renderedRels []string
	// servingRoots and servingClean (direct mode, checkServingFileClean):
	// the serving tree's root platform paths, asked once per batch, and
	// the serving files already found clean. Neither HEAD nor the serving
	// tree moves while the batch holds the lock: the ops write the staging
	// copy.
	servingRoots []string
	rootsAsked   bool
	servingClean map[string]bool
}

// stagingBatchMtime is the modification time a fresh staging checkout gets:
// old enough for the walker's mtime fast path (cfg.TreeScanMtimeGuard), so a
// file no op touched is not re-read on every op's placement walk. A file an
// op writes gets a current mtime and is read again.
var stagingBatchMtime = time.Unix(946684800, 0) // 2000-01-01

// openStaging adds a staging worktree at rev, with only conf.d in its working
// tree (the index holds the whole tree, so the commit keeps every other path).
// branch, when not "", is created at rev and checked out there (PR mode).
// On success the caller MUST closeStaging it (and, in PR mode, delete
// branch when it is not kept), whatever happens; on an error openStaging
// has removed both itself.
//
// mirror (direct mode) fills the staging conf.d from the serving one
// (mirrorServingConf) instead of checking it out: a direct write is judged on
// the tree the exporter reads. PR mode checks out the fresh base, which is
// what its branch carries.
func (w *Writer) openStaging(rev, branch string, mirror bool) (*stagingTree, error) {
	rel, err := w.confRel()
	if err != nil {
		return nil, err
	}
	parent, err := w.batchWorktreesDir()
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(parent, 0o755); err != nil {
		return nil, fmt.Errorf("create batch worktree dir: %w", err)
	}
	root := filepath.Join(parent, strconv.FormatInt(time.Now().UnixNano(), 36)+"-"+strconv.Itoa(os.Getpid()))
	args := []string{"worktree", "add", "--no-checkout"}
	if branch != "" {
		args = append(args, "-b", branch)
	} else {
		args = append(args, "--detach")
	}
	if _, err := w.git(writeAt(w.gitDir), append(args, root, rev)...); err != nil {
		_ = os.RemoveAll(root)
		return nil, fmt.Errorf("add batch worktree: %w", err)
	}
	st := &stagingTree{root: root, mirror: mirror, configDir: filepath.Join(root, rel), rel: rel,
		changed: map[string][]string{}, targets: map[string]string{}}
	// Every failure from here on removes the worktree and, in PR mode, the
	// branch `worktree add -b` just created at rev with nothing on it: the
	// caller only takes over (closeStaging, and WritePRBatch's branch
	// deletion) once this returns the tree. The branch goes after the
	// worktree — git refuses to delete a branch a worktree has checked out.
	opened := false
	defer func() {
		if opened {
			return
		}
		w.closeStaging(st)
		if branch != "" {
			if _, err := w.git(writeAt(w.gitDir), "branch", "-D", branch); err != nil {
				slog.Warn("gitops: could not delete the branch of a batch worktree that failed to open", "branch", branch, "error", err)
			}
		}
	}()
	// #3175: the worktree has its own git dir (and, in PR mode, its own
	// branch), so a conditional include the serving tree's check could not
	// see may apply here. Checked before anything is read into its index
	// or checked out; a refusal removes it, still empty (--force: no status
	// is run inside it).
	if err := w.checkGitDriversIn(root); err != nil {
		return nil, err
	}
	if _, err := w.git(writeAt(root), "reset", "-q"); err != nil {
		return nil, fmt.Errorf("populate batch worktree index: %w", err)
	}
	if err := os.MkdirAll(st.configDir, 0o755); err != nil {
		return nil, fmt.Errorf("create conf.d in the batch worktree: %w", err)
	}
	if mirror {
		if err := w.mirrorServingConf(st); err != nil {
			return nil, fmt.Errorf("copy the serving conf.d into the batch worktree: %w", err)
		}
	} else {
		tracked, err := w.git(readAt(root), "ls-files", "-z", "--", filepath.ToSlash(rel))
		if err != nil {
			return nil, fmt.Errorf("list conf.d in the batch worktree: %w", err)
		}
		if len(tracked) > 0 { // an empty conf.d has nothing to check out
			// literalPathspec: checkout runs post-checkout, so it gets no
			// GIT_LITERAL_PATHSPECS (literalPathspecs).
			if _, err := w.git(writeAt(root), "checkout", "--", literalPathspec(filepath.ToSlash(rel))); err != nil {
				return nil, fmt.Errorf("check out conf.d in the batch worktree: %w", err)
			}
		}
	}
	if err := w.checkoutAncestorIgnores(root, rel); err != nil {
		return nil, err
	}
	_ = filepath.WalkDir(st.configDir, func(p string, d fs.DirEntry, err error) error {
		if err == nil && d.Type().IsRegular() {
			_ = os.Chtimes(p, stagingBatchMtime, stagingBatchMtime)
		}
		return nil
	})
	opened = true
	if w.hooks.onBatchStaging != nil {
		w.hooks.onBatchStaging(st)
	}
	return st, nil
}

// checkoutAncestorIgnores checks out, in the staging worktree root, the
// .gitignore of every directory above conf.d (rel, top-level-relative) that
// rev tracks — the top level's included — so `git add` there applies the
// rules a `git add` in the serving worktree applies: a new file a parent
// directory's .gitignore excludes is refused, not committed. conf.d's own
// (and those below it) came with conf.d itself. Nothing to do when conf.d
// is the top level. The files are rev's, so they are unchanged in the
// commit.
func (w *Writer) checkoutAncestorIgnores(root, rel string) error {
	if rel == "." || rel == "" {
		return nil
	}
	var candidates []string
	for dir := filepath.Dir(rel); ; dir = filepath.Dir(dir) {
		candidates = append(candidates, filepath.ToSlash(filepath.Join(dir, ".gitignore")))
		if dir == "." {
			break
		}
	}
	tracked, err := w.git(readAt(root), append([]string{"ls-files", "-z", "--"}, candidates...)...)
	if err != nil {
		return fmt.Errorf("list the .gitignore files above conf.d in the batch worktree: %w", err)
	}
	var paths []string
	for _, p := range bytes.Split(bytes.TrimSuffix(tracked, []byte{0}), []byte{0}) {
		if len(p) > 0 {
			// literalPathspec: checkout runs post-checkout, so it gets no
			// GIT_LITERAL_PATHSPECS (literalPathspecs).
			paths = append(paths, literalPathspec(string(p)))
		}
	}
	if len(paths) == 0 {
		return nil
	}
	if _, err := w.git(writeAt(root), append([]string{"checkout", "--"}, paths...)...); err != nil {
		return fmt.Errorf("check out the .gitignore files above conf.d in the batch worktree: %w", err)
	}
	return nil
}

// mirrorServingConf copies the SERVING conf.d into the staging conf.d as it
// is on disk — tracked or not, committed or not: the exporter reads the
// serving tree, and a direct-mode write has always been judged on it (a
// gitignored `team/x.yaml` declaring a tenant is a declaration). Nothing of
// it is committed except the batch's own paths, and the copy is thrown away.
// Directories and symlinks are recreated as such; `.git` is skipped.
//
// ⛔ IT JUDGES NOTHING (#2939). An entry it cannot copy — a special file (a
// FIFO named *.yaml: copying would read it), a file whose read fails, a link
// it cannot read — becomes a symlink to the serving entry, so every read of
// it in the staging tree (the placement walk, an op's merge) meets the
// serving entry and fails exactly as it does there, without blocking (the
// walker never opens a special file, cfg.OpenConfFile refuses one). A
// directory below the root that cannot be listed is left out: there is
// nothing to copy, and the batch is refused on the serving walk's
// walk_error (applyBatch judges the serving tree in direct mode). Whether
// the batch may be written with such entries in the tree is decided once,
// by refuseUnreadableTree — not here. Only the root itself failing to list,
// or a failure to create the copy, fails the batch.
func (w *Writer) mirrorServingConf(st *stagingTree) error {
	src, err := filepath.Abs(w.configDir)
	if err != nil {
		return err
	}
	entries, err := os.ReadDir(src)
	if err != nil {
		return err
	}
	return mirrorDir(src, src, st.configDir, entries)
}

// mirrorDir copies the listed entries of the serving directory dir (under
// the serving root src) into the matching staging directory under dstRoot,
// recursively. See mirrorServingConf.
func mirrorDir(src, dir, dstRoot string, entries []fs.DirEntry) error {
	for _, d := range entries {
		p := filepath.Join(dir, d.Name())
		rel, err := filepath.Rel(src, p)
		if err != nil {
			return err
		}
		dst := filepath.Join(dstRoot, rel)
		switch t := d.Type(); {
		case t.IsDir():
			if d.Name() == ".git" {
				continue
			}
			sub, lerr := os.ReadDir(p)
			if lerr != nil {
				continue // not listable: left out (see mirrorServingConf)
			}
			if err := os.MkdirAll(dst, 0o755); err != nil {
				return err
			}
			if err := mirrorDir(src, p, dstRoot, sub); err != nil {
				return err
			}
		case t&os.ModeSymlink != 0:
			target, err := os.Readlink(p)
			if err != nil {
				if err := linkServing(p, dst); err != nil {
					return err
				}
				continue
			}
			// A relative target is resolved from the SERVING link: one that
			// stays inside conf.d is copied as is (it resolves to the staging
			// copy), one that leaves conf.d is made absolute, so the staging
			// link reads the same file the serving one does.
			if !filepath.IsAbs(target) {
				resolved := filepath.Join(filepath.Dir(p), target)
				if r, rerr := filepath.Rel(src, resolved); rerr != nil || r == ".." || strings.HasPrefix(r, ".."+string(filepath.Separator)) {
					target = resolved
				}
			}
			_ = os.Remove(dst)
			if err := os.Symlink(target, dst); err != nil {
				return err
			}
		case t.IsRegular():
			// cfg.ReadConfFile, not os.ReadFile: an entry swapped for a FIFO
			// since the listing is refused instead of blocking (#2939).
			raw, rerr := cfg.ReadConfFile(p)
			fi, ierr := d.Info()
			if rerr != nil || ierr != nil {
				if err := linkServing(p, dst); err != nil {
					return err
				}
				continue
			}
			_ = os.Remove(dst)
			if err := os.WriteFile(dst, raw, fi.Mode().Perm()); err != nil {
				return err
			}
		default: // a special file: never opened (cfg.IsSpecialFile)
			if err := linkServing(p, dst); err != nil {
				return err
			}
		}
	}
	return nil
}

// linkServing makes the staging entry dst a symlink to the serving entry p
// (absolute), for an entry mirrorDir does not copy.
func linkServing(p, dst string) error {
	_ = os.Remove(dst)
	return os.Symlink(p, dst)
}

// closeStaging removes the staging worktree; best effort (startup's
// PruneBatchWorktrees collects what this cannot).
func (w *Writer) closeStaging(st *stagingTree) {
	if _, err := w.git(writeAt(w.gitDir), "worktree", "remove", "--force", st.root); err != nil {
		slog.Warn("gitops: could not remove a batch worktree; removing the directory", "path", st.root, "error", err)
		_ = os.RemoveAll(st.root)
		_, _ = w.git(writeAt(w.gitDir), "worktree", "prune")
	}
}

// PruneBatchWorktrees removes every staging worktree a previous process left
// behind (killed mid-batch) and git's records of them. Call it once at
// startup, before serving: nothing else uses those worktrees, and the serving
// tree and branch were never touched by an unfinished batch.
func (w *Writer) PruneBatchWorktrees() error {
	dir, err := w.batchWorktreesDir()
	if err != nil {
		return err
	}
	entries, err := os.ReadDir(dir)
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return fmt.Errorf("read batch worktree dir: %w", err)
	}
	for _, e := range entries {
		p := filepath.Join(dir, e.Name())
		if err := os.RemoveAll(p); err != nil {
			return fmt.Errorf("remove leftover batch worktree %s: %w", e.Name(), err)
		}
		slog.Warn("gitops: removed a batch worktree left by an earlier process", "path", p)
	}
	_, err = w.git(writeAt(w.gitDir), "worktree", "prune")
	return err
}

// scan is the staging tree's bounded placement walk, with its own prior.
func (w *Writer) stagingScan(st *stagingTree) func() (*cfg.TreeScan, error) {
	return func() (*cfg.TreeScan, error) {
		return w.walkDir(st.configDir, &w.stuckTreeScans, st.prior, func(s *cfg.TreeScan) { st.prior = s })
	}
}

// commitStaging commits the staging tree's changed paths there, with the
// generator's split of the judged tree (st.rendered, #4570) staged in the
// same commit; the paths the split changed go to st.renderedRels. It returns
// the new commit, or "" when nothing differed from the checked-out commit
// (decided by the batch's paths alone).
// A commit that git reports as failed after it was made still counts: the
// staging HEAD is what is published, and a failure before it moved is not.
func (w *Writer) commitStaging(st *stagingTree, before, authorEmail string) (string, error) {
	if len(st.order) == 0 {
		return "", nil
	}
	msg := st.message
	if msg == "" {
		msg = batchCommitMessage(st.changed)
	}
	committed, rendered, err := w.gitCommitPaths(st.root, st.order, msg, authorEmail, st.validated, st.rendered)
	st.renderedRels = rendered
	head, herr := w.git(readAt(st.root), "rev-parse", "HEAD")
	if herr != nil {
		if err == nil {
			err = herr
		}
		return "", fmt.Errorf("git commit: %w", err)
	}
	after := strings.TrimSpace(string(head))
	switch {
	case after != before:
		if err != nil {
			slog.Warn("gitops: batch commit reported an error after it was made; using it", "commit", after, "error", err)
		}
		return after, nil
	case err != nil && w.stagedRefusal(err):
		return "", err // a refusal of what would be staged, not a git failure
	case err != nil:
		return "", fmt.Errorf("git commit: %w", err)
	case !committed:
		return "", nil
	}
	return after, nil
}
