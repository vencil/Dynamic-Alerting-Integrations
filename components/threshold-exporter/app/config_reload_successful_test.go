package main

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"testing"

	"github.com/prometheus/client_golang/prometheus/testutil"
)

// #4414: da_config_last_reload_successful is whether the committed config
// answers for the source as it now stands — 1 after a load or reload that
// committed (or found nothing to commit), 0 after one that failed, held until
// the next attempt succeeds.

func reloadSuccessful(t *testing.T, m *configMetrics) float64 {
	t.Helper()
	return testutil.ToFloat64(m.set.LastReloadSuccessful)
}

func newSingleFileManager(t *testing.T, body string) (*ConfigManager, *configMetrics, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "config.yaml")
	writeTestYAML(t, path, body)
	fresh, _ := freshMetrics(t)
	m := NewConfigManagerWithDebounce(path, 0)
	t.Cleanup(m.Close)
	m.SetMetrics(fresh)
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	return m, fresh, path
}

const singleFileGood = "defaults:\n  mysql_connections: 80\ntenants:\n  tenant-a:\n    mysql_connections: \"70\"\n"

// Single-file mode: a file that stops parsing reads 0 on every tick while it
// stays broken (the exporter keeps serving the last good config), 1 once fixed.
func TestLastReloadSuccessful_SingleFileBrokenHeldUntilFixed(t *testing.T) {
	t.Parallel()
	m, fresh, path := newSingleFileManager(t, singleFileGood)
	if got := reloadSuccessful(t, fresh); got != 1 {
		t.Fatalf("after the first load = %v, want 1", got)
	}
	writeTestYAML(t, path, "defaults: [unclosed\n")
	for i := 0; i < 3; i++ {
		m.tickOnce()
		if got := reloadSuccessful(t, fresh); got != 0 {
			t.Errorf("tick %d: = %v while the file does not parse, want 0", i, got)
		}
	}
	writeTestYAML(t, path, "defaults:\n  mysql_connections: 81\n")
	m.tickOnce()
	if got := reloadSuccessful(t, fresh); got != 1 {
		t.Errorf("= %v after the fix, want 1", got)
	}
}

// Single-file mode: an unreadable file is a failed reload too; put back as
// it was committed (no change to load), the gauge returns to 1.
func TestLastReloadSuccessful_SingleFileUnreadableThenRestored(t *testing.T) {
	t.Parallel()
	m, fresh, path := newSingleFileManager(t, singleFileGood)
	if err := os.Rename(path, path+".away"); err != nil {
		t.Fatal(err)
	}
	m.tickOnce()
	if got := reloadSuccessful(t, fresh); got != 0 {
		t.Errorf("= %v with the file gone, want 0", got)
	}
	if err := os.Rename(path+".away", path); err != nil {
		t.Fatal(err)
	}
	m.tickOnce()
	if got := reloadSuccessful(t, fresh); got != 1 {
		t.Errorf("= %v with the committed file back, want 1", got)
	}
}

// Directory mode, both scanners: a reload that fails (the tree emptied)
// reads 0; the tree restored to what was committed reads 1 again.
func TestLastReloadSuccessful_DirectoryReloadFailsThenRestored(t *testing.T) {
	t.Parallel()
	for _, hier := range []bool{false, true} {
		m, fresh, dir := newUnusableTreeManager(t, hier)
		if got := reloadSuccessful(t, fresh); got != 1 {
			t.Fatalf("hier=%v: after the first load = %v, want 1", hier, got)
		}
		saved := map[string][]byte{}
		for _, p := range []string{"_defaults.yaml", "tenant-a.yaml", "tenant-b.yaml", filepath.Join("team-a", "tenant-a.yaml")} {
			b, err := os.ReadFile(filepath.Join(dir, p))
			if err != nil {
				continue
			}
			saved[p] = b
			if err := os.Remove(filepath.Join(dir, p)); err != nil {
				t.Fatal(err)
			}
		}
		if _, _, err := m.diffAndReload(); err == nil {
			t.Fatalf("hier=%v: diffAndReload on an empty tree: want an error", hier)
		}
		if got := reloadSuccessful(t, fresh); got != 0 {
			t.Errorf("hier=%v: = %v after a failed reload, want 0", hier, got)
		}
		for p, b := range saved {
			if err := os.WriteFile(filepath.Join(dir, p), b, 0o600); err != nil {
				t.Fatal(err)
			}
		}
		if _, _, err := m.diffAndReload(); err != nil {
			t.Fatalf("hier=%v: diffAndReload after the restore: %v", hier, err)
		}
		if got := reloadSuccessful(t, fresh); got != 1 {
			t.Errorf("hier=%v: = %v after the tree was restored, want 1", hier, got)
		}
	}
}

// Directory mode through the watch tick: a scan that fails (the tree
// emptied) applies nothing and reads 0 on every tick; the tree put back as
// committed reads 1 again without a reload.
func TestLastReloadSuccessful_DirectoryTickScanFailsThenRestored(t *testing.T) {
	t.Parallel()
	for _, hier := range []bool{false, true} {
		m, fresh, dir := newUnusableTreeManager(t, hier)
		saved := map[string][]byte{}
		for _, p := range []string{"_defaults.yaml", "tenant-a.yaml", "tenant-b.yaml", filepath.Join("team-a", "tenant-a.yaml")} {
			b, err := os.ReadFile(filepath.Join(dir, p))
			if err != nil {
				continue
			}
			saved[p] = b
			if err := os.Remove(filepath.Join(dir, p)); err != nil {
				t.Fatal(err)
			}
		}
		for i := 0; i < 2; i++ {
			m.tickOnce()
			if got := reloadSuccessful(t, fresh); got != 0 {
				t.Errorf("hier=%v tick %d: = %v with the tree emptied, want 0", hier, i, got)
			}
		}
		for p, b := range saved {
			if err := os.WriteFile(filepath.Join(dir, p), b, 0o600); err != nil {
				t.Fatal(err)
			}
		}
		m.tickOnce()
		if got := reloadSuccessful(t, fresh); got != 1 {
			t.Errorf("hier=%v: = %v with the committed tree back, want 1", hier, got)
		}
	}
}
