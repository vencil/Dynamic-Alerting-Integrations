package platform

import (
	"fmt"
	"sync"
	"testing"
	"time"

	"github.com/jonboulle/clockwork"
)

const batchRefA = BatchBranchPrefix + "20261017-101010"

// #3123 review F1: a batch record registered while the forge call is in flight
// must survive that Sync (the listing may not show the PR yet). Sync used to
// alias the record map it compared against, so such a record was always
// dropped.
func TestSync_KeepsBatchRecordRegisteredDuringForgeCall(t *testing.T) {
	t.Cleanup(ResetMetricsRegistriesForTest)
	var tr *PollingTracker
	tr = NewPollingTracker(func() ([]PRInfo, error) {
		// The forge call is in flight: a batch PR is created and registered.
		tr.RegisterPR(PRInfo{Number: 9, HeadRef: batchRefA, Tenants: []string{"tenant-b1", "tenant-b2"}})
		return nil, nil // the listing does not show it yet
	}, "test", time.Hour)

	tr.Sync()

	tr.mu.RLock()
	got := tr.own[batchRefA].pr.Tenants
	tr.mu.RUnlock()
	if len(got) != 2 {
		t.Fatalf("record registered during the forge call was dropped: own[%q].pr.Tenants = %v", batchRefA, got)
	}

	// Once the listing has lacked it for ownGrace, it goes.
	clock := clockwork.NewFakeClockAt(time.Now().Add(ownGrace + time.Minute))
	tr.SetClock(clock)
	tr.lister = func() ([]PRInfo, error) { return nil, nil }
	tr.Sync()
	tr.mu.RLock()
	_, still := tr.own[batchRefA]
	tr.mu.RUnlock()
	if still {
		t.Errorf("record of a batch no longer listed was kept")
	}
}

// A listed batch PR gets back the tenants recorded for it, and the listing's
// branch-derived TenantID is cleared.
func TestSync_ReattachesRecordedBatchTenants(t *testing.T) {
	t.Cleanup(ResetMetricsRegistriesForTest)
	tr := NewPollingTracker(func() ([]PRInfo, error) {
		return []PRInfo{{Number: 9, HeadRef: batchRefA, TenantID: "batch"}}, nil
	}, "test", time.Hour)
	tr.RegisterPR(PRInfo{Number: 9, HeadRef: batchRefA, Tenants: []string{"tenant-b1"}})
	tr.Sync()
	prs := tr.PendingPRs()
	if len(prs) != 1 || prs[0].TenantID != "" || len(prs[0].Tenants) != 1 || prs[0].Tenants[0] != "tenant-b1" {
		t.Errorf("after Sync: %+v, want the batch PR with its recorded tenant and no TenantID", prs)
	}
}

// #3123 review round 2: after a Sync, every tenant an open batch PR/MR covers
// still resolves to it (HasPendingPR / PendingPRForTenant), so ClaimTenants
// keeps refusing a second PR on that tenant. Sync used to rebuild byTenant
// from single-tenant entries only.
func TestSync_CoveredTenantsStillResolveToBatchPR(t *testing.T) {
	t.Cleanup(ResetMetricsRegistriesForTest)
	tr := NewPollingTracker(func() ([]PRInfo, error) {
		return []PRInfo{{Number: 9, HeadRef: batchRefA, WebURL: "https://forge.example/pr/9"}}, nil
	}, "test", time.Hour)
	tr.RegisterPR(PRInfo{Number: 9, HeadRef: batchRefA, WebURL: "https://forge.example/pr/9", Tenants: []string{"tenant-a", "tenant-b"}})
	tr.Sync()
	for _, id := range []string{"tenant-a", "tenant-b"} {
		if !tr.HasPendingPR(id) {
			t.Errorf("after Sync, HasPendingPR(%q) = false while its batch PR is open", id)
		}
		if pr, ok := tr.PendingPRForTenant(id); !ok || pr.Number != 9 || len(pr.Tenants) != 2 {
			t.Errorf("after Sync, PendingPRForTenant(%q) = %+v, %v; want the batch PR", id, pr, ok)
		}
		if len(tr.ClaimTenants([]string{id})) == 0 {
			t.Errorf("after Sync, ClaimTenants(%q) succeeded: a second PR could be opened", id)
		}
	}
}

// #3123 review F1: RegisterPR and Sync run concurrently in production (a
// PR-mode batch vs WatchLoop / RefreshNow). Run under -race: the previous
// Sync read the record map outside the lock while RegisterPR wrote it.
func TestSync_ConcurrentRegisterPRIsRaceFree(t *testing.T) {
	t.Cleanup(ResetMetricsRegistriesForTest)
	tr := NewPollingTracker(func() ([]PRInfo, error) {
		return []PRInfo{{Number: 1, HeadRef: batchRefA}}, nil
	}, "test", time.Hour)
	var wg sync.WaitGroup
	for g := 0; g < 4; g++ {
		wg.Add(2)
		go func(g int) {
			defer wg.Done()
			for i := 0; i < 200; i++ {
				tr.RegisterPR(PRInfo{Number: i, HeadRef: fmt.Sprintf("%s%d-%d", BatchBranchPrefix, g, i), Tenants: []string{"tenant-r"}})
			}
		}(g)
		go func() {
			defer wg.Done()
			for i := 0; i < 50; i++ {
				tr.Sync()
			}
		}()
	}
	wg.Wait()
}

// #5106: a claim over several tenants is all or none, and lists every tenant
// that blocks it.
func TestClaimTenants_AllOrNone(t *testing.T) {
	t.Parallel()
	tr := NewPollingTracker(nil, "test", time.Hour)
	tr.RegisterPR(PRInfo{Number: 1, HeadRef: "tenant-api/t-pending/1", TenantID: "t-pending"})
	if b := tr.ClaimTenants([]string{"t-claimed"}); len(b) != 0 {
		t.Fatalf("first claim blocked by %v", b)
	}
	if got := fmt.Sprint(tr.ClaimTenants([]string{"t-free", "t-pending", "t-claimed", "t-pending"})); got != "[t-pending t-claimed]" {
		t.Errorf("blocked = %s, want [t-pending t-claimed]", got)
	}
	if b := tr.ClaimTenants([]string{"t-free", "t-free"}); len(b) != 0 {
		t.Errorf("t-free was claimed by the refused call, or by its own repeat: %v", b)
	}
}

// #5106: a PR registered while a sync's forge call is in flight still blocks
// its tenants when that call returns a list without it — for a single-tenant
// PR, a batch PR and an unconfirmed one. The next sync decides.
func TestSync_KeepsTenantsBlockedForPRRegisteredDuringForgeCall(t *testing.T) {
	t.Cleanup(ResetMetricsRegistriesForTest)
	for name, pr := range map[string]PRInfo{
		"single":      {Number: 9, HeadRef: "tenant-api/t-a/1", TenantID: "t-a"},
		"batch":       {Number: 9, HeadRef: batchRefA, Tenants: []string{"t-a"}},
		"unconfirmed": {HeadRef: batchRefA, Tenants: []string{"t-a"}},
	} {
		var tr *PollingTracker
		tr = NewPollingTracker(func() ([]PRInfo, error) {
			tr.RegisterPR(pr)
			return nil, nil
		}, "test", time.Hour)
		tr.Sync()
		if len(tr.ClaimTenants([]string{"t-a"})) == 0 {
			t.Errorf("%s: t-a could be claimed while its PR is open", name)
		}
		if got, want := len(tr.PendingPRs()), min(pr.Number, 1); got != want {
			t.Errorf("%s: %d PRs listed, want %d", name, got, want)
		}
		tr.lister = func() ([]PRInfo, error) { return nil, nil }
		tr.Sync()
		if b := tr.ClaimTenants([]string{"t-a"}); len(b) != 0 {
			t.Errorf("%s: t-a still blocked after a sync that no longer lists its PR", name)
		}
	}
}

func TestCreateRefused(t *testing.T) {
	t.Parallel()
	api := func(status int) error {
		return fmt.Errorf("create PR: %w", &APIError{StatusCode: status, RateLimited: status == 429})
	}
	for _, c := range []struct {
		err  error
		want bool
	}{
		{api(400), true}, {api(403), true}, {api(404), true}, {api(422), true}, {api(429), true},
		{fmt.Errorf("create PR: %w", ErrCircuitOpen), true},
		{api(408), false}, {api(409), false}, {api(500), false}, {api(502), false},
		{fmt.Errorf("parse PR response: EOF"), false}, {nil, false},
	} {
		if got := CreateRefused(c.err); got != c.want {
			t.Errorf("CreateRefused(%v) = %t, want %t", c.err, got, c.want)
		}
	}
}

// #5106: a sync that runs before the forge lists a batch PR (a create that
// answered 5xx and went through late) unblocks its tenants, but the PR is
// recognised once it is listed.
func TestSync_BatchPRListedLateKeepsItsTenants(t *testing.T) {
	t.Cleanup(ResetMetricsRegistriesForTest)
	var list []PRInfo
	tr := NewPollingTracker(func() ([]PRInfo, error) { return list, nil }, "test", time.Hour)
	tr.RegisterPR(PRInfo{HeadRef: batchRefA, Tenants: []string{"t-a"}})
	tr.Sync()
	if tr.HasPendingPR("t-a") {
		t.Fatal("t-a still blocked after a sync that lists no PR")
	}
	list = []PRInfo{{Number: 1, HeadRef: batchRefA}}
	tr.Sync()
	if pr, ok := tr.PendingPRForTenant("t-a"); !ok || pr.Number != 1 {
		t.Errorf("PendingPRForTenant(t-a) = %+v, %t; want the batch PR #1", pr, ok)
	}
}
