// Package gitops implements commit-on-write operations for tenant config files.
//
// Design (ADR-301):
//   - Writes are admitted through a bounded queue (admission.go) and run one
//     at a time under the single-writer lock.
//   - A direct write commits onto the base the generator judged and advances
//     HEAD with a compare-and-swap `update-ref` (commit_cas.go, publish.go):
//     a commit that landed from outside the process in between refuses it.
//   - Commits use the operator's email as git author for audit trail.
//   - The generator judges the written tree before anything is committed
//     or published; a batch writes its tenant files into staging first.
//   - PR-based write-back mode commits to a feature branch in a
//     staging worktree and pushes it for the forge's pull request instead of
//     committing to the base branch.
package gitops

import (
	"os"
	"sync"
	"sync/atomic"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// Writer handles GitOps write-back operations.
type Writer struct {
	mu             sync.Mutex
	configDir      string        // path to conf.d/ directory (YAML files live here)
	gitDir         string        // git repository root (may differ from configDir)
	committerName  string        // SetCommitter; empty = the author
	committerEmail string        // SetCommitter; empty = the author
	onTreeRelease  func()        // #1988: after EVERY w.mu section (success or error), post-unlock; see lockTree
	gitTimeout     time.Duration // per-git-command wall-clock deadline (#630); NewWriter: DefaultGitTimeout; SetGitTimeout
	gitWaitDelay   time.Duration // cmd.WaitDelay grace after a deadline kill (#630); NewWriter: defaultGitKillGrace
	gitBinary      string        // git executable; "git" in prod, overridden in tests (timeout seam)
	baseBranch     string        // PR-mode base to branch from / return to (#638); NewWriter: defaultBaseBranch
	fetchTimeout   time.Duration // in-lock base fetch deadline (TRK-318); NewWriter: DefaultGitFetchTimeout; SetFetchTimeout

	// validator is the generator's verdict every content-changing write asks
	// for before it commits (#2903, write_validator.go). Required (#1535):
	// nil refuses every content-changing write with ErrNoValidator.
	validator WriteValidator

	// previewMu admits one PUT preview's judgement at a time (JudgePreview,
	// #3016): the generator judges one write at a time, and a preview that
	// waited behind another would queue ahead of the writes it competes
	// with — a busy one is answered "not judged" instead.
	previewMu sync.Mutex

	// explaining holds the one ExplainRouting asked at a time.
	explaining chan struct{}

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

	// PR mode's sync of the serving tree with the remote base (base_sync.go).
	// baseUnsettled: the tree is not known to match the local base branch —
	// before the first anchoring (NewWriter), and while advanceBase moves
	// them. baseSyncedAt: BaseSynced's time, Unix nanoseconds, 0 for never.
	baseUnsettled atomic.Bool
	baseSyncedAt  atomic.Int64

	// repoLocs caches where the repository is (repo, repo_locs.go).
	repoLocs repoLocCache

	// storeScan is the tenant_api_store_unreadable_entries gauge's own
	// conf.d walk, cached (StoreUnreadable, store_health.go).
	storeScan storeScanCache

	// hooks are the TEST-ONLY seams (testHooks). Per-Writer, so parallel
	// tests cannot see each other's hooks; the zero value is production.
	hooks testHooks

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

// testHooks are the Writer's TEST-ONLY seams. Every field is nil in
// production; a caller checks for nil before calling one, so the zero value
// changes nothing.
type testHooks struct {
	// gitTestEnv is added to every git command's environment, after the
	// process's.
	gitTestEnv []string

	// onCommitted: a direct write calls it, when non-nil, with the tenant id
	// once its commit is published; a batch calls it once per tenant it
	// changed.
	onCommitted func(tenantID string)

	// onTreeScan: walkTree calls it, when non-nil, once per walk it starts,
	// on the walking goroutine inside the treeScanTimeout bound — so a test
	// can hold a walk open, or make it outlive the bound, without a FIFO.
	onTreeScan func()

	// onReadScanJoin: scanTreeForRead calls it, when non-nil, each time a
	// caller joins a read walk already in flight instead of starting one.
	onReadScanJoin func()

	// onEffectiveWalked: ResolveEffective calls it, when non-nil, after each
	// walk returns and before the resolve reads the files — so a test can
	// change the tree between the two.
	onEffectiveWalked func()

	// beforeBatchSync: publishBatch calls it, when non-nil, after the serving
	// branch was advanced to a batch's commit and before the serving worktree
	// is brought up to it; an error it returns is a failure after the commit
	// landed.
	beforeBatchSync func() error

	// writeTenantFile: writeTenant calls it, when non-nil, instead of
	// writeFileAtomic for the tenant file a PR-mode write, a batch op or a
	// published direct write (gitCommitOnto) writes — so a test can fail that
	// write (there is no structural way to make the rename fail under euid 0).
	writeTenantFile func(path string, content []byte, perm os.FileMode) error

	// beforeCASAdvance: gitCommitOnto calls it, when non-nil, after the commit
	// object is made and the real index synced, and before HEAD is advanced
	// onto it — where a commit from outside the process can still land.
	beforeCASAdvance func()

	// afterBaseSample: sampleJudgedBase calls it, when non-nil, right after it
	// sampled HEAD as the judged base and before the write reads the tenant
	// file. afterTenantRead: validateTenantFile calls it, when non-nil, after
	// the reads (base_hash precondition, merge base) and before the generator
	// judges.
	afterBaseSample func()
	afterTenantRead func()

	// prBranchClock and prBranchSuffix: prBranchName takes the time from
	// prBranchClock and the random suffix from prBranchSuffix when they are
	// non-nil (otherwise time.Now and crypto/rand), so a test can put two
	// writes in the same second, or give them the same name.
	prBranchClock  func() time.Time
	prBranchSuffix func() string

	// onBatchStaging: openStaging calls it, when non-nil, with each staging
	// tree it opened.
	onBatchStaging func(*stagingTree)

	// onMergeInstant: readMergeValidateIn calls it, when non-nil, with each
	// op's tenant and the instant its merge is judged at — so a test can see
	// that a batch's ops share one.
	onMergeInstant func(tenantID string, at time.Time)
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
		gitTimeout:      DefaultGitTimeout,
		gitWaitDelay:    defaultGitKillGrace,
		fetchTimeout:    DefaultGitFetchTimeout,
		gitBinary:       "git",
		explaining:      make(chan struct{}, 1),
		baseBranch:      defaultBaseBranch,
		treeScanTimeout: defaultTreeScanTimeout,
		maxWriteAdmit:   1 + DefaultWriteQueueDepth, // 1 in-flight + N queued
	}
	w.baseUnsettled.Store(true)
	w.storeScan.minInterval = defaultStoreScanMinInterval
	w.storeScan.now = time.Now
	w.storeScan.scan = w.scanStoreFaults
	// Single execution token = single-writer serialisation in front of w.mu, but
	// ctx-aware (TRK-320). Pre-loaded with one token.
	w.writeExec = make(chan struct{}, 1)
	w.writeExec <- struct{}{}
	return w
}

// SetCommitter sets the committer identity of this Writer's commits; an
// empty name or email is the commit's author.
func (w *Writer) SetCommitter(name, email string) {
	w.committerName, w.committerEmail = name, email
}
