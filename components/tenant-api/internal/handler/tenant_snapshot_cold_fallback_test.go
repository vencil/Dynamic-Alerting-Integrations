package handler

import (
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

// #4630 review: with no earlier snapshot, the answer a timed-out load falls
// back to (unknownSnapshot) is read from the root tenant files alone. Since
// #4623 the full listing walks conf.d (the exporter's tenant set), and the
// fallback used to rerun it — so a walk that hangs below the root (a stuck
// mount in a subdirectory) blocked the fallback too, without a bound, and
// the startup prime with it. A hanging walk cannot be staged here (the
// walker opens no FIFO, #2939), so the test pins what tells the two reads
// apart: a tenant only the walk finds is absent from the fallback answer
// and present once a load finishes.
func TestTenantSnapshots_ColdFallbackDoesNotWalkBelowTheRoot(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	const rootTenant, subTenant = "cold-root", "cold-sub"
	for name, body := range map[string]string{
		rootTenant + ".yaml":    "tenants:\n  " + rootTenant + ":\n    cpu: \"70\"\n",
		"team/" + "shared.yaml": "tenants:\n  " + subTenant + ":\n    cpu: \"60\"\n",
	} {
		p := filepath.Join(dir, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}

	cache := wireTenantSnapshots(nil, false)
	const deadline = time.Second
	cache.loadDeadline = deadline
	gate := make(chan struct{})
	var once sync.Once
	release := func() { once.Do(func() { close(gate) }) }
	t.Cleanup(release)
	cache.afterLoad = func() { <-gate }
	d := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: unrestrictedRBAC(t), SearchCache: cache}

	answered := make(chan *SearchResponse, 1)
	go func() { answered <- openSearch(t, d) }()
	var resp *SearchResponse
	select {
	case resp = <-answered:
	case <-time.After(5 * deadline):
		t.Fatalf("search still blocked after %v with a load deadline of %v", 5*deadline, deadline)
	}
	if resp.ConfigDerivation.LoadError != loadTimeoutError {
		t.Fatalf("load_error = %q, want %q", resp.ConfigDerivation.LoadError, loadTimeoutError)
	}
	if ids := searchIDs(resp); !ids[rootTenant] || ids[subTenant] {
		t.Errorf("cold fallback ids = %v: want the root file's tenant %q and not the walk's %q", ids, rootTenant, subTenant)
	}

	// Once the load returns, the next request loads in full: the walk's rows
	// are back.
	release()
	until := time.Now().Add(10 * deadline)
	for {
		cache.mu.Lock()
		stuck := cache.stuck
		cache.mu.Unlock()
		if !stuck {
			break
		}
		if time.Now().After(until) {
			t.Fatal("the blocked load never returned after its gate opened")
		}
		time.Sleep(10 * time.Millisecond)
	}
	cache.afterLoad = nil
	full := openSearch(t, d)
	if full.ConfigDerivation.LoadError != "" {
		t.Fatalf("load_error after the load returned = %q, want none", full.ConfigDerivation.LoadError)
	}
	if ids := searchIDs(full); !ids[rootTenant] || !ids[subTenant] {
		t.Errorf("full load ids = %v: want both %q and %q", ids, rootTenant, subTenant)
	}
}

func searchIDs(resp *SearchResponse) map[string]bool {
	ids := map[string]bool{}
	for _, it := range resp.Items {
		ids[it.ID] = true
	}
	return ids
}
