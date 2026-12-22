package config

// must_at_test.go — an entry point that decides `expires:` takes its
// instant from the caller, and a zero instant is the caller's bug: it never
// stands for time.Now(). A test that loads with the clock and compares at a
// fixed instant goes red once the real clock passes a fixture's `expires:`.
// Each entry below must panic on a zero instant — a fallback to the clock in
// any of them turns its row red.
//
// Seams: none — t.TempDir() trees.

import (
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/testutil"
)

func mustAtTree(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	testutil.WriteTree(t, dir, map[string]string{
		"_defaults.yaml": "defaults:\n  cpu: 70\n",
		"tx.yaml":        "tenants:\n  tx:\n    cpu: {default: \"80\", expires: \"2026-08-02T00:00:00Z\"}\n",
	})
	return dir
}

// wantZeroInstantPanic runs f and fails unless it panics with mustAt's (or
// ScanDirTreeWith's) message, the text the check below looks for.
func wantZeroInstantPanic(t *testing.T, name string, f func()) {
	t.Helper()
	defer func() {
		t.Helper()
		r := recover()
		if r == nil {
			t.Errorf("%s with a zero instant did not panic: it must not fall back to a clock (#4458)", name)
			return
		}
		if msg, _ := r.(string); !strings.Contains(msg, "#4458") {
			t.Errorf("%s panicked with %v, want mustAt's message naming #4458", name, r)
		}
	}()
	f()
}

func TestZeroInstantPanicsAtEveryEntry(t *testing.T) {
	t.Parallel()
	var zero time.Time
	body := []byte("tenants:\n  tx:\n    cpu: {default: \"80\", expires: \"2026-08-02T00:00:00Z\"}\n")
	for name, f := range map[string]func(dir string){
		"LoadDirAt":              func(dir string) { _, _, _ = LoadDirAt(dir, nil, zero) },
		"LoadDirReportAt":        func(dir string) { _, _, _ = LoadDirReportAt(dir, nil, zero) },
		"LoadDirReportWrittenAt": func(dir string) { _, _, _, _ = LoadDirReportWrittenAt(dir, nil, zero) },
		"LoadDirReportLayersAt":  func(dir string) { _, _, _, _ = LoadDirReportLayersAt(dir, nil, zero) },
		"ResolveEffective":       func(dir string) { _, _ = ResolveEffective(dir, "tx", zero) },
		"ResolveEffectiveFromScan": func(dir string) {
			scan, err := ScanDirTree(dir, nil, nil, discardLogger)
			if err != nil {
				t.Fatal(err)
			}
			_, _ = ResolveEffectiveFromScan(scan, "tx", zero)
		},
		"EffectiveTreeFromScan": func(dir string) {
			scan, err := ScanDirTree(dir, nil, nil, discardLogger)
			if err != nil {
				t.Fatal(err)
			}
			_, _ = EffectiveTreeFromScan(scan, dir, nil, ScanOptions{}, zero)
		},
		"LoadDirFromScanAt": func(dir string) {
			scan, err := ScanDirTree(dir, nil, nil, discardLogger)
			if err != nil {
				t.Fatal(err)
			}
			_, _, _, _ = LoadDirFromScanAt(scan, dir, nil, zero)
		},
		"KeyRefs": func(dir string) { _, _ = KeyRefs(dir, []string{"cpu"}, nil, zero) },
		"RootPlatform.Merge": func(dir string) {
			parsed, err := DecodeTenantBody(body)
			if err != nil {
				t.Fatal(err)
			}
			LoadRootPlatform(dir).Merge(parsed, zero)
		},
		"BuildFlatConfig": func(dir string) {
			scan, err := ScanDirTree(dir, nil, nil, discardLogger)
			if err != nil {
				t.Fatal(err)
			}
			_, _ = BuildFlatConfig(scan, loadDirBuildInput(scan, dir, discardLogger, nil))
		},
		"BuildFlatConfig on an empty tree": func(string) {
			_, _ = BuildFlatConfig(&TreeScan{}, FlatBuildInput{Root: t.TempDir()})
		},
		"MergeFlatAt": func(string) {
			MergeFlatAt(map[string]ThresholdConfig{"tx.yaml": {}}, nil, false, zero)
		},
		"SingleFileAt":   func(string) { SingleFileAt(ThresholdConfig{}, zero, discardLogf) },
		"ScopeEffective": func(dir string) { _, _ = ScopeEffective(dir, ".", ScanOptions{}, zero) },
		"EffectiveTree":  func(dir string) { _, _ = EffectiveTree(dir, nil, ScanOptions{}, zero) },
		"ScopeEffective on an empty tree": func(string) {
			_, _ = ScopeEffective(t.TempDir(), ".", ScanOptions{}, zero)
		},
		"ScanDirTree with a prior and no clock": func(dir string) {
			prior, err := ScanDirTree(dir, nil, nil, discardLogger)
			if err != nil {
				t.Fatal(err)
			}
			_, _ = ScanDirTree(dir, prior, nil, discardLogger)
		},
		"ScanDirTree with an observer and no clock": func(dir string) {
			_, _ = ScanDirTree(dir, nil, &recordingObserver{}, discardLogger)
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := mustAtTree(t)
			wantZeroInstantPanic(t, name, func() { f(dir) })
		})
	}
}

// The control: the same entries with an instant do not panic, so the rows
// above are about the zero instant, not about the tree.
func TestNonZeroInstantDoesNotPanic(t *testing.T) {
	t.Parallel()
	dir := mustAtTree(t)
	if _, _, err := LoadDirAt(dir, nil, fixedNow); err != nil {
		t.Fatal(err)
	}
	if m := mergeTenantBytes(dir, []byte("tenants:\n  tx: {}\n"), fixedNow); m.display.Tenants == nil {
		t.Fatal("merge with an instant returned no tenants")
	}
	prior, err := ScanDirTree(dir, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := scanAt(dir, prior, &recordingObserver{}, discardLogger); err != nil {
		t.Fatal(err)
	}
}
