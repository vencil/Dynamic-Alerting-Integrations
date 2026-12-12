package main

// ============================================================
// Adapter onto the ONE conf.d tree walker (pkg/config/tree_scan.go)
// ============================================================
//
// The walker itself — the skip rules, the mtime fast-path that carries
// tenant declarations, the flat and hierarchy products, the metric
// contract — moved to pkg/config (#1941, #1911 ①(a)) so that
// pkg/config.ResolveEffective / ScopeEffective could consume the same walk,
// which they do since W2 (#1677). That move changed nothing on this side: package main keeps
// its historical names through the aliases and the one-line adapter below,
// and every call site reads the same as before except for the (now
// exported) field and method names.
//
// ⛔ package main defines NO walker. scanDirTreeAt below is the only entry
// into the walk from this package; the tests' scanDirTree and the two
// historical functions survive as projections in scan_wrappers_test.go.

import (
	"log"
	"time"

	"github.com/vencil/threshold-exporter/pkg/config"
)

type (
	// treeScan / treeFile / fileStat keep their package-main names so the
	// manager, debounce and test code did not have to be rewritten for the
	// move. Methods and fields are pkg/config's (exported).
	treeScan = config.TreeScan
	treeFile = config.TreeFile
	fileStat = config.FileStat
)

// scanDirTreeAt is config.ScanDirTreeWith with this package's metrics type.
// See config.ScanDirTree for the rules and the metric contract (duration
// observed on every call including errors; last-scan-complete stamped only
// on a clean, conflict-free success). metrics may be nil (no metric
// touched); logger nil falls back to log.Default().
//
// #2592: every walk that returns a scan also re-Sets
// da_config_unreadable_files from its TreeScan.Unreadable — here, at the one
// entry every manager walk takes, so no load or reload path can skip it.
//
// The walk's clock is handed in: the manager's walks pass m.walkClock() (the wall clock unless a test pinned
// one from the files' own mtimes — see ConfigManager.walkNow), so whether a
// file is inside config.TreeScanMtimeGuard is the test's stated
// precondition, not an accident of how fast it ran (#4458).
func scanDirTreeAt(root string, prior *treeScan, metrics *configMetrics, logger *log.Logger, now func() time.Time) (*treeScan, error) {
	scan, err := config.ScanDirTreeWith(root, prior, scanObserverFor(metrics), logger, config.ScanOptions{Now: now})
	if err == nil {
		metrics.SetUnreadableFiles(scan.Unreadable)
	}
	return scan, err
}

// scanObserverFor converts a possibly-nil *configMetrics into a
// config.ScanObserver.
//
// ⛔ THE TYPED-NIL TRAP. Passing `metrics` straight through would store a nil
// *configMetrics in a non-nil interface: config.ScanDirTree's `obs != nil`
// checks would then pass and call its methods on a nil receiver. The
// historical contract ("metrics may be nil: nothing is counted") therefore
// lives HERE first, as an explicit true-nil return. The three observer
// methods of *configMetrics are also nil-receiver safe, as a second,
// independent line of defence (config_metrics.go). Each defence is pinned
// on its own by a subtest of TestScanDirTree_NilConfigMetrics.
func scanObserverFor(metrics *configMetrics) config.ScanObserver {
	if metrics == nil {
		return nil
	}
	return metrics
}
