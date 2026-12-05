package config

import (
	"log"
	"time"
)

// fixedNow is the instant this package's tests resolve at when the instant
// itself is not what they test (#3368). No resolve or load entry of
// pkg/config reads the wall clock — each takes its instant from the caller,
// and a zero one panics (mustAt, #4458) — so every one is handed an instant,
// and a test never reads time.Now() for it: a
// `window:` is half-open [start, end) like Alertmanager's time_intervals, so
// "00:00-23:59" is shut for the whole 23:59 minute and a wall-clock test
// fails one run in 1440. 10:00 UTC is inside every "always on" window the
// tests write and outside none of them; a test about a window's edges pins
// its own instants.
var fixedNow = time.Date(2026, 8, 1, 10, 0, 0, 0, time.UTC)

// fixedClock is the walk clock (ScanOptions.Now, #4458) of this package's
// tests: always fixedNow. A test that wants the mtime fast path ages its
// files from fixedNow (ageTree, agedWrite), never from the wall clock — the
// tests are under the same forbidigo rule as the code. A file the test does
// not age keeps its real mtime, later than fixedNow, so the walk reads it as
// young: no fast path, as for a file written just now.
func fixedClock() time.Time { return fixedNow }

// scanAt is ScanDirTree with the tests' clock, for a walk with a prior or an
// observer (ScanDirTree itself has no clock and panics on either).
func scanAt(root string, prior *TreeScan, obs ScanObserver, logger *log.Logger) (*TreeScan, error) {
	return ScanDirTreeWith(root, prior, obs, logger, ScanOptions{Now: fixedClock})
}
