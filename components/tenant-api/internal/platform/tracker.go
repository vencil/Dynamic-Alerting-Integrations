package platform

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/jonboulle/clockwork"
)

// Lister fetches the current open PRs/MRs from a Git hosting platform.
// Returned PRInfo entries should already be filtered to those owned by
// tenant-api (provider-side branch-prefix filtering, etc.).
type Lister func() ([]PRInfo, error)

// Compile-time interface assertion: *PollingTracker implements Tracker.
var _ Tracker = (*PollingTracker)(nil)

// ownPR is a PR/MR this process registered, and when it was registered or a
// Sync last listed it.
type ownPR struct {
	pr   PRInfo
	seen time.Time
}

// ownGrace is how long the record of a PR/MR the forge does not list is kept.
// It blocks no tenant meanwhile; it is there for a batch PR/MR the forge lists
// late (its list lagging, or a create that answered 5xx and went through after
// the next Sync), whose tenants no other source names.
const ownGrace = 10 * time.Minute

// PollingTracker is the shared cache+poll engine for Git-platform
// pending-PR/MR tracking. GitHub and GitLab PR modes both construct it
// (cmd/server wirePRBackend) and differ only in (a) the Lister they
// pass — the forge client's ListOpenPRs — and (b) the provider-name
// string used in log lines.
//
// Design (ADR-301): eventual consistency — the cache may be up to
// `syncInterval` stale. Concurrent reads use sync.RWMutex; sync()
// acquires a write lock only at the moment of cache replacement.
//
// The polling cadence is floor-clamped at 10s to prevent operators
// accidentally hammering the platform API with sub-second intervals
// (which usually triggers rate limits and earns the deployment a
// platform-side IP block).
type PollingTracker struct {
	lister   Lister
	provider string // "github" / "gitlab" — used in log lines only

	// clock abstracts time.Now() / time.NewTicker so tests can drive the
	// WatchLoop ticker deterministically with a clockwork.FakeClock instead
	// of waiting for real wall-clock ticks. Production constructors plug in
	// clockwork.NewRealClock(); test code can use SetClock to swap in
	// clockwork.NewFakeClock and then `Advance(syncInterval)` to fire ticks
	// synchronously, so TestWatchLoop_TickerTriggersAdditionalSyncs does not
	// depend on runner timing (TRK-011).
	clock clockwork.Clock

	mu         sync.RWMutex
	pendingPRs []PRInfo
	byTenant   map[string]PRInfo   // tenantID → most recent pending PR/MR
	claimed    map[string]struct{} // tenantID → in-flight PR/MR creation claim
	// own holds the PRs/MRs this process registered (RegisterPR), by head
	// branch, until ownGrace after a Sync last listed them. Sync takes two things from it that the forge's list lacks:
	//   - a PR/MR registered while that list was being fetched, which the list
	//     may not show yet;
	//   - the tenants of a batch PR/MR (#3123): the branch names none, and the
	//     PR body is free text anyone with write access to the repository can
	//     edit. A batch PR/MR absent from own (created before a restart) keeps
	//     an empty Tenants.
	own          map[string]ownPR
	syncInterval time.Duration
	lastSync     time.Time

	// refreshMu + refreshInflight dedup concurrent RefreshNow calls (#644 Gemini
	// review). N simultaneous same-tenant 409s would otherwise fire N parallel
	// Sync→ListOpenPRs calls and trip the forge secondary/abuse rate limit; this
	// guard collapses them to ONE in-flight Sync, with later callers waiting on
	// the same done channel (or on their own ctx, whichever fires first).
	refreshMu       sync.Mutex
	refreshInflight chan struct{}
}

// minSyncInterval is the floor for sync cadence. Constructors clamp
// any below-minimum value up to a safe default.
const minSyncInterval = 10 * time.Second

// defaultSyncInterval is what gets substituted when the requested
// interval is below the floor.
const defaultSyncInterval = 30 * time.Second

// NewPollingTracker constructs a tracker that calls `lister` on each
// poll. `provider` is just a tag for log lines ("github" / "gitlab").
// `syncInterval` below 10s is clamped to 30s — operators shouldn't
// be polling that aggressively, see PollingTracker doc.
func NewPollingTracker(lister Lister, provider string, syncInterval time.Duration) *PollingTracker {
	if syncInterval < minSyncInterval {
		syncInterval = defaultSyncInterval
	}
	return &PollingTracker{
		lister:       lister,
		provider:     provider,
		clock:        clockwork.NewRealClock(),
		byTenant:     make(map[string]PRInfo),
		claimed:      make(map[string]struct{}),
		own:          make(map[string]ownPR),
		syncInterval: syncInterval,
	}
}

// SetClock swaps the clock used by WatchLoop's ticker + Sync's lastSync
// stamp. Test-only — production code constructs trackers via
// NewPollingTracker which installs a real clock. Calling this after
// WatchLoop has started is undefined (the ticker is bound to whichever
// clock was current at NewTicker time).
func (t *PollingTracker) SetClock(c clockwork.Clock) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.clock = c
}

// WatchLoop runs an initial sync, then re-syncs every syncInterval.
// Runs until stopCh is closed. Caller is responsible for goroutine
// lifecycle.
func (t *PollingTracker) WatchLoop(stopCh <-chan struct{}) {
	t.Sync()

	ticker := t.clock.NewTicker(t.syncInterval)
	defer ticker.Stop()

	for {
		select {
		case <-ticker.Chan():
			t.Sync()
		case <-stopCh:
			return
		}
	}
}

// Sync fetches the current open PRs/MRs via the lister and replaces
// the cache. Errors are logged but not propagated — the tracker keeps
// serving stale data rather than going dark on transient API failures.
//
// Exported (vs. internal sync()) so tests can drive the poll
// deterministically without waiting on the WatchLoop ticker.
func (t *PollingTracker) Sync() {
	// Which registrations existed BEFORE the forge call. One missing from the
	// listing no longer blocks its tenants if it was already known then — one
	// registered while the call was in flight is a PR the listing may simply not show
	// yet. A copy of the key set, taken under the lock: RegisterPR writes the
	// map, so it must not be read outside the lock.
	t.mu.RLock()
	before := make(map[string]struct{}, len(t.own))
	for ref := range t.own {
		before[ref] = struct{}{}
	}
	t.mu.RUnlock()

	prs, err := t.lister()
	if err != nil {
		slog.Warn("tracker sync failed", "provider", t.provider, "error", err)
		return
	}

	// A batch branch names no tenant; its tenants are re-attached below,
	// under the lock, from the records current at that moment.
	prs = append([]PRInfo(nil), prs...)
	for i := range prs {
		if IsBatchBranch(prs[i].HeadRef) {
			prs[i].TenantID = ""
			prs[i].Tenants = nil
		}
	}

	conflicts := 0
	listed := make(map[string]struct{}, len(prs))
	for _, pr := range prs {
		listed[pr.HeadRef] = struct{}{}
		// #646: surface any tracked PR/MR that the forge reports as in
		// conflict. This is near-impossible by construction (one PR per tenant
		// via ClaimTenants dedup, unique {tenantID}.yaml files; shared files are
		// direct-commit, never PRs), so a conflict here means an out-of-band
		// edit (manual PR commit, base-branch force-push) — worth a loud log.
		// GitHub PRs are always MergeableUnknown (list API omits it), so in
		// practice only GitLab MRs can raise this.
		if pr.Mergeable == MergeableConflict {
			conflicts++
			slog.Warn("forge PR/MR in merge conflict",
				"provider", t.provider, "tenant", pr.TenantID,
				"number", pr.Number, "url", pr.WebURL)
		}
	}

	t.mu.Lock()
	for i := range prs {
		if reg, ok := t.own[prs[i].HeadRef]; ok {
			if IsBatchBranch(prs[i].HeadRef) {
				prs[i].Tenants = append([]string(nil), reg.pr.Tenants...)
			}
			reg.seen = t.clock.Now()
			t.own[prs[i].HeadRef] = reg
		}
	}
	for ref, reg := range t.own {
		if _, ok := listed[ref]; ok {
			continue
		}
		if _, known := before[ref]; known {
			if t.clock.Since(reg.seen) > ownGrace {
				delete(t.own, ref)
			}
			continue
		}
		prs = append(prs, reg.pr) // registered during the forge call
	}
	// Every tenant resolves to its newest open PR/MR (by Number: GitHub PR
	// numbers and GitLab IIDs are both monotonic), the covered tenants of a
	// batch to the batch. A tenant left out here would look PR-less, and
	// ClaimTenants would let a second PR/MR be opened on its file.
	byTenant := make(map[string]PRInfo, len(prs))
	for _, pr := range prs {
		ids := pr.Tenants
		if pr.TenantID != "" {
			ids = []string{pr.TenantID}
		}
		for _, id := range ids {
			if existing, ok := byTenant[id]; !ok || pr.Number > existing.Number {
				byTenant[id] = pr
			}
		}
	}
	t.pendingPRs = prs
	t.byTenant = byTenant
	t.lastSync = t.clock.Now()
	t.mu.Unlock()

	setConflictCount(t.provider, conflicts)
	slog.Info("tracker synced", "provider", t.provider, "pending", len(prs), "conflicts", conflicts)
}

// RefreshNow forces an out-of-cadence Sync, bounded by ctx (#644). Used by the
// 409/pending_pr_exists handler path to close the polling-staleness window: after
// a merge, the cache shows the PR as still open until the next periodic sync (up
// to ~30 s) → spurious 409. We dispatch Sync in a goroutine and return as soon as
// EITHER it completes OR ctx expires. ctx-expiry does NOT cancel the in-flight
// Sync (the Lister has no ctx today; that's the #645 / ListOpenPRs(ctx) refactor)
// — we just stop waiting on it, so the handler can fall through to a stale-409 in
// bounded time. The Sync eventually completes and populates the cache for the
// next request. Safe: never WORSE than today (today the handler just returns 409
// without trying to refresh at all).
func (t *PollingTracker) RefreshNow(ctx context.Context) {
	// Defensive fast-path: if ctx is already Done (a misconfigured caller passing
	// a cancelled ctx), skip even spawning the Sync goroutine. The handler uses a
	// detached context.Background() parent so this normally never fires in prod.
	if err := ctx.Err(); err != nil {
		return
	}

	// In-flight dedup (#644 Gemini): N simultaneous same-tenant 409s would
	// otherwise stampede N forge ListOpenPRs calls and trip the secondary rate
	// limit. Collapse to ONE underlying Sync; later callers wait on the same
	// done channel (or on their own ctx, whichever fires first). Note this only
	// dedups RefreshNow-vs-RefreshNow — the periodic WatchLoop.Sync is still
	// independent, but it's at most one extra concurrent call per 30 s and is
	// the cadence we ALREADY accept.
	t.refreshMu.Lock()
	if existing := t.refreshInflight; existing != nil {
		t.refreshMu.Unlock()
		select {
		case <-existing:
		case <-ctx.Done():
		}
		return
	}
	done := make(chan struct{})
	t.refreshInflight = done
	t.refreshMu.Unlock()

	go func() {
		t.Sync()
		t.refreshMu.Lock()
		t.refreshInflight = nil
		t.refreshMu.Unlock()
		close(done)
	}()

	select {
	case <-done:
	case <-ctx.Done():
		// Sync continues in background; handler proceeds with the cache as-is.
	}
}

// PendingPRs returns a copy of all tracked pending PRs/MRs, without the
// unconfirmed ones (RegisterPR): there may be nothing to show.
func (t *PollingTracker) PendingPRs() []PRInfo {
	t.mu.RLock()
	defer t.mu.RUnlock()
	out := make([]PRInfo, 0, len(t.pendingPRs))
	for _, pr := range t.pendingPRs {
		if pr.Number != 0 {
			out = append(out, pr)
		}
	}
	return out
}

// PendingPRForTenant returns the most-recent pending PR/MR for the
// given tenant, if any. An unconfirmed one (RegisterPR) is not returned,
// though HasPendingPR reports it.
func (t *PollingTracker) PendingPRForTenant(tenantID string) (PRInfo, bool) {
	t.mu.RLock()
	defer t.mu.RUnlock()
	pr, ok := t.byTenant[tenantID]
	if pr.Number == 0 {
		return PRInfo{}, false
	}
	return pr, ok
}

// HasPendingPR reports whether a tenant has at least one open PR/MR, or an
// unconfirmed one (RegisterPR).
func (t *PollingTracker) HasPendingPR(tenantID string) bool {
	t.mu.RLock()
	defer t.mu.RUnlock()
	_, ok := t.byTenant[tenantID]
	return ok
}

// ClaimTenants atomically reserves tenantIDs for one in-flight PR/MR creation,
// all or none. It returns, in the order given, the tenants that already have a
// registered/cached pending PR OR an outstanding claim — i.e. another request
// is already creating one — and claims nothing unless there are none. An id
// given twice is one claim (a batch may hold several ops for one tenant).
//
// This is the dedup atomicity point: correctness for two concurrent writes of
// one tenant rests here, on a synchronous check-and-set under the write lock,
// independent of the async poll cadence (which is why the poll-window race —
// analogous to the #527 federation-token TOCTOU — cannot occur).
//
// SCOPE: like the rest of this in-memory tracker, the claim is per-process.
// PR-mode dedup therefore assumes a single tenant-api replica (the default;
// helm replicaCount=1). Running >1 replica in PR mode is unsupported — each
// replica has an independent cache + claim set, so neither this claim nor the
// poll cache dedups across pods.
func (t *PollingTracker) ClaimTenants(tenantIDs []string) (blocked []string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	seen := make(map[string]struct{}, len(tenantIDs))
	for _, id := range tenantIDs {
		if _, dup := seen[id]; dup {
			continue
		}
		seen[id] = struct{}{}
		_, pending := t.byTenant[id]
		_, claiming := t.claimed[id]
		if pending || claiming {
			blocked = append(blocked, id)
		}
	}
	if len(blocked) > 0 {
		return blocked
	}
	if t.claimed == nil {
		// Defensive: tolerate trackers built as a struct literal (some tests)
		// rather than via NewPollingTracker. delete() on a nil map is already
		// safe, so ReleaseClaims/RegisterPR need no such guard.
		t.claimed = make(map[string]struct{}, len(seen))
	}
	for id := range seen {
		t.claimed[id] = struct{}{}
	}
	return nil
}

// ReleaseClaims drops in-flight claims. No-op for a tenant without one. Call
// on a failed PR/MR creation so a retry isn't blocked by a stuck claim.
func (t *PollingTracker) ReleaseClaims(tenantIDs []string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	for _, id := range tenantIDs {
		delete(t.claimed, id)
	}
}

// RegisterPR adds a freshly-created PR/MR to the cache immediately,
// before the next poll. If the same tenant already has an entry, the
// existing entry is replaced (avoids transient duplicates between
// "client just created" and "next sync confirms it").
//
// A batch PR/MR (pr.Tenants non-empty, #3123) is ONE entry covering all its
// tenants: it is listed once, each covered tenant resolves to it
// (PendingPRForTenant / HasPendingPR), and its tenant list is kept for Sync to
// re-attach. It used to be registered once per tenant, which listed it to
// anyone who could read any one of them.
//
// A PR/MR with Number 0 is unconfirmed: the forge was asked to open it and it
// is not known whether it did (!CreateRefused). It blocks its tenants
// (HasPendingPR, ClaimTenants) but is not listed; the next Sync replaces it
// with the PR/MR the forge lists for its HeadRef, or unblocks its tenants.
func (t *PollingTracker) RegisterPR(pr PRInfo) {
	t.mu.Lock()
	defer t.mu.Unlock()

	if len(pr.Tenants) > 0 {
		pr.TenantID = ""
		pr.Tenants = append([]string(nil), pr.Tenants...)
	}
	if t.own == nil { // a tracker built as a struct literal (some tests)
		t.own = make(map[string]ownPR)
	}
	t.own[pr.HeadRef] = ownPR{pr: pr, seen: t.clock.Now()}

	if len(pr.Tenants) > 0 {
		for _, id := range pr.Tenants {
			delete(t.claimed, id)
			t.byTenant[id] = pr
		}
		for i, existing := range t.pendingPRs {
			if existing.HeadRef == pr.HeadRef {
				t.pendingPRs[i] = pr
				return
			}
		}
		t.pendingPRs = append(t.pendingPRs, pr)
		return
	}

	// The real PR now represents the pending state — supersede any
	// synchronous claim so it doesn't outlive the PR (a stale claim would
	// block the tenant forever once the PR later merges out of byTenant).
	delete(t.claimed, pr.TenantID)

	if pr.TenantID == "" {
		t.pendingPRs = append(t.pendingPRs, pr)
		return
	}

	for i, existing := range t.pendingPRs {
		if existing.TenantID == pr.TenantID {
			t.pendingPRs[i] = pr
			t.byTenant[pr.TenantID] = pr
			return
		}
	}
	t.pendingPRs = append(t.pendingPRs, pr)
	t.byTenant[pr.TenantID] = pr
}

// LastSyncTime returns the timestamp of the most recent Sync call.
// Zero value indicates Sync has never run.
func (t *PollingTracker) LastSyncTime() time.Time {
	t.mu.RLock()
	defer t.mu.RUnlock()
	return t.lastSync
}

// SyncInterval returns the (possibly floor-clamped) poll interval.
// Exported for test inspection.
func (t *PollingTracker) SyncInterval() time.Duration {
	return t.syncInterval
}
