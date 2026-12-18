package gitops

import (
	"errors"
	"fmt"
	"io"
	"log"
	"path/filepath"
	"sync/atomic"
	"time"

	"github.com/vencil/tenant-api/internal/boundedcall"
	"github.com/vencil/tenant-api/internal/confd"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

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
		if w.hooks.onReadScanJoin != nil {
			w.hooks.onReadScanJoin()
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
		if w.hooks.onTreeScan != nil {
			w.hooks.onTreeScan()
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
