package gitops

// #4458: a write's merge decides `expires:` at an instant the write takes
// once, at its entry point. A batch takes ONE for all its ops — were each op
// to take its own, a batch could judge an `expires:` that lapses mid-batch
// both ways. The onMergeInstant seam shows the instant each op is judged at.

import (
	"context"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/testutil"
)

type instantRecorder struct {
	mu  sync.Mutex
	ats []time.Time
}

func (r *instantRecorder) record(_ string, at time.Time) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.ats = append(r.ats, at)
}

// assertOneInstant: n ops were judged, all at one non-zero instant.
func (r *instantRecorder) assertOneInstant(t *testing.T, n int) {
	t.Helper()
	r.mu.Lock()
	defer r.mu.Unlock()
	if len(r.ats) != n {
		t.Fatalf("merges judged = %d, want %d", len(r.ats), n)
	}
	for i, at := range r.ats {
		if at.IsZero() {
			t.Errorf("op %d judged at the zero instant", i)
		}
		if !at.Equal(r.ats[0]) {
			t.Errorf("op %d judged at %s, op 0 at %s: want one instant for the batch",
				i, at.Format(time.RFC3339Nano), r.ats[0].Format(time.RFC3339Nano))
		}
	}
}

func TestWriteBatch_EveryOpIsJudgedAtTheBatchsOneInstant(t *testing.T) {
	dir := seedTreeRepo(t, map[string]string{"i-a.yaml": silentBody("i-a", "warning")})
	w := newTestWriter(dir, dir)
	rec := &instantRecorder{}
	w.hooks.onMergeInstant = rec.record
	if _, err := w.WriteBatch(context.Background(), []BatchOp{
		setOp("i-a", silentBody("i-a", "critical")),
		setOp("i-b", silentBody("i-b", "warning")),
		setOp("i-c", silentBody("i-c", "warning")),
	}, "op@example.com"); err != nil {
		t.Fatalf("WriteBatch: %v", err)
	}
	rec.assertOneInstant(t, 3)
}

// The PR-mode twin. A failing pre-commit hook stops it after the ops are
// merged and judged, so no forge is needed to reach them.
func TestWritePRBatch_EveryOpIsJudgedAtTheBatchsOneInstant(t *testing.T) {
	dir := seedTreeRepo(t, map[string]string{"j-a.yaml": silentBody("j-a", "warning")})
	if err := testutil.WriteExecutable(filepath.Join(dir, ".git", "hooks", "pre-commit"), []byte("#!/bin/sh\nexit 1\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	w := newTestWriter(dir, dir)
	rec := &instantRecorder{}
	w.hooks.onMergeInstant = rec.record
	op := func(id, mode string) PRBatchOp {
		return PRBatchOp{TenantID: id, Merge: func([]byte) (string, error) { return silentBody(id, mode), nil }}
	}
	_, _ = w.WritePRBatch(context.Background(), []PRBatchOp{op("j-a", "critical"), op("j-b", "warning"), op("j-c", "warning")}, "op@example.com")
	rec.assertOneInstant(t, 3)
}
