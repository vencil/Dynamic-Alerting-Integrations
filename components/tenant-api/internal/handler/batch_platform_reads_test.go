package handler

import (
	"net/http"
	"path/filepath"
	"sync/atomic"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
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

// One batch request reads the conf.d root platform layer of the served tree
// once, however many ops it carries: every op's gates share the read
// (batchReads). The in-lock verdicts read the tree the batch lands on, not
// this one.
func TestBatch_RootPlatformReadsPerRequest(t *testing.T) {
	t.Parallel()
	for mode, want := range map[WriteMode]int64{WriteModeDirect: 1, WriteModePRGitHub: 1} {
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

// A batch op the caller may not write is refused with the same text and code
// in both write-back modes: one gating loop judges both.
func TestBatch_WriteDeniedAnswerSameInBothModes(t *testing.T) {
	t.Parallel()
	for _, mode := range []WriteMode{WriteModeDirect, WriteModePRGitHub} {
		t.Run(string(mode), func(t *testing.T) {
			t.Parallel()
			dir := seedGitTree(t, batchTree())
			d := &Deps{Writer: newTestWriter(dir), ConfigDir: dir, WriteMode: mode, RBAC: newRBACManager(t, `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read]
  - name: admins
    tenants: ["t-ok"]
    permissions: [read, write]
`)}
			if mode == WriteModePRGitHub {
				d.PRClient = &mockPlatformClient{providerName: "github"}
				d.PRTracker = &mockPlatformTracker{}
			}
			resp := runTenantBatch(t, dir, d, `[{"tenant_id":"t-ok","patch":{"cpu_usage_percent":"70"}},{"tenant_id":"t-dirty","patch":{"cpu_usage_percent":"71"}}]`)
			if resp.Status != batchStatusRejected || len(resp.Results) != 2 {
				t.Fatalf("response %+v, want a rejected batch with two results", resp)
			}
			got := resp.Results[1]
			if got.Status != "error" || got.Code != errcode.Forbidden || got.Message != batchOpWriteDeniedText("t-dirty") {
				t.Errorf("t-dirty: %+v, want error FORBIDDEN %q", got, batchOpWriteDeniedText("t-dirty"))
			}
			if ok := resp.Results[0]; ok.Status != resultNotApplied {
				t.Errorf("t-ok: %+v, want not_applied", ok)
			}
		})
	}
}
