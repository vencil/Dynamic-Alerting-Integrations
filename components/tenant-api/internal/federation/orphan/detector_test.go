package orphan

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/statestore"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

func TestScanOrphans(t *testing.T) {
	known := map[string]struct{}{"db-a": {}, "db-b": {}}
	records := []token.Record{
		{TokenID: "ftk_live_a", TenantID: "db-a"},
		{TokenID: "ftk_zombie", TenantID: "db-gone"},
		{TokenID: "ftk_live_b", TenantID: "db-b"},
	}
	subsets := []string{"db-b", "db-stale", "db-a"}

	rep := scanOrphans(known, records, subsets)

	if !reflect.DeepEqual(rep.Tokens, []string{"ftk_zombie"}) {
		t.Errorf("orphaned tokens = %v, want [ftk_zombie]", rep.Tokens)
	}
	if !reflect.DeepEqual(rep.Subsets, []string{"db-stale"}) {
		t.Errorf("orphaned subsets = %v, want [db-stale]", rep.Subsets)
	}
}

func TestScanOrphans_AllKnown(t *testing.T) {
	known := map[string]struct{}{"db-a": {}}
	rep := scanOrphans(known,
		[]token.Record{{TokenID: "t1", TenantID: "db-a"}},
		[]string{"db-a"})
	if !rep.empty() {
		t.Errorf("expected no orphans, got %+v", rep)
	}
}

func TestScanOrphans_Empty(t *testing.T) {
	rep := scanOrphans(map[string]struct{}{}, nil, nil)
	if !rep.empty() {
		t.Errorf("expected empty report, got %+v", rep)
	}
}

// All tenants absent (the conf.d-wiped disaster). The detector reports
// everything orphaned — a true, alarming signal, not damage: it only
// observes and never revokes, so there is no misfire to guard against.
func TestScanOrphans_AllOrphaned(t *testing.T) {
	rep := scanOrphans(map[string]struct{}{},
		[]token.Record{{TokenID: "t1", TenantID: "db-a"}, {TokenID: "t2", TenantID: "db-b"}},
		[]string{"db-a"})
	if len(rep.Tokens) != 2 || len(rep.Subsets) != 1 {
		t.Errorf("expected 2 tokens + 1 subset orphaned, got %+v", rep)
	}
}

// TestKnownTenants pins #4609: the known set is what the files declare, as
// the exporter reads them — several tenants in one file, a tenant in a
// subdirectory, a tenant that is not its file's name — plus the name of a
// tenant file that declares nothing (it may be one truncated in place), and
// never a `_`, hidden or non-YAML file.
func TestKnownTenants(t *testing.T) {
	dir := t.TempDir()
	files := map[string]string{
		"db-a.yaml":               "tenants:\n  db-a: {}\n",
		"pair.yml":                "tenants:\n  db-b: {}\n  db-c: {}\n",
		"team/deep.yaml":          "tenants:\n  db-d: {}\n",
		"mismatch.yaml":           "tenants:\n  db-e: {}\n",
		"shell.yaml":              "",
		"_defaults.yaml":          "defaults: {}\n",
		"_rbac.yaml":              "{}",
		"_federation_policy.yaml": "{}",
		".hidden.yaml":            "tenants:\n  h: {}\n",
		"notes.txt":               "tenants:\n  n: {}\n",
	}
	for rel, body := range files {
		p := filepath.Join(dir, rel)
		if err := os.MkdirAll(filepath.Dir(p), 0o700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	known, unread, _, err := knownTenants(scanOf(dir), nil)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]struct{}{"db-a": {}, "db-b": {}, "db-c": {}, "db-d": {}, "db-e": {}, "shell": {}}
	if !reflect.DeepEqual(known, want) || len(unread) != 0 {
		t.Errorf("known tenants = %v, unread = %v; want %v and none", known, unread, want)
	}
}

// A read error must surface as an error — never as an empty set, which
// scanOrphans would read as "every tenant is gone".
func TestKnownTenants_ReadError(t *testing.T) {
	if _, _, _, err := knownTenants(scanOf(filepath.Join(t.TempDir(), "nope")), nil); err == nil {
		t.Fatal("expected an error for a missing configDir, got nil")
	}
}

// TestDetector_ScanOnce_UnreadFileSkipsVerdict pins #4609's #1680 stance: a
// tenant file the walk cannot read declares nothing, but may be a live
// tenant — db-gone's here. The pass gives no verdict (the published gauges
// stay as they were, never spiking to "orphaned") and says how many files
// it could not read; once the file is repaired, the next pass judges again.
func TestDetector_ScanOnce_UnreadFileSkipsVerdict(t *testing.T) {
	saveGauges(t)
	dir, subs := seedConfDir(t)
	subs.ids = nil
	d := NewDetector(scanOf(dir), subs.list, func() ([]token.Record, error) {
		return []token.Record{{TokenID: "ftk_live", TenantID: "db-a"}}, nil
	})
	d.scanOnce()
	if tok, sub := OrphanCounts(); tok != 0 || sub != 0 || UnreadFiles() != 0 {
		t.Fatalf("baseline = (%d, %d, unread %d), want (0, 0, 0)", tok, sub, UnreadFiles())
	}

	broken := filepath.Join(dir, "db-gone.yaml")
	if err := os.WriteFile(broken, []byte("tenants: [\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	d = NewDetector(scanOf(dir), subs.list, liveAndZombieRecords)
	d.scanOnce()
	if tok, sub := OrphanCounts(); tok != 0 || sub != 0 {
		t.Errorf("with db-gone.yaml unparseable: OrphanCounts() = (%d, %d), want the earlier (0, 0) — its token was judged orphaned", tok, sub)
	}
	if got := UnreadFiles(); got != 1 {
		t.Errorf("UnreadFiles() = %d, want 1", got)
	}

	writeTenantFile(t, dir, "db-gone.yaml")
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 0 || UnreadFiles() != 0 {
		t.Errorf("after the repair: tokens %d, unread %d; want 0, 0", tok, UnreadFiles())
	}
}

// TestDetector_ScanOnce_TruncatedTenantFileIsNotOffboarded: a tenant file
// emptied in place declares nothing, but its tenant's token is not orphaned
// (the pre-#4609 name enumeration counted it too), and the pass still
// judges the rest.
func TestDetector_ScanOnce_TruncatedTenantFileIsNotOffboarded(t *testing.T) {
	saveGauges(t)
	dir, subs := seedConfDir(t)
	subs.ids = nil
	if err := os.WriteFile(filepath.Join(dir, "db-gone.yaml"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	d := NewDetector(scanOf(dir), subs.list, func() ([]token.Record, error) {
		return []token.Record{{TokenID: "ftk_gone", TenantID: "db-gone"}, {TokenID: "ftk_x", TenantID: "db-x"}}, nil
	})
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 1 || UnreadFiles() != 0 {
		t.Errorf("OrphanCounts tokens = %d, unread = %d; want 1 (db-x only), 0", tok, UnreadFiles())
	}
}

// TestDetector_ScanOnce_TruncatedSharedFileKeepsItsTenants (#4625 review): a
// file declaring pa and pb, emptied in place, is named for neither; the
// detector remembers what an earlier pass saw it declare, so neither token
// reads as orphaned — through a pass where it is broken, too. Once the file
// is gone, they are judged again, even if an empty file of that name returns.
func TestDetector_ScanOnce_TruncatedSharedFileKeepsItsTenants(t *testing.T) {
	saveGauges(t)
	dir := t.TempDir()
	pair := filepath.Join(dir, "pair.yaml")
	if err := os.WriteFile(pair, []byte("tenants:\n  pa: {}\n  pb: {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	none := func() ([]string, error) { return nil, nil }
	d := NewDetector(scanOf(dir), none, func() ([]token.Record, error) {
		return []token.Record{{TokenID: "ftk_pa", TenantID: "pa"}, {TokenID: "ftk_pb", TenantID: "pb"}}, nil
	})
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 0 {
		t.Fatalf("baseline tokens = %d, want 0", tok)
	}
	if err := os.WriteFile(pair, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 0 || UnreadFiles() != 0 {
		t.Errorf("pair.yaml truncated: tokens %d, unread %d; want 0, 0 — pa and pb read as offboarded", tok, UnreadFiles())
	}
	if err := os.WriteFile(pair, []byte("tenants: [\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	d.scanOnce() // broken: no verdict, but the memory must survive it
	if err := os.WriteFile(pair, []byte("# emptied again\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 0 {
		t.Errorf("pair.yaml broken then emptied: tokens %d, want 0", tok)
	}
	if err := os.Remove(pair); err != nil {
		t.Fatal(err)
	}
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 2 {
		t.Errorf("pair.yaml removed: tokens %d, want 2 — a deleted file must not keep its tenants", tok)
	}
	// Made again as an empty shell, it is a new file: the memory of the
	// deleted one is gone, so pa and pb stay judged offboarded.
	if err := os.WriteFile(pair, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	d.scanOnce()
	if tok, _ := OrphanCounts(); tok != 2 {
		t.Errorf("pair.yaml made again empty: tokens %d, want 2 — the deleted file's tenants came back", tok)
	}
}

// TestDetector_ScanOnce_TenantsTheRootNamesDoNotShow: since #4601 a token is
// issued for any tenant the exporter's walk declares; the detector must count
// the same set, or a token for a tenant in a subdirectory or in a shared
// file reads as orphaned (it did before #4609).
func TestDetector_ScanOnce_TenantsTheRootNamesDoNotShow(t *testing.T) {
	saveGauges(t)
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "pair.yaml"), []byte("tenants:\n  pa: {}\n  pb: {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(dir, "team"), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "team", "deep.yaml"), []byte("tenants:\n  deep: {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	d := NewDetector(scanOf(dir), func() ([]string, error) { return []string{"pb"}, nil }, func() ([]token.Record, error) {
		return []token.Record{{TokenID: "ftk_pa", TenantID: "pa"}, {TokenID: "ftk_deep", TenantID: "deep"}}, nil
	})
	d.scanOnce()
	if tok, sub := OrphanCounts(); tok != 0 || sub != 0 {
		t.Errorf("OrphanCounts() = (%d, %d), want (0, 0)", tok, sub)
	}
}

// SubsetTenants lists the tenant of every subset record and ignores the
// store's other records.
func TestSubsetTenants(t *testing.T) {
	st, err := statestore.NewDir(t.TempDir(), nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, k := range []string{statestore.SubsetKey("db-a"), statestore.SubsetKey("db-stale"), statestore.KeyGroups, statestore.KeyFederationPolicy} {
		if _, err := st.Mutate(context.Background(), k, statestore.Meta{}, func([]byte) ([]byte, error) { return []byte("{}"), nil }); err != nil {
			t.Fatal(err)
		}
	}
	got, err := SubsetTenants(st)()
	if err != nil {
		t.Fatal(err)
	}
	sort.Strings(got)
	if want := []string{"db-a", "db-stale"}; !reflect.DeepEqual(got, want) {
		t.Errorf("subset tenants = %v, want %v", got, want)
	}
}

// An empty store is the common case (no tenant has configured a subset).
func TestSubsetTenants_Empty(t *testing.T) {
	st, err := statestore.NewDir(t.TempDir(), nil)
	if err != nil {
		t.Fatal(err)
	}
	got, err := SubsetTenants(st)()
	if err != nil || len(got) != 0 {
		t.Fatalf("SubsetTenants on an empty store = %v, %v; want none, nil", got, err)
	}
}

// ── Detector wiring (scanOnce / Run) ────────────────────────────────────
//
// The tests below exercise the I/O wiring around the pure scanOrphans
// diff: gauge updates and — critically — the fail-safe invariant that a
// READ ERROR anywhere in the pass (conf.d, _federation/, token store)
// skips the pass WITHOUT touching the gauges. A transient failure must
// never be published as "everything is orphaned" (detector.go, the
// "cannot scan _federation/, skipping pass" early return).
//
// NOT parallel: orphanedTokens / orphanedSubsets are package-level
// gauges. Each test snapshots and restores them.

// saveGauges snapshots the orphan gauges and restores them on cleanup so
// these tests cannot leak state into each other (or future gauge tests).
func saveGauges(t *testing.T) {
	t.Helper()
	prevTok, prevSub := OrphanCounts()
	prevUnread := UnreadFiles()
	t.Cleanup(func() {
		orphanedTokens.Store(prevTok)
		orphanedSubsets.Store(prevSub)
		unreadFiles.Store(prevUnread)
	})
}

// writeTenantFile drops a minimal tenant YAML into dir, declaring the
// tenant its name's stem says (the walker counts what a file declares, not
// its name).
func writeTenantFile(t *testing.T, dir, name string) {
	t.Helper()
	id := strings.TrimSuffix(strings.TrimSuffix(name, ".yaml"), ".yml")
	if err := os.WriteFile(filepath.Join(dir, name), []byte("tenants:\n  "+id+": {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
}

// scanOf is the detector's tenant set on a cold walk of dir.
func scanOf(dir string) confd.TenantsFunc {
	return func() (cfg.TenantSet, error) { return confd.ScanTenants(dir) }
}

// subsetList is a settable subset listing for the detector.
type subsetList struct{ ids []string }

func (l *subsetList) list() ([]string, error) { return l.ids, nil }

// seedConfDir builds a conf.d with one live tenant (db-a) and a subset
// listing with one stale subset (db-stale), so a scan against a store
// holding a zombie token yields exactly (1 orphaned token, 1 orphaned subset).
func seedConfDir(t *testing.T) (string, *subsetList) {
	t.Helper()
	dir := t.TempDir()
	writeTenantFile(t, dir, "db-a.yaml")
	return dir, &subsetList{ids: []string{"db-stale"}}
}

// liveAndZombieRecords returns a records func: one token owned by the
// live tenant, one owned by a tenant no longer in conf.d.
func liveAndZombieRecords() ([]token.Record, error) {
	return []token.Record{
		{TokenID: "ftk_live", TenantID: "db-a"},
		{TokenID: "ftk_zombie", TenantID: "db-gone"},
	}, nil
}

func TestDetector_ScanOnce_UpdatesGauges(t *testing.T) {
	saveGauges(t)
	dir, subs := seedConfDir(t)

	d := NewDetector(scanOf(dir), subs.list, liveAndZombieRecords)
	d.scanOnce()

	tok, sub := OrphanCounts()
	if tok != 1 || sub != 1 {
		t.Fatalf("OrphanCounts() = (%d, %d), want (1, 1)", tok, sub)
	}

	// A later clean scan OVERWRITES the gauges back to zero (gauge, not
	// counter semantics): make the zombie's tenant reappear and drop the
	// stale subset.
	writeTenantFile(t, dir, "db-gone.yaml")
	subs.ids = []string{"db-a"}
	d.scanOnce()
	if tok, sub := OrphanCounts(); tok != 0 || sub != 0 {
		t.Errorf("clean rescan OrphanCounts() = (%d, %d), want (0, 0)", tok, sub)
	}
}

// TestDetector_ScanOnce_FailSafeSkipsPass locks the fail-safe invariant:
// every read-error path (conf.d unreadable, _federation/ unreadable,
// token store listing fails) must SKIP the pass and leave the previously
// published gauges untouched — never zero them, never spike them to
// "all orphaned".
func TestDetector_ScanOnce_FailSafeSkipsPass(t *testing.T) {
	saveGauges(t)

	// Publish a known-good baseline first: (1, 1).
	dir, subs := seedConfDir(t)
	d := NewDetector(scanOf(dir), subs.list, liveAndZombieRecords)
	d.scanOnce()
	if tok, sub := OrphanCounts(); tok != 1 || sub != 1 {
		t.Fatalf("baseline OrphanCounts() = (%d, %d), want (1, 1)", tok, sub)
	}

	assertGaugesUntouched := func(t *testing.T, when string) {
		t.Helper()
		if tok, sub := OrphanCounts(); tok != 1 || sub != 1 {
			t.Errorf("%s: OrphanCounts() = (%d, %d), want the pre-error (1, 1) — a transient read error leaked into the gauges", when, tok, sub)
		}
	}

	t.Run("confd_unreadable", func(t *testing.T) {
		bad := NewDetector(scanOf(filepath.Join(t.TempDir(), "nope")), subs.list, liveAndZombieRecords)
		bad.scanOnce()
		assertGaugesUntouched(t, "conf.d read error")
	})

	t.Run("subset_list_error", func(t *testing.T) {
		bad := NewDetector(scanOf(dir), func() ([]string, error) {
			return nil, errors.New("state store unavailable")
		}, liveAndZombieRecords)
		bad.scanOnce()
		assertGaugesUntouched(t, "subset listing error")
	})

	t.Run("token_store_error", func(t *testing.T) {
		bad := NewDetector(scanOf(dir), subs.list, func() ([]token.Record, error) {
			return nil, errors.New("configmap get: transient apiserver timeout")
		})
		bad.scanOnce()
		assertGaugesUntouched(t, "token store list error")
	})

	// And the recovery: once the store answers again, the next pass
	// publishes fresh values.
	d.scanOnce()
	if tok, sub := OrphanCounts(); tok != 1 || sub != 1 {
		t.Errorf("recovery scan OrphanCounts() = (%d, %d), want (1, 1)", tok, sub)
	}
}

// TestDetector_Run_ScansImmediatelyTicksAndStops drives the Run loop:
// one scan fires immediately (before any tick), the ticker fires at
// least one more, and closing stopCh terminates the goroutine.
func TestDetector_Run_ScansImmediatelyTicksAndStops(t *testing.T) {
	saveGauges(t)
	dir, subs := seedConfDir(t)

	var scans atomic.Int64
	d := NewDetector(scanOf(dir), subs.list, func() ([]token.Record, error) {
		scans.Add(1)
		return liveAndZombieRecords()
	})

	stopCh := make(chan struct{})
	done := make(chan struct{})
	go func() {
		defer close(done)
		d.Run(2*time.Millisecond, stopCh)
	}()

	// Wait for the immediate scan plus at least one ticker-driven scan.
	deadline := time.After(5 * time.Second)
	for scans.Load() < 2 {
		select {
		case <-deadline:
			t.Fatalf("Run performed %d scans within 5s, want >= 2 (immediate + tick)", scans.Load())
		case <-time.After(time.Millisecond):
		}
	}

	close(stopCh)
	select {
	case <-done:
	case <-time.After(5 * time.Second):
		t.Fatal("Run did not return within 5s of stopCh closing")
	}

	if tok, sub := OrphanCounts(); tok != 1 || sub != 1 {
		t.Errorf("after Run, OrphanCounts() = (%d, %d), want (1, 1)", tok, sub)
	}
}
