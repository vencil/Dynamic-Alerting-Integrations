package main

import (
	"io"
	"log"
	"path/filepath"
	"testing"
)

// A flat tree (no `_defaults.yaml`) whose tenant file was edited and
// reloaded while flat, then gains a root `_defaults.yaml`: the transition
// tick's only change is the new defaults file, so every tenant counts under
// reason=defaults — none under reason=source, whose edit an earlier reload
// already served.
func TestFlatToHierarchical_TransitionTickCountsOnlyTheDefaultsChange(t *testing.T) {
	t.Parallel()
	fresh, _ := freshMetrics(t)
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "t1.yaml"), "tenants:\n  t1:\n    mysql_connections: \"5\"\n")
	writeTestYAML(t, filepath.Join(dir, "t2.yaml"), "tenants:\n  t2:\n    mysql_connections: \"5\"\n")

	m := NewConfigManager(dir, WithDebounce(0))
	m.SetMetrics(fresh)
	m.SetLogger(log.New(io.Discard, "", 0))
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}

	// While flat: edit t1 and reload (the flat incremental path serves it).
	writeTestYAML(t, filepath.Join(dir, "t1.yaml"), "tenants:\n  t1:\n    mysql_connections: \"6\"\n")
	touchTreeAt(t, dir, fixedNow.Add(10))
	reloadOnce(t, m)
	if got := m.GetConfig().Tenants["t1"]["mysql_connections"].Default; got != "6" {
		t.Fatalf("premise: the flat reload did not serve t1's edit (got %q)", got)
	}

	// The transition: a root defaults file appears, nothing else changes.
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  mysql_connections: 80\n  redis_connections: 50\n")
	touchTreeAt(t, dir, fixedNow.Add(20))
	before, _ := blastRadiusSample(t, fresh, "source", "tenant", "applied")
	reloadOnce(t, m)
	if after, _ := blastRadiusSample(t, fresh, "source", "tenant", "applied"); after != before {
		t.Errorf("the transition tick counted a reason=source change (%d → %d observations); t1's edit was served by an earlier flat reload", before, after)
	}
	if c, sum := blastRadiusSample(t, fresh, "defaults", "global", "applied"); c != 1 || sum != 2 {
		t.Errorf("defaults/global/applied: count=%d sum=%v, want one observation of both tenants", c, sum)
	}
}
