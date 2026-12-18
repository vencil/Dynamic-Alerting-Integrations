package main

// A quiet watch tick's scan becomes the prior of the next one
// (adoptQuietScan). The walk refuses the mtime fast-path to a file its prior
// read while the mtime was inside TreeScanMtimeGuard; with flat.tree set
// only by a commit, a file the commit's scan read young was read again on
// every quiet tick until the next commit — decode mode writes the whole tree
// just before its first load, so that was every file.
//
// Seams: ConfigManager.walkNow (the walk clock), SetMetrics(freshMetrics),
// SetLogger; t.TempDir() trees.

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/pkg/config"
)

func TestDetectChange_QuietTickSettlesAFileReadInsideTheGuard(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name  string
		files map[string]string
	}{
		{"flat", map[string]string{"t1.yaml": "tenants:\n  t1:\n    cpu: \"70\"\n"}},
		{"hierarchical", map[string]string{
			"_defaults.yaml": "defaults:\n  cpu: 80\n",
			"t1.yaml":        "tenants:\n  t1:\n    cpu: \"70\"\n",
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			mtime := time.Now().Add(-time.Hour).Truncate(time.Second)
			for name, body := range tc.files {
				p := filepath.Join(dir, name)
				if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
					t.Fatal(err)
				}
				if err := os.Chtimes(p, mtime, mtime); err != nil {
					t.Fatal(err)
				}
			}
			m := NewConfigManager(dir)
			fresh, _ := freshMetrics(t)
			m.SetMetrics(fresh)
			m.SetLogger(log.New(io.Discard, "", 0))
			// The load reads every file inside the guard, as decode mode's
			// first load does right after it writes the tree.
			m.walkNow = func() time.Time { return mtime.Add(config.TreeScanMtimeGuard / 4) }
			if err := m.Load(); err != nil {
				t.Fatal(err)
			}
			m.walkNow = func() time.Time { return mtime.Add(2 * config.TreeScanMtimeGuard) }

			prior := func() *treeScan {
				m.mu.RLock()
				defer m.mu.RUnlock()
				return m.flat.tree
			}
			for tick := 1; tick <= 2; tick++ {
				if changed, _, err := m.detectChange(); err != nil || changed {
					t.Fatalf("tick %d: changed=%v err=%v on an untouched tree", tick, changed, err)
				}
				f := prior().Files["t1.yaml"]
				if f == nil {
					t.Fatalf("tick %d: t1.yaml missing from the prior", tick)
				}
				// Tick 1 re-reads the file once (its prior read was young);
				// from tick 2 on it is stat-only.
				if wantReused := tick > 1; f.Reused != wantReused || f.ReadInsideGuard {
					t.Fatalf("tick %d: prior's t1.yaml Reused=%v ReadInsideGuard=%v, want Reused=%v and settled: "+
						"the quiet tick's scan did not become the next prior", tick, f.Reused, f.ReadInsideGuard, wantReused)
				}
			}
		})
	}
}
