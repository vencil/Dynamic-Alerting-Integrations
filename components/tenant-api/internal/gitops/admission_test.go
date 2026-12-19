package gitops

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

// TestSetWriteQueueDepth: 0 (no queue) and the ceiling are taken; a depth
// outside [0, MaxWriteQueueDepth] leaves the admission bound as it was (no
// int32 overflow).
func TestSetWriteQueueDepth(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		depth int
		want  int32
	}{
		{0, 1},
		{12, 13},
		{MaxWriteQueueDepth, 1 + MaxWriteQueueDepth},
		{-3, 1 + DefaultWriteQueueDepth},
		{MaxWriteQueueDepth + 1, 1 + DefaultWriteQueueDepth},
		{3_000_000_000, 1 + DefaultWriteQueueDepth},
	} {
		w := NewWriter(t.TempDir(), "")
		w.SetWriteQueueDepth(tc.depth)
		if w.maxWriteAdmit != tc.want {
			t.Errorf("SetWriteQueueDepth(%d): maxWriteAdmit = %d, want %d", tc.depth, w.maxWriteAdmit, tc.want)
		}
	}
}

// TestAcquireWrite_ShedsWhenFull is TRK-320 acceptance criterion 1: once the
// admitted (running + queued) count reaches maxWriteAdmit, further acquires
// fast-fail with ErrWriteOverloaded instead of blocking.
func TestAcquireWrite_ShedsWhenFull(t *testing.T) {
	t.Parallel()
	w := newTestWriter(t.TempDir(), t.TempDir())
	w.maxWriteAdmit = 2 // 1 in-flight + 1 queued

	ctx := context.Background()
	// First acquire holds the single execution token.
	if err := w.acquireWrite(ctx); err != nil {
		t.Fatalf("acquire #1: %v", err)
	}
	// Second is admitted into the queue (would block on the token) — but we can't
	// block the test goroutine, so park it in a goroutine and confirm it's queued
	// by observing the third acquire shed.
	queued := make(chan error, 1)
	go func() { queued <- w.acquireWrite(ctx) }() // occupies the 1 queue slot, blocks on token

	// Give the goroutine a moment to enter the queue (inFlight → 2).
	waitFor(t, func() bool { return w.writeInFlight.Load() == 2 })

	// Third acquire must shed immediately.
	if err := w.acquireWrite(ctx); !errors.Is(err, ErrWriteOverloaded) {
		t.Fatalf("acquire #3 = %v, want ErrWriteOverloaded", err)
	}

	// Release the token → the queued acquire proceeds.
	w.releaseWrite()
	if err := <-queued; err != nil {
		t.Fatalf("queued acquire after release: %v", err)
	}
	w.releaseWrite()
	if got := w.writeInFlight.Load(); got != 0 {
		t.Errorf("inFlight after drain = %d, want 0", got)
	}
}

// TestAcquireWrite_CtxCancelledWhileQueued is TRK-320 acceptance criterion 2: a
// client that disconnects/times out WHILE QUEUED is released immediately and
// never gets the token (so its write never runs — no orphan write).
func TestAcquireWrite_CtxCancelledWhileQueued(t *testing.T) {
	t.Parallel()
	w := newTestWriter(t.TempDir(), t.TempDir())
	w.maxWriteAdmit = 5

	// Hold the execution token so the next acquire must queue.
	if err := w.acquireWrite(context.Background()); err != nil {
		t.Fatalf("prime acquire: %v", err)
	}
	defer w.releaseWrite()

	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- w.acquireWrite(ctx) }()
	waitFor(t, func() bool { return w.writeInFlight.Load() == 2 }) // queued

	cancel() // client gives up while queued

	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) {
			t.Fatalf("queued acquire after cancel = %v, want context.Canceled", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("queued acquire did not return after ctx cancel — goroutine leaked (mutex-style block)")
	}
	// The slot was released, so only the primed holder remains.
	waitFor(t, func() bool { return w.writeInFlight.Load() == 1 })
}

// TestWrite_CancelledCtxDoesNotWrite is the end-to-end orphan-write guard: a
// Put whose ctx is already done while another write holds the token must NOT
// execute (no file created), proving admission is enforced before the critical
// section.
func TestWrite_CancelledCtxDoesNotWrite(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	w := newTestWriter(dir, dir)
	w.maxWriteAdmit = 5

	// Occupy the token so the cancelled Write must queue then bail.
	if err := w.acquireWrite(context.Background()); err != nil {
		t.Fatalf("prime acquire: %v", err)
	}
	defer w.releaseWrite()

	ctx, cancel := context.WithCancel(context.Background())
	cancel() // already done before the call

	_, err := w.Put(ctx, PutRequest{TenantID: "db-a", Author: "alice@example.com", Body: "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n"})
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("Write with cancelled ctx = %v, want context.Canceled", err)
	}
	if _, statErr := os.Stat(filepath.Join(dir, "db-a.yaml")); statErr == nil {
		t.Error("db-a.yaml was written despite a cancelled ctx — orphan write not prevented (TRK-320)")
	}
}

// waitFor polls cond until true or fails the test after a short deadline.
func waitFor(t *testing.T, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(2 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatal("condition not met within deadline")
		}
		time.Sleep(time.Millisecond)
	}
}
