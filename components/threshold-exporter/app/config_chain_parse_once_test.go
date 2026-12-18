package main

import (
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
)

// A reload tick reads and parses each defaults file once for every tenant
// chain that holds it (tenantFilesOnce.chain), and the next tick reads it
// again: after each edit of the root `_defaults.yaml` every merged_hash is
// the one a cold load of the edited tree computes, never the previous
// tick's.
func TestReloadReadsEachChainFileOncePerTick(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	rootDefaults := filepath.Join(root, "_defaults.yaml")
	writeAgedFile(t, rootDefaults, "defaults:\n  mysql_connections_percent: 50\n")
	for _, d := range []string{"east", "west"} {
		writeAgedFile(t, filepath.Join(root, d, "_defaults.yaml"), "defaults:\n  redis_connected_clients: 40\n")
		for f := 0; f < 2; f++ {
			writeAgedFile(t, filepath.Join(root, d, fmt.Sprintf("t%d.yaml", f)), fmt.Sprintf(
				"tenants:\n  %[1]s-%[2]d-a:\n    redis_connected_clients: \"7\"\n  %[1]s-%[2]d-b:\n    redis_connected_clients: \"8\"\n", d, f))
		}
	}
	mgr := coldLoaded(t, root)
	reads := map[string]int{}
	mgr.reloadMergeRead = func(p string) ([]byte, error) {
		reads[p]++
		return os.ReadFile(p)
	}

	prev := maps.Clone(mgr.hierarchy.mergedHashes)
	for _, v := range []int{60, 70} {
		testutil.WriteFile(t, rootDefaults, fmt.Sprintf("defaults:\n  mysql_connections_percent: %d\n", v))
		clear(reads)
		reloaded, _, err := mgr.diffAndReload()
		if err != nil {
			t.Fatalf("value %d: diffAndReload: %v", v, err)
		}
		if reloaded != 8 {
			t.Fatalf("value %d: reloaded %d tenants, want all 8", v, reloaded)
		}
		for _, p := range []string{rootDefaults, filepath.Join(root, "east", "_defaults.yaml"), filepath.Join(root, "west", "_defaults.yaml")} {
			if reads[p] != 1 {
				t.Errorf("value %d: %s read %d times this tick, want once", v, p, reads[p])
			}
		}
		got := mgr.hierarchy.mergedHashes
		want := coldLoaded(t, root).hierarchy.mergedHashes
		if !maps.Equal(got, want) {
			t.Errorf("value %d: merged hashes %v, want a cold load's %v", v, got, want)
		}
		for tid, h := range got {
			if h == prev[tid] {
				t.Errorf("value %d: tenant %s kept the previous tick's merged_hash %s", v, tid, h)
			}
		}
		prev = maps.Clone(got)
	}
}
