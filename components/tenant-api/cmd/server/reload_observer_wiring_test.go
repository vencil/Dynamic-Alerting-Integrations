package main

import (
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"slices"
	"sort"
	"strings"
	"sync"
	"testing"

	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/tenantorg"
	"github.com/vencil/tenant-api/internal/views"
)

// recordingObserver collects the component label of every RecordReload call.
// SetReloadObserver replays the initial-load outcome on install, so wiring alone
// produces exactly one call per wired manager.
type recordingObserver struct {
	mu     sync.Mutex
	labels map[string]bool
}

func (r *recordingObserver) RecordReload(component string, ok bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.labels[component] = ok
}

// newWiringManagers builds main's config manager list (configManagers) with the
// same constructors main uses (not a path-less configwatcher.NewStatic
// snapshot, whose label is the caller's choice), against an empty conf.d and an
// empty state store.
func newWiringManagers(t *testing.T) []configManager {
	t.Helper()
	store, err := statestore.NewDir(t.TempDir(), nil)
	if err != nil {
		t.Fatal(err)
	}
	rbacMgr, err := rbac.NewManager("", nil)
	if err != nil {
		t.Fatal(err)
	}
	tenantOrgMgr, err := tenantorg.NewManager(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	return configManagers(rbacMgr, tenantOrgMgr, fedpolicy.NewManager(store), groups.NewManager(store), views.NewManager(store))
}

// #1073: main wires every manager of configManagers to the reload observer,
// and the observer's component set is those managers' labels
// (configManagerLabels). A component in the set that main does not wire would
// keep its last-reload-successful gauge at the starting 0 for ever
// (TenantApiConfigReloadStale fires on a healthy manager).
//
// What it does NOT cover:
//   - main not calling wireConfigReloadObserver at all (this test calls the
//     function directly, not main);
//   - a manager missing from configManagers: it is in neither the wiring nor
//     the component set, so both sides stay equal.
//     TestConfigManagers_CoverEveryWatcherLabel guards the list against the
//     configwatcher.New call sites instead.
func TestWireConfigReloadObserver_CoversEveryComponent(t *testing.T) {
	t.Parallel()
	obs := &recordingObserver{labels: map[string]bool{}}
	managers := newWiringManagers(t)

	wireConfigReloadObserver(obs, managers)

	wired := make([]string, 0, len(obs.labels))
	for c, ok := range obs.labels {
		wired = append(wired, c)
		if !ok {
			t.Errorf("component %q replayed a failed initial load on empty fixtures", c)
		}
	}
	sort.Strings(wired)
	want := configManagerLabels(managers)
	sort.Strings(want)
	if !reflect.DeepEqual(wired, want) {
		t.Fatalf("wireConfigReloadObserver wires %v, but the reload metrics are emitted for %v — "+
			"an unwired component's last-reload-successful gauge never leaves 0", wired, want)
	}
}

// End to end with the real store: after main's wiring the observer covers one
// component per manager, and every gauge reads 1 on healthy managers. Pairs
// with the handler-side test that pins an unwired component at 0.
func TestWireConfigReloadObserver_HealthyManagersReadOne(t *testing.T) {
	// NOT t.Parallel: NewConfigReloadObserver installs the package-level store
	// /metrics renders.
	managers := newWiringManagers(t)
	obs := handler.NewConfigReloadObserver(configManagerLabels(managers))

	wireConfigReloadObserver(obs, managers)

	m := obs.(*handler.ConfigReloadMetrics)
	if got := len(m.Components()); got != len(managers) {
		t.Fatalf("observer covers %d components (%v) for %d managers — two managers share a label",
			got, m.Components(), len(managers))
	}
	snap := m.StateSnapshot()
	for _, c := range m.Components() {
		if snap[c] != 1 {
			t.Errorf("last_reload_successful{component=%q} = %d after wiring, want 1", c, snap[c])
		}
	}
}

// configManagers must hold every manager that constructs a hot-reloading
// configwatcher.Watcher: a manager left out runs no WatchLoop and reports no
// reload outcome, and RecordReload ignores a label it was not built with, so
// the omission is invisible at run time. This test makes the list's coverage
// mechanical: the labels of the configwatcher.New / NewWithReader call sites
// under internal/ must be exactly the labels of the managers configManagers
// returns.
//
// configwatcher.NewStatic is not a construction site here: it is path-less
// (WatchLoop and Reload are no-ops), and its one production caller,
// rbac.NewCandidate, builds a dry-run snapshot that never reloads.
func TestConfigManagers_CoverEveryWatcherLabel(t *testing.T) {
	t.Parallel()
	// reCall finds EVERY construction site; reLabel finds only those whose
	// label is a string literal. If the two counts differ, some call site
	// passes a const or variable label that reLabel cannot see — the guard
	// would be blind to exactly the manager it is meant to protect, so that is
	// a hard failure. `(\[[^]]*\])?` also matches explicit generic
	// instantiation (`configwatcher.New[T](…)`).
	reCall := regexp.MustCompile(`configwatcher\.New(?:WithReader)?(\[[^]]*\])?\(`)
	reLabel := regexp.MustCompile(`configwatcher\.New(?:WithReader)?(\[[^]]*\])?\(\s*[A-Za-z0-9_.]+\s*,\s*"([^"]+)"`)

	var found []string
	calls := 0
	err := filepath.WalkDir(filepath.Join("..", "..", "internal"), func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() || !strings.HasSuffix(p, ".go") || strings.HasSuffix(p, "_test.go") {
			return nil
		}
		b, readErr := os.ReadFile(p)
		if readErr != nil {
			return readErr
		}
		src := string(b)
		calls += len(reCall.FindAllString(src, -1))
		for _, m := range reLabel.FindAllStringSubmatch(src, -1) {
			found = append(found, m[2]) // group 1 is the optional [TypeArgs]
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walk internal/: %v", err)
	}
	if calls != len(found) {
		t.Fatalf("found %d configwatcher.New call site(s) but only %d with a string-literal label "+
			"(%v) — a non-literal label is invisible to this guard; extend reLabel or inline the literal",
			calls, len(found), found)
	}
	sort.Strings(found)

	var listed []string
	for _, m := range newWiringManagers(t) {
		listed = append(listed, m.Label)
	}
	sort.Strings(listed)
	if !slices.Equal(found, listed) {
		t.Fatalf("configwatcher.New call sites carry labels %v, but configManagers lists %v — "+
			"a manager missing from configManagers never reloads and reports nothing", found, listed)
	}
}
