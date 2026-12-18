package gitops

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"strings"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// PutRequest is one whole-file write of a tenant's config: Body replaces the
// tenant's file, whatever its spelling on disk (Put, PutPR).
//
// BaseHash, when not "", is the optimistic-concurrency precondition (direct
// mode only): the tenant file must still hash to it at the moment of the
// write, or nothing is written and *PreconditionError (errors.Is
// ErrPrecondition) is returned. It is compared against cfg.ComputeSourceHash
// of the raw on-disk bytes, i.e. exactly the `source_hash` GET /tenants/{id}
// reports. The check runs INSIDE the writer lock, on the file resolved there
// and before the body is validated and committed, so it is the authoritative
// one: a caller that also compares hashes in its handler is doing a cheap
// early rejection, not concurrency control — that comparison reads the file
// outside the lock, leaving a window in which another write can land between
// the read and the commit.
//
// RequireBase makes the precondition mandatory: an empty BaseHash is then
// refused with *PreconditionError rather than treated as "no precondition".
// A caller whose write is only correct on the bytes it read (the
// custom-alerts merge) sets it, so that a hash variable that happens to be
// empty cannot degrade into an unconditional overwrite.
//
// Check, when not nil, is the caller's TreeCheck, run under the writer lock
// after the tenant's file is resolved — and after the precondition — before
// the body is validated and written (ADR-027 §7: PUT's scope and label
// verdict; its gates outside the lock read a tree an earlier queued write may
// still change).
//
// The zero BaseHash, RequireBase and Check is an unconditional write.
type PutRequest struct {
	TenantID    string
	Author      string // the commit's author email
	Body        string // the tenant file's full new content (YAML)
	BaseHash    string
	RequireBase bool
	Check       TreeCheck
}

// Put validates, persists, and commits a tenant's config YAML (direct mode).
//
// Flow (steps 6–8 live in commitFileChange):
//  1. Pre-flight: validateBodyOnly — body-shaped defects only, no tree read
//  2. Admission (single-writer token), then lock the tree and, before any
//     read of it, leave a stranded PR branch (lockTreeOnBase, #1723); then
//     sample HEAD as the judged base, before any read of the tenant file
//     (sampleJudgedBase, #1535 item 6)
//  3. Resolve the tenant's file, under the lock (#1673 / #2078)
//  4. req.BaseHash precondition on that file, then req.Check
//  5. validate, under the lock — the authoritative verdict and the
//     notices returned (#1681); then the generator's verdict on the judged
//     base (validateTenantFile, #2903 — required, #1535)
//  6. Commit the judged bytes at that path alone onto the judged base from
//     a temporary index, sync the real index entry, advance HEAD by
//     compare-and-swap, and only then write the file resolved in step 3
//     (gitCommitOnto, #1535)
//  7. onWrite callback (e.g. SSE broadcast)
//
// notices carries the advisory deprecation channel (#1231 1b): non-blocking
// deprecated-key alias advisories from validate(), meaningful ONLY when err is
// nil — handlers surface them in the 200 response so the author sees the
// migration signal on the very write that succeeded with an old spelling.
func (w *Writer) Put(ctx context.Context, req PutRequest) (notices []string, err error) {
	if req.RequireBase && req.BaseHash == "" {
		return nil, &PreconditionError{TenantID: req.TenantID, Expected: "", Current: ""}
	}
	return w.write(ctx, req.TenantID, req.Author, req.Body, req.BaseHash, req.Check)
}

// afterResolveStep is resolvePut's step 3 for a write and for its preview
// (PreviewPut): one copy, so the preview of a request judges what the write
// would. First the optimistic-concurrency precondition — a caller whose base
// is stale hears ErrPrecondition (refresh and retry), not a validation verdict
// about a file it has not seen; it runs after the git-managed refusal (#3064,
// see resolvePut) — then check, the caller's TreeCheck on the serving tree.
// An empty baseHash asks for no precondition; nil for both is nil.
func (w *Writer) afterResolveStep(tenantID, baseHash string, check TreeCheck) func(existing []byte, exists bool) error {
	if baseHash == "" && check == nil {
		return nil
	}
	return func(existing []byte, exists bool) error {
		if baseHash != "" {
			// The bytes resolvePut read, the same bytes the rest of the
			// write or preview judges: a second read could see another file.
			// No file yet leaves current empty → mismatch.
			var current string
			if exists {
				current = cfg.ComputeSourceHash(existing)
			}
			if current != baseHash {
				return &PreconditionError{TenantID: tenantID, Expected: baseHash, Current: current}
			}
		}
		if check != nil {
			return check(w.configDir)
		}
		return nil
	}
}

// write is Put's body. baseHash is empty for an unconditional write; check,
// when not nil, is the caller's TreeCheck on the serving tree. The body replaces the tenant's file whole: the
// file is the tenant's alone (#3064; a git-managed one is refused in
// resolvePut).
func (w *Writer) write(ctx context.Context, tenantID, authorEmail, yamlContent, baseHash string, check TreeCheck) (notices []string, err error) {
	// Step 0: reserved-id backstop (defense-in-depth; see guardTenantID).
	if err := guardTenantID(tenantID); err != nil {
		return nil, err
	}
	// Step 1: PRE-FLIGHT, body only — the same validateBodyOnly PutPR's
	// pre-flight runs, and for the same reason.
	//
	// ⛔ NOTHING HERE MAY READ THE TREE. Every write queued ahead of this one
	// may change conf.d before this one runs, so a verdict taken on the tree
	// now is a verdict on a tree the write does not land on, in both
	// directions (#1681):
	//
	//   - BYPASS: a stale verdict on the tenant's file (whether it is
	//     API-managed, #3064) still admits a write to a file an earlier write
	//     made git-managed.
	//   - OVER-REJECT: a stale #2078 walk (resolveTenantFilePath) or verdict refuses
	//     a write that is legal where it lands — an id whose other declaration
	//     an earlier write is about to remove, or a base-hash precondition
	//     that is stale and should hear ErrPrecondition, not a validation verdict.
	//
	// What is left — is this body well-formed? — cannot go stale, and
	// rejecting it here keeps a bad body from consuming the single-writer
	// token. Step 3 is the authoritative run.
	if errs := validateBodyOnly(tenantID, yamlContent); len(errs) > 0 {
		return nil, fmt.Errorf("%w: %s", ErrValidation, strings.Join(errs, "; "))
	}

	// Step 2: load-shedding admission (TRK-320) before w.mu.
	if err := w.acquireWrite(ctx); err != nil {
		return nil, err
	}
	defer w.releaseWrite()

	// #1723: the branch check runs before Step 3 reads the tree — on a stranded
	// PR branch those reads would answer for the branch (lockTreeOnBase).
	if err := w.lockTreeOnBase(); err != nil {
		return nil, err
	}
	defer w.unlockTree()

	// #1535 item 6: the judged base is sampled BEFORE the tenant file is
	// read (the precondition, resolvePut) — see sampleJudgedBase.
	judgedBase, err := w.sampleJudgedBase()
	if err != nil {
		return nil, err
	}

	// Step 3: AUTHORITATIVE resolve + validate, under the lock, against the
	// tree the commit below lands on. Every in-process write that changes
	// conf.d holds w.mu, which this goroutine now holds until the commit — so
	// no other write can make this verdict stale.
	//
	// #1673: resolve ONCE here and use that path for the base-hash read, for
	// validate's baseline and for the commit, so the three cannot disagree.
	//
	// #3062: resolvePut is the one copy of these steps, shared with the PR
	// write (on the fresh base) and the previews (PreviewPut).
	//
	// The caller's step on the resolved file: the X-DA-Base-Hash
	// precondition, then check (afterResolveStep, shared with PreviewPut).
	afterResolve := w.afterResolveStep(tenantID, baseHash, check)
	// #1535 item 6: checkTenantFileClean runs on the resolved file before
	// resolvePut reads it — the git-managed verdict, the precondition and
	// validate's baseline are all taken on that file.
	res, errs, err := w.resolvePut(ctx, w.configDir, tenantID, yamlContent, w.scanTree, w.checkTenantFileClean, afterResolve)
	if err != nil {
		return nil, err
	}
	if len(errs) > 0 {
		return nil, fmt.Errorf("%w: %s", ErrValidation, strings.Join(errs, "; "))
	}
	filePath, existing, content, notices := res.FilePath, res.Existing, res.Content, res.Notices

	// No-op short-circuit (unchangedFile, the rule PreviewPut shares).
	if w.unchangedFile(filePath, existing, content) {
		return notices, nil
	}

	// #2903 (ADR-036 §4): the generator judges the judged base with this
	// content written over the file, still under the lock — nothing is
	// written before it passes. Its key verdict joins the notices.
	verdict, split, err := w.validateTenantFile(ctx, judgedBase, filePath, tenantID, []byte(content))
	if err != nil {
		return nil, err
	}
	notices = append(notices, verdict...)

	if err := w.commitFileChange(
		filePath,
		tenantID,
		authorEmail,
		[]byte(content),
		split,
		judgedBase,
	); err != nil {
		return nil, err
	}
	return notices, nil
}

// writeFileAtomic replaces filePath with content via a temp file in the
// same directory plus os.Rename, mirroring federation/token.store.save.
//
// Why not os.WriteFile: it truncates in place, so anything reading the
// file concurrently can observe a half-written, unparseable document.
// That window is reachable in-process — a config manager's Reload()
// runs OUTSIDE w.mu, so it can read _groups.yaml while another request
// holds the lock mid-write — and out-of-process, since the
// threshold-exporter's Directory Scanner reads conf.d on its own clock.
// A torn read surfaces as "parse error" and is exactly the mid-flight
// reload failure the hot-reload managers keep serving last-good for.
//
// The temp name must not end in .yaml: conf.d/*.yaml is globbed as the
// tenant set, and a transiently-visible temp would register as a bogus
// tenant. It also gets perm explicitly — os.CreateTemp makes 0600 and
// the exporter reads these files as a different UID.
//
// A kill between the temp's creation and the rename skips the deferred
// remove; PruneAtomicTemps clears such leftovers at startup (#1070).
//
// No fsync: the goal here is atomicity against concurrent readers, not
// crash durability. The commit that immediately follows is what makes
// the change durable, and git restores the worktree from it.
//
// Atomicity of the swap is a POSIX rename(2) guarantee — the runtime is
// a Linux container. On Windows os.Rename onto a path another handle has
// open fails with a sharing violation instead; that only affects
// dev-host tooling, never the deployed service.
func writeFileAtomic(filePath string, content []byte, perm os.FileMode) error {
	tmp, err := createAtomicTemp(filePath)
	if err != nil {
		return fmt.Errorf("create temp file: %w", err)
	}
	tmpName := tmp.Name()
	// No-op once the rename succeeds; cleans up on every error path.
	defer func() { _ = os.Remove(tmpName) }()

	if _, err := tmp.Write(content); err != nil {
		_ = tmp.Close()
		return fmt.Errorf("write temp file: %w", err)
	}
	if err := tmp.Close(); err != nil {
		return fmt.Errorf("close temp file: %w", err)
	}
	if err := os.Chmod(tmpName, perm); err != nil {
		return fmt.Errorf("chmod temp file: %w", err)
	}
	if err := os.Rename(tmpName, filePath); err != nil {
		return fmt.Errorf("rename temp file: %w", err)
	}
	return nil
}

// writeTenant writes a tenant file for PutPR's op (prPutOnBase), a batch op
// (applyBatchOp) and a published direct write (gitCommitOnto):
// writeFileAtomic, or the writeTenantFile test seam.
func (w *Writer) writeTenant(path string, content []byte, perm os.FileMode) error {
	if w.hooks.writeTenantFile != nil {
		return w.hooks.writeTenantFile(path, content, perm)
	}
	return writeFileAtomic(path, content, perm)
}

// commitFileChange is the commit+conflict-detect+notify flow of the tenant
// writes. tenant-api's own records (groups, views, federation, the
// AccountID registry) no longer come through here: they live in the state
// store, outside git (#2856). Caller MUST hold w.mu before calling.
//
// `commitTag` identifies what's being committed in log lines, the
// commit message subject, and the onWrite callback argument: the tenant ID.
//
// ⛔ Callers MUST take the lock with lockTreeOnBase (#1723) and keep it to
// here: the branch check runs there, before the caller's first read, and
// this function does not repeat it.
//
// judgedBase (#2903) is the commit the generator judged this write on
// (validateTenantFile) — required (#1535: a Writer without a validator
// refuses before it gets here, and there is no unjudged commit path). The
// write commits only onto it: when HEAD is no longer judgedBase — a commit
// made from outside this process while the generator judged — it returns
// ErrConflict from gitCommitOnto's compare-and-swap. The committed blob
// must also be exactly content (hashJudged); when git attributes would
// rewrite it, the write is refused.
//
// The serving worktree is written only once the commit is published
// (gitCommitOnto): a write that does not publish leaves it untouched, so no
// reader — locked or not — sees content no commit holds. The publish
// marker (#3173) records a commit from just before the real index is
// synced until the serving worktree is brought up to it; a marker left
// behind settles both on the next write or at startup
// (RecoverBatchPublish).
//
// split (#4570; nil: none) is the generator's split of the judged tree:
// gitCommitOnto commits it with the file, and brings its paths up in the
// serving worktree only once the commit is published.
func (w *Writer) commitFileChange(filePath, commitTag, authorEmail string, content []byte, split *RenderedSplit, judgedBase string, trailer ...string) error {
	if judgedBase == "" {
		return fmt.Errorf("%w: no judged base for %s", ErrNoValidator, commitTag)
	}
	// #1723, asked again until the tree is settled: lockTreeOnBase ran this
	// check, but it lets a symbolic-ref that fails pass (the branch is
	// unknown, not wrong), and the commit's CAS against judgedBase compares
	// hashes only, not the branch — so this second read is what keeps a
	// write off a stranded PR branch when that first read failed.
	if !w.prBranchSettled {
		if err := w.leavePRBranch(); err != nil {
			return err
		}
	}
	committed, err := w.gitCommitOnto(filePath, commitTag, authorEmail, content, split, judgedBase, trailer...)
	if err != nil {
		// A judged write that did not commit leaves nothing in the serving
		// worktree (ADR-036 §4: only a pass is written) — whatever stopped
		// it: the refusals below, or git failing (index.lock, a timeout,
		// update-ref).
		if w.stagedRefusal(err) || errors.Is(err, ErrConflict) {
			return err
		}
		slog.Warn("gitops: commit failed", "commit_tag", commitTag, "error", err)
		return fmt.Errorf("git commit: %w", err)
	}

	if !committed {
		// judgedBase already holds content at the path — the serving file
		// differed from it only as .gitattributes normalisation allows
		// (checkTenantFileClean passed): an idempotent re-write, a success
		// with no commit, as long as HEAD is still judgedBase. The file is
		// written with content, which IS the committed blob.
		head, err := w.currentHEAD()
		if err != nil {
			return fmt.Errorf("read HEAD before write: %w", err)
		}
		if head != judgedBase {
			slog.Warn("gitops: HEAD moved while the generator judged the write",
				"commit_tag", commitTag, "judged_base", judgedBase, "head", head)
			return ErrConflict
		}
		if err := writeFileAtomic(filePath, content, cfg.ConfDFileMode); err != nil {
			return fmt.Errorf("write file: %w", err)
		}
		slog.Info("gitops: no changes to commit", "commit_tag", commitTag)
		return nil
	}

	slog.Info("gitops: committed", "commit_tag", commitTag, "author", authorEmail)

	// v2.6.0: Notify via callback (e.g. SSE hub broadcast).
	if w.onWrite != nil {
		w.onWrite(commitTag)
	}

	return nil
}

// currentHEAD returns the current HEAD commit hash of the git repository.
// A read (gitOpts.readOnly): it runs outside w.mu too — a preview's base
// (JudgePreview, under previewMu only) and the startup CheckHEAD — so a
// timeout must not clear the write locks (clearStaleGitLocks) a concurrent
// write holds.
func (w *Writer) currentHEAD() (string, error) {
	out, err := w.git(readAt(w.gitDir), "rev-parse", "HEAD")
	if err != nil {
		return "", fmt.Errorf("rev-parse HEAD: %w", err)
	}
	return strings.TrimSpace(string(out)), nil
}

// gitCommitPaths stages every path in paths and creates ONE commit with msg
// in dir, the operator as author — the commit of a worktree whose index
// holds nothing but what tenant-api put there: a staging worktree
// (commitStaging: a direct batch, or a PR-mode write's feature branch).
// committed is false when nothing was staged (HEAD is unmoved). A direct
// write on the serving branch does NOT come here: it commits through
// gitCommitOnto, which never commits the serving repository's own index.
//
// Committer identity is sourced from the GIT_COMMITTER_NAME /
// GIT_COMMITTER_EMAIL environment variables (set in the K8s Deployment):
//   - author  = the human operator (from X-Forwarded-Email via oauth2-proxy)
//   - committer = the service account (da-portal@dynamic-alerting.local)
//
// validated (#2903) is the bytes the generator judged, by path as in paths:
// after staging, every such path's index blob must be exactly those bytes —
// a .gitattributes rule can rewrite a file as it is staged — or the paths
// are unstaged and the write refused (checkStagedAsValidated); nothing is
// committed. It is required (#1535).
//
// split (#4570; nil: none) is the generator's split of the judged tree,
// staged after paths and before the commit (stageRendered), so the one
// commit holds both; rendered is the paths it changed. Whether there is
// anything to commit is decided by paths alone. On a refusal of the split
// the index keeps what was staged: the caller throws the staging worktree
// away.
func (w *Writer) gitCommitPaths(dir string, paths []string, msg, authorEmail string, validated map[string][]byte, split *RenderedSplit) (committed bool, rendered []string, err error) {
	changed, err := w.stagePaths(dir, paths, validated)
	if err != nil || !changed {
		return false, nil, err
	}
	rendered, err = w.stageRendered(dir, nil, split)
	if err != nil {
		return false, nil, err
	}
	authorName, committerName, committerEmail := w.commitIdentity(authorEmail)
	author := fmt.Sprintf("%s <%s>", authorName, authorEmail)

	if _, err := w.git(writeAt(dir),
		"-c", "user.name="+committerName,
		"-c", "user.email="+committerEmail,
		"commit",
		"--author="+author,
		"-m", msg,
	); err != nil {
		return false, rendered, err
	}
	return true, rendered, nil
}
