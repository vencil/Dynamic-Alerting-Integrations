// Package gitops implements commit-on-write operations for tenant config files.
//
// Design (ADR-009, ADR-011):
//   - All write operations hold a sync.Mutex to prevent concurrent git conflicts.
//   - Each write records the HEAD commit before and after to detect conflicts.
//   - Commits use the operator's email as git author for audit trail.
//   - Schema validation is run before any disk write.
//   - v2.6.0: PR-based write-back mode (ADR-011) creates feature branches
//     and pushes for external PR creation instead of committing to the main branch.
package gitops

import (
	"context"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"log"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/vencil/tenant-api/internal/boundedcall"
	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/threshold-exporter/pkg/confdname"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// OnWriteFunc is called after a successful config write.
// tenantID is the tenant or entity that was written (tenant ID, "groups", "views", etc.)
type OnWriteFunc func(tenantID string)

// The per-command git timeout/kill-grace/fetch-timeout constants and the
// low-level git command runner (Writer.git / gitErr / clearStaleGitLocks)
// live in gitcmd.go.

// Writer handles GitOps write-back operations.
type Writer struct {
	mu             sync.Mutex
	configDir      string        // path to conf.d/ directory (YAML files live here)
	gitDir         string        // git repository root (may differ from configDir)
	committerName  string        // cached from GIT_COMMITTER_NAME env var
	committerEmail string        // cached from GIT_COMMITTER_EMAIL env var
	onWrite        OnWriteFunc   // v2.6.0: callback for post-write notifications (e.g. SSE hub)
	onTreeRelease  func()        // #1988: after EVERY w.mu section (success or error), post-unlock; see lockTree
	gitTimeout     time.Duration // per-git-command wall-clock deadline (#630); NewWriter: TENANT_API_GIT_TIMEOUT or defaultGitTimeout
	gitWaitDelay   time.Duration // cmd.WaitDelay grace after a deadline kill (#630); NewWriter: defaultGitKillGrace
	gitBinary      string        // git executable; "git" in prod, overridden in tests (timeout seam)
	gitTestEnv     []string      // TEST-ONLY (#3175): added to every git command's environment, after the process's; nil in prod
	baseBranch     string        // PR-mode base to branch from / return to (#638); NewWriter: defaultBaseBranch
	fetchTimeout   time.Duration // in-lock base fetch deadline (TRK-318); NewWriter: TA_GIT_FETCH_TIMEOUT or defaultGitFetchTimeout

	// validator is the generator's verdict every content-changing write asks
	// for before it commits (#2903, write_validator.go). Required (#1535):
	// nil refuses every content-changing write with ErrNoValidator.
	validator WriteValidator

	// previewMu admits one PUT preview's judgement at a time (JudgePreview,
	// #3016): the generator judges one write at a time, and a preview that
	// waited behind another would queue ahead of the writes it competes
	// with — a busy one is answered "not judged" instead.
	previewMu sync.Mutex

	// #2078 conf.d walk bound (see scanTree); NewWriter: defaultTreeScanTimeout.
	// stuckTreeScans counts write-path walks that outlived it and are still
	// running; stuckReadTreeScans does the same for the read path (#2153,
	// see scanTreeForRead). Two counters so that a stuck read walk never
	// fails a write.
	treeScanTimeout    time.Duration
	stuckTreeScans     atomic.Int32
	stuckReadTreeScans atomic.Int32

	// readScan is the read path's in-flight walk (#2153), nil when none is
	// running; readScanMu guards it. See scanTreeForRead.
	readScanMu sync.Mutex
	readScan   *treeScanFlight

	// treePrior is the last conf.d walk that COMPLETED and was handed back to
	// its caller (#2153): walkTree passes it to the next cfg.ScanDirTree as
	// the prior, so a file whose stat is unchanged is not read and parsed
	// again. Only walkTree stores it (see scanTree for which walks qualify);
	// atomic because walks run both under w.mu (scanTree) and without it
	// (scanTreeForRead).
	treePrior atomic.Pointer[cfg.TreeScan]

	// prBranchSettled: the serving tree was found off the PR branch
	// namespace, or put back on base, once (leavePRBranch). No PR-mode
	// write leaves the tree on a feature branch, so it is not asked again.
	// Guarded by mu.
	prBranchSettled bool

	// repoLocs caches where the repository is (repo, repo_locs.go).
	repoLocs repoLocCache

	// storeScan is the tenant_api_store_unreadable_entries gauge's own
	// conf.d walk, cached (StoreUnreadable, store_health.go).
	storeScan storeScanCache

	// onTreeScan is a TEST-ONLY seam (#2153): walkTree calls it, when
	// non-nil, once per walk it starts, on the walking goroutine inside the
	// treeScanTimeout bound — so a test can hold a walk open, or make it
	// outlive the bound, without a FIFO. Per-Writer, so parallel tests cannot
	// see each other's hooks. Always nil in production.
	onTreeScan func()

	// onReadScanJoin is a TEST-ONLY seam (#2153): scanTreeForRead calls it,
	// when non-nil, each time a caller joins a read walk already in flight
	// instead of starting one. Always nil in production.
	onReadScanJoin func()

	// onEffectiveWalked is a TEST-ONLY seam (#1977): ResolveEffective calls
	// it, when non-nil, after each walk returns and before the resolve reads
	// the files — so a test can change the tree between the two. Always nil
	// in production.
	onEffectiveWalked func()

	// beforeBatchSync is a TEST-ONLY seam (#2900): publishBatch calls it,
	// when non-nil, after the serving branch was advanced to a batch's commit
	// and before the serving worktree is brought up to it; an error it
	// returns is a failure after the commit landed. Always nil in production.
	beforeBatchSync func() error

	// writeTenantFile is a TEST-ONLY seam (#2939): writeTenant calls it,
	// when non-nil, instead of writeFileAtomic for the tenant file a PR-mode
	// write, a batch op or a published direct write (gitCommitOnto) writes —
	// so a test can fail that write (there is no structural way to make the
	// rename fail under euid 0). Per-Writer, so parallel tests cannot see each
	// other's hooks. Always nil in production.
	writeTenantFile func(path string, content []byte, perm os.FileMode) error

	// beforeCASAdvance is a TEST-ONLY seam (#2903): gitCommitOnto calls it,
	// when non-nil, after the commit object is made and the real index
	// synced, and before HEAD is advanced onto it — where a commit from
	// outside the process can still land. Always nil in production.
	beforeCASAdvance func()

	// afterBaseSample and afterTenantRead are TEST-ONLY seams (#1535 item
	// 6): sampleJudgedBase calls afterBaseSample, when non-nil, right after
	// it sampled HEAD as the judged base and before the write reads the
	// tenant file; validateTenantFile calls afterTenantRead, when non-nil,
	// after the reads (base_hash precondition, merge base) and before the
	// generator judges — where HEAD used to be sampled. Always nil in
	// production.
	afterBaseSample func()
	afterTenantRead func()

	// prBranchClock and prBranchSuffix are TEST-ONLY seams (#1724):
	// prBranchName takes the time from prBranchClock and the random suffix
	// from prBranchSuffix when they are non-nil, so a test can put two writes
	// in the same second, or give them the same name. Always nil in
	// production (time.Now, crypto/rand).
	prBranchClock  func() time.Time
	prBranchSuffix func() string

	// onBatchStaging is a TEST-ONLY seam (#2900): openStaging calls it, when
	// non-nil, with each staging tree it opened. Always nil in production.
	onBatchStaging func(*stagingTree)

	// onMergeInstant is a TEST-ONLY seam (#4458): readMergeValidateIn calls
	// it, when non-nil, with each op's tenant and the instant its merge is
	// judged at — so a test can see that a batch's ops share one. Always
	// nil in production.
	onMergeInstant func(tenantID string, at time.Time)

	// Load-shedding admission control (TRK-320). Before taking w.mu, every write
	// passes through acquireWrite(ctx): a single execution token (writeExec, cap 1)
	// serialises the one in-flight write, while writeInFlight bounds the total
	// admitted (running + queued) at maxWriteAdmit. Past that → ErrWriteOverloaded
	// (handler → 503). Queueing for the token is ctx-aware, so a client that times
	// out / disconnects WHILE QUEUED is released immediately instead of piling up
	// a goroutine and then running an orphan write once its turn finally comes.
	// NewWriter makes writeExec; every Writer is built by it.
	writeExec     chan struct{}
	writeInFlight atomic.Int32
	maxWriteAdmit int32
}

// defaultBaseBranch is the PR-mode base branch when none is configured (#638).
const defaultBaseBranch = "main"

// NewWriter creates a Writer for the given directories.
// configDir is where tenant YAML files live; gitDir is the git repo root.
// If gitDir is empty, configDir is used as the git root.
func NewWriter(configDir, gitDir string) *Writer {
	if gitDir == "" {
		gitDir = configDir
	}
	w := &Writer{
		configDir:       configDir,
		gitDir:          gitDir,
		committerName:   os.Getenv("GIT_COMMITTER_NAME"),
		committerEmail:  os.Getenv("GIT_COMMITTER_EMAIL"),
		gitTimeout:      gitTimeoutFromEnv(),
		gitWaitDelay:    defaultGitKillGrace,
		fetchTimeout:    fetchTimeoutFromEnv(),
		gitBinary:       "git",
		baseBranch:      defaultBaseBranch,
		treeScanTimeout: defaultTreeScanTimeout,
		maxWriteAdmit:   1 + writeQueueDepthFromEnv(), // 1 in-flight + N queued
	}
	w.storeScan.minInterval = defaultStoreScanMinInterval
	w.storeScan.now = time.Now
	w.storeScan.scan = w.scanStoreFaults
	// Single execution token = single-writer serialisation in front of w.mu, but
	// ctx-aware (TRK-320). Pre-loaded with one token.
	w.writeExec = make(chan struct{}, 1)
	w.writeExec <- struct{}{}
	return w
}

// gitTimeoutFromEnv reads TENANT_API_GIT_TIMEOUT as a Go duration, falling back
// to defaultGitTimeout when unset, unparseable, or non-positive (a clamp keeps a
// fat-fingered "0"/"-5s" from disabling the lock-release safety net).
// gitTimeoutFromEnv / fetchTimeoutFromEnv live in gitcmd.go alongside the git
// command runner whose deadlines they configure.

// SetOnWrite registers a callback to be invoked after a successful config write.
// This is used by v2.6.0 WebSocket/SSE hub to broadcast config change events.
func (w *Writer) SetOnWrite(fn OnWriteFunc) {
	w.onWrite = fn
}

// lockTree / unlockTree bracket every section that may change the conf.d
// tree: the single-writer lock (w.mu), plus the onTreeRelease callback on the
// way out (#1988 D1).
//
// ⛔ WHY ON RELEASE AND NOT ON COMMIT. onWrite fires only after a successful
// commit, but the tree changes earlier and more often than that: a PR-mode
// write anchors the serving tree on base (checkoutBaseClean) without ever
// calling onWrite, and a direct write whose commit fails (or
// hits ErrConflict) has already replaced the file. A reader that caches what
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
	if err := w.CheckGitDrivers(); err != nil {
		w.unlockTree()
		return err
	}
	if err := w.RecoverBatchPublish(); err != nil {
		w.unlockTree()
		return err
	}
	return nil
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

// previewTenantFilePath is resolveTenantFilePath on the serving conf.d for
// the callers that only preview a write and take no lock — PreviewCurrent
// and JudgeWrite: the same resolution and the same #2078 guard, but the walk
// comes from scanTreeForRead, shared with concurrent readers and bounded by
// the read path's own breaker.
//
// ⛔ NEVER FROM A WRITE PATH. Its walk may have started before the caller
// arrived (see scanTreeForRead), which a preview may accept and a write may
// not.
func (w *Writer) previewTenantFilePath(tenantID string) (string, error) {
	return w.resolveTenantFilePath(w.configDir, tenantID, w.scanTreeForRead)
}

// JudgeWrite is the verdict a write of tenantID would get from the tree
// before any byte of its body is looked at — the same resolution and the
// same judgement (resolveTenantFilePath: placement, judgeTree) Put and the
// previews give, on the shared read walk, without a lock. A handler that
// must read the tenant file before it can call the Writer (PUT
// …/custom-alerts merges into it) asks this first, so that it answers the
// same tree with the same verdict as PUT and /diff: a store fault before the
// file's own unreadability (#2939 R4-N3). The write itself is judged again,
// under the lock.
func (w *Writer) JudgeWrite(tenantID string) error {
	if err := guardTenantID(tenantID); err != nil {
		return err
	}
	_, err := w.previewTenantFilePath(tenantID)
	return err
}

// DeclaredElsewhere reports whether, in the tree this server reads now, a
// conf.d file other than tenantID's own top-level file declares tenantID
// (#3172) — the #2078 guard's condition (ErrTenantDeclaredElsewhere). GET
// /tenants/{id} carries it so that a reader can see that condition without
// a 409.
//
// It is NOT a promise of what a write answers: a write may be refused
// earlier in its sequence for another reason (write scope, the body, a
// tenant file that is not a regular file), and a PR-mode write judges the
// latest base branch, which can differ from the tree read here.
//
// Same judgement, same walk as the previews: ensureNotDeclaredElsewhere on
// scanTreeForRead (the shared read walk on the prior, no lock), against the
// file a write would land on (confd.TenantFilePathForWrite). It is NOT a
// second scan: a GET joins a read walk already in flight, and an unchanged
// file is not read again (#2153). Only this one guard is asked —
// placement and the whole-tree verdict (resolveTenantFilePath's other
// checks) are not, so an unreadable entry elsewhere does not make this an
// error.
//
// ⚠️ Two cases, only one a duplicate. A true duplicate (the own file and
// another both declare the id) is /effective's 409, and threshold-exporter
// refuses to reload the whole tree. Declared only elsewhere (the own file
// declares nothing for the id — a `tenants: {}` shell, a file the walker
// cannot decode — and one other file does) is no duplicate: the exporter
// loads it and /effective serves the other file's declaration; this is true
// all the same, since the #2078 guard refuses a write into the own file.
//
// A walk that cannot run (ErrTenantTreeScan, wrapped) is returned as an
// error: the answer is unknown, not false.
func (w *Writer) DeclaredElsewhere(tenantID string) (bool, error) {
	if err := guardTenantID(tenantID); err != nil {
		return false, err
	}
	target, err := confd.TenantFilePathForWrite(w.configDir, tenantID)
	if err != nil {
		return false, err
	}
	err = w.ensureNotDeclaredElsewhere(w.scanTreeForRead, tenantID, target)
	switch {
	case err == nil:
		return false, nil
	case errors.Is(err, ErrTenantDeclaredElsewhere):
		return true, nil
	}
	return false, err
}

// resolveTenantFilePath is the writer-side answer to "which file does this
// tenant's config live in" (#1673), in the conf.d at configDir. It returns
// the tenant's EXISTING file whatever its spelling, and DefaultTenantFileName
// only for a tenant that has none — so a write to a tenant stored as
// `<id>.yml` updates that file instead of creating a second `<id>.yaml`
// beside it. An ambiguous tenant (both spellings on disk) is refused rather
// than silently resolved; see confd.ErrAmbiguousTenantFile. Callers that both
// READ the existing file and WRITE it back resolve ONCE and pass the path
// down, so the two halves of one flow cannot disagree.
//
// #2078: the answer must also be the ONLY file the exporter's walker would
// attribute the id to — see ErrTenantDeclaredElsewhere. This is asked on
// EVERY write, the ordinary update included: "`<id>.yaml` exists" does not
// mean it declares the id (a `tenants: {}` shell, a file that does not parse,
// a file declaring some other key), and writing the id into it while another
// file declares it hands the exporter a duplicate. Consequently a tree that
// ALREADY declares the id twice is refused even for an update of
// `<id>.yaml` — that tree is one the exporter rejects anyway, and the fix is
// removing the other declaration, not writing to either one.
//
// walk is configDir's walk, which the #2078 guard judges: scanTree for a
// direct write (under w.mu), the staging walk for a PR write on the fresh
// base, scanTreeForRead for a preview (previewTenantFilePath). The same walk
// then decides #2939's whole-tree verdict (refuseUnreadableTree): an
// unreadable conf.d entry refuses the write — and, the preview resolving
// here too, the preview — with *TreeUnreadableError (git-fixable, or a store
// fault), or, for path itself when it is not an unresolvable symlink,
// *TargetUnreadableError. Callers: resolvePut (Put, PutPR, PreviewPut) and
// previewTenantFilePath.
func (w *Writer) resolveTenantFilePath(configDir, tenantID string, walk func() (*cfg.TreeScan, error)) (string, error) {
	path, err := confd.TenantFilePathForWrite(configDir, tenantID)
	if err != nil {
		return "", err
	}
	var scan *cfg.TreeScan
	walked := func() (*cfg.TreeScan, error) {
		s, err := walk()
		scan = s
		return s, err
	}
	if err := w.ensureNotDeclaredElsewhere(walked, tenantID, path); err != nil {
		return "", err
	}
	if err := refuseUnreadableTree(scan, confRelKey(configDir, path), tenantID); err != nil {
		var te *TargetUnreadableError
		if errors.As(err, &te) {
			return "", err // its text already names the tenant
		}
		return "", fmt.Errorf("tenant %s: %w", tenantID, err)
	}
	return path, nil
}

// discardScanLogger swallows the walker's per-file WARNs: this scan is a
// yes/no question asked on a write, and the exporter already reports the same
// tree's unreadable / unparseable files on its own reload loop.
var discardScanLogger = log.New(io.Discard, "", 0)

// defaultTreeScanTimeout bounds one #2078 conf.d walk. The walker reads every
// file, and a file whose read never returns (a hung network mount; a FIFO
// named *.yaml did until #2939, the walker no longer opens one) would
// otherwise hang the write — inside a direct or PR write, while holding the single-writer lock, i.e. every later write too.
// Measured on a 1000-file tree a walk takes ~20 ms.
const defaultTreeScanTimeout = 5 * time.Second

// errTreeScanTimeout / errTreeScanStuck / errReadScanAborted are wrapped in
// ErrTenantTreeScan by ensureNotDeclaredElsewhere: the guard fails closed
// on all three. They reach the server log only. errReadScanAborted is what a
// read caller gets if the shared walk it waited on ended without a result;
// walkTree recovers the walker's panics, so it is a fail-closed default, not
// an expected outcome.
var (
	errTreeScanTimeout = errors.New("conf.d walk timed out")
	errTreeScanStuck   = errors.New("an earlier conf.d walk is still blocked; restart tenant-api to recover")
	errReadScanAborted = errors.New("the shared conf.d walk ended without a result")
)

// scanTree is the direct write path's conf.d walk (Put, and WriteBatch's
// whole-tree verdict — under w.mu), bounded by
// treeScanTimeout. A walk that outlives it cannot be cancelled (the walker
// takes no context), so it is left running and counted in stuckTreeScans
// until it returns; while the count is non-zero, later calls fail at once.
// The mechanism is boundedcall.Run, shared with the tenant GET's bounded
// read of the root platform files (#2208).
//
// ⚠️ That bounds new walks only AFTER the first timeout. The write path's
// walks are serialised by w.mu, so it has at most one walk running. The
// read-only callers (PreviewCurrent, PreviewPut) take no lock and do NOT come
// here: they walk through scanTreeForRead, which shares one in-flight walk
// between them and counts its stuck walks in stuckReadTreeScans — so a walk
// a reader left blocked fails later reads only, never a write. A blocked
// walk ends only when the file it is reading is opened for writing or the
// process restarts: removing the file does not unblock a read already in
// progress.
//
// #2153: each walk takes treePrior as its prior — the exporter's own mtime
// fast-path, under ScanDirTree's contract unchanged: a file whose stat
// matches the prior's and is older than cfg.TreeScanMtimeGuard carries the
// prior's hash and tenant declarations unread; anything else (moved stat,
// young file, prior parse failure, no prior entry) is read, and parsed
// unless its hash equals the prior's. The walk is therefore never a cache
// with its own invalidation rule — this Writer's own writes and the PR
// paths' checkouts change a file's stat, and the walker judges that.
// ⚠️ It inherits that contract's known gap: if the prior recorded a file
// while it was still inside the guard, and the file is then rewritten with
// the same size within the same mtime tick, a walk made after the guard has
// passed carries the prior's declarations for the old bytes.
//
// ⛔ ONLY A WALK HANDED BACK TO ITS CALLER BECOMES THE PRIOR. The store
// happens in the walking goroutine, under the same mutex that decides
// abandonment, and only when the walk succeeded and was not abandoned: a
// walk that errored, or that returns after its caller already timed out and
// failed closed, never replaces the prior. (A walk that ends with a
// duplicate-tenant Conflict is a completed walk — its files are exactly what
// the next walk's fast-path reads — so it does qualify.) The store is
// last-writer-wins between concurrent callers; any completed walk is a valid
// prior, an older one only costs reads. The rule is the same on both paths:
// a read walk (scanTreeForRead) that completes in time becomes the prior
// too, and a read walk shared by several callers is one walk, stored once.
//
// ⛔ The prior is published only after ReleaseData, as ScanDirTree's
// contract asks of a retained scan: the fast-path reads Hash, Stat,
// TenantIDs and ParseFailed, and keeping every file's bytes and decoded
// config alive until the next walk would be a retention nobody asked for.
// No caller of scanTree reads TreeFile.Data or Partials. Once published the
// scan is never mutated again, so concurrent walks may read it as a prior.
func (w *Writer) scanTree() (*cfg.TreeScan, error) {
	return w.walkTree(&w.stuckTreeScans)
}

// treeScanFlight is one read-path walk and the callers waiting on it (see
// scanTreeForRead). scan and err are set once, before done is closed.
type treeScanFlight struct {
	done chan struct{}
	scan *cfg.TreeScan
	err  error
}

// scanTreeForRead is the read path's conf.d walk, for the callers that only
// preview a write and take no lock (PreviewCurrent, JudgeWrite — via
// previewTenantFilePath — and PreviewPut). It is scanTree's bounded walk with two differences
// (#2153):
//
//   - ONE WALK IN FLIGHT. A caller that arrives while a read walk is running
//     does not start its own: it waits for that walk and gets its result —
//     the same scan, or the same error (a timeout included), so it waits no
//     longer than the walk's own bound. Without the writer lock nothing
//     else serialises these callers, so without this each would start a
//     walk of its own, and each could block on the same file before the
//     first timeout trips the breaker.
//   - ITS OWN BREAKER. The walk counts in stuckReadTreeScans, not
//     stuckTreeScans: a read walk left blocked fails later reads at once
//     (errTreeScanStuck, which ensureNotDeclaredElsewhere wraps in
//     ErrTenantTreeScan) until it returns, and never fails a write.
//
// ⚠️ A caller may get a walk that started BEFORE it arrived, so a write that
// landed in between may be missing from the verdict. That is acceptable for
// a preview only: the write itself is judged again, under w.mu, on a walk of
// its own (scanTree). ⛔ Which is why the write path must never join this
// walk — a walk started before the previous write landed would judge the
// next one against a tree that is already gone.
//
// The prior contract is walkTree's, unchanged: the shared walk commits once,
// and only if it completed in time.
func (w *Writer) scanTreeForRead() (*cfg.TreeScan, error) {
	w.readScanMu.Lock()
	if f := w.readScan; f != nil {
		w.readScanMu.Unlock()
		if w.onReadScanJoin != nil {
			w.onReadScanJoin()
		}
		<-f.done
		return f.scan, f.err
	}
	f := &treeScanFlight{done: make(chan struct{}), err: errReadScanAborted}
	w.readScan = f
	w.readScanMu.Unlock()
	// Clear before close: a caller that arrives after the walk ended starts
	// a new one rather than taking this finished result.
	defer func() {
		w.readScanMu.Lock()
		w.readScan = nil
		w.readScanMu.Unlock()
		close(f.done)
	}()
	f.scan, f.err = w.walkTree(&w.stuckReadTreeScans)
	return f.scan, f.err
}

// walkTree is the bounded walk behind scanTree and scanTreeForRead; stuck is
// the breaker of the path it walks for.
func (w *Writer) walkTree(stuck *atomic.Int32) (*cfg.TreeScan, error) {
	return w.walkTreeFrom(stuck, true)
}

// walkTreeFrom is walkTree; withPrior false walks cold (no prior: every file
// read and hashed), for a caller that found the prior's carried hash no
// longer matches a file's bytes (ResolveEffective). Either walk is
// published as the next prior under the same rule.
func (w *Writer) walkTreeFrom(stuck *atomic.Int32, withPrior bool) (*cfg.TreeScan, error) {
	var prior *cfg.TreeScan
	if withPrior {
		prior = w.treePrior.Load()
	}
	return w.walkDir(w.configDir, stuck, prior, func(s *cfg.TreeScan) { w.treePrior.Store(s) })
}

// walkDir is the bounded conf.d walk of root with prior as the walker's prior;
// publish runs, on the walking goroutine under the abandonment mutex, for a
// walk handed back to its caller (see walkTreeFrom for why only those). The
// batch staging tree (#2900) walks its own root with its own prior through it.
func (w *Writer) walkDir(root string, stuck *atomic.Int32, prior *cfg.TreeScan, publish func(*cfg.TreeScan)) (*cfg.TreeScan, error) {
	if stuck.Load() > 0 {
		return nil, errTreeScanStuck
	}
	timeout := w.treeScanTimeout
	type result struct {
		scan *cfg.TreeScan
		err  error
	}
	// boundedcall.RunCommit keeps #2153's publication rule: the commit runs
	// on the walking goroutine under the same mutex that decides abandonment,
	// and only for a walk handed back to its caller (returned, not panicked,
	// not abandoned) — so an errored, panicked or late walk never becomes the
	// prior.
	r, err := boundedcall.RunCommit(timeout, stuck, func() result {
		if w.onTreeScan != nil {
			w.onTreeScan()
		}
		// obs is a literal nil interface on purpose — see cfg.ScanObserver's
		// typed-nil trap.
		// The wall clock for the mtime fast-path (#4458: pkg/config reads
		// none): it ages the files' kernel mtimes.
		s, err := cfg.ScanDirTreeWith(root, prior, nil, discardScanLogger, cfg.ScanOptions{Now: time.Now})
		if err == nil {
			s.ReleaseData() // before anyone else can see s
		}
		return result{s, err}
	}, func(r result) {
		if r.err == nil {
			publish(r.scan)
		}
	})
	switch {
	case errors.Is(err, boundedcall.ErrStuck):
		return nil, errTreeScanStuck
	case errors.Is(err, boundedcall.ErrTimedOut):
		return nil, fmt.Errorf("%w after %v", errTreeScanTimeout, timeout)
	case err != nil: // boundedcall.ErrPanicked: the guard fails closed on it too
		return nil, err
	}
	return r.scan, r.err
}

// ensureNotDeclaredElsewhere is the #2078 guard: target may be written only if
// the exporter's own walker — the one whose duplicate verdict makes the
// exporter refuse the tree — attributes tenantID to no file, or to target.
//
// Same walker, not a re-implementation: which files count (extensions, hidden
// entries, `_` prefixes, symlinked roots) and what counts as a declaration (a
// file the full decode accepts) cannot drift from what the exporter loads.
//
// The judgement is made on the walk that walk returns — scanTree on the write
// path, scanTreeForRead on the preview path (see previewTenantFilePath).
func (w *Writer) ensureNotDeclaredElsewhere(walk func() (*cfg.TreeScan, error), tenantID, target string) error {
	scan, err := walk()
	if err != nil {
		return fmt.Errorf("%w: tenant %s: %w", ErrTenantTreeScan, tenantID, err)
	}
	located, lerr := scan.Locate(tenantID)
	var dup *cfg.DuplicateTenantError
	switch {
	case errors.Is(lerr, cfg.ErrTenantNotFound):
		return nil
	case errors.As(lerr, &dup):
		return fmt.Errorf("%w: tenant %s: %w", ErrTenantDeclaredElsewhere, tenantID, lerr)
	case lerr != nil:
		return fmt.Errorf("%w: tenant %s: %w", ErrTenantTreeScan, tenantID, lerr)
	}
	// Locate answers under scan.AbsRoot — absolute, and with a symlinked
	// configDir already resolved — while target is configDir-relative in
	// whatever form the operator passed. Compare in the walker's form: the
	// target is always a top-level file, so its walker path is AbsRoot/<base>.
	if filepath.Clean(located) == filepath.Join(scan.AbsRoot, filepath.Base(target)) {
		return nil
	}
	return fmt.Errorf("%w: tenant %s is declared by %s", ErrTenantDeclaredElsewhere, tenantID, located)
}

// PreviewCurrent returns the tenant's current file content for a preview, and
// whether the file exists. It resolves the file through
// previewTenantFilePath: no lock, the #2078 walk shared with concurrent
// previews (see scanTreeForRead).
func (w *Writer) PreviewCurrent(tenantID string) ([]byte, bool, error) {
	filePath, err := w.previewTenantFilePath(tenantID)
	if err != nil {
		return nil, false, err
	}
	existing, err := readTenantFile(filePath) // never blocks on a FIFO (#2939)
	if os.IsNotExist(err) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, fmt.Errorf("read existing: %w", err)
	}
	return existing, true, nil
}

// DiffTexts is the unified diff from current to proposed, for two texts the
// caller prepared itself (PreviewCurrent's bytes, or the masked preview,
// #1560). exists=false renders proposed as a new file. Equal texts
// give "".
//
// The header names current/<id>.yaml and proposed/<id>.yaml: no conf.d or
// temp-dir path reaches the caller. The tenant id never reaches git or the
// filesystem, though (#3062; CodeQL go/command-injection, go/path-injection):
// the diff runs, from inside a private directory, on two temporary files with
// the fixed names diffCurrentFile / diffProposedFile, and relabelDiffHeader
// then puts the id into the header lines as plain text.
func (w *Writer) DiffTexts(tenantID, current string, exists bool, proposed string) (string, error) {
	if !exists {
		// New file — show the entire proposed content as an addition
		var lines []string
		for _, line := range strings.Split(proposed, "\n") {
			lines = append(lines, "+"+line)
		}
		return strings.Join(lines, "\n"), nil
	}
	if current == proposed {
		return "", nil
	}

	dir, err := os.MkdirTemp("", "tenant-api-diff-*")
	if err != nil {
		return "", fmt.Errorf("create temp dir: %w", err)
	}
	defer func() { _ = os.RemoveAll(dir) }()
	for _, f := range []struct{ sub, text string }{
		{"current", current},
		{"proposed", proposed},
	} {
		if err := os.Mkdir(filepath.Join(dir, f.sub), 0o700); err != nil {
			return "", fmt.Errorf("create temp dir: %w", err)
		}
		if err := os.WriteFile(filepath.Join(dir, f.sub, diffFileName), []byte(f.text), 0o600); err != nil {
			return "", fmt.Errorf("write temp file: %w", err)
		}
	}

	// #3175: --no-ext-diff keeps diff.external / GIT_EXTERNAL_DIFF (a
	// program named only by config or the environment, which the driver
	// check does not cover) from running for a preview; --no-textconv is a
	// second layer behind that check's refusal of diff.*.textconv.
	// git diff exits 1 when there are differences — that's expected, so the error
	// is intentionally discarded. A deadline-killed diff likewise returns empty
	// output here (this is a read-only advisory diff, not a write path: a
	// read, its failure clears no lock).
	out, _ := w.git(gitOpts{cwd: dir, readOnly: true, out: outStdoutQuiet},
		"diff", "--no-index", "--no-ext-diff", "--no-textconv", "--", diffCurrentFile, diffProposedFile)
	return relabelDiffHeader(string(out), tenantID+".yaml"), nil
}

// The fixed temporary file names DiffTexts hands git, relative to its private
// directory. Fixed so that nothing a request carries is a git argument or a
// path component (#3062).
const (
	diffFileName     = "tenant.yaml"
	diffCurrentFile  = "current/" + diffFileName
	diffProposedFile = "proposed/" + diffFileName
)

// relabelDiffHeader renames the fixed file names in a `git diff --no-index`
// output's header (diff --git, ---, +++, a "Binary files" line) to
// current/<shown> and proposed/<shown>. Only the text before the first hunk
// is touched, so a content line that happens to spell a fixed name is kept
// as written.
func relabelDiffHeader(out, shown string) string {
	header, body := out, ""
	if i := strings.Index(out, "\n@@"); i >= 0 {
		header, body = out[:i], out[i:]
	}
	header = strings.NewReplacer(
		diffCurrentFile, "current/"+shown,
		diffProposedFile, "proposed/"+shown,
	).Replace(header)
	return header + body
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
	if w.writeTenantFile != nil {
		return w.writeTenantFile(path, content, perm)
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
