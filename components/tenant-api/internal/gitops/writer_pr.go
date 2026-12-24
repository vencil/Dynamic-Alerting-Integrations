package gitops

// PR-mode write-back (ADR-301): instead of committing tenant config to the base
// branch, PutPR / WritePRBatch cut a feature branch in a staging worktree,
// commit there, and push so a handler can open a GitHub PR / GitLab MR. Both
// are prWrite; the serving tree is only anchored on base, never written. The
// base-branch helpers (writer_base.go) and the staging tree (staging.go)
// are shared with the direct writes.

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/platform"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// PRWriteResult contains the result of a PR-mode write operation.
type PRWriteResult struct {
	BranchName string // the feature branch name (prBranchName)
	FilePath   string // the path of the written file
	// Notices is validateReplacing's advisory deprecation channel (#1231 1b) —
	// non-blocking deprecated-key alias advisories the handler surfaces in
	// its 200 pending_review response. For WritePRBatch it aggregates every
	// op's notices; each message already self-identifies its tenant
	// (`tenant=<id>` is part of the ValidateTenantKeys wording).
	Notices []string
}

// ErrPushFailed is what a PR-mode write returns (as *PushError) when pushing
// its feature branch to origin failed — for any reason, a timeout included
// (#1724). No PR/MR may be opened: the forge would open it on whatever
// origin holds under that name, which is not this write's commit. The local
// branch is deleted with the staging worktree, so a retry starts
// clean and cuts a new branch (prBranchName); the commit is rebuilt from the
// request, so nothing is lost by dropping it.
var ErrPushFailed = errors.New("push of the PR-mode feature branch to origin failed; no PR/MR opened")

// PushError is the error a PR-mode write returns when its push failed. It
// unwraps to ErrPushFailed ONLY — the git error is
// kept in Cause and rendered with %v, never wrapped: a push that timed out
// wraps ErrGitTimeout (#3173) and one that met index.lock contention wraps
// ErrWriteOverloaded, and either would make a handler answer the generic
// cancelled / overloaded 503 instead of the push-failed one. Its text carries
// the remote's output, so it goes to the log, not the client.
type PushError struct {
	Branch string
	Cause  error
}

func (e *PushError) Error() string {
	return fmt.Sprintf("%v (branch %q): %v", ErrPushFailed, e.Branch, e.Cause)
}

// Unwrap makes errors.Is(err, ErrPushFailed) hold, and nothing else.
func (e *PushError) Unwrap() error { return ErrPushFailed }

// prBranchSuffixBytes is the random part of a PR-mode branch name, in bytes
// (hex-encoded: twice as many characters). The timestamp alone resolved to
// the second, so two writes in one second — a batch of other tenants, a
// retry right after a refusal — cut the same branch, and the second push was
// rejected or reused the first one's branch (#1724).
const prBranchSuffixBytes = 6

// prBranchName names a PR-mode feature branch: prefix, the UTC time to the
// second, and a random suffix ("<prefix><yyyymmdd-hhmmss>-<12 hex>").
// platform.TenantIDFromBranch reads only the segment after the branch
// prefix, so the suffix does not change which tenant a branch names.
func (w *Writer) prBranchName(prefix string) (string, error) {
	now := time.Now
	if w.hooks.prBranchClock != nil {
		now = w.hooks.prBranchClock
	}
	var suffix string
	if w.hooks.prBranchSuffix != nil {
		suffix = w.hooks.prBranchSuffix()
	} else {
		b := make([]byte, prBranchSuffixBytes)
		if _, err := rand.Read(b); err != nil {
			return "", fmt.Errorf("generate branch suffix: %w", err)
		}
		suffix = hex.EncodeToString(b)
	}
	return prefix + now().UTC().Format("20060102-150405") + "-" + suffix, nil
}

// errPRBaseHash refuses a PR-mode PutRequest that asks for a base-hash
// precondition, which PR mode does not implement: honouring the request
// without it would be the unconditional overwrite the caller asked not to get.
var errPRBaseHash = errors.New("PR-mode write takes no base-hash precondition")

// TreeCheck is the caller's verdict on a write, taken under the writer lock
// on the tree the write lands on, after the tenant's file is resolved there
// and before anything of the write is on it. configDir is that tree's conf.d:
//
//   - PR mode (PutPR): the FRESH base the feature branch is cut
//     from, as git holds it (openFreshBase, #2972 — not the serving tree,
//     whose uncommitted entries the PR does not carry);
//   - direct mode (Put): the serving tree, which no other write can
//     change until this one has committed.
//
// A caller's checks outside the lock read a tree another write may change
// before this one runs, so they can only refuse early; this is the verdict
// that counts (ADR-305 §7: the write scope and the label gate). A non-nil
// error refuses the write — nothing is written, committed or pushed, and in
// PR mode the branch is dropped — and is returned to the caller unchanged.
type TreeCheck func(configDir string) error

// PutPR validates and writes a tenant config to a feature branch for PR
// creation (PR mode). Unlike Put, it:
//  1. Cuts a feature branch from the freshest base in a staging worktree
//  2. Writes the file and commits there
//  3. Pushes the branch to origin
//  4. Returns the branch name (the caller creates the PR)
//
// The serving tree is not touched.
//
// req.Check, when not nil, runs under the writer lock on the fresh base the
// branch is cut from, after the tenant's file is resolved there and before
// the body is validated and written. PUT passes its authoritative check
// here — the metadata write scope (#2857) — because its pre-check reads the
// pod's local tree, which may lag the base. PR mode has no base-hash
// precondition: a request carrying req.BaseHash or req.RequireBase is
// refused before anything runs (the PUT handler refuses a base hash in PR
// mode with 501 before it gets here).
//
// It is prWrite with one op: the body replaces the tenant's file in the
// staging worktree, whatever its spelling there, never a second file beside
// it. A body byte-identical to the base commits nothing and returns
// ErrNoChanges with the notices (#1102).
func (w *Writer) PutPR(ctx context.Context, req PutRequest) (*PRWriteResult, error) {
	if req.BaseHash != "" || req.RequireBase {
		return nil, errPRBaseHash
	}
	tenantID, authorEmail, yamlContent, check := req.TenantID, req.Author, req.Body, req.Check
	// Reserved-id backstop (defense-in-depth; see guardTenantID).
	if err := guardTenantID(tenantID); err != nil {
		return nil, err
	}
	// Body-only pre-flight, before anything touches git: it maps a bad body
	// to ErrValidation without a git repo. It judges nothing tree-derived —
	// not even the tenant's path (#1718): every verdict on a tree is taken
	// on the fresh base the write lands on, below. Its notices are not
	// collected; the authoritative validateReplacing's are.
	if errs := validateBodyOnly(tenantID, yamlContent); len(errs) > 0 {
		return nil, fmt.Errorf("%w: %s", ErrValidation, strings.Join(errs, "; "))
	}
	var filePath string
	res, err := w.prWrite(ctx, prWriteSpec{
		branchPrefix: platform.BranchPrefix + tenantID + "/",
		authorEmail:  authorEmail,
		message:      tenantCommitMessage(tenantID),
		logAttrs:     []any{"tenant", tenantID},
		openErr: func(err error) error {
			// A conf.d that cannot be reached is the walk failing to run,
			// which the #2078 guard fails closed on (ErrTenantTreeScan), as
			// the walk itself would report it. ⛔ Only then: openFreshBase
			// also fails on git (index.lock contention is
			// ErrWriteOverloaded, a retryable 503), and the handlers map
			// ErrTenantTreeScan to a 500 before they look at
			// ErrWriteOverloaded (the handler's kindsWriteFlow).
			if _, serr := os.Stat(w.configDir); serr != nil {
				return fmt.Errorf("%w: tenant %s: %w", ErrTenantTreeScan, tenantID, err)
			}
			return err
		},
		apply: func(st *stagingTree) ([]string, error) {
			p, notices, err := w.prPutOnBase(ctx, st, tenantID, yamlContent, check)
			filePath = p
			return notices, err
		},
	})
	if res != nil && err == nil {
		res.FilePath = filePath
	}
	return res, err
}

// prPutOnBase is PutPR's op on the staging tree st (the fresh
// base): resolve the tenant's file there, run the caller's check, the
// authoritative validate, and write the body over the file. It returns the
// tenant's file named in the serving tree — the same conf.d-relative name as
// on the base, which the feature branch carries — and the validateReplacing's
// notices. Caller holds w.mu.
//
// Every verdict is taken on the tree the write lands on (#1673, #1681,
// #1718): resolvePut is the one copy of the refusal sequence, shared with
// the direct write and the previews (#3062), and refuses a tenant
// git-managed on the base before the caller's check (#3064).
//
// The body is written even when byte-identical to the base, as every PUT is
// judged by the generator: commitStaging then finds nothing staged.
func (w *Writer) prPutOnBase(ctx context.Context, st *stagingTree, tenantID, yamlContent string, check TreeCheck) (servingPath string, notices []string, err error) {
	var afterResolve func([]byte, bool) error
	if check != nil {
		afterResolve = func([]byte, bool) error { return check(st.configDir) }
	}
	res, errs, err := w.resolvePut(ctx, st.configDir, tenantID, yamlContent, w.stagingScan(st), nil, afterResolve)
	if err != nil {
		return "", nil, err
	}
	if len(errs) > 0 {
		return "", nil, fmt.Errorf("%w: %s", ErrValidation, strings.Join(errs, "; "))
	}
	// Replaced by rename, as every tenant write (writeFileAtomic): a tenant
	// file that is a symlink — dangling, or pointing outside conf.d —
	// becomes a regular file, and nothing is written where it pointed
	// (#2939, ADR-203 §4's repair path).
	if err := w.writeTenant(res.FilePath, []byte(res.Content), cfg.ConfDFileMode); err != nil {
		return "", nil, fmt.Errorf("write file: %w", err)
	}
	rel, err := filepath.Rel(st.root, res.FilePath)
	if err != nil {
		return "", nil, fmt.Errorf("write file: %w", err)
	}
	st.order = append(st.order, rel)
	st.changed[rel] = []string{tenantID}
	servingPath = filepath.Join(w.configDir, filepath.FromSlash(confRelKey(st.configDir, res.FilePath)))
	return servingPath, res.Notices, nil
}

// openFreshBase opens the tree a PR-mode write is judged and committed on:
// a staging worktree at rev, the commit the feature branch is cut from,
// with branch created there and conf.d checked out exactly as git holds it
// (openStaging without the mirror) — the tree the service serves once the
// PR merges. The caller MUST closeStaging it and delete branch.
//
// ⛔ NOT THE SERVING TREE (#2972). The serving working tree also holds what
// git does not: an uncommitted FIFO, a .gitignore'd entry. A PR carries
// none of it, so every tree-derived verdict — placement, the #2078 walk,
// #2939's judgeTree, the caller's fresh-base check, the authoritative
// validate — is taken on this tree, by both PR paths.
func (w *Writer) openFreshBase(rev, branch string) (*stagingTree, error) {
	return w.openStaging(rev, branch, false)
}

// prWriteSpec is what differs between the PR-mode writes (prWrite).
type prWriteSpec struct {
	branchPrefix string // prBranchName's prefix
	authorEmail  string
	// logKind names the branch in the log lines ("" or "batch ").
	logKind string
	// logAttrs are added to the "branch created" log line.
	logAttrs []any
	// message is the commit message; "" is batchCommitMessage.
	message string
	// openErr, when set, maps openFreshBase's error.
	openErr func(error) error
	// apply writes the change into the staging tree — recording every path
	// it wrote in st.order and st.changed — and returns its notices. An
	// error refuses the write and is returned as is.
	apply func(st *stagingTree) (notices []string, err error)
	// verdictErr, when set, maps the generator's refusal (validateStaging).
	verdictErr func(error) error
}

// prWrite is the one PR-mode write (ADR-301, #2900): under the admission
// token and the writer lock it anchors the serving tree on a clean base,
// fetches the freshest base (TRK-318), cuts the feature branch in a staging
// worktree there (openFreshBase), applies the change, has the generator
// judge the branch point with the change written over it (#2903, ADR-203
// §4), commits the judged bytes with the generator's split of the judged
// tree (#4570), and pushes. The serving tree is never written; the local
// branch never outlives the write: pushed, it is on origin (#641); not
// pushed, a retry rebuilds the commit (#1724).
//
// Returns ErrNoChanges with the notices when nothing differs from the
// branch point (#1102: no change-free PR/MR), and *PushError when the push
// failed (#1724: no PR/MR may be opened).
func (w *Writer) prWrite(ctx context.Context, spec prWriteSpec) (*PRWriteResult, error) {
	// Load-shedding admission (TRK-320) before w.mu.
	if err := w.acquireWrite(ctx); err != nil {
		return nil, err
	}
	defer w.releaseWrite()

	if err := w.lockTreeRecovered(); err != nil { // #2900/#3173: settle an interrupted publish
		return nil, err
	}
	defer w.unlockTree()

	branchName, err := w.prBranchName(spec.branchPrefix) // unique per write, #1724
	if err != nil {
		return nil, err
	}

	// Anchor the serving tree on a clean base (#638): the PR-mode invariant
	// between writes, which the read paths check (TreeOnBase).
	// checkoutBaseClean re-checks the git config on base (#3175); a driver
	// there refuses the write.
	base := w.base()
	if err := w.checkoutBaseClean(base); err != nil {
		return nil, err
	}
	w.prBranchSettled = true
	// TRK-318: cut from the freshest origin/<base>, not the possibly stale
	// local base — a long-lived pod's local base stalls after a remote merge
	// and would silently roll back a shared file another change already
	// merged. A fetch timeout returns ErrForgeDegraded → 503 (never proceed
	// on a stale base). See ADR-304 §寫入前抓最新.
	branchPoint, err := w.resolveFreshBaseRef(base)
	if err != nil {
		return nil, err
	}

	st, err := w.openFreshBase(branchPoint, branchName)
	if err != nil {
		if spec.openErr != nil {
			return nil, spec.openErr(err)
		}
		return nil, err
	}
	defer func() {
		w.closeStaging(st)
		if _, err := w.git(writeAt(w.gitDir), "branch", "-D", branchName); err != nil {
			slog.Warn("gitops: failed to delete local "+spec.logKind+"branch", "branch", branchName, "error", err)
		}
	}()
	st.message = spec.message

	notices, err := spec.apply(st)
	if err != nil {
		return nil, err
	}

	before, err := w.git(readAt(st.root), "rev-parse", "HEAD")
	if err != nil {
		return nil, fmt.Errorf("read the branch point: %w", err)
	}
	verdict, err := w.validateStaging(ctx, st, strings.TrimSpace(string(before)))
	if err != nil {
		if spec.verdictErr != nil {
			return nil, spec.verdictErr(err)
		}
		return nil, err
	}
	commit, err := w.commitStaging(st, strings.TrimSpace(string(before)), spec.authorEmail)
	if err != nil {
		if w.stagedRefusal(err) {
			return nil, err
		}
		return nil, fmt.Errorf("commit on branch: %w", err)
	}
	// Nothing differs from the branch point: don't push an empty branch or
	// open a change-free PR/MR (a forge would 422); the caller answers a
	// clean "no changes" (#1102), with the notices (#1231 F5: an idempotent
	// retry of a body carrying a deprecated spelling keeps its migration
	// signal). The key verdict is not among them: it is only for a write
	// that commits.
	if commit == "" {
		return &PRWriteResult{Notices: notices}, ErrNoChanges
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}

	if _, err := w.git(writeAt(st.root), "push", "origin", branchName); err != nil {
		slog.Warn("gitops: push "+spec.logKind+"branch failed — no PR/MR will be opened", "branch", branchName, "error", err)
		return nil, &PushError{Branch: branchName, Cause: err}
	}

	slog.Info("gitops: PR "+spec.logKind+"branch created",
		append([]any{"branch", branchName, "commit", commit}, append(spec.logAttrs, "author", spec.authorEmail)...)...)

	return &PRWriteResult{
		BranchName: branchName,
		// One list (PR-mode results are write-level): each line of the key
		// verdict names its tenants.
		Notices: append(notices, verdict.lines()...),
	}, nil
}

// deletePRBranchWait bounds how long DeletePRBranch queues for the write
// plane before it gives up.
const deletePRBranchWait = 10 * time.Second

// DeletePRBranch deletes a feature branch a PR-mode write pushed to origin and
// for which the forge then opened no PR/MR (platform.CreateRefused): nothing
// points to it and a retry cuts another. It is best-effort: the caller logs the
// error. It queues like a write, for at most deletePRBranchWait — so it can be
// shed, and holds one queue slot meanwhile — and the push gets the base
// fetch's short deadline (fetchTimeout), not the 60s one, as other writes wait
// for it.
//
// It takes the write lock because `push --delete` also removes the
// remote-tracking ref, and its deadline branch sweeps stale locks (gitErr).
// ctx's cancellation is ignored: a client that hung up leaves the same branch.
func (w *Writer) DeletePRBranch(ctx context.Context, branch string) error {
	if !strings.HasPrefix(branch, platform.BranchPrefix) {
		return fmt.Errorf("%q is not a PR branch (prefix %s)", branch, platform.BranchPrefix)
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), deletePRBranchWait)
	defer cancel()
	if err := w.acquireWrite(ctx); err != nil {
		return err
	}
	defer w.releaseWrite()
	w.lockTree()
	defer w.unlockTree()
	_, err := w.git(gitOpts{dir: w.gitDir, timeout: w.fetchTimeout}, "push", "origin", "--delete", "refs/heads/"+branch)
	return err
}

// WritePRBatch merges and writes multiple tenant configs to a single feature branch.
// This supports batch PR mode where all changes are consolidated into one PR,
// as ONE commit (#2900): every op is merged, validated and written in turn
// on the staging tree (prWrite), and the changed files are committed
// together only when all of them passed. Every op is judged, even after one
// is refused: a refusal — a body that fails validation included — returns
// *BatchRejectedError with one outcome per op, and nothing is committed or
// pushed unless every op passes.
//
// Each op carries a MergeFunc (not pre-built content): the merge runs under
// the lock against the fresh base, so a partial patch preserves untouched
// keys (#1097). In request order: a second op for the same tenant merges
// onto the first op's result, and the placement walk sees the earlier ops'
// files. notices aggregates every op's advisory channel (#1231 1b), the
// no-op ones' included.
func (w *Writer) WritePRBatch(ctx context.Context, ops []PRBatchOp, authorEmail string) (*PRWriteResult, error) {
	at := time.Now() // the batch's one instant (#4458): every op's merge uses it
	if len(ops) == 0 {
		return nil, fmt.Errorf("empty batch operations")
	}
	// Reserved-id backstop per op (defense-in-depth; see guardTenantID),
	// before git: such an id refuses the whole request.
	for _, op := range ops {
		if err := guardTenantID(op.TenantID); err != nil {
			return nil, err
		}
	}

	var batch []BatchOp
	var outcomes []BatchOpOutcome
	return w.prWrite(ctx, prWriteSpec{
		branchPrefix: platform.BatchBranchPrefix,
		authorEmail:  authorEmail,
		logKind:      "batch ",
		logAttrs:     []any{"ops", len(ops)},
		apply: func(st *stagingTree) ([]string, error) {
			batch = make([]BatchOp, len(ops))
			for i, op := range ops {
				batch[i] = BatchOp{TenantID: op.TenantID, Merge: op.mergeIn(st.configDir)}
			}
			var err error
			outcomes, err = w.applyBatch(ctx, st, batch, w.stagingScan(st), at)
			if err != nil {
				return nil, err
			}
			var notices []string
			for _, o := range outcomes {
				notices = append(notices, o.Notices...)
			}
			return notices, nil
		},
		verdictErr: func(err error) error { return rejectBatchOnVerdict(err, batch, outcomes) },
	})
}

// PRBatchOp represents a single operation in a PR-mode batch write.
//
// Merge computes the tenant file's new content from its current bytes on the
// fresh base the branch is cut from (#1097) — carrying a MergeFunc rather
// than pre-built content lets the merge run under the writer lock there, so
// a partial patch preserves keys it did not name.
//
// FreshMerge, when set, replaces Merge: it also gets the staging worktree's
// conf.d, which is where verdicts that depend on the tree belong (the
// caller's metadata write scope, #2857). A merge error refuses its op, which
// rejects the batch (*BatchRejectedError, every op judged); nothing of the
// batch is written.
type PRBatchOp struct {
	TenantID string
	Merge    MergeFunc
	// FreshMerge gets configDir: the conf.d of the staging worktree the
	// branch is cut in (#2900), which is where its tree-dependent verdicts
	// must read.
	FreshMerge func(configDir string, existing []byte) (string, error)
}

// mergeIn is op's merge on the tree at configDir.
func (op PRBatchOp) mergeIn(configDir string) MergeFunc {
	if op.FreshMerge != nil {
		return func(existing []byte) (string, error) { return op.FreshMerge(configDir, existing) }
	}
	return op.Merge
}
