package gitops

// The direct single-file commit bound to the generator's verdict (#2903,
// ADR-036 §4 "驗的和寫的必須是同一份"). The generator judged the tree at
// judgedBase; w.mu keeps every in-process write out, but a commit made from
// outside the process can land at any time. So the commit is made as an
// object whose parent is judgedBase, and HEAD is advanced onto it with a
// compare-and-swap (`update-ref HEAD <new> <judgedBase>`, as publishBatch
// does): if HEAD is no longer judgedBase, nothing is published.
//
// The commit's tree is judgedBase's plus the written path and nothing else
// (#1535) — and, when the generator answered one, its split of the judged
// tree (#4570, rendered_split.go): it is built in a temporary index, never
// from the serving repository's own — see gitCommitOnto.

import (
	"bytes"
	"crypto/sha1"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"os"
	pathpkg "path"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// tenantCommitMessage is the message of a tenant write's commit. trailer
// (optional) is appended to the body so an audit annotation (e.g. an
// admission-validator --force bypass) is permanently bound to the commit,
// not just an ephemeral log line.
func tenantCommitMessage(tenantID string, trailer ...string) string {
	msg := fmt.Sprintf("tenant/%s: update via portal\n\nTimestamp: %s\nSource: da-portal/tenant-manager",
		tenantID, time.Now().UTC().Format(time.RFC3339))
	if len(trailer) > 0 && trailer[0] != "" {
		msg += "\n\n" + trailer[0]
	}
	return msg
}

// commitIdentity is the author name and the committer of a write by
// authorEmail. The author name defaults to the email's local part; the
// committer is the service account from GIT_COMMITTER_NAME /
// GIT_COMMITTER_EMAIL (set in the K8s Deployment), falling back to the
// author (dev/local mode).
func (w *Writer) commitIdentity(authorEmail string) (authorName, committerName, committerEmail string) {
	authorName = authorEmail
	if at := strings.Index(authorEmail, "@"); at > 0 {
		authorName = authorEmail[:at]
	}
	committerName, committerEmail = w.committerName, w.committerEmail
	if committerName == "" {
		committerName = authorName
	}
	if committerEmail == "" {
		committerEmail = authorEmail
	}
	return authorName, committerName, committerEmail
}

// stagePaths stages every path in paths in dir in one `git add` (so the
// index never holds part of them for longer than this command), holds the
// staged blobs to validated (checkStagedAsValidated; on a refusal the paths
// are unstaged), and reports whether anything differs from HEAD. dir is a
// worktree whose index holds nothing but what tenant-api puts there
// (gitCommitPaths); a direct write on the serving branch never stages in
// the serving repository's own index (gitCommitOnto).
func (w *Writer) stagePaths(dir string, paths []string, validated map[string][]byte) (changed bool, err error) {
	if _, err := w.git(writeAt(dir), append([]string{"add", "--"}, paths...)...); err != nil {
		// git add refuses a new path a .gitignore excludes (the staging
		// worktree has the ones above conf.d, checkoutAncestorIgnores):
		// answered as the single direct write answers it (refuseIgnored).
		if ierr := w.refuseIgnoredIn(dir, paths); ierr != nil {
			return false, ierr
		}
		return false, err
	}
	if err := w.checkStagedAsValidated(dir, validated); err != nil {
		if _, uerr := w.git(writeAt(dir), append([]string{"reset", "-q", "--"}, paths...)...); uerr != nil {
			slog.Warn("gitops: could not unstage a refused write", "error", uerr)
		}
		return false, err
	}
	// Exit 0 means nothing is staged — nothing to commit; any failure
	// counts as something staged. A read: its failure clears no lock.
	// --no-ext-diff / --no-textconv (#3175): no program from config or the
	// environment runs here, whatever --quiet does with them.
	_, derr := w.git(gitOpts{dir: dir, readOnly: true}, "diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv")
	return derr != nil, nil
}

// tempIndexPrefix names a direct write's temporary index file, in the
// serving worktree's git dir (gitCommitOnto).
const tempIndexPrefix = "tenant-api-commit-index-"

// tempWorkSuffix names stageJudged's scratch work tree: the temporary
// index's name followed by it, a directory beside the index.
const tempWorkSuffix = ".work"

// tempIndexName matches exactly the names gitCommitOnto gives a temporary
// index (tempIndexPrefix<pid>-<unix nanos>) and git's lock file beside it.
var tempIndexName = regexp.MustCompile(`^` + regexp.QuoteMeta(tempIndexPrefix) + `[0-9]+-[0-9]+(\.lock)?$`)

// tempWorkName matches exactly the names of stageJudged's scratch work
// trees (a temporary index's name and tempWorkSuffix).
var tempWorkName = regexp.MustCompile(`^` + regexp.QuoteMeta(tempIndexPrefix) + `[0-9]+-[0-9]+` + regexp.QuoteMeta(tempWorkSuffix) + `$`)

// PruneCommitIndexes removes the temporary index files (and their .lock)
// and scratch work trees a previous process left in the serving worktree's
// git dir when it was killed during a direct write: gitCommitOnto removes
// its own with a defer, which a kill skips. Only regular files, and
// directories, whose whole name is one gitCommitOnto makes for that kind
// are removed; nothing else in the git dir is touched.
// Call it once at startup, before serving and outside the writer lock, as
// PruneBatchWorktrees: a live write's index would match too.
//
// A separate call from PruneBatchWorktrees rather than a step inside it:
// the two clean different directories (this one the per-worktree git dir,
// the batches the common dir) for different writers, and neither's
// failure should keep the other from running.
func (w *Writer) PruneCommitIndexes() error {
	loc, err := w.repo()
	if err != nil {
		return fmt.Errorf("locate the git dir: %w", err)
	}
	dir := loc.absGitDir
	entries, err := os.ReadDir(dir)
	if err != nil {
		return fmt.Errorf("read the git dir: %w", err)
	}
	var errs []error
	for _, e := range entries {
		file := e.Type().IsRegular() && tempIndexName.MatchString(e.Name())
		work := e.IsDir() && tempWorkName.MatchString(e.Name())
		if !file && !work {
			continue
		}
		p := filepath.Join(dir, e.Name())
		if err := os.RemoveAll(p); err != nil && !errors.Is(err, fs.ErrNotExist) {
			errs = append(errs, err)
			continue
		}
		slog.Warn("gitops: removed a temporary commit index left by an earlier process", "path", p)
	}
	return errors.Join(errs...)
}

// gitCommitOnto publishes content — the bytes the generator judged for
// filePath on base — as a commit whose parent is base, advancing HEAD onto
// it only if HEAD is still base (ADR-036 §4). committed is false when base
// already holds content at the path: nothing is created or touched.
//
// ⛔ THE SERVING WORKTREE NEVER HOLDS WHAT NO COMMIT HOLDS. It is written
// only once the commit is published, in this order — a batch's
// (publishBatch), with the real index before the ref update:
//
//  1. The commit, built in a TEMPORARY index (GIT_INDEX_FILE): base's tree
//     read into it, then content staged at the path by `git add` itself
//     (stageJudged), so git stores it exactly as a `git add` on base would
//     — .gitattributes, core.autocrlf with its "CRLF already in the index
//     stays" rule, the kept mode under core.fileMode=false, .gitignore for
//     a new file. When git would store other bytes than content, the write
//     is refused (refuseStaged): the commit holds exactly the judged bytes,
//     and they are what the serving file gets in step 6. Then the
//     generator's split of the judged tree when it answered one
//     (stageRendered, #4570).
//     ⛔ It holds this path and the split, nothing else (#1535):
//     `write-tree` on the serving repository's own index writes the WHOLE
//     index, so a file an operator `git add`-ed there by hand would ride
//     along in a tenant's commit, never judged by the generator.
//  3. The publish marker, naming the commit and every path it changes (the
//     tenant file, then the split's), before anything outside the
//     temporary index is touched.
//  4. The real index (the serving repository's own): the path's entry set
//     to the committed blob BEFORE HEAD moves, so a held index.lock refuses
//     the write as lock contention (ErrWriteOverloaded) while nothing is
//     published — rather than a published commit whose path the real index
//     still holds at the old blob (`git status` would show a staged revert
//     of the tenant's write, and an operator's next `git commit` would make
//     it). No other entry is read or written: a file staged out of band is
//     still staged after the write, committed or not.
//  5. The compare-and-swap (advanceHEAD).
//  6. The serving worktree: the tenant file written with content (the
//     blob's bytes), the split's paths brought up to the commit
//     (syncServingPaths); then the marker goes.
//
// NOT PUBLISHED — HEAD moved (ErrConflict), the ref update failed with the
// branch still at base (a timeout wraps ErrGitTimeout), the real index was
// locked, or any earlier step failed: the serving worktree was never
// touched, and the real index's entry is put back (unsyncIndexEntry). The
// marker goes once the entry is settled; when it cannot be, the marker
// stays and the next write (or startup) resets the entry
// (RecoverBatchPublish). One exception to "never touched": when HEAD moved
// outside tenant-api onto a commit that already holds the written blob (an
// outside `git commit` that took the synced real index), index and HEAD
// agree and the serving file alone is behind — it is brought up to HEAD,
// only while it still holds what it held before the write
// (alignServingToHEAD). The write still answers ErrConflict.
//
// A ref update that reports an error after HEAD reached the commit (git
// killed by its timeout once the ref was written) is published. One after
// which neither HEAD nor the branch can be read is
// *WriteOutcomeUnknownError (#3173): the real index is left as it is and
// the marker stays — RecoverBatchPublish settles the worktree and the index
// once the branch can be read. When step 6 fails after the publish, the
// write is still a success and the marker stays: the next write (or
// startup) brings the paths up. Caller holds w.mu.
func (w *Writer) gitCommitOnto(filePath, tenantID, authorEmail string, content []byte, split *RenderedSplit, base string, trailer ...string) (committed bool, err error) {
	loc, err := w.repo()
	if err != nil {
		return false, fmt.Errorf("locate the git dir: %w", err)
	}
	// The path as the index names it (top-level-relative): w.gitDir can be
	// a subdirectory of the repository (NewWriter roots git at conf.d when
	// no git dir is given), so the commands that take it run at the top.
	idxPath, err := w.indexPath(filePath)
	if err != nil {
		return false, err
	}
	// What the serving file holds before the write (nil: absent), for
	// alignServingToHEAD after an outside commit took our blob.
	prior, priorErr := readServing(filePath)
	// A serving file that exists is tracked (checkTenantFileClean passed on
	// it), and a tracked path is never ignored; only a new one is asked.
	if _, serr := os.Lstat(filePath); errors.Is(serr, fs.ErrNotExist) {
		if err := w.refuseIgnored(loc, idxPath); err != nil {
			return false, err
		}
	}
	if err := refuseBeyondSymlink(loc.top, idxPath); err != nil {
		return false, err
	}

	index := filepath.Join(loc.absGitDir,
		fmt.Sprintf("%s%d-%d", tempIndexPrefix, os.Getpid(), time.Now().UnixNano()))
	defer func() {
		_ = os.Remove(index)
		_ = os.Remove(index + ".lock")
	}()
	env := []string{"GIT_INDEX_FILE=" + index}
	if _, err := w.git(gitOpts{dir: w.gitDir, env: env}, "read-tree", base); err != nil {
		return false, err
	}
	committedEntry, err := w.stageJudged(loc, env, index, idxPath, filePath, content)
	if err != nil {
		return false, err
	}
	// Exit 0 means nothing differs from base — nothing to commit; any
	// failure counts as a difference. A read: its failure clears no lock.
	// --no-ext-diff / --no-textconv (#3175): no program from config or the
	// environment runs here, whatever --quiet does with them.
	if _, derr := w.git(gitOpts{dir: w.gitDir, env: env, readOnly: true},
		"diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv", base); derr == nil {
		return false, nil
	}
	// #4570: the split, into the temporary index only.
	renderedRels, err := w.stageRendered(w.gitDir, env, split)
	if err != nil {
		return false, err
	}
	tree, err := w.git(gitOpts{dir: w.gitDir, env: env, out: outStdoutQuiet}, "write-tree")
	if err != nil {
		return false, err
	}
	authorName, committerName, committerEmail := w.commitIdentity(authorEmail)
	out, err := w.git(gitOpts{dir: w.gitDir, out: outStdoutQuiet,
		// added to gitEnv's: no inherited pathspec setting
		env: []string{"GIT_AUTHOR_NAME=" + authorName, "GIT_AUTHOR_EMAIL=" + authorEmail,
			"GIT_COMMITTER_NAME=" + committerName, "GIT_COMMITTER_EMAIL=" + committerEmail}},
		"commit-tree", strings.TrimSpace(string(tree)), "-p", base, "-m", tenantCommitMessage(tenantID, trailer...))
	if err != nil {
		return false, err
	}
	commit := strings.TrimSpace(string(out))

	// Step 3: an atomic replace, so the marker is whole or absent. When it
	// fails, nothing outside the temporary index was touched.
	if err := w.writePublishMarker(commit, append([]string{idxPath}, renderedRels...)); err != nil {
		return false, fmt.Errorf("record the publish: %w", err)
	}

	// Step 4: committedEntry is the path's entry in the temporary index,
	// in `ls-files -s -z --full-name` form.
	zeroOID := strings.Repeat("0", len(commit))
	priorEntries, err := w.indexEntries(nil, filePath)
	if err != nil {
		w.removePublishMarker() // nothing touched yet
		return false, fmt.Errorf("read the index entry: %w", err)
	}
	notPublished := func() {
		settled, headHolds := w.unsyncIndexEntry(tenantID, filePath, idxPath, zeroOID, committedEntry, priorEntries)
		if !settled {
			return
		}
		// HEAD moved outside tenant-api onto a commit that holds this very
		// blob (an outside `git commit` took the synced real index): index
		// and HEAD agree, so the serving file is the one thing behind: it is
		// brought up here, or the tenant reads stale and every later write
		// is TENANT_FILE_DIRTY. When that fails the marker stays, but
		// RecoverBatchPublish only settles index entries for a commit that
		// was not published: the file is then left for the operator (the
		// failure is logged).
		if headHolds && !w.alignServingToHEAD(tenantID, filePath, content, prior, priorErr) {
			return
		}
		w.removePublishMarker()
	}
	if err := w.setIndexEntries(idxPath, zeroOID, committedEntry); err != nil {
		// update-index replaces the index whole under index.lock: a refusal
		// (a held lock) left it as it was; a timeout may not have.
		notPublished()
		return false, err
	}

	// Step 5.
	if w.hooks.beforeCASAdvance != nil {
		w.hooks.beforeCASAdvance()
	}
	adv := w.advanceHEAD("tenant-api: tenant/"+tenantID, base, commit)
	switch adv.state {
	case refUnmoved:
		// Nothing was published — a timeout included (it wraps
		// ErrGitTimeout: not committed, retry).
		notPublished()
		return false, fmt.Errorf("advance HEAD: %w", adv.err)
	case refMoved:
		notPublished()
		slog.Warn("gitops: HEAD moved before the judged write was published",
			"tenant", tenantID, "judged_base", base, "head", adv.now)
		return false, ErrConflict
	case refUnknown:
		slog.Error("gitops: HEAD unreadable after a failed HEAD update; whether the write was published is unknown — the publish marker is kept",
			"tenant", tenantID, "commit", commit, "path", idxPath, "error", adv.readErr)
		return false, &WriteOutcomeUnknownError{Commit: commit,
			Cause: fmt.Errorf("advance HEAD: %w; read the branch back: %w", adv.err, adv.readErr)}
	}
	if adv.err != nil {
		slog.Warn("gitops: HEAD update reported an error after it took effect",
			"tenant", tenantID, "commit", commit, "error", adv.err)
	}

	// Step 6. The real index already agrees with the commit for the tenant
	// file (step 4); the split's paths get theirs from syncServingPaths.
	if err := w.writeTenant(filePath, content, cfg.ConfDFileMode); err != nil {
		slog.Error("gitops: the write is published, but the serving worktree could not be brought up to it; the publish marker is kept for the next write",
			"tenant", tenantID, "commit", commit, "error", err)
		return true, nil
	}
	if err := w.syncServingPaths(commit, renderedRels); err != nil {
		slog.Error("gitops: the write is published, but the serving worktree could not be brought up to its split; the publish marker is kept for the next write",
			"tenant", tenantID, "commit", commit, "error", err)
		return true, nil
	}
	w.removePublishMarker()
	return true, nil
}

// stageJudged stages content at idxPath (filePath as the index names it)
// in the temporary index (env; index its file, already holding base) with
// `git add` itself, and returns the entry it made (`ls-files -s -z
// --full-name`). content is written to a scratch work tree beside the
// index (<index>.work, mirroring the top level; removed on return) and
// added from there with --work-tree, so the serving worktree is not
// touched while git applies every rule it applies to `git add`: the
// path's .gitattributes (read from the index — base's — since the scratch
// tree has none), core.autocrlf, an index entry that already holds CRLF
// (stored as it is), core.fileMode=false (the entry's mode kept). When the
// blob is not content itself, the write is refused (refuseStaged, naming
// filePath relative to w.gitDir). Caller holds w.mu.
func (w *Writer) stageJudged(loc repoLocs, env []string, index, idxPath, filePath string, content []byte) ([]byte, error) {
	work := index + tempWorkSuffix
	defer func() { _ = os.RemoveAll(work) }()
	scratch := filepath.Join(work, filepath.FromSlash(idxPath))
	if err := os.MkdirAll(filepath.Dir(scratch), 0o700); err != nil {
		return nil, fmt.Errorf("prepare the scratch work tree: %w", err)
	}
	if err := writeFileAtomic(scratch, content, cfg.ConfDFileMode); err != nil {
		return nil, fmt.Errorf("prepare the scratch work tree: %w", err)
	}
	if _, err := w.git(gitOpts{dir: work, env: env},
		"--git-dir="+loc.absGitDir, "--work-tree="+work, "add", "--", idxPath); err != nil {
		return nil, err
	}
	entry, err := w.indexEntries(env, filePath)
	if err != nil {
		return nil, fmt.Errorf("read the staged entry: %w", err)
	}
	oid := indexEntryOID(entry)
	if oid == "" {
		return nil, fmt.Errorf("the staged entry of %s is not one file: %q", idxPath, entry)
	}
	if oid == blobOID(loc.objectFormat, content) {
		return entry, nil
	}
	rel, err := filepath.Rel(w.gitDir, filePath)
	if err != nil {
		return nil, fmt.Errorf("locate a staged file: %w", err)
	}
	return nil, w.refuseStaged([]string{filepath.ToSlash(rel)})
}

// refuseBeyondSymlink refuses idxPath (top-level-relative) when a
// directory on the way to it is a symlink in the serving worktree under
// top, as `git add` refuses a path beyond a symbolic link: staged from the
// scratch work tree (stageJudged), where that directory is a real one, it
// would replace the link in the commit with a directory.
func refuseBeyondSymlink(top, idxPath string) error {
	dir := top
	parts := strings.Split(idxPath, "/")
	for _, part := range parts[:len(parts)-1] {
		dir = filepath.Join(dir, part)
		fi, err := os.Lstat(dir)
		if err != nil {
			if errors.Is(err, fs.ErrNotExist) {
				return nil
			}
			return fmt.Errorf("check the path to %s: %w", idxPath, err)
		}
		if fi.Mode()&fs.ModeSymlink != 0 {
			return fmt.Errorf("%s is beyond a symbolic link", idxPath)
		}
	}
	return nil
}

// refuseIgnored refuses a new tenant file at idxPath (top-level-relative)
// when the serving worktree's .gitignore covers it, as `git add` there
// refuses one: stageJudged adds from a scratch work tree, which holds no
// .gitignore of the serving worktree's.
func (w *Writer) refuseIgnored(loc repoLocs, idxPath string) error {
	_, err := w.git(gitOpts{dir: loc.top, readOnly: true, okExit: []int{1}}, "check-ignore", "-q", "--", idxPath)
	switch {
	case err == nil:
		return fmt.Errorf("%s is ignored by .gitignore: a new file there is not committed", idxPath)
	case exitCode(err) == 1:
		return nil
	}
	return err
}

// refuseIgnoredIn is refuseIgnored for the paths `git add` was given in
// the worktree dir: the refusal for the first of them a .gitignore there
// excludes (a tracked path never is), nil when none is or it cannot tell.
// Asked only after `git add` failed, so a write that stages costs nothing.
func (w *Writer) refuseIgnoredIn(dir string, paths []string) error {
	var in bytes.Buffer
	for _, p := range paths {
		in.WriteString(p + "\x00")
	}
	out, err := w.git(gitOpts{dir: dir, readOnly: true, okExit: []int{1}, out: outStdout, stdin: &in},
		"check-ignore", "-z", "--stdin")
	if err != nil {
		return nil
	}
	first, _, _ := bytes.Cut(out, []byte{0})
	if len(first) == 0 {
		return nil
	}
	return fmt.Errorf("%s is ignored by .gitignore: a new file there is not committed", first)
}

// blobOID is the id git gives a blob of content, unconverted, in a
// repository of objectFormat ("sha256", else SHA-1): the hash of
// "blob <size>\x00" followed by content.
func blobOID(objectFormat string, content []byte) string {
	h := sha1.New()
	if objectFormat == "sha256" {
		h = sha256.New()
	}
	fmt.Fprintf(h, "blob %d\x00", len(content))
	h.Write(content)
	return hex.EncodeToString(h.Sum(nil))
}

// unsyncIndexEntry settles the real index's entry for the written path
// after a write that did not publish (gitCommitOnto) and reports whether it
// is settled — false only when it could not be read or put back, and the
// publish marker must then stay for RecoverBatchPublish.
//
// The entry goes back to priorEntries only while it is still exactly the
// one the sync wrote and HEAD does not hold that blob. Between the sync and
// the ref update something outside can have changed it: an operator's `git
// add` of the path (theirs to keep), or a `git commit` that took the real
// index, our blob with it, and moved HEAD (putting the old entry back would
// stage a revert of that commit). Then the entry is left as it is. Best
// effort: the re-read and the update-index are two git calls with no
// index.lock held between them, so an outside `git add` landing in that gap
// is overwritten. Caller holds w.mu.
func (w *Writer) unsyncIndexEntry(tenantID, filePath, idxPath, zeroOID string, committedEntry, priorEntries []byte) (settled, headHolds bool) {
	now, err := w.indexEntries(nil, filePath)
	switch {
	case err != nil:
		slog.Error("gitops: could not read the index entry back after a write that did not commit",
			"tenant", tenantID, "error", err)
		return false, false
	case bytes.Equal(now, priorEntries):
		return true, false // never synced: the update-index was refused
	case !bytes.Equal(now, committedEntry):
		slog.Warn("gitops: the index entry changed outside tenant-api during a write that did not commit; left as it is",
			"tenant", tenantID, "path", idxPath)
		return true, false
	case w.headHoldsEntry(idxPath, committedEntry):
		slog.Warn("gitops: HEAD already holds the written blob; the index entry is left as it is",
			"tenant", tenantID, "path", idxPath)
		return true, true
	}
	if err := w.setIndexEntries(idxPath, zeroOID, priorEntries); err != nil {
		slog.Error("gitops: could not put the index entry back after a write that did not commit",
			"tenant", tenantID, "error", err)
		return false, false
	}
	return true, false
}

// readServing is the serving file's bytes, nil when there is none.
func readServing(filePath string) ([]byte, error) {
	b, err := os.ReadFile(filePath)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	return b, err
}

// alignServingToHEAD writes content — the blob HEAD now holds at filePath
// (headHoldsEntry; stageJudged made the blob content's bytes) — into the
// serving file after a write that did not publish because HEAD moved
// outside tenant-api onto a commit holding that blob, and reports whether
// the serving file agrees with HEAD afterwards. ⛔ Only while the serving
// file still holds what it held before the write (prior; nil: absent) — an
// operator's edit of it since is theirs and left as it is (reported as
// agreeing: the marker could not repair it either). false (the marker
// stays) when the file cannot be read or written. Caller holds w.mu.
func (w *Writer) alignServingToHEAD(tenantID, filePath string, content, prior []byte, priorErr error) bool {
	if priorErr != nil {
		slog.Error("gitops: HEAD moved onto the written blob, but the serving file could not be read before the write; left as it is",
			"tenant", tenantID, "error", priorErr)
		return false
	}
	now, err := readServing(filePath)
	if err != nil {
		slog.Error("gitops: HEAD moved onto the written blob, but the serving file could not be read; the publish marker is kept",
			"tenant", tenantID, "error", err)
		return false
	}
	if (now == nil) != (prior == nil) || !bytes.Equal(now, prior) {
		slog.Warn("gitops: HEAD moved onto the written blob, and the serving file changed outside tenant-api; left as it is",
			"tenant", tenantID)
		return true
	}
	if err := w.writeTenant(filePath, content, cfg.ConfDFileMode); err != nil {
		slog.Error("gitops: HEAD moved onto the written blob, but the serving file could not be brought up to it; the publish marker is kept",
			"tenant", tenantID, "error", err)
		return false
	}
	slog.Warn("gitops: HEAD moved outside tenant-api onto a commit holding the written blob; the serving file is brought up to it",
		"tenant", tenantID)
	return true
}

// headHoldsEntry reports whether HEAD's tree holds, at idxPath, the object
// of entry (one `ls-files -s -z` entry). false when it cannot tell.
func (w *Writer) headHoldsEntry(idxPath string, entry []byte) bool {
	meta, _, ok := bytes.Cut(entry, []byte("\t"))
	fields := strings.Fields(string(meta))
	if !ok || len(fields) < 2 {
		return false
	}
	// HEAD:<path> names a path from the top level, as the index does.
	out, err := w.git(readAt(w.gitDir), "rev-parse", "--verify", "-q", "HEAD:"+idxPath)
	return err == nil && strings.TrimSpace(string(out)) == fields[1]
}

// indexPath is filePath as the index names it: relative to the
// repository's top level (`rev-parse --show-prefix` — w.gitDir's own
// place under it — plus filePath relative to w.gitDir), slash-separated.
// `update-index --index-info` takes these paths and nothing else.
func (w *Writer) indexPath(filePath string) (string, error) {
	rel, err := filepath.Rel(w.gitDir, filePath)
	if err != nil {
		return "", fmt.Errorf("locate the index entry: %w", err)
	}
	loc, err := w.repo()
	if err != nil {
		return "", fmt.Errorf("locate the index entry: %w", err)
	}
	return pathpkg.Clean(loc.prefix + filepath.ToSlash(rel)), nil
}

// indexEntries is every entry an index holds for filePath (env selects a
// temporary one; nil the real one), `ls-files -s -z` output with
// top-level-relative names (--full-name) — the form setIndexEntries feeds
// back to `update-index --index-info`, whatever directory git ran in.
func (w *Writer) indexEntries(env []string, filePath string) ([]byte, error) {
	return w.git(gitOpts{dir: w.gitDir, env: env, readOnly: true, out: outStdout}, "ls-files", "-s", "-z", "--full-name", "--", filePath)
}

// setIndexEntries replaces every entry the real index holds for idxPath
// (top-level-relative, indexPath; all stages) with entries —
// indexEntries output; empty takes the path out of the index — in one
// `update-index --index-info`, under git's own index lock. zeroOID is the
// repository's all-zero object id. Caller holds w.mu.
func (w *Writer) setIndexEntries(idxPath, zeroOID string, entries []byte) error {
	// A mode-0 line removes the path, whatever stages it has.
	var in bytes.Buffer
	in.WriteString("0 " + zeroOID + "\t" + idxPath + "\x00")
	in.Write(entries)
	_, err := w.git(gitOpts{dir: w.gitDir, stdin: &in}, "update-index", "-z", "--index-info")
	return err
}
