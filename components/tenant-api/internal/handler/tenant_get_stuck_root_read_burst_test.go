package handler

// #2208 follow-up (PR #2214 security review): a root platform read that never
// returns must cost ONE stuck goroutine, however many GETs arrive inside the
// first timeout window. The root read is tenant-independent, so concurrent
// GETs for one conf.d share a single in-flight read (and its bound) instead
// of each starting — and leaking — their own. The read is held open through
// the loadRoot seam (holdRootReads); it used to be a FIFO, which the walker
// no longer opens (#2939).

import (
	"net/http"
	"net/http/httptest"
	"runtime"
	"sync"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/boundedcall"
	"github.com/vencil/tenant-api/internal/testutil"
)

func TestGetTenant_ConcurrentGETsShareOneStuckRootRead(t *testing.T) {
	configDir := testutil.ConfigDir(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
		"tx.yaml":        "tenants:\n  tx:\n    mysql_connections: \"90\"\n",
	})

	guard := &boundedcall.Guard{Timeout: 200 * time.Millisecond}
	d := &Deps{ConfigDir: configDir, Writer: newTestWriter(configDir), hooks: depsHooks{rootReadGuard: guard}}
	release := holdRootReads(t, d)
	get := func() int {
		req := testutil.ChiRequest("GET", "/api/v1/tenants/tx", "id", "tx", nil)
		w := httptest.NewRecorder()
		GetTenant(d)(w, req)
		return w.Code
	}

	before := runtime.NumGoroutine()
	const n = 20
	codes := make([]int, n)
	start := make(chan struct{})
	var wg sync.WaitGroup
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			<-start
			codes[i] = get()
		}(i)
	}
	close(start)
	done := make(chan struct{})
	go func() { wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-time.After(5 * time.Second):
		t.Fatalf("GETs still blocked after 5s with a %v bound", guard.Timeout)
	}
	for i, c := range codes {
		if c != http.StatusInternalServerError {
			t.Errorf("GET %d = %d, want 500 while the root read is stuck", i, c)
		}
	}
	if s := guard.Stuck(); s > 1 {
		t.Errorf("%d concurrent GETs left %d stuck root reads, want at most 1", n, s)
	}
	// Tolerance for runtime/test goroutines; one stuck read is expected.
	//
	// Poll, don't sample once (#2367): wg.Done runs in a defer, so when
	// Wait returns the GET goroutines (and the waiter) may still be
	// exiting, and NumGoroutine is process-wide. A single read right
	// after the burst once saw all 20+ of them. The poll runs BEFORE
	// release(): the stuck read is still stuck, so a leaked read cannot
	// drain during the wait and still fails here after the deadline.
	goroutineDeadline := time.Now().Add(2 * time.Second)
	for runtime.NumGoroutine()-before > 3 && time.Now().Before(goroutineDeadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if extra := runtime.NumGoroutine() - before; extra > 3 {
		t.Errorf("%d goroutines outlive the burst after 2s (want the one stuck read, give or take)", extra)
	}

	release()
	deadline := time.Now().Add(5 * time.Second)
	for guard.Stuck() != 0 {
		if time.Now().After(deadline) {
			t.Fatalf("stuck read never drained (stuck=%d)", guard.Stuck())
		}
		time.Sleep(10 * time.Millisecond)
	}
	if c := get(); c != http.StatusOK {
		t.Fatalf("GET after recovery = %d", c)
	}
}
