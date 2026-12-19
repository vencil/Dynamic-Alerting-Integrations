package gitops

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"os"
	"path/filepath"
	"strings"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// publishBatch makes a batch's commit the serving state, in the order every
// direct write publishes in (ADR-036 §4; gitCommitOnto): record the paths
// in the publish marker, advance the serving branch from headBefore to
// commit with a compare-and-swap (advanceHEAD), THEN bring those paths in
// the serving worktree up to it — atomically per file, as every write does
// — reset their index entries, and drop the marker. The paths are the
// batch's and the ones its split changed (st.renderedRels, #4570). Caller
// holds w.mu.
//
// ⚠️ THE GUARANTEE IS "NEVER UNCOMMITTED", NOT "NEVER MIXED". A reader never
// sees content no commit holds; while the files are brought up one by one it
// can see some of the batch's files new and others still old — every one of
// them committed content. A process killed between the ref update and the
// file sync leaves the worktree behind the branch; the marker makes the next
// writer (or startup, RecoverBatchPublish) reset those paths to the branch.
//
// A ref update that reports an error is decided by where the branch is
// afterwards (advanceHEAD): at commit, published; at headBefore, nothing
// written (the marker goes; a timeout wraps ErrGitTimeout); elsewhere,
// ErrConflict. When neither can be read, *WriteOutcomeUnknownError and the
// marker STAYS: if the branch did move, the marker is the only record of
// which serving paths are behind it, and RecoverBatchPublish (the next
// write, or startup) decides once the branch can be read.
func (w *Writer) publishBatch(st *stagingTree, headBefore, commit string) error {
	rels := append(append([]string(nil), st.order...), st.renderedRels...)
	if err := w.writePublishMarker(commit, rels); err != nil {
		return fmt.Errorf("record the batch publish: %w", err)
	}
	adv := w.advanceHEAD("tenant-api: batch", headBefore, commit)
	switch adv.state {
	case refPublished:
		if adv.err != nil {
			// The ref moved although git reported an error: it is published.
			slog.Warn("gitops: batch ref update reported an error after it took effect", "commit", commit, "error", adv.err)
		}
	case refUnmoved:
		// The ref did not move: nothing written.
		w.removePublishMarker()
		return fmt.Errorf("advance the serving branch: %w", adv.err)
	case refMoved:
		w.removePublishMarker()
		slog.Warn("gitops: serving branch moved outside tenant-api during a batch — nothing written",
			"expected", headBefore, "actual", adv.now)
		return ErrConflict
	default:
		slog.Error("gitops: the serving branch cannot be read after a failed batch ref update; whether the batch was published is unknown — the publish marker is kept",
			"commit", commit, "error", adv.err, "read_error", adv.readErr)
		return &WriteOutcomeUnknownError{Commit: commit,
			Cause: fmt.Errorf("advance the serving branch: %w; read the branch back: %w", adv.err, adv.readErr)}
	}
	// From here on the batch IS committed; a failure leaves the marker, so the
	// next write (or startup) brings the worktree up to the branch.
	if w.hooks.beforeBatchSync != nil {
		if err := w.hooks.beforeBatchSync(); err != nil {
			return &BatchCommittedError{Commit: commit, Cause: err}
		}
	}
	if err := w.syncServingPaths(commit, rels); err != nil {
		return &BatchCommittedError{Commit: commit, Cause: err}
	}
	w.removePublishMarker()
	return nil
}

// publishMarkerName is the publish marker, in the common git dir: the commit
// a direct write is publishing on its first line, then its paths (relative
// to the top level), one per line. It is written before anything outside
// the commit is touched and removed once the serving repository agrees with
// the outcome (gitCommitOnto, publishBatch). The name predates the
// single-tenant write's use of it (#3173) and stays, so a marker an older
// process left is still found.
const publishMarkerName = "tenant-api-batch-publish"

// legacyServingWritten and legacyNoCommit are the first-line words of a
// marker an older process left for a single-tenant write that wrote the
// serving file BEFORE its commit: "<commit> serving-written", or
// "- serving-written" when it stopped before it had a commit. Nothing
// writes them any more; RecoverBatchPublish still reads them, because such
// a marker can be on the volume at upgrade, and its serving file can hold a
// write that was never published.
const (
	legacyServingWritten = "serving-written"
	legacyNoCommit       = "-"
)

func (w *Writer) publishMarkerPath() (string, error) {
	dir, err := w.batchWorktreesDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(filepath.Dir(dir), publishMarkerName), nil
}

func (w *Writer) writePublishMarker(commit string, rels []string) error {
	p, err := w.publishMarkerPath()
	if err != nil {
		return err
	}
	return writeFileAtomic(p, []byte(commit+"\n"+strings.Join(rels, "\n")+"\n"), 0o644)
}

// indexHoldsUnpublished reports whether the real index's entry for rel
// (top-level-relative; serving its absolute name) is still the blob commit
// holds for rel while HEAD holds something else — gitCommitOnto's index
// sync for a commit that was not published, left in place.
func (w *Writer) indexHoldsUnpublished(commit, rel, serving string) (bool, error) {
	ours, err := w.git(readAt(w.gitDir), "ls-tree", "-z", "--full-tree", commit, "--", rel)
	if err != nil {
		return false, fmt.Errorf("look up %s in %s: %w", rel, commit, err)
	}
	oid := treeEntryOID(ours)
	if oid == "" {
		return false, nil
	}
	entry, err := w.indexEntries(nil, serving)
	if err != nil {
		return false, fmt.Errorf("read the index entry of %s: %w", rel, err)
	}
	if indexEntryOID(entry) != oid {
		return false, nil
	}
	head, err := w.git(readAt(w.gitDir), "ls-tree", "-z", "--full-tree", "HEAD", "--", rel)
	if err != nil {
		return false, fmt.Errorf("look up %s in HEAD: %w", rel, err)
	}
	return treeEntryOID(head) != oid, nil
}

// parsePublishMarker reads a publish marker: the commit alone on the first
// line (every marker this version writes, and a batch's from before), or a
// legacy single-tenant one (legacyServingWritten: legacy is true; commit is
// "" for legacyNoCommit). An unknown word after the commit is an error,
// not a marker to drop: reading a marker from a newer format as a batch's
// would drop it without putting anything back. So is legacyNoCommit
// without legacyServingWritten.
func parsePublishMarker(raw []byte) (commit string, rels []string, legacy bool, err error) {
	lines := strings.Split(strings.TrimSpace(string(raw)), "\n")
	fields := strings.Fields(lines[0])
	switch {
	case len(fields) == 1 && fields[0] != legacyNoCommit:
	case len(fields) == 2 && fields[1] == legacyServingWritten:
		legacy = true
	default:
		return "", nil, false, fmt.Errorf("unrecognised publish marker first line %q", lines[0])
	}
	commit = fields[0]
	if commit == legacyNoCommit {
		commit = ""
	}
	return commit, lines[1:], legacy, nil
}

func (w *Writer) removePublishMarker() {
	if p, err := w.publishMarkerPath(); err == nil {
		if err := os.Remove(p); err != nil && !errors.Is(err, fs.ErrNotExist) {
			slog.Warn("gitops: could not remove the publish marker", "path", p, "error", err)
		}
	}
}

// syncServingPaths writes each path's content at commit into the serving
// worktree (writeServingFiles) and resets its index entry to HEAD. An empty
// set is a no-op (a bare `git reset --` would reset the whole index).
func (w *Writer) syncServingPaths(commit string, rels []string) error {
	serving, err := w.writeServingFiles(commit, rels)
	if err != nil || len(serving) == 0 {
		return err
	}
	if _, err := w.git(writeAt(w.gitDir), append([]string{"reset", "-q", "--"}, serving...)...); err != nil {
		return fmt.Errorf("update the serving index: %w", err)
	}
	return nil
}

// gitSymlinkMode is the tree-entry mode git records a symlink with.
const gitSymlinkMode = "120000"

// lsTreeEntry is the mode and object id of the one entry `ls-tree -z`
// printed (`<mode> SP <type> SP <oid> TAB <path> NUL`).
func lsTreeEntry(listed []byte) (mode, oid string, ok bool) {
	meta, _, found := strings.Cut(string(listed), "\t")
	if !found {
		return "", "", false
	}
	fields := strings.Fields(meta)
	if len(fields) != 3 || fields[1] != "blob" {
		return "", "", false
	}
	return fields[0], fields[2], true
}

// writeServingFiles writes each path's content at commit into the serving
// worktree (writeFileAtomic, its directory created when missing — a split's
// first shard, #4570; a symlink entry as a symlink, writeSymlinkAtomic) and
// returns their absolute names; the index is not
// touched. A path commit does not have — the branch moved on and deleted it
// after an interrupted publish, or a split's shard the commit removed
// (#4570) — is removed from the worktree, not treated as an error:
// otherwise the publish marker naming it could never be cleared and every
// later write would fail on it.
func (w *Writer) writeServingFiles(commit string, rels []string) ([]string, error) {
	if len(rels) == 0 {
		return nil, nil
	}
	loc, err := w.repo()
	if err != nil {
		return nil, fmt.Errorf("locate the serving worktree: %w", err)
	}
	serving := make([]string, len(rels))
	for i, rel := range rels {
		serving[i] = filepath.Join(loc.top, filepath.FromSlash(rel))
		// ⛔ Only a POSITIVE "not in this commit" deletes: ls-tree exits 0
		// with no output. Any failure (a missing object, a timeout, a lock)
		// is an error — `cat-file -e` fails the same way for a corrupt tree
		// as for an absent path, and deleting a committed file on a broken
		// repository cannot be undone. The marker stays for the next try.
		listed, err := w.git(readAt(w.gitDir), "ls-tree", "-z", "--full-tree", commit, "--", filepath.ToSlash(rel))
		if err != nil {
			return nil, fmt.Errorf("look up %s in %s: %w", filepath.ToSlash(rel), commit, err)
		}
		if len(listed) == 0 {
			if err := os.Remove(serving[i]); err != nil && !errors.Is(err, fs.ErrNotExist) {
				return nil, fmt.Errorf("update the serving worktree: %w", err)
			}
			continue
		}
		// The entry's type and its content come from the one ls-tree line
		// (`<mode> <type> <oid>\t<path>`): reading the blob by its object id,
		// not by commit:path again, keeps them from two different trees when
		// the ref commit names moves in between (an operator's git on the
		// same volume).
		mode, oid, ok := lsTreeEntry(listed)
		if !ok {
			return nil, fmt.Errorf("look up %s in %s: unexpected ls-tree output %q", filepath.ToSlash(rel), commit, listed)
		}
		content, err := w.git(readAt(w.gitDir), "cat-file", "blob", oid)
		if err == nil {
			err = os.MkdirAll(filepath.Dir(serving[i]), 0o755)
		}
		if err == nil {
			// A symlink in the commit (mode 120000; its blob is the link's
			// target) becomes a symlink, as `git checkout` makes it: the
			// serving worktree is the commit checked out.
			if mode == gitSymlinkMode {
				err = writeSymlinkAtomic(serving[i], string(content))
			} else {
				err = writeFileAtomic(serving[i], content, cfg.ConfDFileMode)
			}
		}
		if err != nil {
			return nil, fmt.Errorf("update the serving worktree: %w", err)
		}
	}
	return serving, nil
}

// RecoverBatchPublish settles a publish the publish marker records as
// unfinished — a batch's or a single-tenant direct write's — once HEAD can
// be read:
//
//   - PUBLISHED (HEAD is the marker's commit or descends from it): the
//     paths it names are reset to HEAD, worktree and index — a write that a
//     crash (or a failed file sync) interrupted between the branch update
//     and the worktree update, or whose ref update took effect although
//     neither HEAD nor the branch could be read back.
//   - NOT PUBLISHED: the serving worktree was never touched. A path whose
//     real-index entry still names the blob the commit holds for it (while
//     HEAD does not: indexHoldsUnpublished) is reset to HEAD — a
//     single-tenant write syncs the real index before its ref update
//     (gitCommitOnto) and could not put it back; any other entry is an
//     operator's and left as it is.
//   - LEGACY (legacyServingWritten, left by an older version that wrote the
//     serving file before its commit): when not published, the serving
//     file can still hold the write, so each path is first put back as
//     HEAD has it (restoreServingFromHEAD: a checkout of HEAD's entry, its
//     type kept, or removed when HEAD has none; the index untouched);
//     otherwise the tenant would stay
//     TENANT_FILE_DIRTY for every later write. Without a commit
//     (legacyNoCommit) the index was never synced and is not touched.
//
// ⛔ Only a POSITIVE answer decides, and any failure — HEAD still
// unreadable, a failed ancestry check, a sync that fails — keeps the marker
// and blocks writes (markerBlocksWrites) for the next try. It only touches
// the marker's own paths — the write's conf.d files and, when it committed
// the generator's split (#4570), the split's paths beside conf.d — never an
// uncommitted edit of any other file. Called at startup and, under the
// writer lock, before every write's first read of the tree
// (lockTreeRecovered); a no-op when there is no marker.
func (w *Writer) RecoverBatchPublish() error {
	p, err := w.publishMarkerPath()
	if err != nil {
		return nil // no git repository: nothing was ever published
	}
	raw, err := os.ReadFile(p)
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil {
		return markerBlocksWrites(p, fmt.Errorf("read the publish marker: %w", err))
	}
	commit, rels, legacy, err := parsePublishMarker(raw)
	if err != nil {
		return markerBlocksWrites(p, err)
	}
	if commit == "" {
		// A legacy single-tenant write stopped before it had a commit:
		// nothing was published and the real index was never synced. Only
		// the serving file is put back.
		if err := w.restoreServingFromHEAD(rels); err != nil {
			return markerBlocksWrites(p, fmt.Errorf("put back a write that was not committed: %w", err))
		}
		slog.Warn("gitops: put the serving worktree back to the branch after a write that stopped before its commit",
			"paths", len(rels))
		w.removePublishMarker()
		return nil
	}
	head, err := w.currentHEAD()
	if err != nil {
		return markerBlocksWrites(p, fmt.Errorf("read HEAD to recover an interrupted publish: %w", err))
	}
	published := head == commit
	if !published {
		// ⛔ Only a POSITIVE answer decides: dropping the marker without a
		// sync on a failed check (a timeout, a lock, a missing object) would
		// lose the only record of which paths are behind the branch.
		if published, err = w.isAncestor(commit, head); err != nil {
			return markerBlocksWrites(p, fmt.Errorf("recover an interrupted publish: %w", err))
		}
	}
	if published {
		if err := w.syncServingPaths("HEAD", rels); err != nil {
			return markerBlocksWrites(p, fmt.Errorf("recover an interrupted publish: %w", err))
		}
		slog.Warn("gitops: brought the serving worktree up to the branch after an interrupted publish",
			"commit", commit, "paths", len(rels))
		w.removePublishMarker()
		return nil
	}
	if legacy {
		if err := w.restoreServingFromHEAD(rels); err != nil {
			return markerBlocksWrites(p, fmt.Errorf("put back a write that was not published: %w", err))
		}
		slog.Warn("gitops: put the serving worktree back to the branch after a write that was not published",
			"commit", commit, "paths", len(rels))
	}
	if err := w.resetUnpublishedEntries(commit, rels); err != nil {
		return markerBlocksWrites(p, fmt.Errorf("put back a write that was not published: %w", err))
	}
	w.removePublishMarker()
	return nil
}

// restoreServingFromHEAD puts each path in rels (top-level-relative) back
// in the serving worktree as HEAD has it, the index untouched: `git restore
// --source=HEAD --worktree` writes it as a checkout would, so an entry HEAD
// holds as a symbolic link — a dangling one included — comes back as that
// link, not as a regular file holding its target (writeServingFiles' raw
// blob write), which git would then report modified. A path HEAD does not
// have is removed (a link itself, not what it points to). ⛔ As in
// writeServingFiles, only a POSITIVE "not in HEAD" (ls-tree exits 0 with no
// output) deletes; every git failure is an error and keeps the marker.
func (w *Writer) restoreServingFromHEAD(rels []string) error {
	if len(rels) == 0 {
		return nil
	}
	loc, err := w.repo()
	if err != nil {
		return fmt.Errorf("locate the serving worktree: %w", err)
	}
	var restore []string
	for _, rel := range rels {
		serving := filepath.Join(loc.top, filepath.FromSlash(rel))
		listed, err := w.git(readAt(w.gitDir), "ls-tree", "-z", "--full-tree", "HEAD", "--", filepath.ToSlash(rel))
		if err != nil {
			return fmt.Errorf("look up %s in HEAD: %w", filepath.ToSlash(rel), err)
		}
		if len(listed) == 0 {
			if err := os.Remove(serving); err != nil && !errors.Is(err, fs.ErrNotExist) {
				return fmt.Errorf("update the serving worktree: %w", err)
			}
			continue
		}
		// restore takes no GIT_LITERAL_PATHSPECS (literalPathspecs' list is
		// closed): each path is made literal itself.
		restore = append(restore, literalPathspec(serving))
	}
	if len(restore) == 0 {
		return nil
	}
	if _, err := w.git(writeAt(w.gitDir), append([]string{"restore", "--source=HEAD", "--worktree", "--"}, restore...)...); err != nil {
		return fmt.Errorf("restore the serving worktree from HEAD: %w", err)
	}
	return nil
}

// resetUnpublishedEntries resets to HEAD the real-index entry of each path
// in rels (top-level-relative) that still names the blob commit — a write
// that was not published — holds for it while HEAD does not
// (indexHoldsUnpublished); every other entry is left as it is. Every git
// failure is an error.
func (w *Writer) resetUnpublishedEntries(commit string, rels []string) error {
	loc, err := w.repo()
	if err != nil {
		return fmt.Errorf("locate the serving worktree: %w", err)
	}
	var reset []string
	for _, rel := range rels {
		serving := filepath.Join(loc.top, filepath.FromSlash(rel))
		pending, err := w.indexHoldsUnpublished(commit, rel, serving)
		if err != nil {
			return err
		}
		if pending {
			reset = append(reset, serving)
		}
	}
	if len(reset) == 0 {
		return nil
	}
	if _, err := w.git(writeAt(w.gitDir), append([]string{"reset", "-q", "--"}, reset...)...); err != nil {
		return fmt.Errorf("reset the serving index: %w", err)
	}
	return nil
}

// treeEntryOID is the object id of the one entry `ls-tree -z` printed
// ("<mode> <type> <oid>\t<path>\x00"), "" when there is not exactly one.
func treeEntryOID(out []byte) string {
	entries := bytes.Split(bytes.TrimSuffix(out, []byte{0}), []byte{0})
	if len(out) == 0 || len(entries) != 1 {
		return ""
	}
	meta, _, _ := bytes.Cut(entries[0], []byte("\t"))
	if f := strings.Fields(string(meta)); len(f) == 3 {
		return f[2]
	}
	return ""
}

// indexEntryOID is the object id of the one stage-0 entry `ls-files -s -z`
// printed ("<mode> <oid> <stage>\t<path>\x00"), "" when there is not
// exactly one (absent, or a conflict's stages).
func indexEntryOID(out []byte) string {
	entries := bytes.Split(bytes.TrimSuffix(out, []byte{0}), []byte{0})
	if len(out) == 0 || len(entries) != 1 {
		return ""
	}
	meta, _, _ := bytes.Cut(entries[0], []byte("\t"))
	if f := strings.Fields(string(meta)); len(f) == 3 && f[2] == "0" {
		return f[1]
	}
	return ""
}

// markerBlocksWrites makes a recovery failure actionable: while it fails,
// every write fails with it (lockTreeRecovered), so the error names the
// marker and the way out.
func markerBlocksWrites(marker string, err error) error {
	return fmt.Errorf("%w (writes are blocked until the publish marker %s is resolved; "+
		"if its commit is gone, remove the marker after checking the serving worktree against the branch)", err, marker)
}

// isAncestor reports whether commit is an ancestor of head
// (`git merge-base --is-ancestor`). Exit 0 is yes and exit 1 is a positive
// no; any other failure — a deadline kill, a missing object, a lock — is an
// error, never a "no".
func (w *Writer) isAncestor(commit, head string) (bool, error) {
	_, err := w.git(gitOpts{dir: w.gitDir, readOnly: true, okExit: []int{1}}, "merge-base", "--is-ancestor", commit, head)
	switch {
	case err == nil:
		return true, nil
	case exitCode(err) == 1:
		return false, nil
	}
	return false, err
}
