package gitops

// The generator's verdict on a write (ADR-036 §4, #2903).
//
// Every Writer path that changes a conf.d file's content asks a
// WriteValidator before it commits: under the writer lock, with the full
// new content of every file it is about to write already computed, after
// the Go checks of that path, before anything is committed. The validator is
// the generator container (internal/generator): it judges base commit +
// writes with `generate-routes --validate --strict`, and a non-nil error
// refuses the write — nothing is committed, and nothing of the write is left
// in the serving tree.
//
// The paths (the list the #2903 test walks, writer_validator_test.go):
//
//   - write (Write / WriteIfUnchanged: PUT /tenants/{id}, and
//     PUT /tenants/{id}/custom-alerts, which commits through WriteIfUnchanged)
//   - WriteMerged
//   - WriteBatch (direct-mode tenant and group batches, sync and async)
//   - WritePRChecked (WritePR; PR-mode PUT /tenants/{id})
//   - WritePRBatch (PR-mode tenant and group batches)
//
// base is the commit the write lands on: the serving HEAD under the lock in
// direct mode, the commit the feature branch is cut from in PR mode.
//
// On a pass the validator may also return the split of the judged tree
// (Judgement.Rendered, #4570, rendered_split.go): every path above commits it
// in the same commit as the tenant files — direct single (gitCommitOnto, on
// its temporary index), direct batch and PR batch (commitStaging, in the
// staging worktree's index), PR single (gitCommitPaths on the feature
// branch) — and a direct write brings the split's paths up in the serving
// worktree once its commit is published.

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// ProposedFile is one file a write is about to commit: Path relative to
// conf.d (slash-separated, as the generator's `writes[].path`), Content the
// exact bytes that will be committed, Tenants the tenants the write is for
// (what makes a finding "related" to it).
type ProposedFile struct {
	Path    string
	Content []byte
	Tenants []string
}

// WriteValidator judges the conf.d tree at base with files written over it.
// A nil error lets the write commit those exact bytes; any error refuses it,
// and is returned to the Writer's caller unchanged. With a nil error it may
// return a Judgement: the key verdict on the write (ADR-038 decision 5,
// key_verdict.go), on which the Writer may still refuse it
// (keyVerdictRefusal), and the split of the judged tree the write commits
// with it (#4570, rendered_split.go). A nil Judgement, or nil fields, is
// none of them.
type WriteValidator interface {
	ValidateWrites(ctx context.Context, base string, files []ProposedFile) (*Judgement, error)
}

// SetValidator installs the validator every content-changing write asks
// (see the file comment). Set it once at startup, before the server serves.
//
// ⛔ IT IS REQUIRED (#1535). A Writer without one refuses every write that
// would change content, with ErrNoValidator, before anything is written:
// there is one commit path, the judged one. (There used to be a second,
// unjudged one for a nil validator — reached only by tests — that committed
// the whole index with `git commit` and kept every residue the judged path
// had been rid of.) Tests install a permissive one (gitopstest.Permissive).
func (w *Writer) SetValidator(v WriteValidator) { w.validator = v }

// ErrNoValidator is what a content-changing write is refused with when the
// Writer has no WriteValidator (SetValidator): nothing can judge it, so
// nothing is written. A wiring defect, never a client's.
var ErrNoValidator = errors.New("gitops: no write validator installed; refusing to write")

// errValidatorBase reports a write whose base commit could not be read for
// the validator: without it there is nothing to judge, so nothing is
// written.
var errValidatorBase = errors.New("cannot read the commit the write lands on")

// validateProposed asks the validator about files over base and renders
// its key verdict for ctx's caller (adviseKeyVerdict) — or refuses the
// write on it (*KeyVerdictError, keyVerdictRefusal); nothing when there is
// nothing to write, ErrNoValidator when no validator is installed. On a
// pass it also returns the split of the judged tree to commit with the write
// (nil: none), checked before anything is written (checkRenderedSplit:
// ErrRenderedSplitRefused). Caller holds w.mu, except a preview's
// (JudgePreview), which commits nothing.
func (w *Writer) validateProposed(ctx context.Context, base string, files []ProposedFile) (verdictAdvice, *RenderedSplit, error) {
	if len(files) == 0 {
		return verdictAdvice{}, nil, nil
	}
	if w.validator == nil {
		return verdictAdvice{}, nil, ErrNoValidator
	}
	j, err := w.validator.ValidateWrites(ctx, base, files)
	if err != nil {
		return verdictAdvice{}, nil, err
	}
	if j == nil {
		j = &Judgement{}
	}
	if refusal := keyVerdictRefusal(files, j.KeyVerdict); refusal != nil {
		return verdictAdvice{}, nil, refusal
	}
	if err := w.checkRenderedSplit(j.Rendered); err != nil {
		return verdictAdvice{}, nil, err
	}
	return adviseKeyVerdict(ctx, files, j.KeyVerdict), j.Rendered, nil
}

// sampleJudgedBase reads HEAD as the commit a single-tenant write is judged
// on and commits onto: the serving HEAD (direct mode) or the checked-out
// feature branch's HEAD — its branch point (PR mode, before anything is
// committed on it). Caller holds w.mu.
//
// ⛔ THE DIRECT WRITES CALL IT BEFORE THEY READ THE TENANT FILE (#1535 item
// 6), as WriteBatch samples headBefore before it copies the serving tree.
// Sampled after the reads, a commit made from outside the process between
// the read (the base_hash precondition, the merge base) and the sample
// became the judged base itself: the compare-and-swap then passed and the
// write overwrote that commit with 200. Sampled first, such a commit moves
// HEAD off the judged base and commitFileChange refuses with ErrConflict.
//
// The reads are of the serving worktree; that the tenant file there is
// what the judged base holds is checkTenantFileClean's, run right after
// this sample and before the read.
//
// The #3175 git driver re-check is not here but earlier, in
// lockTreeRecovered: in PR mode this sample comes after the checkout and the
// fetch, and a batch never takes it — both already ran git on files.
func (w *Writer) sampleJudgedBase() (string, error) {
	base, err := w.currentHEAD()
	if err != nil {
		return "", fmt.Errorf("%w: %v", errValidatorBase, err)
	}
	if w.afterBaseSample != nil {
		w.afterBaseSample()
	}
	return base, nil
}

// validateTenantFile is validateProposed for one tenant file under
// w.configDir, against base — the commit sampleJudgedBase returned — with
// the key verdict as lines of the write's notices, and the split to commit
// with the write (nil: none). Caller holds w.mu.
//
// The direct-mode caller hands base to commitFileChange, which commits only
// while HEAD is still base: w.mu keeps every in-process write out, but not a
// commit made from outside the process since the sample.
func (w *Writer) validateTenantFile(ctx context.Context, base, filePath, tenantID string, content []byte) ([]string, *RenderedSplit, error) {
	if w.afterTenantRead != nil {
		w.afterTenantRead()
	}
	if w.validator == nil {
		return nil, nil, ErrNoValidator
	}
	adv, split, err := w.validateProposed(ctx, base, []ProposedFile{{
		Path: confRelKey(w.configDir, filePath), Content: content, Tenants: []string{tenantID},
	}})
	if err != nil {
		return nil, nil, err
	}
	return adv.lines(), split, nil
}

// validateStaging is validateProposed for every file a batch changed in its
// staging tree, read back from there — the bytes commitStaging commits.
// On a pass it records them in st.validated, which commitStaging holds the
// staged blobs to (checkStagedAsValidated), and the split of the judged
// tree in st.rendered, which commitStaging commits with them; it returns
// the key verdict rendered for ctx's caller. Caller holds w.mu.
func (w *Writer) validateStaging(ctx context.Context, st *stagingTree, base string) (verdictAdvice, error) {
	if len(st.order) == 0 {
		return verdictAdvice{}, nil
	}
	if w.validator == nil {
		return verdictAdvice{}, ErrNoValidator
	}
	files := make([]ProposedFile, 0, len(st.order))
	validated := make(map[string][]byte, len(st.order))
	for _, rel := range st.order {
		content, err := os.ReadFile(filepath.Join(st.root, rel))
		if err != nil {
			return verdictAdvice{}, fmt.Errorf("read a batch file for the generator: %w", err)
		}
		path := filepath.ToSlash(rel)
		if st.rel != "." && st.rel != "" {
			path = strings.TrimPrefix(path, filepath.ToSlash(st.rel)+"/")
		}
		files = append(files, ProposedFile{Path: path, Content: content,
			Tenants: append([]string(nil), st.changed[rel]...)})
		validated[rel] = content
	}
	adv, split, err := w.validateProposed(ctx, base, files)
	if err != nil {
		return verdictAdvice{}, err
	}
	st.validated = validated
	st.rendered = split
	return adv, nil
}

// ErrContentNormalized is what a write is refused with (errors.Is) when git
// would commit other bytes than the ones the generator judged: a
// .gitattributes rule (eol, text, a clean filter…) rewrote a file as it was
// staged (ADR-036 §4 "驗的和寫的必須是同一份"). Nothing is committed. A
// validator that implements NormalizationRefuser answers it in its own
// terms instead; this is the fallback.
var ErrContentNormalized = errors.New("git attributes would commit other bytes than the ones the generator judged")

// NormalizationRefuser is implemented by a WriteValidator that renders the
// refusal of a write whose staged bytes differ from the judged ones itself
// (the generator gate: a non-retryable GENERATOR_REJECTED, counted). paths
// are the files concerned, as the caller staged them.
type NormalizationRefuser interface {
	RefuseNormalized(paths []string) error
}

// checkStagedAsValidated compares the blob staged in dir's index (env:
// the temporary index's GIT_INDEX_FILE, or nil) for every path in validated
// (a path as given to `git add` in dir) with the bytes the generator
// judged, and refuses the write (see ErrContentNormalized) when one
// differs. Every commit is judged (#1535), so an empty validated is a
// caller's defect, refused rather than checking nothing. Caller holds w.mu.
func (w *Writer) checkStagedAsValidated(dir string, env []string, validated map[string][]byte) error {
	if len(validated) == 0 {
		return errors.New("gitops: commit without the bytes the generator judged")
	}
	var changed []string
	for p, want := range validated {
		rel := p
		if filepath.IsAbs(p) {
			r, err := filepath.Rel(dir, p)
			if err != nil {
				return fmt.Errorf("locate a staged file: %w", err)
			}
			rel = r
		}
		got, err := w.git(gitOpts{dir: dir, env: env, readOnly: true, out: outStdout}, "cat-file", "blob", ":./"+filepath.ToSlash(rel))
		if err != nil {
			return fmt.Errorf("read a staged file back: %w", err)
		}
		if !bytes.Equal(got, want) {
			changed = append(changed, filepath.ToSlash(rel))
		}
	}
	if len(changed) == 0 {
		return nil
	}
	sort.Strings(changed)
	return w.refuseStaged(changed)
}

// refuseStaged is the refusal of a write whose staged bytes at paths are not
// the ones the generator judged: the validator's own (NormalizationRefuser),
// else ErrContentNormalized. checkStagedAsValidated's for the tenant files,
// checkRenderedStaged's for the split.
func (w *Writer) refuseStaged(paths []string) error {
	if r, ok := w.validator.(NormalizationRefuser); ok {
		return &normalizedRefusal{err: r.RefuseNormalized(paths)}
	}
	return fmt.Errorf("%w: %s", ErrContentNormalized, strings.Join(paths, ", "))
}

// stagedRefusal reports whether err is a refusal of what would be staged,
// answered as it is (never wrapped as a git failure): checkStagedAsValidated's
// (ErrContentNormalized, or what the validator's RefuseNormalized returned,
// marked by normalizedRefusal), or a split that cannot be committed
// (ErrRenderedSplitRefused, refuseSplit).
func (w *Writer) stagedRefusal(err error) bool {
	var n *normalizedRefusal
	return errors.Is(err, ErrContentNormalized) || errors.As(err, &n) ||
		errors.Is(err, ErrRenderedSplitRefused)
}

// normalizedRefusal carries a NormalizationRefuser's error through the
// commit path unchanged (Unwrap), marked as the staged-bytes refusal.
type normalizedRefusal struct{ err error }

func (e *normalizedRefusal) Error() string { return e.err.Error() }
func (e *normalizedRefusal) Unwrap() error { return e.err }

// restoreFromHEAD puts the serving file filePath back as HEAD has it after
// a write that did not commit (removed when HEAD has no such file). It
// touches the worktree only: since #1535 a direct write builds its commit
// in a temporary index and gitCommitOnto puts the real index's entry back
// itself, so the real index holds what it held before the write — an
// operator's staged change to this very path included — and resetting it
// here would destroy that. `git restore --worktree` writes the file as a
// checkout would (smudge, eol); when it fails (an index.lock, a timeout)
// the file is written from HEAD's blob directly, which needs no lock — the
// serving file is what the exporter and every later read see.
// Caller holds w.mu.
func (w *Writer) restoreFromHEAD(filePath string) error {
	out, err := w.git(readAt(w.gitDir), "ls-tree", "--name-only", "HEAD", "--", filePath)
	if err != nil {
		return fmt.Errorf("read HEAD's entry: %w", err)
	}
	if len(bytes.TrimSpace(out)) == 0 {
		if err := os.Remove(filePath); err != nil && !os.IsNotExist(err) {
			return err
		}
		return nil
	}
	// restore takes no GIT_LITERAL_PATHSPECS (literalPathspecs' list is
	// closed): the path is made literal itself.
	_, rerr := w.git(writeAt(w.gitDir), "restore", "--source=HEAD", "--worktree", "--", literalPathspec(filePath))
	if rerr == nil {
		return nil
	}
	rerr = fmt.Errorf("restore: %w", rerr)
	rel, err := filepath.Rel(w.gitDir, filePath)
	if err != nil {
		return errors.Join(err, rerr)
	}
	blob, err := w.git(readAt(w.gitDir), "cat-file", "blob", "HEAD:./"+filepath.ToSlash(rel))
	if err != nil {
		return errors.Join(fmt.Errorf("read HEAD's blob: %w", err), rerr)
	}
	if err := writeFileAtomic(filePath, blob, cfg.ConfDFileMode); err != nil {
		return errors.Join(err, rerr)
	}
	return rerr
}

// unchangedFile is the no-op rule of the single-file writes (Write and
// WriteMerged, #2903): content changes nothing when it is byte-identical to
// the serving file (existing; nil when there is none). That the serving
// file is what the judged base holds is checkTenantFileClean's, which both
// writes ran before they read it (#1535 item 6): git compares the two
// itself, .gitattributes normalisation included, so no byte compare with
// HEAD's blob is needed here — that one called a CRLF checkout of an LF
// blob changed. When it holds, the write is a success with nothing
// committed and the generator not asked (the tree it would judge is the
// base's own).
func (w *Writer) unchangedFile(filePath string, existing []byte, content string) bool {
	return existing != nil && string(existing) == content
}

// CheckHEAD reports whether the Writer's git dir has a readable HEAD — the
// commit every tenant write samples first (sampleJudgedBase). When it does
// not (conf.d is not a git repository, or HEAD is broken), every write
// fails there with a server error, before any verdict on its body. For a
// startup warning.
func (w *Writer) CheckHEAD() error {
	_, err := w.currentHEAD()
	return err
}
