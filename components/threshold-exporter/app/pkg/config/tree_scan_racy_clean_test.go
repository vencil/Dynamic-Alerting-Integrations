package config

// A file read while its mtime was still inside TreeScanMtimeGuard is
// read again by the next scan, even with its stat unchanged. On a
// coarse-mtime filesystem a rewrite within the same mtime tick, to the same
// size, leaves the stat as it was (git's "racily clean" file), so bytes read
// inside the guard are not proven settled. Without the re-read, the next
// scan, once the guard has passed, would reuse the stale hash and
// declarations forever.
//
// Seams: none — a t.TempDir() tree, a clock the test steps (ScanOptions.Now).

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestScanDirTree_ReadInsideTheGuardIsReadAgain(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	p := filepath.Join(root, "t1.yaml")
	const before, after = "tenants:\n  t1:\n    cpu: \"70\"\n", "tenants:\n  t2:\n    cpu: \"70\"\n"
	mtime := fixedNow.Add(-time.Hour)
	write := func(body string) {
		t.Helper()
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
		// The same mtime both times: the rewrite lands in the same tick.
		if err := os.Chtimes(p, mtime, mtime); err != nil {
			t.Fatal(err)
		}
	}
	scan := func(prior *TreeScan, at time.Time) (*TreeScan, *TreeFile) {
		t.Helper()
		s, err := ScanDirTreeWith(root, prior, nil, discardLogger,
			ScanOptions{Now: func() time.Time { return at }})
		if err != nil {
			t.Fatal(err)
		}
		f := s.Files["t1.yaml"]
		if f == nil {
			t.Fatalf("t1.yaml missing from the scan: %v", s.Files)
		}
		return s, f
	}

	inside := mtime.Add(TreeScanMtimeGuard / 4)
	outside := mtime.Add(2 * TreeScanMtimeGuard)

	write(before)
	firstScan, first := scan(nil, inside)
	if !first.ReadInsideGuard {
		t.Fatal("a file read inside the guard is not flagged ReadInsideGuard")
	}
	write(after)

	secondScan, second := scan(firstScan, outside)
	if second.Reused {
		t.Fatal("the first scan past the guard reused bytes read inside it: the same-stat rewrite is never seen")
	}
	if second.Hash == first.Hash || len(second.TenantIDs) != 1 || second.TenantIDs[0] != "t2" {
		t.Fatalf("second scan: hash moved = %v, tenants = %v; want the rewrite's t2", second.Hash != first.Hash, second.TenantIDs)
	}
	if second.ReadInsideGuard {
		t.Fatal("a read made past the guard is flagged ReadInsideGuard")
	}

	_, third := scan(secondScan, outside)
	if !third.Reused {
		t.Fatal("a file read past the guard did not take the fast-path on the next scan")
	}
	if third.ReadInsideGuard {
		t.Fatal("a reused file is flagged ReadInsideGuard")
	}
}

// A clockless scan cannot age its reads: each file counts as read inside the
// guard, so a chain that starts from one pays one extra read rather than
// trusting bytes it never aged.
func TestScanDirTree_ClocklessReadCountsAsInsideTheGuard(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	agedWrite(t, filepath.Join(root, "t1.yaml"), "tenants:\n  t1:\n    cpu: \"70\"\n", time.Hour)
	s, err := ScanDirTree(root, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	if f := s.Files["t1.yaml"]; f == nil || !f.ReadInsideGuard {
		t.Fatalf("clockless read: %+v, want ReadInsideGuard", f)
	}
}
