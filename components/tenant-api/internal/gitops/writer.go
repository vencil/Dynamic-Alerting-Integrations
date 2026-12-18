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
	"os"
	"sync"
	"sync/atomic"
	"time"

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
