package handler

import (
	"net/http"
	"path/filepath"
	"sync/atomic"
	"testing"
)

// countPlatformReads counts every read of dir's root platform layer
// (loadPlatformMetadata) for the rest of the test.
func countPlatformReads(t *testing.T, dir string) *atomic.Int64 {
	t.Helper()
	c := &atomic.Int64{}
	key := filepath.Clean(dir)
	platformReadCounters.Store(key, c)
	t.Cleanup(func() { platformReadCounters.Delete(key) })
	return c
}

// platformReadsBatchOps is a batch of four ops on two tenants, each tenant's
// second op moving its profile — the ops whose post-state and label checks
// read the tenant's metadata again.
const platformReadsBatchOps = `[
	{"tenant_id":"t-ok","patch":{"cpu_usage_percent":"70"}},
	{"tenant_id":"t-dirty","patch":{"cpu_usage_percent":"71"}},
	{"tenant_id":"t-ok","patch":{"_profile":"small"}},
	{"tenant_id":"t-dirty","patch":{"_profile":"small"}}
]`

// How often one batch request reads the conf.d root platform layer of the
// served tree. Pinned so the number only goes down.
func TestBatch_RootPlatformReadsPerRequest(t *testing.T) {
	t.Parallel()
	for mode, want := range map[WriteMode]int64{WriteModeDirect: 12, WriteModePRGitHub: 9} {
		t.Run(string(mode), func(t *testing.T) {
			t.Parallel()
			files := batchTree()
			files["_profiles.yaml"] = "profiles:\n  small:\n    cpu_usage_percent: \"60\"\n"
			dir := seedGitTree(t, files)
			d := &Deps{Writer: newTestWriter(dir), ConfigDir: dir, RBAC: adminRBAC(t), WriteMode: mode}
			if mode == WriteModePRGitHub {
				d.PRClient = &mockPlatformClient{providerName: "github"}
				d.PRTracker = &mockPlatformTracker{}
			}
			reads := countPlatformReads(t, dir)
			w := postTenantBatch(t, d, platformReadsBatchOps)
			if w.Code != http.StatusOK {
				t.Fatalf("status %d: %s", w.Code, w.Body.String())
			}
			if got := reads.Load(); got != want {
				t.Errorf("%d reads of the root platform layer, want %d", got, want)
			}
		})
	}
}
