// Package configwatcher implements the shared hot-reload-from-disk
// pattern used by all tenant-api YAML config managers (rbac /
// policy / groups / views).
//
// Pre-PR-8 each of those four packages had its own Manager type with
// near-identical scaffolding — atomic cache, SHA-256-keyed
// dedup of disk reads, missing-file → empty-config fallback,
// WatchLoop for periodic re-reads (rbac / policy) or Reload for
// post-write refresh (groups / views). The boilerplate was ~80 LoC
// per package, shipping the same six-step load function four times.
//
// `Watcher[T]` is the generic core. Each domain-specific Manager
// embeds `*Watcher[ConfigType]` and contributes only its own
// per-config methods (Allowed for rbac, OrgsForTenant for
// tenantorg, ListGroups for groups, etc.). Get / Reload / WatchLoop
// promote through the embed.
//
// Concurrency: reads are lock-free (one atomic pointer to the snapshot and
// its hash). Writes are
// serialised by loadMu — load() can be entered concurrently by the
// WatchLoop ticker and by a caller-driven Reload (federation-policy
// has both), and the read+hash+store sequence must be atomic as a
// whole, not merely race-free: two loads that read different file
// generations outside the lock would let the older one win the store.
package configwatcher

import (
	"crypto/sha256"
	"fmt"
	"log/slog"
	"os"
	"sync"
	"sync/atomic"
	"time"
)

// ParseFunc parses raw YAML bytes into a typed config snapshot.
type ParseFunc[T any] func([]byte) (*T, error)

// EmptyFunc returns a zero-value snapshot to use when the path is
// empty (no file configured), the file doesn't exist, or initial load fails.
type EmptyFunc[T any] func() *T

// ReadFunc replaces the single-file read of a Watcher built by NewWithReader:
// it returns the bytes to hash and hand to ParseFunc. exists=false is the
// missing-file case (empty() is stored, no error); a non-nil err is a read
// failure (the last-good snapshot is kept). It is how a Watcher follows a
// config that is not one file (a state-store record; or several files, whose
// bytes encode all of them, so a change to any is a new hash).
//
// The ParseFunc of such a watcher may return a non-nil snapshot WITH its
// error: some sources failed and the snapshot is what the others (and the
// failed ones' own last good content) still give. The watcher stores it and
// reports the load as failed; a nil snapshot with an error keeps the last
// good one, as for New.
type ReadFunc func() (data []byte, exists bool, err error)

// ReloadObserver is an optional sink for the outcome of EVERY reload attempt.
// It is declared here (configwatcher is a leaf package importing only stdlib)
// and implemented in the handler package, which owns /metrics exposition —
// mirroring how rbac declares ScopeAuditRecorder and handler implements it
// (import direction handler → configwatcher; configwatcher never imports
// handler).
//
// Why it exists: a reload FAILURE keeps serving the LAST-GOOD snapshot (load()
// returns the error without Store-ing; a NewWithReader partial snapshot aside),
// so a config an admin edited with a typo silently stops taking effect. Neither
// reload path tells an operator:
//   - WatchLoop (periodic tick) logs a WARN and moves on.
//   - Reload (post-write refresh) returns the error to its one production
//     caller, handler/state.go's reloadState, run after a groups / views /
//     federation-policy write that succeeded. Since #1073 the handler answers
//     that writer 503 STATE_RELOAD_FAILED instead of 2xx — but only the writer
//     learns of it; the background reload after an unknown outcome
//     (ReloadAsync, #1535) tells no one at all.
//
// The observer records the outcome (ok) of each load so the handler can drive
// TWO complementary metrics from one observation point:
//   - a monotonic failure COUNTER (increment when !ok) — reload failure RATE,
//     for dashboards/trend (Gemini #1056 disposition 3a).
//   - a per-component STATE gauge (last-reload-successful) — answers "is this
//     manager CURRENTLY serving stale config", which the counter structurally
//     cannot: a failure is counted once per attempt, so how many it adds up
//     to depends on the retry cadence (the WatchLoop interval), while the
//     config IS stale from the first one until a load succeeds.
type ReloadObserver interface {
	// RecordReload reports the outcome of one reload attempt (a WatchLoop tick,
	// a post-write Reload, or a ReloadAsync on its own background goroutine —
	// so it may be called from several goroutines) for the named component (the Watcher's label,
	// e.g. "RBAC" / "policy" / "groups"). ok=false means load() returned an
	// error and kept the last-good snapshot.
	RecordReload(component string, ok bool)
}

// Watcher caches a parsed YAML config plus its SHA-256, reloads on
// demand or via a periodic ticker, and serves snapshots lock-free.
//
// Path semantics:
//   - "" (empty path) — no file. Get returns empty(), WatchLoop
//     is a no-op, load is a no-op. rbac uses this for "no
//     _rbac.yaml configured".
//   - non-empty + file missing — empty config stored, no error.
//   - non-empty + file present + parse error — returned to caller.
type Watcher[T any] struct {
	path  string
	label string // log tag, e.g. "rbac" / "policy" / "groups"
	parse ParseFunc[T]
	empty EmptyFunc[T]
	// read, when set (NewWithReader), replaces os.ReadFile(path); path is
	// then only the description in logs and Path().
	read ReadFunc

	// current is the served snapshot together with the hash of the bytes it
	// is the full parse of, stored as one pointer so a reader never pairs a
	// config with another reload's hash (Snapshot).
	current atomic.Pointer[snapshot[T]]

	// loadMu guards dedupHash and serialises the whole read+parse+store
	// sequence in load(). Get() does not take it — reads stay lock-free
	// off the atomic pointer — so a slow (FUSE-stalled) ReadFile under this
	// lock delays only other reloads, never request-path reads.
	loadMu sync.Mutex
	// dedupHash is the hash load() compares the next read against to skip an
	// unchanged source. It is the stored snapshot's hash, except that Reload
	// and ReloadAsync clear it to force a re-read while the snapshot stays.
	dedupHash string

	// lastOK is the outcome (err == nil) of the most recent load(), captured
	// unconditionally (even before an observer is installed). SetReloadObserver
	// replays it so a startup parse failure — which happens while reloadObs is
	// still nil — is reflected on the gauge the moment the observer is wired,
	// instead of the gauge sitting at the observer's starting value (0, "not
	// yet confirmed") until the next load (a WatchLoop tick, or forever for a
	// watcher nobody runs a WatchLoop for). Defaults true (no-file / pre-load
	// are healthy).
	//
	// Concurrency: both the WRITE (loadLocked's defer) and the READ
	// (SetReloadObserver's replay) hold loadMu, so lastOK is fully serialised with
	// dedupHash and with itself — no race and no dependence on startup ordering.
	lastOK bool

	// reloadObs is the optional reload-outcome metric sink (instance-method DI,
	// mirroring rbac.Manager.scopeAudit). nil (the default) means no recording —
	// WatchLoop still logs the WARN and keeps last-good, it just emits no metric.
	// Installed once at startup via SetReloadObserver, BEFORE WatchLoop is
	// launched AND before the server serves (handlers reach it via Reload), then
	// read-only; the goroutine-start / write-before-serve provides the
	// happens-before edge so no atomic is needed (matches SetScopeAuditor).
	reloadObs ReloadObserver

	// asyncPending is set while a ReloadAsync goroutine is WAITING for loadMu
	// and cleared, under loadMu, just before that goroutine reads. See
	// ReloadAsync for why it means "waiting", not "running".
	asyncPending atomic.Bool
}

// snapshot is one stored config and the SHA-256 of the bytes it is the full
// parse of ("" for empty(), an Override, or a partial snapshot).
type snapshot[T any] struct {
	cfg  *T
	hash string
}

// store publishes cfg with hash as the served snapshot.
func (w *Watcher[T]) store(cfg *T, hash string) {
	w.current.Store(&snapshot[T]{cfg: cfg, hash: hash})
}

// New constructs a Watcher and runs an initial load. The initial
// load result is returned so callers can decide whether to fail
// fast (rbac.NewManager: fatal) or log-and-continue (others).
//
// path: full filesystem path. Empty = no file (the empty config).
// label: log line prefix (e.g. "rbac", "policy"). Used as
//
//	"<label>: loaded ... from <path>" / "WARN: <label> reload failed: %v".
//
// parse: bytes → *T. Caller can normalise nil maps inside (matches
//
//	what each previous load() did).
//
// empty: the zero-value snapshot. Stored on missing-file and on
//
//	initial-load-failure paths so Get is never nil.
func New[T any](path, label string, parse ParseFunc[T], empty EmptyFunc[T]) (*Watcher[T], error) {
	w := &Watcher[T]{
		path:   path,
		label:  label,
		parse:  parse,
		empty:  empty,
		lastOK: true, // healthy until a load() proves otherwise (no-file stays true)
	}
	// Always start with empty so Get is non-nil even before load().
	w.store(empty(), "")
	if path == "" {
		slog.Info("config: no path provided, running with empty config", "component", label)
		return w, nil
	}
	if err := w.load(); err != nil {
		return w, err
	}
	return w, nil
}

// NewWithReader is New with read in place of the single-file read of path
// (see ReadFunc). desc names the source in logs and Path() and must be
// non-empty: there is no no-file mode. Everything else — SHA-256 dedup of
// read's bytes, last-good on a failure, WatchLoop, Reload, the reload
// observer — is New's.
func NewWithReader[T any](desc, label string, read ReadFunc, parse ParseFunc[T], empty EmptyFunc[T]) (*Watcher[T], error) {
	if desc == "" || read == nil {
		return nil, fmt.Errorf("configwatcher: NewWithReader needs a description and a reader")
	}
	w := &Watcher[T]{
		path:   desc,
		label:  label,
		parse:  parse,
		empty:  empty,
		read:   read,
		lastOK: true,
	}
	w.store(empty(), "")
	if err := w.load(); err != nil {
		return w, err
	}
	return w, nil
}

// Label is the component label the Watcher was built with: the "component"
// of its log lines and the component it reports to the ReloadObserver.
func (w *Watcher[T]) Label() string { return w.label }

// Get returns the current config snapshot. Lock-free; never nil.
func (w *Watcher[T]) Get() *T {
	cfg, _ := w.Snapshot()
	return cfg
}

// Snapshot returns the current config together with the SHA-256 of the bytes
// it is the full parse of, read in one atomic load: the pair always comes from
// the same reload. The hash is "" when the config is not the parse of any
// bytes (no file, a missing file, an Override, a partial snapshot). Lock-free;
// the config is never nil.
func (w *Watcher[T]) Snapshot() (*T, string) {
	if s := w.current.Load(); s != nil && s.cfg != nil {
		return s.cfg, s.hash
	}
	return w.empty(), ""
}

// Reload forces a re-read on the next call (clears the dedup hash).
// Used after writes to pick up the just-written file before the
// WatchLoop ticker fires.
//
// The outcome is recorded on the reload observer (by load()) as well as
// returned. Its production caller (handler/state.go's reloadState) answers
// the writer 503 STATE_RELOAD_FAILED on an error (#1073), but that reaches
// the one client only; the metric is what tells an operator that the manager
// is serving a stale snapshot until a later load succeeds — as for a failed
// WatchLoop tick or background reload (ReloadAsync).
func (w *Watcher[T]) Reload() error {
	w.loadMu.Lock()
	defer w.loadMu.Unlock()
	w.dedupHash = ""
	// loadLocked (not load) — we already hold loadMu; load() would re-lock and
	// self-deadlock. loadLocked's defer records the outcome (lastOK + observer)
	// under the lock (a cheap atomic update in config_reload_metrics.go, no
	// lock-ordering risk), so Reload's post-write failures are observed too.
	return w.loadLocked()
}

// ReloadAsync is Reload in the background, coalesced: it returns at once, and
// at most one background reload WAITS for loadMu at a time — a call while one
// is already waiting is dropped. tenant-api calls it after a write whose
// outcome is unknown (#1535), so during an API-server outage a stream of
// failed writes queues one reload, not one per write, each of which would
// hold loadMu for a read of up to the store's call timeout.
//
// The flag means "waiting", not "running", and is cleared under loadMu right
// before the read. A dropped call is therefore always covered by a read that
// starts after it: the waiting goroutine has not read yet. With "running"
// semantics a call arriving while a reload is mid-read would be dropped
// although that read may predate the write the call is about, and the
// snapshot would miss the write until the next WatchLoop tick. So in the worst
// case two background reloads exist per watcher: one reading, one waiting.
//
// A panic in the read or parse is turned into a failed reload by loadLocked,
// as on every other path, so the goroutine never takes the process down.
func (w *Watcher[T]) ReloadAsync() {
	if !w.asyncPending.CompareAndSwap(false, true) {
		return
	}
	go w.reloadAsync()
}

func (w *Watcher[T]) reloadAsync() {
	w.loadMu.Lock()
	defer w.loadMu.Unlock()
	w.asyncPending.Store(false)
	w.dedupHash = ""
	_ = w.loadLocked()
}

// SetReloadObserver installs the optional reload-outcome metric sink. In
// practice main.go calls it once at startup before `go …WatchLoop(…)` and long
// before ListenAndServe, but correctness no longer DEPENDS on that ordering: the
// body takes loadMu, so the reloadObs write, the lastOK read, and the replay are
// atomic with respect to a concurrent loadLocked (which also holds loadMu). A
// future refactor that reloads earlier therefore cannot race the replay or read a
// torn lastOK (Gemini #1072 review pt3 — codify the assumption instead of relying
// on temporal coupling). Passing nil leaves recording disabled (the reload still
// logs the WARN and keeps last-good). Mirrors rbac.Manager.SetScopeAuditor.
// Promoted through the embed so every domain Manager exposes it.
//
// On install it REPLAYS the initial-load outcome (w.lastOK): the initial load in
// New() ran while reloadObs was nil, so without this replay the gauge would keep
// the observer's starting value until the next load — a WatchLoop tick later, or
// never for a watcher nobody runs a WatchLoop for (tests, tools). The observer
// starts every gauge at 0 ("not yet confirmed", #1073), so this replay is also
// what moves a wired manager to its real state before the server serves: healthy
// and no-file managers replay ok=true (gauge 1, no false positive), a file broken
// at startup replays ok=false (gauge 0), and a manager never wired stays at 0. The replay goes through
// RecordReload, so a replayed startup FAILURE also increments the failure counter
// once — a real load failure counted once; it stays below the
// TenantApiConfigReloadFailing rate threshold, and the == 0 gauge is what fires.
func (w *Watcher[T]) SetReloadObserver(o ReloadObserver) {
	// loadMu makes {reloadObs write, lastOK read, replay} atomic vs a concurrent
	// loadLocked — no reliance on startup ordering. No self-deadlock: this path
	// never calls load()/loadLocked, and RecordReload is a lock-free atomic update.
	w.loadMu.Lock()
	defer w.loadMu.Unlock()
	w.reloadObs = o
	if o != nil {
		o.RecordReload(w.label, w.lastOK)
	}
}

// WatchLoop polls the file every `interval` and stores any parsed
// changes. No-op for empty path. Stops when stopCh is closed.
func (w *Watcher[T]) WatchLoop(interval time.Duration, stopCh <-chan struct{}) {
	if w.path == "" {
		return
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-stopCh:
			return
		case <-ticker.C:
			if err := w.load(); err != nil {
				// Reload failed → load() kept the last-good snapshot (for a New
				// watcher), or stored the partial one a NewWithReader parse could
				// still build; either way the edited (broken) config is silently
				// not fully in effect. load() already records the outcome on the observer
				// (failure counter + last-reload-successful gauge); the WARN log
				// is for the operator (Gemini #1056 disposition 3a).
				slog.Warn("config reload failed", "component", w.label, "error", err)
			}
		}
	}
}

// load takes loadMu and performs one read+parse+store cycle.
func (w *Watcher[T]) load() error {
	w.loadMu.Lock()
	defer w.loadMu.Unlock()
	return w.loadLocked()
}

// loadLocked is the read+parse+store cycle. Caller must hold loadMu:
// the whole sequence is serialised, not just the dedupHash write, so a
// load that reads an older file generation can never overwrite the
// snapshot stored by a concurrent load that read a newer one.
//
// Empty path or missing file → store empty(). A missing file is NOT
// an error: for rbac that empty snapshot is what makes a deleted
// _rbac.yaml deny everything (ADR-027 §7: an empty rule set grants nothing),
// and for every manager it is how a GitOps `git rm` of the config
// takes effect. Do not "harden" this into an error — see
// config_reload_test.go TestLoad_DeletedFile (internal/rbac).
//
// SHA-256 dedup avoids re-parsing unchanged files on every WatchLoop
// tick. Invariant: a non-empty dedupHash means the stored snapshot is
// exactly the full, successful parse of those bytes; every other store
// (empty path, missing file, a partial snapshot) clears it. On a parse
// failure that stores nothing dedupHash is left untouched (holding the
// last GOOD hash), so the next tick re-reads the still-broken file
// and fails again rather than silently deduping the failure away —
// which is what lets the reload-failure counter keep climbing while
// the snapshot stays stale.
//
// The outcome (err == nil) is captured at EVERY exit via a named-return + defer,
// so success paths (dedup no-op, missing-file, parse OK) and failure paths are all
// covered from ONE point (this is the single funnel every caller reaches: New→load,
// WatchLoop→load, Reload→loadLocked, ReloadAsync→loadLocked), keeping the failure counter and the
// last-reload-successful gauge consistent. The defer ALWAYS records w.lastOK — held
// under loadMu, so its write is serialised with dedupHash — and forwards to the
// observer when one is present. During New()'s initial load reloadObs is nil (it is
// installed post-construction), so that load emits no live metric — but its outcome
// is preserved in lastOK and REPLAYED by SetReloadObserver (it matters until the
// first WatchLoop tick, and always for a watcher run without one).
//
// A panic in the read or the parse is recovered here and returned as the error
// — before the outcome is recorded, so it is recorded once, as a failure, and
// the last-good snapshot stays. This covers every path: a WatchLoop tick and a
// ReloadAsync goroutine have no HTTP recovery above them to stop a panic from
// taking the process down, and a request-path Reload would otherwise answer
// 500 for a write that succeeded.
func (w *Watcher[T]) loadLocked() (err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fmt.Errorf("load %s: panic: %v", w.path, r)
			slog.Error("config reload panicked", "component", w.label, "path", w.path, "panic", r)
		}
		w.lastOK = err == nil
		if w.reloadObs != nil {
			w.reloadObs.RecordReload(w.label, err == nil)
		}
	}()
	if w.path == "" {
		w.store(w.empty(), "")
		w.dedupHash = ""
		return nil
	}
	data, exists, err := w.readSource()
	if err != nil {
		return fmt.Errorf("read %s: %w", w.path, err)
	}
	if !exists {
		// empty() is not a parse of any bytes: forget the hash, or the same
		// content put back (a revert of the delete) would be deduped away and
		// the empty snapshot would stay.
		w.store(w.empty(), "")
		w.dedupHash = ""
		return nil
	}

	hash := fmt.Sprintf("%x", sha256.Sum256(data))
	if hash == w.dedupHash {
		return nil
	}

	cfg, err := w.parse(data)
	if err != nil {
		// NewWithReader only: a parse that fails for PART of its sources
		// returns the snapshot it could still build beside the error (see
		// ReadFunc). It is stored, so the sound sources take effect, and
		// its hash is cleared: the stored snapshot is no longer the parse of
		// the last good bytes, so those bytes coming back (a revert) must be
		// parsed again, not deduped against a hash that now names nothing
		// stored. The next tick re-parses these bytes too (hash != "") and
		// the failure keeps being reported. A New watcher never stores on an
		// error.
		if w.read != nil && cfg != nil {
			w.store(cfg, "")
			w.dedupHash = ""
		}
		return fmt.Errorf("parse %s: %w", w.path, err)
	}
	w.store(cfg, hash)
	w.dedupHash = hash
	slog.Info("config loaded", "component", w.label, "path", w.path)
	return nil
}

// readSource is one read of the watched source: read when set, else the file
// at path (a missing file is exists=false, not an error).
func (w *Watcher[T]) readSource() (data []byte, exists bool, err error) {
	if w.read != nil {
		return w.read()
	}
	data, err = os.ReadFile(w.path)
	if err != nil {
		if os.IsNotExist(err) {
			return nil, false, nil
		}
		return nil, false, err
	}
	return data, true, nil
}

// LastHash returns the SHA-256 of the bytes the current snapshot is the
// full parse of (empty string before any successful load, and after a
// missing-file, Override or partial-snapshot store). A failed reload keeps
// the last good snapshot and so its hash. To pair the hash with the config
// it names, use Snapshot.
func (w *Watcher[T]) LastHash() string {
	_, hash := w.Snapshot()
	return hash
}

// Override stores cfg as the current snapshot and clears the dedup
// hash so the next disk-driven load() runs uncached. Intended for
// tests that exercise downstream logic against a synthetic
// snapshot without writing a temp YAML file. Not meaningful for
// production code (the next WatchLoop tick or Reload() will
// overwrite anything Override stored).
func (w *Watcher[T]) Override(cfg *T) {
	w.loadMu.Lock()
	defer w.loadMu.Unlock()
	w.dedupHash = ""
	w.store(cfg, "")
}

// NewForTest constructs a Watcher pre-populated with `cfg`. No file
// path is configured, so WatchLoop is a no-op, Reload is a no-op
// (just clears the hash), and Get returns cfg directly. Intended
// for unit tests that exercise permission / lookup logic against
// an in-memory config without disk I/O.
//
// NOTE: rbac.NewCandidate is a PRODUCTION caller (the P7 dry-run builds an
// in-memory candidate snapshot this way — no path, no watch, unanchored is
// exactly what a candidate wants). Renaming or test-gating this must not
// silently break that path; see internal/rbac/candidate.go.
//
// Caller is responsible for keeping `cfg` alive for the lifetime
// of the returned Watcher; the snapshot is stored by pointer.
func NewForTest[T any](label string, cfg *T) *Watcher[T] {
	w := &Watcher[T]{
		path:  "",
		label: label,
		// empty is a reasonable fallback even though it's unreachable
		// for path="" — Override / Get always have a value stored.
		empty: func() *T { return cfg },
	}
	w.store(cfg, "")
	return w
}
