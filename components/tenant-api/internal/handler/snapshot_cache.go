package handler

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/vencil/tenant-api/internal/gitops"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// tenantSnapshot is one load of the config dir: the per-file summaries
// (loadAllTenants) and the exporter's view of the same tree (config.LoadDirAt,
// #1988). Both are shared across requests — DO NOT mutate. Filter / sort
// work on copies built downstream, and withConfigDerived copies before it
// attaches the per-request reading.
type tenantSnapshot struct {
	summaries []TenantSummary
	derived   configDerivation
	loadedAt  time.Time
	// served is the exporter's rows per tenant, resolved once from derived
	// at loadedAt (exporterRows); nil on a snapshot without a derivation.
	served *servedRows
}

// servedRows is a snapshot's /metrics rows, by tenant: derived.config
// resolved at the snapshot's instant, once, on first use (#4623: GET of a
// tenant with no root file of its name reads them).
type servedRows struct {
	once     sync.Once
	byTenant map[string][]cfg.ResolvedThreshold
	ok       bool
}

// exporterRows returns the rows /metrics served for tenantID at the
// snapshot's instant — the load's own resolve (chain and all), silent (the
// resolver's WARN lines are the exporter's to write) — and whether the load
// holds the tenant at all. false when there is no derivation, the tenant is
// not in it (loaded before it was added), or the resolve could not key a
// row. One resolve per snapshot, however many GETs read it.
func (s *tenantSnapshot) exporterRows(tenantID string) ([]cfg.ResolvedThreshold, bool) {
	c := s.derived.config
	if s.served == nil || c == nil {
		return nil, false
	}
	s.served.once.Do(func() {
		res, err := c.Resolve(s.loadedAt, cfg.ResolveOptions{Keys: true, Silent: true})
		if err != nil {
			return
		}
		keyed := res.Keyed
		s.served.byTenant = make(map[string][]cfg.ResolvedThreshold, len(c.Tenants))
		for _, k := range keyed {
			s.served.byTenant[k.Tenant] = append(s.served.byTenant[k.Tenant], k.ResolvedThreshold)
		}
		s.served.ok = true
	})
	if _, held := c.Tenants[tenantID]; !held || !s.served.ok {
		return nil, false
	}
	rows := make([]cfg.ResolvedThreshold, 0, len(s.served.byTenant[tenantID]))
	return append(rows, s.served.byTenant[tenantID]...), true
}

func loadTenantSnapshot(configDir string) (*tenantSnapshot, error) {
	summaries, err := loadAllTenants(configDir)
	if err != nil {
		return nil, err
	}
	// One instant for the snapshot (#4458): the config is built for it, and
	// it is the ConfigLoadedAt the response reports.
	at := time.Now()
	return &tenantSnapshot{summaries: summaries, derived: loadConfigDerivation(configDir, at), loadedAt: at,
		served: &servedRows{}}, nil
}

// underivedSnapshot is what is served when there is no trustworthy tree to
// derive from: the tenants, but no config_derived for any of them, with
// loadErr saying why. (withConfigDerived drops the raw per-file state values
// whenever there is no derivation — on every unknown path alike.)
func underivedSnapshot(summaries []TenantSummary, loadedAt time.Time, loadErr string) *tenantSnapshot {
	return &tenantSnapshot{summaries: summaries, derived: configDerivation{loadErr: loadErr}, loadedAt: loadedAt}
}

// Why a request got no derived state. All content-free: configDerivedMeta
// replaces any load error with scopedLoadError for scoped callers anyway.
const (
	writerBusyLoadError = "a config write is in progress; state not derived yet"
	stillLoadingError   = "config is still loading; state not derived yet"
	loadTimeoutError    = "config load did not finish in time; state not derived"
	loadPanicError      = "config load failed; state not derived"
)

// reloadWaitBound caps how long a request waits for ANOTHER request's reload
// before it answers without it. A reload never waits for the writer and its
// load is itself bounded (loadDeadline), so this only matters for a slow load.
const reloadWaitBound = 2 * time.Second

// defaultLoadDeadline bounds how long one load may hold the writer's tree
// lock (see tenantSnapshotCache). It is therefore also the longest a write
// can be delayed by a reader.
const defaultLoadDeadline = 5 * time.Second

// tenantSnapshotCache caches the disk scan + YAML parse of the full
// tenant set, and the config.LoadDirAt of the same dir, for the list and
// the search endpoints. LoadDirAt is a cold load (every file read and
// decoded), so per-request loading is exactly what this cache exists to
// prevent.
//
// Tied to the GitOps writer by WireTenantSnapshots:
//   - a load runs only while it holds the writer's tree lock, taken
//     WITHOUT waiting (TryWithTreeLock), so a write never delays a read;
//   - ONE reload at a time (singleflight). Other requests that need a
//     reload wait for it (bounded, and never past their own context)
//     instead of racing it for the tree lock, so "writer-busy" means only
//     that a write holds the tree. A request joins only a reload that
//     started after every Invalidate it has seen;
//   - every writer lock section ends with Invalidate, success or error.
//     Invalidate marks the snapshot STALE: it is older than the latest
//     write. ⛔ A stale snapshot is never served as known. When no fresh
//     answer can be had — a write holds the tree, the wait for another
//     request's reload ran out, the load failed — the answer is UNKNOWN:
//     the tenants (from the last snapshot when there is one), no
//     config_derived, raw values dropped, load_error saying why. A snapshot
//     that is not stale is served as known even while a write runs;
//   - one load holds the tree lock for at most loadDeadline. It runs in a
//     goroutine: a read that never returns (a stuck network mount — the
//     exporter's walker blocks on one; a FIFO named *.yaml it no longer
//     opens, #2939) would otherwise keep the tree lock, and every write, forever.
//     Past the deadline the reload releases the lock and answers unknown;
//     the load's eventual result is discarded, and no other load starts
//     until it returns — at most one such goroutine exists at a time. A
//     panic in the load is recovered into an unknown answer as well;
//   - in PR mode the load first checks the tree is on the base branch with
//     nothing the loader would read uncommitted (gitops.TreeOnBase). A PR
//     branch checked out in it holds an unmerged proposal; that tree is
//     never derived from.
//
// The TTL bounds how long a change made OUTSIDE this API (a git pull, a
// ConfigMap swap) can go unseen. tenant-api has no conf.d watcher.
type tenantSnapshotCache struct {
	// mu guards the fields below. ⛔ Never held across a load or a wait.
	mu       sync.Mutex
	cached   *tenantSnapshot
	stale    bool   // Invalidate was called since cached was loaded
	gen      uint64 // Invalidate count
	inflight *snapshotReload
	stuck    bool // a load passed its deadline and has not returned yet
	ttl      time.Duration

	// loadDeadline bounds one load (0 → defaultLoadDeadline).
	loadDeadline time.Duration
	// tryReadTree runs a load under the writer's tree lock, or reports
	// false without running it when a write holds the lock; nil loads
	// directly (no writer: tests, or a deployment that never writes).
	tryReadTree func(func()) bool
	// checkTree runs before a load; non-nil error means the tree must not
	// be derived from (PR mode: TreeOnBase).
	checkTree func() error
	// afterLoad is a test seam, run after a load read conf.d and before its
	// result is published.
	afterLoad func()
}

// snapshotReload is one in-flight reload; done closes when snap/err are set.
type snapshotReload struct {
	gen  uint64 // c.gen when the reload started
	done chan struct{}
	snap *tenantSnapshot
	err  error
}

// loadOutcome is what one bounded load produced.
type loadOutcome struct {
	snap     *tenantSnapshot
	err      error
	treeErr  error
	panicked bool
}

// NewTenantSnapshotCache constructs a cache with the default TTL.
// Tests inject a shorter TTL by setting `ttl` after construction.
func NewTenantSnapshotCache() *tenantSnapshotCache {
	return &tenantSnapshotCache{ttl: snapshotTTL}
}

// maxAge is how old a snapshot the cache serves fresh may be: its TTL
// (snapshotTTL unless a test shortened it). A nil cache loads on every call.
func (c *tenantSnapshotCache) maxAge() time.Duration {
	if c == nil || c.ttl <= 0 {
		return snapshotTTL
	}
	return c.ttl
}

// WireTenantSnapshots builds the cache Deps.SearchCache serves from, ties
// it to writer (see tenantSnapshotCache) and loads it once, so a request
// arriving during the first write still has a base snapshot to serve.
// prMode enables the base-branch check. cmd/server calls it; a nil writer
// yields an unwired cache.
func WireTenantSnapshots(writer *gitops.Writer, configDir string, prMode bool) *tenantSnapshotCache {
	c := wireTenantSnapshots(writer, prMode)
	_, _ = c.snapshot(context.Background(), configDir) // prime; an error is retried by the first request
	return c
}

func wireTenantSnapshots(writer *gitops.Writer, prMode bool) *tenantSnapshotCache {
	c := NewTenantSnapshotCache()
	if writer != nil {
		c.tryReadTree = writer.TryWithTreeLock
		writer.SetOnTreeRelease(c.Invalidate)
		if prMode {
			c.checkTree = writer.TreeOnBase
		}
	}
	return c
}

// snapshot returns a fresh-or-cached snapshot, or an unknown one (see
// tenantSnapshotCache). A nil cache (tests that build Deps literally) loads
// on every call. ctx ends the wait for another request's reload.
func (c *tenantSnapshotCache) snapshot(ctx context.Context, configDir string) (*tenantSnapshot, error) {
	if c == nil {
		return loadTenantSnapshot(configDir)
	}
	for {
		c.mu.Lock()
		cur, stale, gen := c.cached, c.stale, c.gen
		if cur != nil && !stale && time.Since(cur.loadedAt) < c.ttl {
			c.mu.Unlock()
			return cur, nil
		}
		r := c.inflight
		if r == nil {
			r = &snapshotReload{gen: gen, done: make(chan struct{})}
			c.inflight = r
			c.mu.Unlock()
			c.reload(configDir, r, cur)
			return r.snap, r.err
		}
		c.mu.Unlock()

		// Another request is reloading: wait for it, but not forever and
		// not past this request's own life.
		wait := time.NewTimer(reloadWaitBound)
		select {
		case <-r.done:
			wait.Stop()
		case <-ctx.Done():
			wait.Stop()
			return nil, ctx.Err()
		case <-wait.C:
			return c.answerWithout(configDir, cur, stillLoadingError)
		}
		// Its result answers this request only if it started after every
		// Invalidate this request saw; otherwise loop and reload again.
		if r.gen == gen {
			return r.snap, r.err
		}
	}
}

// answerWithout answers when no fresh load is available: cur if it is still
// the cached snapshot and not stale (known), otherwise unknown with why.
func (c *tenantSnapshotCache) answerWithout(configDir string, cur *tenantSnapshot, why string) (*tenantSnapshot, error) {
	c.mu.Lock()
	known := cur != nil && c.cached == cur && !c.stale
	c.mu.Unlock()
	if known {
		return cur, nil
	}
	return unknownSnapshot(configDir, cur, why)
}

// unknownSnapshot lists the tenants without derived state: from cur when
// there is one, otherwise from the root tenant files as they stand
// (loadRootTenants: no walk below the root — the full load just failed to
// finish one; known limitation: that read is not under the tree lock).
func unknownSnapshot(configDir string, cur *tenantSnapshot, why string) (*tenantSnapshot, error) {
	if cur != nil {
		return underivedSnapshot(cur.summaries, cur.loadedAt, why), nil
	}
	summaries, err := loadRootTenants(configDir)
	if err != nil {
		return nil, err
	}
	return underivedSnapshot(summaries, time.Now(), why), nil
}

// reload performs r: at most one bounded load under the tree lock, published
// to the cache and to every request waiting on r. Whatever happens — a
// panic included — r is completed and the cache is free to reload again.
func (c *tenantSnapshotCache) reload(configDir string, r *snapshotReload, cur *tenantSnapshot) {
	defer func() {
		if p := recover(); p != nil {
			slog.Error("tenant snapshot reload panicked", "panic", p)
			r.snap, r.err = unknownSnapshot(configDir, cur, loadPanicError)
		}
		c.mu.Lock()
		c.inflight = nil
		c.mu.Unlock()
		close(r.done)
	}()

	c.mu.Lock()
	stuck := c.stuck
	c.mu.Unlock()
	if stuck {
		// A previous load is still blocked; do not start a second one.
		r.snap, r.err = c.answerWithout(configDir, cur, loadTimeoutError)
		return
	}

	var out loadOutcome
	var timedOut bool
	work := func() { out, timedOut = c.boundedLoad(configDir) }
	locked := true
	if c.tryReadTree != nil {
		locked = c.tryReadTree(work)
	} else {
		work()
	}

	switch {
	case !locked:
		// A WRITE holds the tree (readers never contend for it: this is the
		// only reload in flight).
		r.snap, r.err = c.answerWithout(configDir, cur, writerBusyLoadError)
	case timedOut:
		r.snap, r.err = unknownSnapshot(configDir, cur, loadTimeoutError)
	case out.panicked:
		r.snap, r.err = unknownSnapshot(configDir, cur, loadPanicError)
	case out.treeErr != nil:
		// Not cached: every reload re-checks until the tree is back on base.
		r.snap, r.err = unknownSnapshot(configDir, cur, relativeToConfDir(out.treeErr.Error(), configDir))
	case out.err != nil:
		r.err = out.err
	default:
		r.snap = out.snap
		c.mu.Lock()
		c.cached = out.snap
		// An Invalidate that landed while this load ran may describe a
		// change the load did not see; keep the result, but reload next time.
		c.stale = c.gen != r.gen
		c.mu.Unlock()
	}
}

// boundedLoad runs the tree check and the load in a goroutine and waits at
// most loadDeadline for it. Past the deadline it marks the cache stuck until
// the goroutine returns, and reports timedOut; the result is then discarded.
func (c *tenantSnapshotCache) boundedLoad(configDir string) (loadOutcome, bool) {
	done := make(chan loadOutcome, 1)
	go func() {
		var out loadOutcome
		defer func() {
			if p := recover(); p != nil {
				slog.Error("tenant snapshot load panicked", "panic", p)
				out = loadOutcome{panicked: true}
			}
			done <- out
		}()
		if c.checkTree != nil {
			if out.treeErr = c.checkTree(); out.treeErr != nil {
				return
			}
		}
		out.snap, out.err = loadTenantSnapshot(configDir)
		if c.afterLoad != nil {
			c.afterLoad()
		}
	}()
	deadline := c.loadDeadline
	if deadline <= 0 {
		deadline = defaultLoadDeadline
	}
	t := time.NewTimer(deadline)
	defer t.Stop()
	select {
	case out := <-done:
		return out, false
	case <-t.C:
		slog.Warn("tenant snapshot load passed its deadline; releasing the tree lock", "deadline", deadline)
		c.mu.Lock()
		c.stuck = true
		c.mu.Unlock()
		go func() {
			<-done // discarded
			c.mu.Lock()
			c.stuck = false
			c.mu.Unlock()
		}()
		return loadOutcome{}, true
	}
}

// Invalidate marks the snapshot stale: it is never served as known again, and
// the next request reloads when it can take the tree lock. Nil-receiver safe.
func (c *tenantSnapshotCache) Invalidate() {
	if c == nil {
		return
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	c.stale = true
	c.gen++
}
